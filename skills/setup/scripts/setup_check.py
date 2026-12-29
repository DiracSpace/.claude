# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Check that this machine is ready for the personal Claude Code setup, and apply the settings it owns.

    check [--json]           report every check: ready, needed or warn, with the fix for each gap
    set-root <path>          write CLAUDE_WORKSPACE_ROOT into ~/.claude/settings.json (env)
    exclude-conventions      add the large synced convention rules to claudeMdExcludes, so they load on demand

Reads only names, paths and git metadata. It never reads a secret: the worlds file is checked for existence only.
The settings commands merge into the file and keep everything else in it.

Exit codes: 0 done (gaps are reported, not fatal), 2 bad input.
"""

import argparse
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT_VARIABLE = "CLAUDE_WORKSPACE_ROOT"
REPOSITORY = ("diracspace", ".claude")
VAULT_REPOSITORY = ("diracspace", "personal-vault")
WORLD_FOLDERS = ("edwire", "constelutions", "personal")
VAULT_FOLDERS = ("EdWire", "Constelutions")
REQUIRED_TOOLS = ("git", "uv", "gh")
OPTIONAL_TOOLS = ("pnpm",)
# Synced from AlexCR97/.claude: thousands of lines that matter only when writing code. The rules
# conventions-*.md tell Claude to read them from the raw mirror when it touches a matching file. They
# must never @-import them: an import is expanded at startup even inside a rule scoped by `paths`.
CONVENTION_RULES = (
    "csharp-conventions.md",
    "python-conventions.md",
    "solid-principles.md",
    "domain-driven-design.md",
    "design-patterns.md",
)
# The SSH host is left for the developer to pick: an alias of theirs does not belong in this public repository.
VAULT_URL = "git@<ssh-host>:DiracSpace/Personal-Vault.git"
CONVENTIONS_SOURCE = "alexcr97"
CLAUDE_SYNC_SOURCE = "https://github.com/DiracSpace/ClaudeSync"
ROOT_CANDIDATES = ("Documents", "Proyectos", "Projects", "projects", "src", "code")


class UsageError(Exception):
    pass


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # ready, needed or warn
    detail: str
    fix: str = ""


def claude_home(environ: Mapping[str, str]) -> Path:
    configured: str = environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / ".claude"


def settings_path(environ: Mapping[str, str]) -> Path:
    return claude_home(environ) / "settings.json"


def read_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise UsageError(f"{path} cannot be read as JSON; fix it first") from error
    if not isinstance(settings, dict):
        raise UsageError(f"{path} cannot be read as JSON; fix it first")
    return settings


def write_settings(path: Path, settings: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def configured_root(settings: Mapping, environ: Mapping[str, str]) -> Path | None:
    """The root from settings.json first (what new sessions get), then from this process's environment."""
    env = settings.get("env", {})
    value: str = (env.get(ROOT_VARIABLE, "") if isinstance(env, dict) else "") or environ.get(ROOT_VARIABLE, "")
    return Path(value.strip()).expanduser() if value.strip() else None


def propose_root(home: Path) -> Path | None:
    """The first usual folder that holds Personal-Vault."""
    for name in ROOT_CANDIDATES:
        if (home / name / "Personal-Vault").is_dir():
            return home / name
    return None


def git(directory: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(directory), *arguments], capture_output=True, text=True, encoding="utf-8", check=False
    )


def is_repository(directory: Path) -> bool:
    return directory.is_dir() and git(directory, "rev-parse", "--is-inside-work-tree").stdout.strip() == "true"


def owner_and_repository(url: str) -> tuple[str, str] | None:
    url = url.strip().removesuffix("/").removesuffix(".git")
    path: str = url.split("://", 1)[1].split("/", 1)[-1] if "://" in url else url.split(":", 1)[-1]
    parts: list[str] = [part for part in path.split("/") if part]
    return (parts[-2].lower(), parts[-1].lower()) if len(parts) >= 2 else None


def is_this_repository(directory: Path) -> bool:
    if not is_repository(directory):
        return False
    remote = git(directory, "remote", "get-url", "origin")
    return remote.returncode == 0 and owner_and_repository(remote.stdout) == REPOSITORY


def is_vault_clone(directory: Path) -> bool:
    # `.git` is tested first: git would otherwise answer for a repository that merely contains the folder.
    if not (directory / ".git").exists():
        return False
    remote = git(directory, "remote", "get-url", "origin")
    return remote.returncode == 0 and owner_and_repository(remote.stdout) == VAULT_REPOSITORY


