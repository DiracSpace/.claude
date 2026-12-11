"""One-time, per-machine setup: register the install gate hook and mirror the cooldown into pnpm.

`settings.json` is never committed: Claude Code writes to it, and it holds machine paths and
plugin names. So each machine registers the hook here, and running it again is safe. Any
earlier install_gate.py entry is replaced, and the rest of the file is kept as it was.

pnpm has its own cooldown, `minimumReleaseAge`, in minutes. With it, pnpm picks an older
version by itself instead of the check failing afterwards. It is set globally from
`minimum_release_age_days`, and `minimumReleaseAgeExclude` from the trusted npm entries, so
config.json stays the one place the policy lives.
"""

import json
import re
import shutil
import subprocess
from collections.abc import Callable
from datetime import date
from pathlib import Path

from lockfiles import NPM
from store import Config, ConfigError, read_json, write_json

DEFAULT_SETTINGS = Path.home() / ".claude" / "settings.json"
GATE_SCRIPT = Path(__file__).resolve().parent / "install_gate.py"
HOOK_EVENTS = ("PreToolUse", "PostToolUse")
HOOK_MATCHER = "Bash|PowerShell"
HOOK_TIMEOUT_SECONDS = 600
# pnpm is often a .cmd shim on Windows, which cmd.exe re-parses: only characters npm names allow are passed.
PNPM_EXCLUDE_ENTRY = re.compile(r"^@?[A-Za-z0-9._*-]+(/[A-Za-z0-9._*-]+)?(@[A-Za-z0-9._+-]+)?$")

type Runner = Callable[[list[str]], subprocess.CompletedProcess]


def hook_command(script: Path = GATE_SCRIPT) -> str:
    return f'uv run --script "{script.as_posix()}"'


def register_hook(settings_path: Path, command: str) -> bool:
    """Add the gate to PreToolUse and PostToolUse, replacing any earlier one. Return whether the file changed."""
    settings = read_json(settings_path) if settings_path.exists() else {}
    if not isinstance(settings, dict):
        raise ConfigError(f"{settings_path} cannot be read as JSON; fix it before running setup")
    hooks = settings.get("hooks", {})
    updated_hooks = dict(hooks)
    for event in HOOK_EVENTS:
        groups = []
        for group in hooks.get(event, []):
            kept = [hook for hook in group.get("hooks", []) if "install_gate.py" not in str(hook.get("command", ""))]
            if kept:
                groups.append({**group, "hooks": kept})
        groups.append(
            {
                "matcher": HOOK_MATCHER,
                "hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT_SECONDS}],
            }
        )
        updated_hooks[event] = groups
    if updated_hooks == hooks:
        return False
    write_json(settings_path, {**settings, "hooks": updated_hooks}, sort_keys=False)
    return True


def pnpm_excludes(config: Config, today: date) -> tuple[list[str], list[str]]:
    """Return the trusted npm entries as pnpm exclude patterns, and the ones that could not be passed safely."""
    entries, skipped = [], []
    for trusted in config.trusted:
        if trusted.ecosystem != NPM or (trusted.expires is not None and today > trusted.expires):
            continue
        entry = f"{trusted.name}@{trusted.version}" if trusted.version else trusted.name
        (entries if PNPM_EXCLUDE_ENTRY.match(entry) else skipped).append(entry)
    return entries, skipped


def run_command(arguments: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(arguments, capture_output=True, text=True, check=False)


def apply_pnpm_cooldown(config: Config, today: date, run: Runner = run_command) -> dict:
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        return {"applied": False, "note": "pnpm is not on PATH; nothing was set"}
    minutes = config.minimum_release_age_days * 24 * 60
    excludes, skipped = pnpm_excludes(config, today)
    commands = [[pnpm, "config", "set", "minimumReleaseAge", str(minutes), "--location", "global"]]
    current = run([pnpm, "config", "get", "minimumReleaseAgeExclude", "--location", "global", "--json"])
    if excludes or current.stdout.strip() not in {"", "null", "undefined"}:
        commands.append(
            [pnpm, "config", "set", "minimumReleaseAgeExclude", json.dumps(excludes), "--location", "global", "--json"]
        )
    for arguments in commands:
        result = run(arguments)
        if result.returncode != 0:
            raise ConfigError(f"pnpm config set failed: {(result.stderr or result.stdout).strip()}")
    report: dict = {"applied": True, "minimumReleaseAge": minutes, "minimumReleaseAgeExclude": excludes}
    if skipped:
        report["skipped_excludes"] = skipped
    return report
