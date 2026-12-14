# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Keep each repository's world and git identity in its own local git config.

    detect [dir]                                         print the world the folder or remote points to
    show [dir]                                           print the claude.* keys and the effective identity
    stamp <dir> --world W [--worlds-file F] [--dry-run]  set the missing keys from the worlds file
    session-context                                      SessionStart hook: print the keys for the session's cwd
    setup [--settings PATH]                              once per machine: register the SessionStart hook

The keys live in `.git/config` (`git config --local`), so they are never committed:

    user.name, user.email   the world's commit identity (required)
    claude.world            edwire, constelutions, personal or vault
    claude.github-account   the account `gh` runs as in this repository (optional)
    claude.ticket-context   <namespace>[/<product>] for the ticket-* skills (optional)

The values come from the worlds file, `KEY=value` lines such as `EDWIRE_GIT_EMAIL=...`. It lives in
the private Personal-Vault, so no email reaches a public repository. A variable already in the
environment wins over the file.

Exit codes: 0 done (conflicts and missing values are reported, not fatal), 2 bad input.
"""

import argparse
import io
import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath
from urllib.parse import urlsplit

WORLDS = ("edwire", "constelutions", "personal", "vault")
DEFAULT_WORLDS_FILE = Path.home() / "Documents" / "Personal-Vault" / "Workspace" / "worlds.env"
DEFAULT_SETTINGS = Path.home() / ".claude" / "settings.json"
SCRIPT = Path(__file__).resolve()
HOOK_EVENT = "SessionStart"
HOOK_TIMEOUT_SECONDS = 30

# The world folders under ~/Documents, as in rules/workspaces.md.
FOLDER_WORLDS = {
    "edwire": "edwire",
    "constelutions": "constelutions",
    "personal": "personal",
    "personal-vault": "vault",
}
OWNER_WORLDS = {
    "edgraph-private": "edwire",
    "edgraph-oss": "edwire",
    "edwire": "edwire",
    "constelutions": "constelutions",
    "diracspace": "personal",
}
VAULT_REPOSITORY = ("diracspace", "personal-vault")

# git config key -> suffix of the worlds-file variable, read as <WORLD>_<SUFFIX>.
WORLD_KEYS = {
    "user.name": "GIT_NAME",
    "user.email": "GIT_EMAIL",
    "claude.github-account": "GITHUB_ACCOUNT",
    "claude.ticket-context": "TICKET_CONTEXT",
}
# Without these a commit fails; the others only add convenience, so their absence is not a gap.
REQUIRED_KEYS = ("user.name", "user.email")
SHOWN_KEYS = ("claude.world", "claude.github-account", "claude.ticket-context", "user.name", "user.email")


class UsageError(Exception):
    pass


def git(directory: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(directory), *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def is_repository(directory: Path) -> bool:
    return directory.is_dir() and git(directory, "rev-parse", "--is-inside-work-tree").stdout.strip() == "true"


def local_value(directory: Path, key: str) -> str | None:
    result = git(directory, "config", "--local", "--get", key)
    return result.stdout.strip() if result.returncode == 0 else None


def effective_config(directory: Path) -> dict[str, tuple[str, str]]:
    """Each claude.* and user.* key's effective value and the scope it comes from, in one git call."""
    result = git(directory, "config", "--show-scope", "--get-regexp", r"^(claude|user)\.")
    config: dict[str, tuple[str, str]] = {}
    for line in result.stdout.splitlines():
        scope, _, entry = line.partition("\t")
        key, _, value = entry.partition(" ")
        config[key] = (value, scope)  # git lists lower to higher precedence, so the last entry is the one in effect
    return config


