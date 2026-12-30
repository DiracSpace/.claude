# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Keep each repository's world and git identity in its own local git config.

    detect [dir]                                         print the world the folder or remote points to
    show [dir]                                           print the claude.* keys and the effective identity
    stamp <dir> --world W [--worlds-file F] [--dry-run]  set the missing keys from the worlds file
    brief [dir]                                          print the world bootstrap for a folder
    ticket-context [dir] [--world W]                     the name to give the ticket skills, or the question to ask
    session-context                                      SessionStart hook: keys, world bootstrap and setup gaps
    subagent-context                                     SubagentStart hook: the world and where its docs are
    cwd-environment                                      CwdChanged hook: point GH_TOKEN at the new folder's account
    setup [--settings PATH]                              once per machine: register the three hooks

The keys live in `.git/config` (`git config --local`), so they are never committed:

    user.name, user.email   the world's commit identity (required)
    claude.world            edwire, constelutions, personal or vault
    claude.github-account   the account `gh` runs as in this repository (optional); the SessionStart
                            and CwdChanged hooks export it as GH_TOKEN, so scripts inherit it
    claude.ticket-context   <namespace>[/<product>] for the ticket skills (optional)

The ticket skills may know a world by another name, and their folders can differ between machines.
The world's own name and the namespace in its worlds-file TICKET_CONTEXT are its two names.
session-context only points to ticket-context, which checks the folders when a ticket skill is about
to run. It writes nothing.

The values come from the worlds file, `KEY=value` lines such as `EDWIRE_GIT_EMAIL=...`. It lives in
the private Personal-Vault, so no email reaches a public repository. A variable already in the
environment wins over the file.

The world folders and the worlds file sit under the workspace root, `$CLAUDE_WORKSPACE_ROOT`
(default `~/Documents`). The setup skill writes it into `~/.claude/settings.json` (`env`).

Exit codes: 0 done (conflicts and missing values are reported, not fatal), 2 bad input.
"""

import argparse
import io
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath
from urllib.parse import urlsplit

WORLDS = ("edwire", "constelutions", "personal", "vault")
ROOT_VARIABLE = "CLAUDE_WORKSPACE_ROOT"
DEFAULT_SETTINGS = Path.home() / ".claude" / "settings.json"
SCRIPT = Path(__file__).resolve()
SESSION_EVENT = "SessionStart"
SUBAGENT_EVENT = "SubagentStart"
CWD_EVENT = "CwdChanged"
HOOK_COMMANDS = {
    SESSION_EVENT: "session-context",
    SUBAGENT_EVENT: "subagent-context",
    CWD_EVENT: "cwd-environment",
}
ENV_FILE_VARIABLE = "CLAUDE_ENV_FILE"
GITHUB_TOKEN_VARIABLE = "GH_TOKEN"
GITHUB_LOGIN_COMMAND = "gh auth login --hostname github.com --git-protocol ssh --web"
GITHUB_LOOKUP_TIMEOUT_SECONDS = 10
IS_WINDOWS = os.name == "nt"
HOOK_TIMEOUT_SECONDS = 30
# Claude Code caps a hook's context at 10,000 characters; past that it shows only a preview.
CONTEXT_LIMIT = 9_000
# Notes listed by name; past this, the bootstrap points at the folder so the directives after the list survive.
MAX_LISTED_NOTES = 40
BOOTSTRAP_MARKER = "World bootstrap"

# The world folders under the workspace root, as in rules/workspaces.md.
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
# The world's private notes, under <root>/Personal-Vault/<folder>/Architecture/.
VAULT_FOLDERS = {"edwire": "EdWire", "constelutions": "Constelutions"}
COMPONENT_RULES = {"edwire": "rules/edwire/components.md", "constelutions": "rules/startup/components.md"}
STARTING_DOCS = ("overview.md", "ubiquitous-language.md")
ENVIRONMENTS_FILE = "environments.json"

# Without these a commit fails; the others only add convenience, so their absence is not a gap.
REQUIRED_KEYS = ("user.name", "user.email")
SHOWN_KEYS = ("claude.world", "claude.github-account", "claude.ticket-context", "user.name", "user.email")


class UsageError(Exception):
    pass


def workspace_root(environ: Mapping[str, str]) -> Path:
    configured: str = environ.get(ROOT_VARIABLE, "").strip()
    return Path(configured).expanduser() if configured else Path.home() / "Documents"


def default_worlds_file(environ: Mapping[str, str]) -> Path:
    return workspace_root(environ) / "Personal-Vault" / "Workspace" / "worlds.env"


def claude_home(environ: Mapping[str, str]) -> Path:
    configured: str = environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / ".claude"


def vault_architecture(world: str, environ: Mapping[str, str]) -> Path | None:
    folder: str | None = VAULT_FOLDERS.get(world)
    return workspace_root(environ) / "Personal-Vault" / folder / "Architecture" if folder else None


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


def ticket_context_names(worlds_file: Path, environ: Mapping[str, str]) -> dict[str, str]:
    """World -> the namespace the ticket skills know it by, for each world where the two differ.

    This runs inside the SessionStart hook: an unreadable worlds file gives no names, never a lost bootstrap.
    """
    names: dict[str, str] = {}
    for world in WORLDS:
        try:
            value: str = world_values(world, worlds_file, environ).get("claude.ticket-context", "")
        except UsageError:
            return {}
        namespace: str = value.partition("/")[0]
        if namespace and namespace != world:
            names[world] = namespace
    return names


def ticket_context_pointer(names: Mapping[str, str], world: str | None = None) -> str:
    """One line that says where to find the ticket skills' name; the answer itself waits until it is needed."""
    command: str = f'uv run --script "{SCRIPT.as_posix()}" ticket-context'
    if world:
        lead: str = f"Ticket skills may call `{world}` `{names[world]}`. " if world in names else ""
    else:
        pairs: str = ", ".join(f"`{namespace}` for `{known}`" for known, namespace in names.items())
        lead = f"Ticket skills may use another name for a world: {pairs}. " if pairs else ""
        command += " --world <world>"
    return f"- {lead}Before the first ticket skill, run `{command}` and follow what it says."