def world_repositories(root: Path) -> list[Path]:
    """Every folder directly inside a world folder, and its .claude, that holds a git repository."""
    found: list[Path] = []
    for world in WORLD_FOLDERS:
        folder: Path = root / world
        if not folder.is_dir():
            continue
        for child in sorted(folder.iterdir()):
            for candidate in (child, child / ".claude"):
                if (candidate / ".git").exists():
                    found.append(candidate)
    return found


def find_fast_forward_blocker(home: Path) -> str:
    """Why git would refuse to fast-forward to origin/main, from its own dry run. Empty when it would not."""
    # The dry run trusts the index's cached file details, so a touched but unchanged file would read as edited.
    git(home, "update-index", "-q", "--refresh")
    dry_run = git(home, "read-tree", "-n", "-m", "-u", "HEAD", "origin/main")
    if dry_run.returncode == 0:
        return ""
    reason, *_ = dry_run.stderr.strip().splitlines() or ["git gave no reason"]
    return reason.removeprefix("error: ").removeprefix("fatal: ")


def check_claude_home(home: Path, root: Path | None) -> Check:
    if not is_this_repository(home):
        return Check(
            "claude-home",
            "needed",
            f"{home} is not a clone of DiracSpace/.claude",
            "git clone git@github.com:DiracSpace/.claude.git ~/.claude (move the current folder aside first)",
        )
    counted = git(home, "rev-list", "--left-right", "--count", "HEAD...origin/main")
    counts: list[str] = counted.stdout.split() if counted.returncode == 0 else []
    ahead, behind = (int(counts[0]), int(counts[1])) if len(counts) == 2 else (0, 0)
    branch: str = git(home, "symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()
    others: list[Path] = (
        [path for path in world_repositories(root) if is_this_repository(path) and path.resolve() != home.resolve()]
        if root
        else []
    )
    notes: list[str] = [] if len(counts) == 2 else ["origin/main is unknown here, so ahead and behind were not checked"]
    if behind:
        notes.append(f"{behind} commit(s) behind origin/main")
    if ahead:
        notes.append(f"{ahead} commit(s) ahead of origin/main")
    if ahead and behind:
        notes.append("a fast-forward cannot settle it")
    if behind and branch != "main":
        where: str = f"branch {branch}" if branch else "a detached HEAD"
        notes.append(f"on {where}, not main")
    is_only_behind_on_main: bool = behind > 0 and not ahead and branch == "main"
    blocker: str = find_fast_forward_blocker(home) if is_only_behind_on_main else ""
    if blocker:
        notes.append(f"git would refuse the fast-forward: {blocker}")
    if others:
        notes.append("other clones that sessions never load: " + ", ".join(str(path) for path in others))
    if not notes:
        return Check("claude-home", "ready", f"{home} is the clone sessions load, in step with origin/main")
    # --no-rebase: with pull.rebase set, git refuses any uncommitted change, even one the pull does not touch.
    pull: str = f'git -C "{home}" pull --ff-only --no-rebase origin main'
    fix: str = pull if is_only_behind_on_main and not blocker else ""
    if others:
        fix = (fix + "; " if fix else "") + "remove the other clones by hand once their work is pushed"
    return Check("claude-home", "warn", "; ".join(notes), fix)


def check_tools(which=shutil.which) -> Check:
    missing: list[str] = [tool for tool in REQUIRED_TOOLS if which(tool) is None]
    optional: list[str] = [tool for tool in OPTIONAL_TOOLS if which(tool) is None]
    if missing:
        return Check("tools", "needed", f"not on PATH: {', '.join(missing)}", "install them (uv: docs.astral.sh/uv)")
    if optional:
        return Check("tools", "warn", f"optional, not on PATH: {', '.join(optional)} (the pnpm cooldown needs it)")
    return Check("tools", "ready", "git, uv, gh and pnpm are on PATH")


def check_root(settings: Mapping, environ: Mapping[str, str], home: Path) -> Check:
    root: Path | None = configured_root(settings, environ)
    if root is None:
        proposal: Path | None = propose_root(home)
        hint: str = f"setup_check.py set-root {proposal}" if proposal else "setup_check.py set-root <folder>"
        return Check("workspace-root", "needed", f"{ROOT_VARIABLE} is not set in settings.json", hint)
    if not root.is_dir():
        return Check("workspace-root", "needed", f"{ROOT_VARIABLE} points to {root}, which does not exist")
    return Check("workspace-root", "ready", f"{ROOT_VARIABLE} = {root}")


def odd_names(folder: Path) -> list[str]:
    """File names with invisible or format characters, such as a stray U+200E."""
    if not folder.is_dir():
        return []
    return [
        repr(path.name)
        for path in folder.iterdir()
        if any(unicodedata.category(character) in ("Cf", "Cc", "Zs") for character in path.name)
    ]


def check_worlds_file(root: Path | None) -> Check:
    if root is None:
        return Check("worlds-file", "needed", "unknown until the workspace root is set")
    folder: Path = root / "Personal-Vault" / "Workspace"
    path: Path = folder / "worlds.env"
    if path.is_file():
        return Check("worlds-file", "ready", f"{path} exists (values not read)")
    detail: str = f"no {path}"
    odd: list[str] = odd_names(folder)
    if odd:
        detail += f"; names with invisible characters in that folder: {', '.join(odd)}"
    return Check(
        "worlds-file",
        "needed",
        detail,
        "copy skills/repo-world/worlds.example.env there as worlds.env and fill in each world's values",
    )


def check_vault_clone(root: Path | None) -> Check:
    if root is None or not root.is_dir():
        return Check("vault-clone", "needed", "unknown until the workspace root is set")
    vault: Path = root / "Personal-Vault"
    if not vault.exists():
        return Check("vault-clone", "needed", f"no {vault}", f'git clone {VAULT_URL} "{vault}"')
    if not is_vault_clone(vault):
        return Check("vault-clone", "warn", f"{vault} is not a clone of Personal-Vault, so it is left alone")
    counted = git(vault, "rev-list", "--left-right", "--count", "HEAD...@{upstream}")
    if counted.returncode != 0:
        return Check("vault-clone", "warn", f"{vault} has no known upstream, so behind was not checked")
    ahead, behind = (int(count) for count in counted.stdout.split())
    if ahead:
        state: str = f"{behind} behind, so a fast-forward cannot settle it" if behind else "not pushed"
        return Check("vault-clone", "warn", f"{vault}: {ahead} commit(s) ahead, {state}")
    if behind:
        return Check("vault-clone", "warn", f"{vault}: {behind} commit(s) behind", f'git -C "{vault}" pull --ff-only')
    return Check("vault-clone", "ready", f"{vault} is in step with its upstream, as of the last fetch")


def check_vault(root: Path | None) -> Check:
    if root is None:
        return Check("vault-notes", "needed", "unknown until the workspace root is set")
    missing: list[str] = [
        str(root / "Personal-Vault" / folder / "Architecture")
        for folder in VAULT_FOLDERS
        if not (root / "Personal-Vault" / folder / "Architecture").is_dir()
    ]
    if missing:
        return Check(
            "vault-notes",
            "needed",
            f"missing: {', '.join(missing)}",
            "see vault-clone; notes missing from an up to date Vault are only reported",
        )
    return Check("vault-notes", "ready", f"Architecture notes for {', '.join(VAULT_FOLDERS)}")


def hook_commands(settings: Mapping) -> dict[str, list[str]]:
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict):
        return {}
    return {
        event: [str(hook.get("command", "")) for group in groups for hook in group.get("hooks", [])]
        for event, groups in hooks.items()
        if isinstance(groups, list)
    }


