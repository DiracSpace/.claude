"""Read the exact package versions a lockfile pins.

`read_lockfile(path)` picks a parser by file name and returns one `Package` per distinct
ecosystem, name and version. The standard library has no YAML parser, so pnpm-lock.yaml
and pubspec.lock are read line by line: only the few keys needed here are understood.

A package that does not come from its ecosystem's public registry (a git, tarball, path
or link dependency) is returned with `registry=False`. The checkers cannot vouch for it,
so the policy blocks it unless it is trusted.
"""

import json
import os
import re
import sys
import tomllib
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

NPM = "npm"
PYPI = "PyPI"
PUB = "Pub"
NUGET = "NuGet"
PSGALLERY = "PSGallery"

ECOSYSTEMS = (NPM, PYPI, PUB, NUGET, PSGALLERY)

LOCKFILE_NAMES = (
    "pnpm-lock.yaml",
    "uv.lock",
    "pubspec.lock",
    "packages.lock.json",
    "project.assets.json",
    "dotnet-tools.json",
)
SCRIPT_LOCK_SUFFIX = ".py.lock"
# Where a lockfile sits relative to its project folder, when not in the folder itself.
LOCKFILE_FOLDERS = {"project.assets.json": ("obj",), "dotnet-tools.json": (".config", "")}

PUBLIC_NPM_TARBALL = "https://registry.npmjs.org/"
PUBLIC_NUGET_FEED = "https://api.nuget.org/v3/index.json"
MAX_NUGET_CONFIG_BYTES = 1_000_000
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
PEER_SUFFIX = re.compile(r"\(.*\)$")


class LockfileError(ValueError):
    pass


@dataclass(frozen=True, order=True)
class Package:
    ecosystem: str
    name: str
    version: str
    registry: bool = True

    @property
    def key(self) -> str:
        return f"{self.ecosystem}:{self.name}@{self.version}"


def canonical_ecosystem(value: str) -> str:
    for ecosystem in ECOSYSTEMS:
        if ecosystem.lower() == value.lower():
            return ecosystem
    aliases = {"pnpm": NPM, "pypi": PYPI, "pip": PYPI, "uv": PYPI, "dart": PUB, "pub": PUB, "powershell": PSGALLERY}
    if value.lower() in aliases:
        return aliases[value.lower()]
    raise LockfileError(f"unknown ecosystem {value!r}; use one of {', '.join(ECOSYSTEMS)}")


def read_lockfile(path: Path) -> list[Package]:
    parsers = {
        "pnpm-lock.yaml": parse_pnpm_lock,
        "uv.lock": parse_uv_lock,
        "pubspec.lock": parse_pubspec_lock,
        "packages.lock.json": parse_nuget_lock,
        "project.assets.json": parse_nuget_assets,
        "dotnet-tools.json": parse_dotnet_tools,
    }
    # `uv lock --script x.py` writes x.py.lock, in the same format as uv.lock.
    parser = parsers.get("uv.lock" if path.name.endswith(SCRIPT_LOCK_SUFFIX) else path.name)
    if parser is None:
        raise LockfileError(f"{path.name} is not a supported lockfile; expected one of {', '.join(LOCKFILE_NAMES)}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as error:
        raise LockfileError(f"cannot read {path}: {error.strerror or error}") from None
    return sorted(set(parser(text)))


def find_lockfile(start: Path, names: tuple[str, ...] = LOCKFILE_NAMES) -> Path | None:
    """Return the nearest of the named lockfiles in `start` or a parent folder, or None."""
    for folder in (start, *start.parents):
        for name in names:
            for subfolder in LOCKFILE_FOLDERS.get(name, ("",)):
                candidate = folder / subfolder / name
                if candidate.is_file():
                    return candidate
    return None


def unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1]
    return text


def yaml_sections(text: str, section: str) -> dict[str, list[str]]:
    """Return each two-space key under a top-level `section:` with the lines nested below it."""
    entries: dict[str, list[str]] = {}
    inside = False
    current: list[str] | None = None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            inside = line.rstrip() == f"{section}:"
            current = None
            continue
        if not inside:
            continue
        stripped = line.strip()
        if len(line) - len(line.lstrip(" ")) == 2:
            # A key can hold colons itself (foo@file:../foo, foo@https://...), so the value starts at ": ".
            if stripped.endswith(":"):
                key, value = stripped[:-1], ""
            else:
                key, _, value = stripped.partition(": ")
            current = entries.setdefault(unquote(key), [])
            if value:
                current.append(value)
        elif current is not None:
            current.append(stripped)
    return entries


def split_name_version(spec: str) -> tuple[str, str]:
    at = spec.rfind("@")
    if at <= 0:
        raise LockfileError(f"cannot read the package key {spec!r}")
    return spec[:at], spec[at + 1 :]


def parse_pnpm_lock(text: str) -> list[Package]:
    version_line = next((line for line in text.splitlines() if line.startswith("lockfileVersion:")), "")
    lockfile_version = unquote(version_line.partition(":")[2])
    if not lockfile_version:
        raise LockfileError("pnpm-lock.yaml has no lockfileVersion")
    if int(lockfile_version.split(".")[0]) < 6:
        raise LockfileError(f"pnpm lockfileVersion {lockfile_version} is too old; run pnpm install --lockfile-only")
    packages = []
    for key, body in yaml_sections(text, "packages").items():
        name, version = split_name_version(PEER_SUFFIX.sub("", key.removeprefix("/")))
        details = " ".join(body)
        tarball = re.search(r"tarball:\s*([^,}\s]+)", details)
        from_registry = (
            version[:1].isdigit()
            and "type: git" not in details
            and "directory:" not in details
            and (tarball is None or tarball[1].startswith(PUBLIC_NPM_TARBALL))
        )
        packages.append(Package(NPM, name, version, from_registry))
    return packages