def ticket_home(environ: Mapping[str, str]) -> Path:
    """Where the ticket skills keep their namespaces: `SDLC_HOME`, else `.sdlc` in the user's home."""
    override: str = environ.get("SDLC_HOME", "").strip()
    if override:
        return Path(override).expanduser()
    home: str = environ.get("USERPROFILE" if os.name == "nt" else "HOME", "").strip()
    return (Path(home) if home else Path.home()) / ".sdlc"


def has_ticket_scope(home: Path, scope: str) -> bool:
    """Whether the ticket skills accept `<namespace>[/<product>]`; their `default` folders need not exist."""
    namespace, _, product = scope.partition("/")
    if not namespace or (namespace != "default" and not (home / namespace).is_dir()):
        return False
    return product in ("", "default") or (home / namespace / product).is_dir()


def ticket_context_question(
    *, world: str, names: Sequence[str], existing: Sequence[str], saved: str, wanted: str, value: str, here: str
) -> str:
    """The yes-or-no question to ask. `value` falls short of `wanted` when the ticket skills lack the product."""
    if not existing:
        neither: str = " nor ".join(f"`{name}`" for name in names)
        return f"the ticket skills here have neither {neither} for this world. Set up `{value}` with /sdlc:setup?"
    lacking: str = f" They have no `{wanted}`." if value != wanted and wanted != saved else ""
    if saved:
        opening: str = (
            f"this clone holds `{saved}`, which the ticket skills here do not have."
            f" They call this world `{existing[0]}`."
        )
    elif existing[0] == world:
        missing: str = "".join(f", not `{name}`" for name in names if name not in existing)
        opening = f"this {here} is `{world}`, and the ticket skills here have it under that name{missing}."
    else:
        opening = f"this {here} is `{world}`, which the ticket skills here call `{existing[0]}`."
    also: str = f" `{existing[1]}` also exists there." if len(existing) > 1 else ""
    return f"{opening}{lacking} Use `{value}`?{also}"