def check_world_hooks(settings: Mapping) -> Check:
    commands: dict[str, list[str]] = hook_commands(settings)
    missing: list[str] = [
        event
        for event in ("SessionStart", "SubagentStart", "CwdChanged")
        if not any("repo_world.py" in command for command in commands.get(event, []))
    ]
    if missing:
        return Check(
            "world-hooks",
            "needed",
            f"not registered: {', '.join(missing)}",
            "uv run --script ~/.claude/skills/repo-world/scripts/repo_world.py setup",
        )
    return Check("world-hooks", "ready", "SessionStart, SubagentStart and CwdChanged run repo_world.py")


def check_install_gate(settings: Mapping) -> Check:
    if any("install_gate.py" in command for command in hook_commands(settings).get("PreToolUse", [])):
        return Check("install-gate", "ready", "install_gate.py runs before shell commands")
    return Check(
        "install-gate",
        "needed",
        "the package install gate is not registered",
        "uv run --script ~/.claude/skills/safe-install/scripts/package_guard.py setup",
    )


def check_public_guard(settings: Mapping) -> Check:
    hooks = settings.get("hooks", {})
    groups = hooks.get("PreToolUse", []) if isinstance(hooks, dict) else []
    matchers = [
        str(group.get("matcher", ""))
        for group in groups
        if any("public_guard.py" in str(hook.get("command", "")) for hook in group.get("hooks", []))
    ]
    # An empty matcher and `*` cover every tool.
    if any(matcher in {"", "*"} or "PowerShell" in matcher for matcher in matchers):
        return Check("public-guard", "ready", "public_guard.py runs before commits, pushes and pull request text")
    return Check(
        "public-guard",
        "needed",
        "the guard does not watch PowerShell" if matchers else "the public repository guard is not registered",
        "uv run --script ~/.claude/skills/public-guard/scripts/public_guard.py register",
    )


