"""The guard's state folder, `~/.package-guard/`.

    config.json              the policy and the trusted packages; built-in defaults apply without it
    stamps.json              lockfile hashes and package versions that passed, with the time they passed,
                             and the lockfiles whose full check blocked (`failed:` keys) until they pass
    last-verdict.json        the last blocked check: its findings, the day each too-new version clears and the
                             plain-words report, for whatever has to act on it
    cache/published.json     publish time per package version, which never changes once set
    cache/osv-vulns.json     OSV severity per advisory id and modified time
    cache/osv-fixed.json     the versions that fix an advisory for a package, kept for `stamp_ttl_hours`

config.json:

    {
      "minimum_release_age_days": 7,
      "block_vulnerabilities_at": "high",
      "stamp_ttl_hours": 24,
      "trusted": [
        {"ecosystem": "npm", "name": "@me/*", "reason": "my own packages"},
        {"ecosystem": "npm", "name": "left-pad", "version": "1.3.0", "reason": "reviewed", "expires": "2027-01-31"},
        {"ecosystem": "npm", "name": "@work/*", "reason": "private feed", "private": true}
      ]
    }

A trusted package skips the release-age check and the block on non-registry sources, but
is still scanned for malware and vulnerabilities. A `private` entry is never sent to any
advisory database or registry, so its name stays on this machine; it is not scanned.

Every file is written to a temporary file and renamed, so a crash cannot leave a half-written file.
"""

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from lockfiles import Package, canonical_ecosystem

DEFAULT_HOME = Path.home() / ".package-guard"
THRESHOLDS = ("low", "medium", "high", "critical", "never")
FAILED = "failed:"


class ConfigError(ValueError):
    pass