def ticket_context_advice(directory: Path, environ: Mapping[str, str], named_world: str | None = None) -> str:
    """Which name to give the ticket skills here, or the question to ask before giving one."""
    in_clone: bool = is_repository(directory)
    config: dict[str, tuple[str, str]] = effective_config(directory) if in_clone else {}
    saved: str = config.get("claude.ticket-context", ("", ""))[0]
    home: Path = ticket_home(environ)
    if has_ticket_scope(home, saved):
        return f"Ticket skills: use `{saved}`, saved in this clone. Nothing to ask."
    world: str = named_world or resolve_world(directory, config, environ)[0] or ""
    if not world:
        return "Ticket skills: no world is known for this folder. Ask the user which one, then pass --world."
    unread: str = ""
    preferred: str = ""
    try:
        preferred = world_values(world, default_worlds_file(environ), environ).get("claude.ticket-context", "")
    except UsageError as error:
        unread = f"Ticket skills: {error}\n"
    names: list[str] = [name for name in (preferred.partition("/")[0], world) if name]
    existing: list[str] = [name for name in names if (home / name).is_dir()]
    _, separator, product = (saved or preferred).partition("/")
    namespace: str = (existing or names)[0]
    wanted: str = f"{namespace}{separator}{product}"
    value: str = wanted if not existing or has_ticket_scope(home, wanted) else namespace
    question: str = ticket_context_question(
        world=world,
        names=names,
        existing=existing,
        saved=saved,
        wanted=wanted,
        value=value,
        here="repository" if in_clone else "folder",
    )
    save: str = "There is no clone to save it in, so ask once per session."
    if in_clone:
        after: str = "After a yes" if existing else "After a yes, and once it is set up"
        clone: str = shlex.quote(directory.resolve().as_posix())
        save = f"{after}: `git -C {clone} config --local claude.ticket-context {shlex.quote(value)}`"
    return f"{unread}Ask the user, and wait for a yes: {question}\n{save}"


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


def detect_world(directory: Path, root: Path) -> tuple[str, str] | None:
    """The world and how it was found: by the folder under the workspace root first, then by the remote owner."""
    try:
        relative: PurePath = directory.resolve().relative_to(root.resolve())
    except ValueError:
        relative = PurePath()
    if relative.parts and relative.parts[0].lower() in FOLDER_WORLDS:
        return FOLDER_WORLDS[relative.parts[0].lower()], f"folder {root.name}/{relative.parts[0]}"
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


def is_local(entry: tuple[str, str] | None) -> bool:
    return entry is not None and entry[1] in ("local", "worktree")


def resolve_world(
    directory: Path, config: Mapping[str, tuple[str, str]], environ: Mapping[str, str]
) -> tuple[str | None, str, tuple[str, str] | None]:
    """The world, how it is known, and what detection found (None when the key settles it)."""
    entry: tuple[str, str] | None = config.get("claude.world")
    if is_local(entry) and entry is not None and entry[0] in WORLDS:
        return entry[0], "claude.world", None
    detected: tuple[str, str] | None = detect_world(directory, workspace_root(environ))
    if detected:
        return detected[0], f"detected by {detected[1]}, not yet in claude.world", detected
    return None, "", None


def first_heading(path: Path) -> str:
    try:
        with path.open(encoding="utf-8") as handle:
            for _, line in zip(range(30), handle, strict=False):
                if line.startswith("# "):
                    return line[2:].strip()[:100]
    except OSError, UnicodeDecodeError:
        return ""
    return ""


def starting_doc(world: str, name: str, environ: Mapping[str, str]) -> Path | None:
    """The Vault copy of a starting document when it exists, else the public one."""
    vault: Path | None = vault_architecture(world, environ)
    for folder in (vault, claude_home(environ) / "docs" / world / "architecture"):
        if folder is not None and (folder / name).is_file():
            return folder / name
    return None


def describe_environment(spec: Mapping[str, object]) -> str:
    """The tier, then what a session can read there, such as `nonprod: logs`."""
    targets: object = spec.get("targets")
    offered: str = f": {', '.join(targets)}" if isinstance(targets, dict) and targets else ""
    return f"{spec.get('tier', '?')}{offered}"