def convention_excludes() -> list[str]:
    """Globs, not absolute paths: they match on every OS and survive a moved home folder."""
    return [f"**/rules/external/{CONVENTIONS_SOURCE}/{name}" for name in CONVENTION_RULES]


def convention_imports(home: Path) -> list[str]:
    """Rules outside rules/external/ that @-import a convention file, which loads it in every session."""
    rules: Path = home / "rules"
    if not rules.is_dir():
        return []
    found: list[str] = []
    for rule in sorted(rules.rglob("*.md")):
        relative: Path = rule.relative_to(rules)
        if relative.parts[0] == "external":
            continue
        try:
            lines: list[str] = rule.read_text(encoding="utf-8").splitlines()
        except OSError, UnicodeDecodeError:
            continue
        if any(line.startswith("@") and line.rstrip().endswith(CONVENTION_RULES) for line in lines):
            found.append(f"rules/{relative.as_posix()}")
    return found


def check_conventions(settings: Mapping, home: Path) -> Check:
    excludes = settings.get("claudeMdExcludes", [])
    present: set[str] = set(excludes) if isinstance(excludes, list) else set()
    missing: list[str] = [pattern for pattern in convention_excludes() if pattern not in present]
    if missing:
        return Check(
            "conventions",
            "needed",
            f"{len(missing)} large convention rule(s) still load in every session",
            "setup_check.py exclude-conventions",
        )
    imports: list[str] = convention_imports(home)
    if imports:
        return Check(
            "conventions",
            "needed",
            f"{', '.join(imports)} @-import(s) a convention file, which loads it in every session",
            "replace each import with an instruction to read the file, as rules/conventions-*.md do",
        )
    return Check("conventions", "ready", "convention rules load only when Claude touches matching code")


def unsynced_files(lock: Mapping, home: Path) -> list[str]:
    """Files the lock lists that are not mirrored, and mirrored rules that are not active."""
    missing: list[str] = []
    for name, repository in lock.get("repositories", {}).items():
        mirror: Path = home / repository.get("mirror", "")
        for relative in repository.get("files", {}):
            if not (mirror / relative).is_file():
                missing.append(f"{name}: {relative}")
            elif relative.startswith("rules/") and not (home / "rules" / "external" / name / relative[6:]).is_file():
                missing.append(f"{name}: rules/external/{name}/{relative[6:]}")
    return missing


def check_claude_sync(home: Path, which=shutil.which) -> Check:
    """Synced content is optional, so a machine without the command or the lock file only warns."""
    lock_path: Path = home / "claude-sync.lock.json"
    if which("claude-sync") is None:
        detail: str = f"optional: claude-sync is not on PATH; it is the binary generated by {CLAUDE_SYNC_SOURCE}"
        try:
            unsynced: list[str] = unsynced_files(json.loads(lock_path.read_text(encoding="utf-8")), home)
        except OSError, ValueError, AttributeError, TypeError:
            unsynced = []
        if unsynced:
            detail += f"; {len(unsynced)} synced file(s) missing, such as {unsynced[0]}"
        return Check(
            "claude-sync",
            "warn",
            detail,
            f"install the binary from {CLAUDE_SYNC_SOURCE}, then run claude-sync update",
        )
    try:
        missing: list[str] = unsynced_files(json.loads(lock_path.read_text(encoding="utf-8")), home)
    except FileNotFoundError:
        return Check(
            "claude-sync",
            "warn",
            f"optional: no {lock_path.name}, expected until the first claude-sync update "
            f"(the command comes from {CLAUDE_SYNC_SOURCE})",
            "claude-sync update",
        )
    except OSError, ValueError, AttributeError, TypeError:
        return Check("claude-sync", "needed", f"no readable {lock_path}", "claude-sync update")
    if missing:
        return Check(
            "claude-sync",
            "needed",
            f"{len(missing)} synced file(s) missing, such as {missing[0]}",
            "claude-sync update",
        )
    return Check("claude-sync", "ready", "every file in the lock is mirrored and its rules are active")