def parse_uv_lock(text: str) -> list[Package]:
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise LockfileError(f"uv.lock is not valid TOML: {error}") from None
    packages = []
    for entry in document.get("package", []):
        source = entry.get("source", {})
        if source.keys() & {"virtual", "editable"}:
            continue
        packages.append(Package(PYPI, entry["name"], str(entry.get("version", "")), "registry" in source))
    return packages


def parse_pubspec_lock(text: str) -> list[Package]:
    packages = []
    for name, body in yaml_sections(text, "packages").items():
        fields = {}
        for line in body:
            key, separator, value = line.partition(": ")
            if separator:
                fields[key] = unquote(value)
        if fields.get("source") == "sdk":
            continue
        packages.append(Package(PUB, name, fields.get("version", ""), fields.get("source") == "hosted"))
    return packages


def load_json(text: str, name: str) -> dict:
    try:
        return json.loads(text)
    except ValueError as error:
        raise LockfileError(f"{name} is not valid JSON: {error}") from None


def parse_dotnet_tools(text: str) -> list[Package]:
    """The local tool manifest that `dotnet tool restore` installs from: every tool pins its version."""
    tools = load_json(text, "dotnet-tools.json").get("tools", {})
    return [
        Package(NUGET, name, str(tool["version"]))
        for name, tool in tools.items()
        if isinstance(tool, dict) and tool.get("version")
    ]


def parse_nuget_lock(text: str) -> list[Package]:
    document = load_json(text, "packages.lock.json")
    packages = []
    for framework in document.get("dependencies", {}).values():
        for name, entry in framework.items():
            if entry.get("type") == "Project":
                continue
            packages.append(Package(NUGET, name, entry["resolved"]))
    return packages


def parse_nuget_assets(text: str) -> list[Package]:
    document = load_json(text, "project.assets.json")
    packages = []
    for key, entry in document.get("libraries", {}).items():
        if entry.get("type") != "package":
            continue
        name, _, version = key.partition("/")
        packages.append(Package(NUGET, name, version))
    return packages


def default_user_nuget_config() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "NuGet" / "NuGet.Config"
    return Path.home() / ".nuget" / "NuGet" / "NuGet.Config"


def feed_url(value: str) -> str | None:
    """Return a feed URL with no credential in it, or None for a local folder or anything unusable.

    Only https is accepted, and plain http for the loopback. The user, password and query are dropped: a token can ride
    in any of them.
    """
    try:
        parts = urllib.parse.urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return None
    if not parts.hostname or parts.scheme not in ("http", "https"):
        return None
    if parts.scheme == "http" and parts.hostname not in LOOPBACK_HOSTS:
        return None
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    netloc = f"{host}:{port}" if port else host
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def nuget_config_files(start: Path, user_config: Path) -> list[Path]:
    """The nuget.config files that apply to a folder, outermost first: the user's, then each folder down to it."""
    found = [user_config] if user_config.is_file() else []
    for folder in reversed((start, *start.parents)):
        try:
            names = {entry.name.lower(): entry for entry in folder.iterdir() if entry.is_file()}
        except OSError:
            continue
        if "nuget.config" in names:
            found.append(names["nuget.config"])
    return found


def read_nuget_sources(config: Path, sources: dict[str, str], disabled: dict[str, bool]) -> None:
    """Apply one nuget.config on top of the sources inherited so far (clear, add and remove, then disabled)."""
    try:
        if config.stat().st_size > MAX_NUGET_CONFIG_BYTES:
            raise LockfileError(f"{config} is too large to read as a nuget.config")
        root = ElementTree.parse(config).getroot()
    except ElementTree.ParseError as error:
        raise LockfileError(f"{config} is not a readable nuget.config: {error}") from None
    except OSError as error:
        raise LockfileError(f"cannot read {config}: {error.strerror or error}") from None
    for section in root:
        if section.tag.lower() == "packagesources":
            for entry in section:
                tag, key = entry.tag.lower(), entry.get("key", "")
                if tag == "clear":
                    sources.clear()
                elif tag == "add" and key:
                    sources[key] = entry.get("value", "")
                elif tag == "remove":
                    sources.pop(key, None)
        elif section.tag.lower() == "disabledpackagesources":
            for entry in section:
                if entry.tag.lower() == "add" and entry.get("key"):
                    disabled[entry.get("key", "")] = entry.get("value", "").lower() == "true"


def nuget_feeds(lockfile: Path, user_config: Path | None = None) -> list[str]:
    """Return the v3 feed index URLs a NuGet lockfile's project restores from, with no credential in them.

    A project.assets.json lists the feeds its restore used. Any other lockfile falls back to the nuget.config files
    that apply to its folder, as NuGet merges them; with none, to the public feed only.
    """
    if lockfile.name == "project.assets.json":
        document = load_json(lockfile.read_text(encoding="utf-8-sig"), "project.assets.json")
        sources = document.get("project", {}).get("restore", {}).get("sources", {})
        return [url for value in sources if (url := feed_url(value))] or [PUBLIC_NUGET_FEED]
    sources: dict[str, str] = {}
    disabled: dict[str, bool] = {}
    start = lockfile.resolve().parent
    for config in nuget_config_files(start, user_config or default_user_nuget_config()):
        read_nuget_sources(config, sources, disabled)
    feeds = []
    for key, value in sources.items():
        url = feed_url(value)
        if url and not disabled.get(key) and url not in feeds:
            feeds.append(url)
    return feeds or [PUBLIC_NUGET_FEED]