def environments_line(world: str, environ: Mapping[str, str]) -> str | None:
    """One line naming the world's remote environments and their tiers, from its private descriptor."""
    folder: str | None = VAULT_FOLDERS.get(world)
    if folder is None:
        return None
    path: Path = workspace_root(environ) / "Personal-Vault" / folder / ENVIRONMENTS_FILE
    try:
        environments: object = json.loads(path.read_text(encoding="utf-8")).get("environments")
    except FileNotFoundError:
        return None
    except OSError, UnicodeDecodeError, json.JSONDecodeError, AttributeError:
        # This runs inside the SessionStart hook: a bad file must cost one line, never the whole bootstrap.
        return f"- Environments: {path} is not valid; run the remote-env skill's `check`."
    if not isinstance(environments, dict) or not environments:
        return None
    named: list[str] = [
        f"{name} ({describe_environment(spec)})" if isinstance(spec, dict) else name
        for name, spec in environments.items()
    ]
    return (
        f"- Environments: {', '.join(named)}. Reach them only through the remote-env skill;"
        " the tiers are in rules/remote-environments.md."
    )


def repository_docs(directory: Path) -> list[Path]:
    top: str = git(directory, "rev-parse", "--show-toplevel").stdout.strip()
    base: Path = Path(top) if top else directory
    return [path for path in (base / "CONTEXT.md", base / "docs" / "adr") if path.exists()]


def bootstrap_lines(directory: Path, world: str | None, source: str, environ: Mapping[str, str]) -> list[str]:
    """Where the world's knowledge lives, as absolute paths, and the order to read it in."""
    if world is None:
        return [
            f"{BOOTSTRAP_MARKER}: the world is unknown. Neither claude.world, the folder under"
            f" {workspace_root(environ)}, nor the remote settles it.",
            "- Before investigating, ask the user which world this repository belongs to (rules/workspaces.md).",
        ]
    home: Path = claude_home(environ)
    lines: list[str] = [f"{BOOTSTRAP_MARKER} for {world} ({source}):"]
    docs: Path = home / "docs" / world / "architecture"
    if docs.is_dir():
        lines.append(f"- Public docs: {docs}/")
    vault: Path | None = vault_architecture(world, environ)
    if vault is not None and vault.is_dir():
        lines.append(
            f"- Private Vault notes, the authority on architecture (never copy them into a public repository,"
            f" commit or pull request): {vault}/"
        )
        notes: list[Path] = sorted(vault.glob("*.md"))
        for note in notes[:MAX_LISTED_NOTES]:
            heading: str = first_heading(note)
            lines.append(f"  - {note.name}" + (f": {heading}" if heading else ""))
        if len(notes) > MAX_LISTED_NOTES:
            lines.append(f"  - … and {len(notes) - MAX_LISTED_NOTES} more: list the folder")
    own_docs: list[Path] = repository_docs(directory)
    for path in own_docs:
        lines.append(f"- This repository: {path}{'/' if path.is_dir() else ''}")
    if world in COMPONENT_RULES:
        lines.append(f"- Components: {home / COMPONENT_RULES[world]}")
    environments: str | None = environments_line(world, environ)
    if environments:
        lines.append(environments)
    starting: list[str] = [str(path) for name in STARTING_DOCS if (path := starting_doc(world, name, environ))]
    starting += [str(path) for path in own_docs if path.name == "CONTEXT.md"]
    if starting:
        lines.append(
            "Before your first plan, investigation or question to the user, read "
            + ", ".join(starting)
            + ". Plan mode does not skip this. Then read the notes above that match the task's topic."
        )
    lines.append(
        "Before asking the user to do something by hand (register a redirect, create a user, set a secret),"
        " search the Infra code and the Vault notes for a way it is already provisioned, and propose that first"
        " (rules/how-to-investigate.md)."
    )
    lines.append("Print this block again with /repo-world brief.")
    return lines