def check_clones(root: Path | None) -> Check:
    if root is None:
        return Check("clones", "needed", "unknown until the workspace root is set")
    vault: Path = root / "Personal-Vault"
    vault_found: bool = is_vault_clone(vault)
    repositories: list[Path] = world_repositories(root) + ([vault] if vault_found else [])
    unset: list[str] = [
        path.relative_to(root).as_posix()
        for path in repositories
        if git(path, "config", "--local", "--get", "claude.world").returncode != 0
    ]
    if unset:
        return Check(
            "clones",
            "needed",
            f"no claude.world in {len(unset)} clone(s): {', '.join(unset)}",
            "scripts/clone-workspace.sh (backfills every listed clone) or /repo-world in each",
        )
    counted: str = "the Vault and every clone" if vault_found else "every clone"
    verb: str = "have" if vault_found else "has"
    return Check("clones", "ready", f"{counted} under the world folders {verb} claude.world")


def check_remote_env(system: str | None = None, which=shutil.which, runner=subprocess.run) -> Check:
    """Tailscale and an OS secret store, which the remote-env skill needs. Optional, so gaps only warn."""
    gaps: list[str] = []
    fixes: list[str] = []
    if which("tailscale") is None:
        gaps.append("tailscale is not on PATH")
        fixes.append("install Tailscale (tailscale.com/download) and sign in")
    else:
        done = runner(["tailscale", "status", "--json"], capture_output=True, text=True, check=False)
        try:
            state: str = json.loads(done.stdout).get("BackendState", "") if done.returncode == 0 else ""
        except json.JSONDecodeError:
            state = ""
        if state != "Running":
            gaps.append(f"Tailscale is {state or 'not running'}")
            fixes.append("tailscale up")
    kind: str = system or platform.system()
    if kind == "Linux" and which("secret-tool") is None:
        gaps.append("secret-tool is not on PATH, so no password store")
        fixes.append("install libsecret (the package that provides secret-tool)")
    elif kind not in ("Linux", "Windows"):
        gaps.append(f"no supported secret store on {kind}")
    if gaps:
        return Check("remote-env", "warn", "; ".join(gaps), "; ".join(fixes))
    return Check("remote-env", "ready", "Tailscale is running and an OS secret store is available")