def parse_env_file(text: str) -> dict[str, str]:
    """`KEY=value` lines. A `#` starts a comment, and a value may be in single or double quotes."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line: str = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip().removeprefix("export ").strip()] = value
    return values


def world_values(world: str, worlds_file: Path, environ: Mapping[str, str]) -> dict[str, str]:
    """The world's git config values. A variable already in the environment wins over the file."""
    from_file: dict[str, str] = {}
    if worlds_file.is_file():
        try:
            from_file = parse_env_file(worlds_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as error:
            raise UsageError(f"cannot read the worlds file {worlds_file}: {error}") from error
    values: dict[str, str] = {}
    for key, suffix in WORLD_KEYS.items():
        variable: str = f"{world.upper()}_{suffix}"
        value: str = environ.get(variable, "").strip() or from_file.get(variable, "").strip()
        if value:
            values[key] = value
    return values


def remote_owner_and_repository(url: str) -> tuple[str, str] | None:
    """Owner and repository from an SSH, scp-like or HTTPS remote, GitHub or Azure DevOps."""
    url = url.strip().removesuffix("/").removesuffix(".git")
    if "://" in url:
        path: str = urlsplit(url).path
    elif ":" in url:
        path = url.split(":", 1)[1]
    else:
        return None
    parts: list[str] = [part for part in path.split("/") if part]
    if parts and parts[0] == "v3":  # Azure DevOps SSH: v3/<organization>/<project>/<repository>
        parts = parts[1:]
    if len(parts) < 2:
        return None
    return parts[0].lower(), parts[-1].lower()


def detect_world(directory: Path) -> tuple[str, str] | None:
    """The world and how it was found: by the folder first, then by the remote owner."""
    parts: list[str] = [part.lower() for part in PurePath(directory.resolve()).parts]
    for index, part in enumerate(parts[:-1]):
        if part == "documents" and parts[index + 1] in FOLDER_WORLDS:
            return FOLDER_WORLDS[parts[index + 1]], f"folder Documents/{directory.resolve().parts[index + 1]}"
    remote = git(directory, "remote", "get-url", "origin")
    owner_and_repository = remote_owner_and_repository(remote.stdout) if remote.returncode == 0 else None
    if owner_and_repository is None:
        return None
    if owner_and_repository == VAULT_REPOSITORY:
        return "vault", "remote DiracSpace/Personal-Vault"
    owner: str = owner_and_repository[0]
    return (OWNER_WORLDS[owner], f"remote owner {owner}") if owner in OWNER_WORLDS else None


@dataclass(frozen=True)
class Change:
    status: str  # set, same, conflict, missing (a required key) or absent (an optional key)
    key: str
    value: str | None = None
    current: str | None = None


def plan_stamp(directory: Path, world: str, values: Mapping[str, str]) -> list[Change]:
    """What stamping would do. A key that already holds another value is a conflict and is never overwritten."""
    changes: list[Change] = []
    for key in ("claude.world", *WORLD_KEYS):
        value: str | None = world if key == "claude.world" else values.get(key)
        current: str | None = local_value(directory, key)
        if value is None and current is None:
            changes.append(Change("missing" if key in REQUIRED_KEYS else "absent", key))
        elif value is None or current == value:
            changes.append(Change("same", key, value, current))
        elif current is None:
            changes.append(Change("set", key, value))
        else:
            changes.append(Change("conflict", key, value, current))
    return changes


def stamp(directory: Path, world: str, worlds_file: Path, environ: Mapping[str, str], dry_run: bool) -> list[str]:
    if world not in WORLDS:
        raise UsageError(f"unknown world '{world}'; expected one of {', '.join(WORLDS)}.")
    if not is_repository(directory):
        raise UsageError(f"{directory} is not a git repository.")
    has_worlds_file: bool = worlds_file.is_file()
    changes: list[Change] = plan_stamp(directory, world, world_values(world, worlds_file, environ))
    lines: list[str] = [] if has_worlds_file else [f"no worlds file at {worlds_file}: only the environment is read"]
    for change in changes:
        variable: str = f"{world.upper()}_{WORLD_KEYS.get(change.key, '')}"
        if change.status == "set":
            if not dry_run:
                result = git(directory, "config", "--local", change.key, change.value or "")
                if result.returncode != 0:
                    raise UsageError(f"git config {change.key} failed: {result.stderr.strip()}")
            verb: str = "would run" if dry_run else "ran"
            lines.append(f'{verb}: git -C "{directory}" config --local {change.key} "{change.value}"')
        elif change.status == "conflict":
            lines.append(f"conflict {change.key}: kept '{change.current}', the world's value is '{change.value}'")
        elif change.status == "missing":
            lines.append(f"missing {change.key}: {variable} is not in the worlds file or the environment")
        elif change.status == "absent":
            lines.append(f"not set (optional) {change.key}: no {variable}")
    counts: dict[str, int] = {
        status: sum(c.status == status for c in changes) for status in ("set", "conflict", "missing")
    }
    summary: str = f"{world}: {counts['set']} set, {counts['conflict']} conflict(s), {counts['missing']} missing"
    lines.append(summary if has_worlds_file else f"{summary}, no worlds file")
    return lines


def describe(config: Mapping[str, tuple[str, str]]) -> list[str]:
    return [
        f"{key} = {config[key][0]} ({config[key][1]})" if key in config else f"{key} is not set" for key in SHOWN_KEYS
    ]


def session_context(payload: str) -> str:
    """The text the SessionStart hook adds to the session. Empty outside a repository."""
    cwd: str = json.loads(payload).get("cwd", "") if payload.strip() else ""
    directory: Path = Path(cwd) if cwd else Path.cwd()
    if not is_repository(directory):
        return ""
    config: dict[str, tuple[str, str]] = effective_config(directory)
    lines: list[str] = ["Repository config for this session (git config --local; see rules/repo-config.md):"]
    lines += [f"- {line}" for line in describe(config)]
    if config.get("claude.world", ("", ""))[1] != "local":
        detected = detect_world(directory)
        if detected:
            lines.append(
                f"- No claude.world yet. Detected {detected[0]} by {detected[1]}: offer /repo-world {detected[0]}."
            )
        else:
            lines.append("- No claude.world yet, and neither folder nor remote settles it: ask (rules/workspaces.md).")
    email: tuple[str, str] | None = config.get("user.email")
    if email is None:
        lines.append("- No user.email anywhere: commits fail with 'Author identity unknown'. Offer /repo-world.")
    elif email[1] != "local":
        lines.append(
            f"- user.email comes from the {email[1]} config, not this repository, so it may be another world's"
            " identity. Before committing, offer /repo-world."
        )
    return "\n".join(lines)


def hook_command(script: Path = SCRIPT) -> str:
    return f'uv run --script "{script.as_posix()}" session-context'


def register_hook(settings_path: Path, command: str) -> bool:
    """Add the hook to SessionStart, replacing any earlier one. Return whether the file changed."""
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
    except (OSError, ValueError) as error:
        raise UsageError(f"{settings_path} cannot be read as JSON; fix it before running setup") from error
    if not isinstance(settings, dict):
        raise UsageError(f"{settings_path} cannot be read as JSON; fix it before running setup")
    hooks: dict = settings.get("hooks", {})
    groups: list[dict] = []
    for group in hooks.get(HOOK_EVENT, []):
        kept = [hook for hook in group.get("hooks", []) if SCRIPT.name not in str(hook.get("command", ""))]
        if kept:
            groups.append({**group, "hooks": kept})
    groups.append({"hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT_SECONDS}]})
    updated_hooks: dict = {**hooks, HOOK_EVENT: groups}
    if updated_hooks == hooks:
        return False
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path = settings_path.with_name(settings_path.name + ".tmp")
    temporary.write_text(json.dumps({**settings, "hooks": updated_hooks}, indent=2, ensure_ascii=False), "utf-8")
    os.replace(temporary, settings_path)
    return True


type Handler = Callable[[argparse.Namespace, Mapping[str, str]], tuple[int, str]]


def run_detect(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    detected = detect_world(options.directory)
    return 0, f"{detected[0]}\t{detected[1]}" if detected else ""


def run_show(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    if not is_repository(options.directory):
        raise UsageError(f"{options.directory} is not a git repository.")
    return 0, "\n".join(describe(effective_config(options.directory)))


def run_stamp(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    return 0, "\n".join(stamp(options.directory, options.world, options.worlds_file, environ, options.dry_run))


def run_session_context(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    # A hook that fails would show an error at every session start; no context is the safe answer.
    try:
        context: str = session_context(sys.stdin.read())
    except Exception:
        return 0, ""
    if not context:
        return 0, ""
    return 0, json.dumps({"hookSpecificOutput": {"hookEventName": HOOK_EVENT, "additionalContext": context}})


def run_setup(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    changed: bool = register_hook(options.settings, hook_command())
    return 0, f"{'Registered' if changed else 'Already registered'}: {HOOK_EVENT} hook in {options.settings}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, handler in (("detect", run_detect), ("show", run_show)):
        command = commands.add_parser(name)
        command.add_argument("directory", nargs="?", type=Path, default=Path.cwd())
        command.set_defaults(handler=handler)
    stamp_parser = commands.add_parser("stamp")
    stamp_parser.add_argument("directory", type=Path)
    stamp_parser.add_argument("--world", required=True, choices=WORLDS)
    stamp_parser.add_argument("--worlds-file", type=Path, default=DEFAULT_WORLDS_FILE)
    stamp_parser.add_argument("--dry-run", action="store_true")
    stamp_parser.set_defaults(handler=run_stamp)
    commands.add_parser("session-context").set_defaults(handler=run_session_context)
    setup_parser = commands.add_parser("setup")
    setup_parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    setup_parser.set_defaults(handler=run_setup)
    return parser


def run(arguments: Sequence[str], environ: Mapping[str, str]) -> tuple[int, str]:
    options = build_parser().parse_args(arguments)
    handler: Handler = options.handler
    try:
        return handler(options, environ)
    except UsageError as error:
        return 2, f"error: {error}"


def main() -> int:
    # Windows consoles default to a legacy code page, which garbles names such as "León".
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    code, output_text = run(sys.argv[1:], os.environ)
    if output_text:
        print(output_text, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