def registered_commands(settings_path: Path) -> dict[str, list[str]]:
    """Each hook event's commands in a settings file. Unreadable settings count as no hooks."""
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    hooks = settings.get("hooks", {}) if isinstance(settings, dict) else {}
    if not isinstance(hooks, dict):
        return {}
    return {
        event: [str(hook.get("command", "")) for group in groups for hook in group.get("hooks", [])]
        for event, groups in hooks.items()
        if isinstance(groups, list)
    }


def github_account(directory: Path) -> str | None:
    """The account `claude.github-account` names for a folder, or None outside a repository or without one."""
    if not is_repository(directory):
        return None
    entry: tuple[str, str] | None = effective_config(directory).get("claude.github-account")
    return entry[0] if entry and entry[0] else None


def read_github_token(account: str) -> str | None:
    """The token `gh` holds for the account, or None when it is not signed in. Never print the result.

    A hung `gh` raises subprocess.TimeoutExpired: that says nothing about the login, so it is not "signed out".
    """
    try:
        result = subprocess.run(
            ["gh", "auth", "token", "--user", account],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=GITHUB_LOOKUP_TIMEOUT_SECONDS,
        )
    except OSError:
        return None
    token: str = result.stdout.strip()
    return token if result.returncode == 0 and token else None


def github_environment_lines(account: str | None, token: str | None, *, windows: bool) -> list[str]:
    """Lines for CLAUDE_ENV_FILE. An empty GH_TOKEN is a plain assignment both shells accept, and `gh` ignores it."""
    if account is None or token is None:
        return [f"{GITHUB_TOKEN_VARIABLE}="]
    if windows:
        # PowerShell never runs the file; it accepts plain assignments only, so a lookup would void every line.
        return [f"{GITHUB_TOKEN_VARIABLE}={token}"]
    return [f'export {GITHUB_TOKEN_VARIABLE}="$(gh auth token --user {shlex.quote(account)})"']


def write_environment(environ: Mapping[str, str], lines: Sequence[str]) -> None:
    target: str = environ.get(ENV_FILE_VARIABLE, "").strip()
    if not target:
        return
    with Path(target).open("a", encoding="utf-8") as env_file:
        env_file.writelines(f"{line}\n" for line in lines)


def export_github_account(directory: Path, environ: Mapping[str, str], *, clear_when_unset: bool) -> str | None:
    """Point GH_TOKEN at the folder's account. Return the account when it is configured but not signed in.

    Clearing is for a folder change, which must undo the account an earlier folder exported. At session start
    nothing of ours is set, so clearing would only wipe a GH_TOKEN the user exported themselves.
    """
    account: str | None = github_account(directory)
    token: str | None = read_github_token(account) if account else None
    if token is not None or clear_when_unset:
        write_environment(environ, github_environment_lines(account, token, windows=IS_WINDOWS))
    return account if account and token is None else None


def export_github_account_safely(directory: Path, environ: Mapping[str, str], *, clear_when_unset: bool) -> str | None:
    """export_github_account, where any failure leaves the environment as it was.

    A hook that fails shows an error at every session start and every cd, and a failed export must never cost
    the session its world bootstrap.
    """
    try:
        return export_github_account(directory, environ, clear_when_unset=clear_when_unset)
    except Exception:
        return None


def machine_gaps(environ: Mapping[str, str]) -> list[str]:
    gaps: list[str] = []
    if not environ.get(ROOT_VARIABLE, "").strip():
        gaps.append(f"{ROOT_VARIABLE} is not set, so the workspace root falls back to {workspace_root(environ)}")
    if not default_worlds_file(environ).is_file():
        gaps.append(f"no worlds file at {default_worlds_file(environ)}")
    commands: dict[str, list[str]] = registered_commands(claude_home(environ) / "settings.json")
    if not any("install_gate.py" in command for command in commands.get("PreToolUse", [])):
        gaps.append("the package install gate hook is not registered")
    for event in (SUBAGENT_EVENT, CWD_EVENT):
        if not any(SCRIPT.name in command for command in commands.get(event, [])):
            gaps.append(f"the {event} hook is not registered")
    return gaps