def marketplace_plugins(folder: Path) -> tuple[str, list[str]]:
    """The marketplace name and plugin names a folder publishes, from its manifest."""
    try:
        manifest = json.loads((folder / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        return str(manifest["name"]), [str(plugin["name"]) for plugin in manifest["plugins"]]
    except OSError, ValueError, KeyError, TypeError:
        return "", []


def check_plugins(settings: Mapping, home: Path, *, source: Path | None = None, check_name: str = "plugins") -> Check:
    """Nothing inside a plugin reaches a session until the plugin is enabled. Only warns.

    `source` is the folder of the marketplace to check, this repository's (`home`) by default.
    """
    source = source or home
    marketplace, names = marketplace_plugins(source)
    if not names:
        return Check(check_name, "warn", "cannot read .claude-plugin/marketplace.json, so plugins are unchecked")
    enabled = settings.get("enabledPlugins")
    enabled = enabled if isinstance(enabled, dict) else {}
    missing = [name for name in names if not enabled.get(f"{name}@{marketplace}")]
    if not missing:
        return Check(check_name, "ready", f"every {marketplace} plugin is enabled")
    known_file = home / "plugins" / "known_marketplaces.json"
    try:
        known = marketplace in json.loads(known_file.read_text(encoding="utf-8"))
    except OSError, ValueError, TypeError:
        known = False
    steps = [] if known else [f'claude plugin marketplace add "{source}"']
    for name in missing:
        verb = "enable" if f"{name}@{marketplace}" in enabled else "install"
        steps.append(f"claude plugin {verb} {name}@{marketplace}")
    return Check(
        check_name,
        "warn",
        f"{', '.join(missing)} not enabled: the model cannot see their skills or MCP servers",
        "; ".join(steps),
    )


def check_vault_plugins(settings: Mapping, home: Path, root: Path | None) -> Check:
    """The Vault may ship its own marketplace, for plugins that must not be public."""
    if root is None:
        return Check("vault-plugins", "needed", "unknown until the workspace root is set")
    # A warning, not `needed`: only the Vault's owner can clone it.
    if not is_vault_clone(root / "Personal-Vault"):
        return Check("vault-plugins", "warn", "unknown until the Vault is cloned")
    folder: Path = root / "Personal-Vault" / "Workspace" / "claude-plugins"
    if not (folder / ".claude-plugin" / "marketplace.json").is_file():
        return Check("vault-plugins", "ready", "the Vault ships no plugins")
    return check_plugins(settings, home, source=folder, check_name="vault-plugins")


def run_checks(environ: Mapping[str, str], which=shutil.which) -> list[Check]:
    home: Path = claude_home(environ)
    settings: dict = read_settings(settings_path(environ))
    root: Path | None = configured_root(settings, environ)
    return [
        check_claude_home(home, root),
        check_tools(which),
        check_root(settings, environ, Path.home()),
        check_vault_clone(root),
        check_worlds_file(root),
        check_vault(root),
        check_world_hooks(settings),
        check_install_gate(settings),
        check_public_guard(settings),
        check_conventions(settings, home),
        check_plugins(settings, home),
        check_vault_plugins(settings, home, root),
        check_claude_sync(home, which),
        check_clones(root),
        check_remote_env(which=which),
    ]


def format_checks(checks: Sequence[Check]) -> str:
    lines: list[str] = []
    for check in checks:
        lines.append(f"{check.status:<6}  {check.name:<14}  {check.detail}")
        if check.fix:
            lines.append(f"{'':<6}  {'':<14}  fix: {check.fix}")
    return "\n".join(lines)


def set_root(path: Path, environ: Mapping[str, str]) -> str:
    root: Path = path.expanduser().resolve()
    if not root.is_dir():
        raise UsageError(f"{root} is not a folder")
    target: Path = settings_path(environ)
    settings: dict = read_settings(target)
    env = settings.get("env", {})
    if not isinstance(env, dict):
        raise UsageError(f"env in {target} is not an object; fix it first")
    if env.get(ROOT_VARIABLE) == str(root):
        return f"Already set: {ROOT_VARIABLE} = {root} in {target}"
    write_settings(target, {**settings, "env": {**env, ROOT_VARIABLE: str(root)}})
    return f"Set {ROOT_VARIABLE} = {root} in {target}. Start a new session for hooks to see it."


def exclude_conventions(environ: Mapping[str, str]) -> str:
    target: Path = settings_path(environ)
    settings: dict = read_settings(target)
    excludes = settings.get("claudeMdExcludes", [])
    if not isinstance(excludes, list):
        raise UsageError(f"claudeMdExcludes in {target} is not a list; fix it first")
    added: list[str] = [pattern for pattern in convention_excludes() if pattern not in excludes]
    if not added:
        return f"Already excluded in {target}"
    write_settings(target, {**settings, "claudeMdExcludes": [*excludes, *added]})
    return f"Added {len(added)} pattern(s) to claudeMdExcludes in {target}. Start a new session to see the effect."


def run(arguments: Sequence[str], environ: Mapping[str, str]) -> tuple[int, str]:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check").add_argument("--json", action="store_true")
    commands.add_parser("set-root").add_argument("path", type=Path)
    commands.add_parser("exclude-conventions")
    options = parser.parse_args(arguments)
    try:
        if options.command == "check":
            checks: list[Check] = run_checks(environ)
            if options.json:
                return 0, json.dumps([asdict(check) for check in checks], indent=2, ensure_ascii=False)
            return 0, format_checks(checks)
        if options.command == "set-root":
            return 0, set_root(options.path, environ)
        return 0, exclude_conventions(environ)
    except UsageError as error:
        return 2, f"error: {error}"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    code, output = run(sys.argv[1:], os.environ)
    if output:
        print(output, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