def read_json(path: Path) -> Any:
    """Return the file's JSON, or None when it cannot be read or parsed."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None


def write_json(path: Path, data: Any, *, sort_keys: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(data, indent=2, sort_keys=sort_keys), encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class TrustEntry:
    ecosystem: str
    name: str
    reason: str
    version: str | None = None
    expires: date | None = None
    private: bool = False

    def matches(self, package: Package, today: date) -> bool:
        if self.expires is not None and today > self.expires:
            return False
        if self.ecosystem != package.ecosystem:
            return False
        if not fnmatchcase(package.name.lower(), self.name.lower()):
            return False
        return self.version is None or self.version == package.version

    def to_json(self) -> dict:
        entry: dict[str, Any] = {"ecosystem": self.ecosystem, "name": self.name, "reason": self.reason}
        if self.version:
            entry["version"] = self.version
        if self.expires:
            entry["expires"] = self.expires.isoformat()
        if self.private:
            entry["private"] = True
        return entry


@dataclass(frozen=True)
class Config:
    minimum_release_age_days: int = 7
    block_vulnerabilities_at: str = "high"
    stamp_ttl_hours: int = 24
    trusted: tuple[TrustEntry, ...] = ()

    def trust_for(self, package: Package, today: date) -> TrustEntry | None:
        return next((entry for entry in self.trusted if entry.matches(package, today)), None)


def check_trust_pattern(name: str) -> None:
    """Refuse a pattern that trusts every package, or every scope: it would switch the checks off."""
    if re.split(r"[*?\[]", name, maxsplit=1)[0] in {"", "@"}:
        raise ConfigError(f"trust pattern {name!r} must start with a package name or a scope, such as @me/*")


def parse_trust_entry(raw: object) -> TrustEntry:
    if not isinstance(raw, dict) or not raw.get("name") or not raw.get("ecosystem") or not raw.get("reason"):
        raise ConfigError(f"each trusted entry needs ecosystem, name and reason: {raw!r}")
    check_trust_pattern(str(raw["name"]))
    try:
        expires = date.fromisoformat(raw["expires"]) if raw.get("expires") else None
        ecosystem = canonical_ecosystem(str(raw["ecosystem"]))
    except ValueError as error:
        raise ConfigError(f"trusted entry {raw['name']!r}: {error}") from None
    return TrustEntry(
        ecosystem=ecosystem,
        name=str(raw["name"]),
        reason=str(raw["reason"]),
        version=str(raw["version"]) if raw.get("version") else None,
        expires=expires,
        private=bool(raw.get("private", False)),
    )


def parse_config(raw: object) -> Config:
    if not isinstance(raw, dict):
        raise ConfigError("config.json must hold a JSON object")
    defaults = Config()
    age = raw.get("minimum_release_age_days", defaults.minimum_release_age_days)
    threshold = str(raw.get("block_vulnerabilities_at", defaults.block_vulnerabilities_at)).lower()
    ttl = raw.get("stamp_ttl_hours", defaults.stamp_ttl_hours)
    if not isinstance(age, int) or age < 0:
        raise ConfigError("minimum_release_age_days must be a whole number of days, 0 or more")
    if threshold not in THRESHOLDS:
        raise ConfigError(f"block_vulnerabilities_at must be one of {', '.join(THRESHOLDS)}")
    if not isinstance(ttl, int) or ttl < 1:
        raise ConfigError("stamp_ttl_hours must be a whole number of hours, 1 or more")
    trusted = tuple(parse_trust_entry(entry) for entry in raw.get("trusted", []))
    return Config(age, threshold, ttl, trusted)


class Store:
    def __init__(self, home: Path = DEFAULT_HOME) -> None:
        self.home = home
        self.config_path = home / "config.json"
        self.stamps_path = home / "stamps.json"
        self.verdict_path = home / "last-verdict.json"
        self.published_path = home / "cache" / "published.json"
        self.vulns_path = home / "cache" / "osv-vulns.json"
        self.fixed_path = home / "cache" / "osv-fixed.json"

    def load_config(self) -> Config:
        if not self.config_path.exists():
            return Config()
        raw = read_json(self.config_path)
        if raw is None:
            raise ConfigError(f"{self.config_path} cannot be read as JSON")
        return parse_config(raw)

    def add_trust(self, entry: TrustEntry) -> bool:
        """Add the entry, replacing one for the same ecosystem, name and version. Return whether the file changed."""
        raw = read_json(self.config_path) if self.config_path.exists() else {}
        if not isinstance(raw, dict):
            raise ConfigError(f"{self.config_path} cannot be read as JSON")
        parse_config(raw)
        kept = [
            item
            for item in raw.get("trusted", [])
            if (canonical_ecosystem(str(item.get("ecosystem", ""))), item.get("name"), item.get("version") or None)
            != (entry.ecosystem, entry.name, entry.version)
        ]
        updated = [*kept, entry.to_json()]
        if updated == raw.get("trusted", []):
            return False
        write_json(self.config_path, {**raw, "trusted": updated})
        return True

    def read_cache(self, path: Path) -> dict:
        cached = read_json(path)
        return cached if isinstance(cached, dict) else {}

    def has_valid_stamp(self, key: str, now: datetime, ttl_hours: int) -> bool:
        stamps = self.read_cache(self.stamps_path)
        stamp = stamps.get(key)
        if not isinstance(stamp, dict):
            return False
        try:
            checked_at = datetime.fromisoformat(stamp["checked_at"])
        except KeyError, TypeError, ValueError:
            return False
        return timedelta(0) <= now - checked_at <= timedelta(hours=ttl_hours)

    def write_stamp(self, key: str, now: datetime, label: str) -> None:
        stamps = self.read_cache(self.stamps_path)
        cutoff = now - timedelta(days=30)
        stamps = {
            k: v for k, v in stamps.items() if isinstance(v, dict) and v.get("checked_at", "") >= cutoff.isoformat()
        }
        stamps[key] = {"checked_at": now.isoformat(), "label": label}
        stamps.pop(FAILED + key, None)
        write_json(self.stamps_path, stamps)

    def write_failure(self, key: str, now: datetime, label: str) -> None:
        """Remember that a full check of this key blocked, so a malware-only gate does not let it through."""
        self.write_stamp(FAILED + key, now, label)

    def write_verdict(self, record: dict) -> None:
        write_json(self.verdict_path, record, sort_keys=False)

    def clear_verdict(self) -> None:
        self.verdict_path.unlink(missing_ok=True)

    def read_verdict(self) -> dict:
        record = read_json(self.verdict_path)
        return record if isinstance(record, dict) else {}

    def has_failure(self, key: str) -> bool:
        return isinstance(self.read_cache(self.stamps_path).get(FAILED + key), dict)


def lockfile_stamp_key(path: Path) -> str:
    return "lockfile:" + hashlib.sha256(path.read_bytes()).hexdigest()


def package_stamp_key(package: Package) -> str:
    return "package:" + package.key.lower()