def repository_gaps(
    directory: Path,
    config: Mapping[str, tuple[str, str]],
    world: str | None,
    detected: tuple[str, str] | None,
    environ: Mapping[str, str],
) -> list[str]:
    gaps: list[str] = []
    if not is_local(config.get("claude.world")):
        gaps.append("no claude.world" + (f" (detected {detected[0]} by {detected[1]})" if detected else ""))
    email: tuple[str, str] | None = config.get("user.email")
    if email is None:
        gaps.append("no user.email, so commits fail")
    elif not is_local(email):
        gaps.append(f"user.email comes from the {email[1]} config, so it may be another world's identity")
    if world and not is_local(config.get("claude.github-account")):
        try:
            values: dict[str, str] = world_values(world, default_worlds_file(environ), environ)
        except UsageError:
            values = {}
        if "claude.github-account" in values:
            gaps.append(f"no claude.github-account, though the worlds file has one for {world}")
    vault: Path | None = vault_architecture(world, environ) if world else None
    if vault is not None and not vault.is_dir():
        gaps.append(f"no Vault notes at {vault}")
    resolved: Path = directory.resolve()
    if not (
        resolved.is_relative_to(workspace_root(environ).resolve())
        or resolved.is_relative_to(claude_home(environ).resolve())
    ):
        gaps.append(f"the repository is outside the workspace root {workspace_root(environ)}")
    return gaps


def cap(text: str, limit: int = CONTEXT_LIMIT) -> str:
    if len(text) <= limit:
        return text
    cut: int = text.rfind("\n", 0, limit)
    return text[: cut if cut > 0 else limit] + "\n(truncated: list the folders above for the rest)"


def read_payload(payload: str) -> tuple[Path, str]:
    data = json.loads(payload) if payload.strip() else {}
    cwd: str = str(data.get("cwd", "")) if isinstance(data, dict) else ""
    source: str = str(data.get("source", "startup")) if isinstance(data, dict) else "startup"
    return (Path(cwd) if cwd else Path.cwd()), source


def login_instruction(account: str) -> str:
    return (
        f"gh has no login for {account}, the repository's claude.github-account, so gh would run as another account."
        f" Before the first gh call, ask the user to run `! {GITHUB_LOGIN_COMMAND}`, then check"
        f" `gh auth token --user {account}` exits 0 without printing its output."
    )


def gap_notice(
    repository: str,
    repo_gaps: list[str],
    machine: list[str],
    world: str | None,
    signed_out: str | None = None,
) -> str:
    """The one-line warning Claude Code shows to the user at startup."""
    parts: list[str] = []
    if signed_out:
        parts.append(f"gh is not signed in as {signed_out}. Claude will ask you to run `! {GITHUB_LOGIN_COMMAND}`.")
    if repo_gaps:
        offer: str = f"/repo-world {world}" if world else "/repo-world"
        parts.append(f"{repository} is not fully set up ({'; '.join(repo_gaps)}). Claude will offer {offer}.")
    if machine:
        parts.append(f"Machine setup incomplete ({'; '.join(machine)}). Run /setup.")
    return " ".join(parts)


def session_context(payload: str, environ: Mapping[str, str], signed_out: str | None = None) -> tuple[str, str]:
    """The context the SessionStart hook adds, and the warning it shows to the user (either may be empty).

    `signed_out` is the configured GitHub account that `gh` holds no login for, when there is one.
    """
    directory, source = read_payload(payload)
    announce: bool = source in ("startup", "clear")
    machine: list[str] = machine_gaps(environ)
    names: dict[str, str] = ticket_context_names(default_worlds_file(environ), environ)
    lines: list[str] = []
    repo_gaps: list[str] = []
    world: str | None = None
    if is_repository(directory):
        config: dict[str, tuple[str, str]] = effective_config(directory)
        world, how, detected = resolve_world(directory, config, environ)
        lines = ["Repository config for this session (git config --local; see rules/repo-config.md):"]
        lines += [f"- {line}" for line in describe(config)]
        lines.append(ticket_context_pointer(names, world))
        lines += ["", *bootstrap_lines(directory, world, how, environ)]
        repo_gaps = repository_gaps(directory, config, world, detected, environ)
    if not lines:
        # Global CLAUDE.md treats a missing bootstrap as "setup has not run", so say why there is none.
        lines = [f"{BOOTSTRAP_MARKER}: {directory} is not a git repository, so no world applies."]
        if names:
            lines.append(ticket_context_pointer(names))
    if not repo_gaps and not machine and not signed_out:
        return cap("\n".join(lines)), ""
    lines += ["", "Setup gaps (the user sees them too):"]
    lines += [f"- repository: {gap}" for gap in repo_gaps] + [f"- machine: {gap}" for gap in machine]
    if signed_out:
        lines.append(f"- github: {login_instruction(signed_out)}")
    if announce:
        choices: list[str] = []
        if repo_gaps:
            choices.append(
                (f"connect now with /repo-world {world}" if world else "connect now with /repo-world")
                + ", pick another world, or continue without"
            )
        if machine:
            choices.append("run /setup now or later")
        lines.append(
            "In your first reply, before any other work, raise these with AskUserQuestion: "
            + "; ".join(choices)
            + ". If the user declines, don't raise them again this session."
        )
    else:
        lines.append("They were raised at session start; don't raise them again.")
    notice: str = gap_notice(directory.name, repo_gaps, machine, world, signed_out) if announce else ""
    return cap("\n".join(lines).strip()), notice


def subagent_context(payload: str, environ: Mapping[str, str]) -> str:
    """A short map for a subagent: the world, where its knowledge lives, and how to report."""
    directory, _ = read_payload(payload)
    if not is_repository(directory):
        return ""
    world, how, _ = resolve_world(directory, effective_config(directory), environ)
    if world is None:
        return "World: unknown. Ask the main session which world this is before naming components or terms."
    lines: list[str] = [f"World: {world} ({how}). Repository: {directory}."]
    for name in STARTING_DOCS:
        path: Path | None = starting_doc(world, name, environ)
        if path:
            lines.append(f"- {name.removesuffix('.md').replace('-', ' ').capitalize()}: {path}")
    vault: Path | None = vault_architecture(world, environ)
    if vault is not None and vault.is_dir():
        lines.append(f"- Private Vault notes (never copy them into a public repository, commit or PR): {vault}/")
    docs: Path = claude_home(environ) / "docs" / world / "architecture"
    if docs.is_dir():
        lines.append(f"- Public docs: {docs}/")
    lines += [f"- This repository: {path}" for path in repository_docs(directory)]
    if world in COMPONENT_RULES:
        lines.append(f"- Components: {claude_home(environ) / COMPONENT_RULES[world]}")
    lines.append(
        "Use the glossary's canonical terms, and label every finding with the component it belongs to."
        " Read the notes that match your task before reasoning about it."
    )
    return cap("\n".join(lines))


def hook_command(event: str = SESSION_EVENT, script: Path = SCRIPT) -> str:
    return f'uv run --script "{script.as_posix()}" {HOOK_COMMANDS[event]}'


def register_hook(settings_path: Path, command: str, event: str = SESSION_EVENT) -> bool:
    """Add the hook to the event, replacing any earlier one of this script. Return whether the file changed."""
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
    except (OSError, ValueError) as error:
        raise UsageError(f"{settings_path} cannot be read as JSON; fix it before running setup") from error
    if not isinstance(settings, dict):
        raise UsageError(f"{settings_path} cannot be read as JSON; fix it before running setup")
    hooks: dict = settings.get("hooks", {})
    groups: list[dict] = []
    for group in hooks.get(event, []):
        kept = [hook for hook in group.get("hooks", []) if SCRIPT.name not in str(hook.get("command", ""))]
        if kept:
            groups.append({**group, "hooks": kept})
    groups.append({"hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT_SECONDS}]})
    updated_hooks: dict = {**hooks, event: groups}
    if updated_hooks == hooks:
        return False
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path = settings_path.with_name(settings_path.name + ".tmp")
    temporary.write_text(json.dumps({**settings, "hooks": updated_hooks}, indent=2, ensure_ascii=False), "utf-8")
    os.replace(temporary, settings_path)
    return True


type Handler = Callable[[argparse.Namespace, Mapping[str, str]], tuple[int, str]]


def run_detect(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    detected = detect_world(options.directory, workspace_root(environ))
    return 0, f"{detected[0]}\t{detected[1]}" if detected else ""


def run_show(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    if not is_repository(options.directory):
        raise UsageError(f"{options.directory} is not a git repository.")
    return 0, "\n".join(describe(effective_config(options.directory)))


def run_brief(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    if not is_repository(options.directory):
        raise UsageError(f"{options.directory} is not a git repository.")
    world, how, _ = resolve_world(options.directory, effective_config(options.directory), environ)
    return 0, "\n".join(bootstrap_lines(options.directory, world, how, environ))


def run_ticket_context(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    return 0, ticket_context_advice(options.directory, environ, options.world)


def run_stamp(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    worlds_file: Path = options.worlds_file or default_worlds_file(environ)
    return 0, "\n".join(stamp(options.directory, options.world, worlds_file, environ, options.dry_run))


def run_session_context(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    # A hook that fails would show an error at every session start; no context is the safe answer.
    try:
        payload: str = sys.stdin.read()
        directory, _ = read_payload(payload)
        signed_out: str | None = export_github_account_safely(directory, environ, clear_when_unset=False)
        context, notice = session_context(payload, environ, signed_out)
    except Exception:
        return 0, ""
    output: dict = {}
    if context:
        output["hookSpecificOutput"] = {"hookEventName": SESSION_EVENT, "additionalContext": context}
    if notice:
        output["systemMessage"] = notice
    return 0, json.dumps(output) if output else ""


def run_subagent_context(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    try:
        context: str = subagent_context(sys.stdin.read(), environ)
    except Exception:
        return 0, ""
    if not context:
        return 0, ""
    return 0, json.dumps({"hookSpecificOutput": {"hookEventName": SUBAGENT_EVENT, "additionalContext": context}})


def run_cwd_environment(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return 0, ""
    new_cwd: str = str(data.get("new_cwd", "")) if isinstance(data, dict) else ""
    if not new_cwd:
        return 0, ""
    signed_out: str | None = export_github_account_safely(Path(new_cwd), environ, clear_when_unset=True)
    if not signed_out:
        return 0, ""
    message: str = f"gh is not signed in as {signed_out}, so gh runs as the default account here."
    return 0, json.dumps({"systemMessage": message})


def run_setup(options: argparse.Namespace, environ: Mapping[str, str]) -> tuple[int, str]:
    lines: list[str] = []
    for event in HOOK_COMMANDS:
        changed: bool = register_hook(options.settings, hook_command(event), event)
        lines.append(f"{'Registered' if changed else 'Already registered'}: {event} hook in {options.settings}")
    return 0, "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, handler in (("detect", run_detect), ("show", run_show), ("brief", run_brief)):
        command = commands.add_parser(name)
        command.add_argument("directory", nargs="?", type=Path, default=Path.cwd())
        command.set_defaults(handler=handler)
    ticket_parser = commands.add_parser("ticket-context")
    ticket_parser.add_argument("directory", nargs="?", type=Path, default=Path.cwd())
    ticket_parser.add_argument("--world", choices=WORLDS)
    ticket_parser.set_defaults(handler=run_ticket_context)
    stamp_parser = commands.add_parser("stamp")
    stamp_parser.add_argument("directory", type=Path)
    stamp_parser.add_argument("--world", required=True, choices=WORLDS)
    stamp_parser.add_argument("--worlds-file", type=Path, default=None)
    stamp_parser.add_argument("--dry-run", action="store_true")
    stamp_parser.set_defaults(handler=run_stamp)
    commands.add_parser("session-context").set_defaults(handler=run_session_context)
    commands.add_parser("subagent-context").set_defaults(handler=run_subagent_context)
    commands.add_parser("cwd-environment").set_defaults(handler=run_cwd_environment)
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
