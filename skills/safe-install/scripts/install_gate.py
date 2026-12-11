# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Claude Code hook that keeps package installs behind a passing package_guard check.

Registered as both a PreToolUse and a PostToolUse hook on the Bash and PowerShell tools.
It reads the hook's JSON from stdin, and returns in well under a second for any command
that names no package manager.

The principle: resolve without running package code, check, then install from the frozen
lockfile. Before a command runs (PreToolUse):

- a resolve-only command (`pnpm add --lockfile-only`, `uv lock`, `uv add --no-sync`,
  `dart pub get`, `dotnet restore`...) is allowed;
- a frozen install (`pnpm install --frozen-lockfile`, `uv sync --locked`) is allowed when
  its lockfile has a fresh stamp. Without one the hook runs the check itself, and denies
  the command with the findings when the check blocks;
- a one-off tool or module (`pnpm dlx`, `npx`, `uvx`, `pipx`, `pip install`,
  `dotnet tool install`, `Install-Module`...) must pin an exact version, which is checked
  the same way;
- any other install command is denied, with the safe commands to run instead.

After a resolve-only command (PostToolUse) the hook checks the lockfile it produced and
tells Claude the verdict, so a blocked package is reported before anything is installed.

Commands that restore packages as a side effect (`uv run`, `dotnet build/test/run/publish/pack`,
`dart run/test/compile`, `flutter run/test/build`) get a malware-only check of their lockfile:
a too-new version or a CVE never stops everyday work, but malware does. A passing check is
stamped for `stamp_ttl_hours`, so it runs at most once a day per lockfile.

If the hook itself fails on a command it recognizes, it denies the command: a broken gate
must not let installs through.
"""

import hashlib
import json
import os
import re
import shlex
import sys
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from lockfiles import NPM, NUGET, PSGALLERY, PUB, PYPI, Package, read_lockfile
from package_guard import EXIT_PASSED, Verdict, run_check
from sources import Opener, Sleep
from store import Store, lockfile_stamp_key, package_stamp_key

GUARD = "uv run --script $HOME/.claude/skills/safe-install/scripts/package_guard.py"
PREFILTER = re.compile(
    r"\b(pnpm|npm|npx|yarn|uvx?|pipx?|pip3|dart|flutter|dotnet|install-module|install-psresource"
    r"|update-module|update-psresource|save-module|save-psresource)\b",
    re.IGNORECASE,
)
SEPARATORS = re.compile(r"&&|\|\||[;|\n]")
EXACT_VERSION = re.compile(r"^v?\d+(\.\d+)*([-+][0-9A-Za-z.-]+)?$")
CHANGE_DIRECTORY = {"cd", "set-location", "sl", "pushd", "chdir"}
WRAPPERS = {"&", "sudo", "command", "call"}

PNPM_VALUE_FLAGS = {"-C", "--dir", "--filter", "-F", "--reporter", "--loglevel"}
UV_VALUE_FLAGS = {
    "--directory",
    "--project",
    "--python",
    "-p",
    "--index",
    "--index-url",
    "--extra-index-url",
    "--default-index",
    "--from",
    "--with",
    "--group",
    "--extra",
    "--package",
    "--config-file",
    "--cache-dir",
    "-r",
    "--requirement",
    "-c",
    "--constraint",
}

RECIPES = {
    "pnpm": (
        "Resolve first, without installing: `pnpm add <packages> --lockfile-only` (or `pnpm install"
        " --lockfile-only`). This hook then checks pnpm-lock.yaml. Install with `pnpm install --frozen-lockfile`."
    ),
    "npm": "This machine installs JavaScript packages with pnpm only. Use the safe-install skill.",
    "uv": (
        "Resolve first, without installing: `uv add <packages> --no-sync` or `uv lock`. This hook then"
        " checks uv.lock. Install with `uv sync --locked`."
    ),
    "pinned": (
        "Pin an exact version (npm and uvx: name@1.2.3, pip: name==1.2.3, dotnet: --version 1.2.3,"
        " PowerShell: -RequiredVersion 1.2.3). The hook then checks that version before it runs."
    ),
}


@dataclass(frozen=True)
class Gate:
    """What a command needs before it may run.

    action: "allow"; "lockfile" (a fresh stamp for the lockfile found from `folder`);
    "malware" (the lockfiles found from `folder` are free of malware); "packages" (a fresh
    stamp for each pinned package); or "deny".
    `post_check` marks a resolve-only command whose lockfile is checked after it runs.
    `missing` is the reason to deny a "malware" gate when no lockfile exists yet; empty allows it.
    """

    action: str
    folder: Path
    lockfile_names: tuple[str, ...] = ()
    packages: tuple[Package, ...] = ()
    reason: str = ""
    post_check: bool = False
    missing: str = ""


# ---- reading the command ----


def split_tokens(segment: str, *, powershell: bool) -> list[str]:
    """Split like the shell would. PowerShell keeps backslashes, so its paths are split without POSIX escapes."""
    try:
        tokens = shlex.split(segment, posix=not powershell)
    except ValueError:
        tokens = segment.split()
    return [
        token[1:-1] if len(token) >= 2 and token[0] == token[-1] and token[0] in "'\"" else token for token in tokens
    ]


def expand_path(text: str, folder: Path) -> Path:
    text = re.sub(r"^(\$HOME|\$env:USERPROFILE|\$env:HOME|~)(?=[\\/]|$)", str(Path.home()).replace("\\", "/"), text)
    text = re.sub(r"^/([a-zA-Z])/", r"\1:/", text)
    return (folder / text).resolve()


def executable(token: str) -> str:
    name = re.split(r"[\\/]", token)[-1].lower()
    return re.sub(r"\.(exe|cmd|bat|ps1)$", "", name)


def positionals(args: list[str], value_flags: set[str]) -> tuple[list[str], dict[str, str], set[str]]:
    """Split arguments into positionals, valued options and bare flags."""
    found: list[str] = []
    values: dict[str, str] = {}
    flags: set[str] = set()
    index = 0
    while index < len(args):
        token = args[index]
        if token.startswith("-") and "=" in token:
            name, _, value = token.partition("=")
            values[name] = value
        elif token in value_flags and index + 1 < len(args):
            values[token] = args[index + 1]
            index += 1
        elif token.startswith("-"):
            flags.add(token)
        else:
            found.append(token)
        index += 1
    return found, values, flags


def npm_spec(spec: str) -> Package | None:
    at = spec.rfind("@")
    if at <= 0 or not EXACT_VERSION.match(spec[at + 1 :]):
        return None
    return Package(NPM, spec[:at], spec[at + 1 :].removeprefix("v"))


def pypi_spec(spec: str) -> Package | None:
    match = re.match(r"^([A-Za-z0-9._-]+)(\[[^\]]*\])?(==|@)([^=<>!~,;\s]+)$", spec)
    if not match or not EXACT_VERSION.match(match[4]):
        return None
    return Package(PYPI, match[1], match[4])


def pinned(specs: list[str], parse: Callable[[str], Package | None], folder: Path) -> Gate:
    packages = [parse(spec) for spec in specs]
    if not specs or any(p is None for p in packages):
        return Gate("deny", folder, reason=RECIPES["pinned"])
    return Gate("packages", folder, packages=tuple(p for p in packages if p is not None))


# ---- one classifier per tool ----


def classify_pnpm(args: list[str], folder: Path) -> Gate:
    words, values, flags = positionals(args, PNPM_VALUE_FLAGS)
    folder = expand_path(values.get("-C") or values.get("--dir") or ".", folder)
    if not words and flags & {"--version", "-v", "--help", "-h"}:
        return Gate("allow", folder)
    command, rest = (words[0], words[1:]) if words else ("install", [])
    lockfile = ("pnpm-lock.yaml",)
    if command in {"dlx"}:
        return pinned(rest[:1], npm_spec, folder)
    if command not in {"install", "i", "add", "update", "up", "upgrade"}:
        return Gate("allow", folder)
    if "-g" in flags or "--global" in flags:
        return pinned(rest, npm_spec, folder)
    if "--lockfile-only" in flags:
        return Gate("allow", folder, lockfile, post_check=True)
    if command in {"install", "i"} and "--frozen-lockfile" in flags:
        return Gate("lockfile", folder, lockfile)
    return Gate("deny", folder, reason=RECIPES["pnpm"])


def classify_npx(args: list[str], folder: Path) -> Gate:
    words, values, _ = positionals(args, {"-p", "--package"})
    spec = values.get("-p") or values.get("--package") or (words[0] if words else "")
    return pinned([spec] if spec else [], npm_spec, folder)


def classify_npm(args: list[str], folder: Path) -> Gate:
    words, _, _ = positionals(args, set())
    command = words[0] if words else ""
    if command in {"exec", "x"}:
        return classify_npx(args[args.index(command) + 1 :], folder)
    if command in {"install", "i", "ci", "add", "update", "up", "isntall", "in"}:
        return Gate("deny", folder, reason=RECIPES["npm"])
    return Gate("allow", folder)


def classify_yarn(args: list[str], folder: Path) -> Gate:
    words, _, _ = positionals(args, set())
    command = words[0] if words else "install"
    if command in {"add", "install", "up", "upgrade", "dlx"}:
        return Gate("deny", folder, reason=RECIPES["npm"])
    return Gate("allow", folder)


def classify_pip(args: list[str], folder: Path) -> Gate:
    words, values, _ = positionals(args, UV_VALUE_FLAGS)
    if not words or words[0] != "install":
        return Gate("allow", folder)
    if values.keys() & {"-r", "--requirement"}:
        return Gate("deny", folder, reason=RECIPES["uv"])
    return pinned(words[1:], pypi_spec, folder)


def classify_uvx(args: list[str], folder: Path) -> Gate:
    words, values, _ = positionals(args, UV_VALUE_FLAGS)
    spec = values.get("--from") or (words[0] if words else "")
    return pinned([spec] if spec else [], pypi_spec, folder)


def classify_uv(args: list[str], folder: Path) -> Gate:
    words, values, flags = positionals(args, UV_VALUE_FLAGS)
    folder = expand_path(values.get("--directory") or values.get("--project") or ".", folder)
    command = words[0] if words else ""
    lockfile = ("uv.lock",)
    if command == "lock":
        return Gate("allow", folder, lockfile, post_check=True)
    if command == "add":
        if "--no-sync" in flags or "--frozen" in flags:
            return Gate("allow", folder, lockfile, post_check="--no-sync" in flags)
        return Gate("deny", folder, reason=RECIPES["uv"])
    if command == "sync":
        if flags & {"--locked", "--frozen"}:
            return Gate("lockfile", folder, lockfile)
        return Gate("deny", folder, reason=RECIPES["uv"])
    if command == "pip":
        return classify_pip(args[args.index("pip") + 1 :], folder)
    if command == "tool" and len(words) > 1 and words[1] in {"install", "run", "upgrade"}:
        if words[1] == "upgrade":
            return Gate("deny", folder, reason=RECIPES["pinned"])
        return classify_uvx(args[args.index(words[1]) + 1 :], folder)
    if command == "run" and not flags & {"--script", "--no-project"}:
        return Gate("malware", folder, lockfile)
    return Gate("allow", folder)


def classify_pipx(args: list[str], folder: Path) -> Gate:
    words, _, _ = positionals(args, UV_VALUE_FLAGS)
    if words and words[0] in {"install", "run", "inject"}:
        return pinned(words[1:2] if words[0] != "inject" else words[2:], pypi_spec, folder)
    if words and words[0] in {"upgrade", "upgrade-all", "reinstall", "reinstall-all"}:
        return Gate("deny", folder, reason=RECIPES["pinned"])
    return Gate("allow", folder)


def classify_dart(args: list[str], folder: Path) -> Gate:
    words, values, _ = positionals(args, {"--directory", "-C"})
    folder = expand_path(values.get("--directory") or values.get("-C") or ".", folder)
    if words[:1] and words[0] in {"run", "test", "build", "compile"}:
        missing = "Run `dart pub get` (or `flutter pub get`) first; the hook then checks pubspec.lock."
        return Gate("malware", folder, ("pubspec.lock",), missing=missing)
    if len(words) < 2 or words[0] != "pub":
        return Gate("allow", folder)
    if words[1] in {"get", "add", "upgrade", "downgrade"}:
        return Gate("allow", folder, ("pubspec.lock",), post_check=True)
    if words[1] == "global" and len(words) > 2 and words[2] == "activate":
        if len(words) < 5 or not EXACT_VERSION.match(words[4]):
            return Gate("deny", folder, reason=RECIPES["pinned"])
        return Gate("packages", folder, packages=(Package(PUB, words[3], words[4]),))
    return Gate("allow", folder)


def classify_dotnet(args: list[str], folder: Path) -> Gate:
    words, values, _ = positionals(
        args, {"--version", "-v", "--source", "-s", "--framework", "-f", "--package-directory"}
    )
    nuget = ("packages.lock.json", "project.assets.json")
    if words[:1] == ["restore"] or (len(words) >= 2 and "package" in words[:3] and words[0] == "add"):
        return Gate("allow", folder, nuget, post_check=True)
    if words[:1] and words[0] in {"build", "test", "run", "publish", "pack"}:
        missing = "Run `dotnet restore` first; the hook then checks what it restored."
        return Gate("malware", folder, nuget, missing=missing)
    if words[:2] in (["tool", "install"], ["tool", "update"]):
        version = values.get("--version")
        if len(words) < 3 or not version or not EXACT_VERSION.match(version):
            return Gate("deny", folder, reason=RECIPES["pinned"])
        return Gate("packages", folder, packages=(Package(NUGET, words[2], version),))
    return Gate("allow", folder)


def classify_powershell_module(args: list[str], folder: Path) -> Gate:
    lowered = [a.lower() for a in args]

    def option(*names: str) -> str | None:
        for name in names:
            if name in lowered and lowered.index(name) + 1 < len(args):
                return args[lowered.index(name) + 1]
        return None

    name = option("-name") or next((a for a in args if not a.startswith("-")), None)
    version = option("-requiredversion", "-version")
    if not name or "," in name or not version or not EXACT_VERSION.match(version):
        return Gate("deny", folder, reason=RECIPES["pinned"])
    return Gate("packages", folder, packages=(Package(PSGALLERY, name, version),))


CLASSIFIERS: dict[str, Callable[[list[str], Path], Gate]] = {
    "pnpm": classify_pnpm,
    "npm": classify_npm,
    "npx": classify_npx,
    "yarn": classify_yarn,
    "uv": classify_uv,
    "uvx": classify_uvx,
    "pip": classify_pip,
    "pip3": classify_pip,
    "pipx": classify_pipx,
    "dart": classify_dart,
    "flutter": classify_dart,
    "dotnet": classify_dotnet,
    "install-module": classify_powershell_module,
    "install-psresource": classify_powershell_module,
    "update-module": classify_powershell_module,
    "update-psresource": classify_powershell_module,
    "save-module": classify_powershell_module,
    "save-psresource": classify_powershell_module,
}


def gates(command: str, cwd: Path, *, powershell: bool = False) -> list[Gate]:
    """Return a gate for every package command in a shell command line, following `cd` along the way."""
    found = []
    folder = cwd
    for segment in SEPARATORS.split(command):
        tokens = split_tokens(segment, powershell=powershell)
        while tokens and tokens[0].lower() in WRAPPERS:
            tokens = tokens[1:]
        if not tokens:
            continue
        tool = executable(tokens[0])
        args = tokens[1:]
        if tool in CHANGE_DIRECTORY:
            target = [a for a in args if not a.startswith("-") and a.lower() != "/d"]
            folder = expand_path(target[0], folder) if target else Path.home()
            continue
        if re.fullmatch(r"python[0-9.]*|py", tool) and args[:2] == ["-m", "pip"]:
            tool, args = "pip", args[2:]
        if any("package_guard.py" in a or "install_gate.py" in a for a in args):
            continue
        classifier = CLASSIFIERS.get(tool)
        if classifier is not None:
            found.append(classifier(args, folder))
    return found


# ---- checking ----


def find_named_lockfile(folder: Path, names: tuple[str, ...]) -> Path | None:
    for candidate_folder in (folder, *folder.parents):
        for name in names:
            candidate = candidate_folder / ("obj" if name == "project.assets.json" else "") / name
            if candidate.is_file():
                return candidate
    return None


def nuget_lockfiles(folder: Path) -> list[Path]:
    """Every NuGet lockfile under the folder: a solution restore writes one per project."""
    skipped = {"node_modules", ".git", "bin", ".venv"}
    paths = []
    for root, directories, files in os.walk(folder):
        directories[:] = [d for d in directories if d not in skipped]
        paths += [Path(root) / name for name in ("packages.lock.json", "project.assets.json") if name in files]
    return sorted(paths) or ([found] if (found := find_named_lockfile(folder, ("packages.lock.json",))) else [])


def gate_lockfiles(gate: Gate) -> list[Path]:
    if "packages.lock.json" in gate.lockfile_names:
        return nuget_lockfiles(gate.folder)
    found = find_named_lockfile(gate.folder, gate.lockfile_names)
    return [found] if found else []


def summarize(verdict: Verdict, limit: int = 12) -> str:
    lines = [f"MALWARE {m['package']}: {m['id']} {m['title']}" for m in verdict.malware]
    lines += [f"{v['severity']} vulnerability {v['package']}: {v['id']} {v['title']}" for v in verdict.vulnerabilities]
    lines += [
        f"too new {t['package']}: published {t['published'][:10]}, {t['age_days']} days ago" for t in verdict.too_new
    ]
    lines += [f"publish date unknown {u['package']}: {u['reason']}" for u in verdict.unknown_age]
    lines += [f"not from a public registry {key}" for key in verdict.unverifiable]
    if verdict.error:
        lines.append(f"not checked: {verdict.error}")
    shown = lines[:limit] + ([f"... and {len(lines) - limit} more"] if len(lines) > limit else [])
    return "\n".join(f"- {line}" for line in shown)


def bypass_hint(target: str) -> str:
    return (
        "Malware is never bypassed. Only if the user's own message asks for it, waive a version once with"
        f" `{GUARD} {target} --allow ecosystem:name@version`, or trust it with `{GUARD} trust ...`."
    )


@dataclass
class Checker:
    store: Store
    opener: Opener
    sleep: Sleep
    now: datetime

    def check_lockfile(self, path: Path) -> str | None:
        """Return why the lockfile blocks, or None when it has a fresh stamp or passes now."""
        config = self.store.load_config()
        key = lockfile_stamp_key(path)
        if self.store.has_valid_stamp(key, self.now, config.stamp_ttl_hours):
            return None
        verdict, code = run_check(
            read_lockfile(path), key, str(path), store=self.store, opener=self.opener, sleep=self.sleep, now=self.now
        )
        if code == EXIT_PASSED:
            return None
        return f"{path} did not pass the package check:\n{summarize(verdict)}\n{bypass_hint(f'check {path}')}"

    def check_malware(self, paths: list[Path]) -> str | None:
        """Return why the lockfiles block on malware, or None. A full passing check of a single lockfile counts."""
        config = self.store.load_config()
        hashes = [lockfile_stamp_key(path) for path in paths]
        key = "malware:" + hashlib.sha256("\n".join(sorted(hashes)).encode("utf-8")).hexdigest()
        stamps = [key, hashes[0]] if len(hashes) == 1 else [key]
        if any(self.store.has_valid_stamp(stamp, self.now, config.stamp_ttl_hours) for stamp in stamps):
            return None
        packages = sorted({package for path in paths for package in read_lockfile(path)})
        label = ", ".join(str(path) for path in paths)
        verdict, code = run_check(
            packages,
            key,
            label,
            store=self.store,
            opener=self.opener,
            sleep=self.sleep,
            now=self.now,
            malware_only=True,
        )
        if code == EXIT_PASSED:
            return None
        return f"Malware check of {label} did not pass. Do not run this project's code:\n{summarize(verdict)}"

    def check_packages(self, packages: tuple[Package, ...]) -> str | None:
        config = self.store.load_config()
        problems = []
        for package in packages:
            key = package_stamp_key(package)
            if self.store.has_valid_stamp(key, self.now, config.stamp_ttl_hours):
                continue
            verdict, code = run_check(
                [package], key, package.key, store=self.store, opener=self.opener, sleep=self.sleep, now=self.now
            )
            if code != EXIT_PASSED:
                target = f"check-package {package.ecosystem} {package.name} {package.version}"
                problems.append(
                    f"{package.key} did not pass the package check:\n{summarize(verdict)}\n{bypass_hint(target)}"
                )
        return "\n\n".join(problems) or None


def pre_tool_use(command: str, cwd: Path, checker: Checker, *, powershell: bool) -> str | None:
    """Return the reason to deny the command, or None to let it run."""
    for gate in gates(command, cwd, powershell=powershell):
        if gate.action == "deny":
            return f"Blocked by the package install gate. {gate.reason}"
        if gate.action == "lockfile":
            path = find_named_lockfile(gate.folder, gate.lockfile_names)
            if path is None:
                return f"No {gate.lockfile_names[0]} found from {gate.folder}; resolve one first, without installing."
            reason = checker.check_lockfile(path)
            if reason:
                return reason
        if gate.action == "malware":
            paths = gate_lockfiles(gate)
            if not paths:
                if gate.missing:
                    return f"Blocked by the package install gate. {gate.missing}"
                continue
            reason = checker.check_malware(paths)
            if reason:
                return reason
        if gate.action == "packages":
            reason = checker.check_packages(gate.packages)
            if reason:
                return reason
    return None


def post_tool_use(command: str, cwd: Path, checker: Checker, *, powershell: bool) -> tuple[bool, str] | None:
    """Check the lockfiles a resolve-only command produced. Return (blocked, message), or None."""
    messages = []
    blocked = False
    for gate in gates(command, cwd, powershell=powershell):
        if not gate.post_check:
            continue
        for path in gate_lockfiles(gate):
            reason = checker.check_lockfile(path)
            if reason:
                blocked = True
                undo = "" if path.name in {"pnpm-lock.yaml", "uv.lock"} else " Revert this change before any build."
                messages.append(reason + undo)
            else:
                messages.append(f"{path} passed the package check.")
    return (blocked, "\n\n".join(messages)) if messages else None


def respond(event: dict, checker: Checker) -> dict | None:
    command = str(event.get("tool_input", {}).get("command", ""))
    if not PREFILTER.search(command):
        return None
    cwd = Path(event.get("cwd") or Path.cwd())
    name = event.get("hook_event_name")
    powershell = event.get("tool_name") == "PowerShell"
    try:
        if name == "PreToolUse":
            reason = pre_tool_use(command, cwd, checker, powershell=powershell)
            if reason is None:
                return None
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        if name == "PostToolUse":
            outcome = post_tool_use(command, cwd, checker, powershell=powershell)
            if outcome is None:
                return None
            blocked, message = outcome
            if blocked:
                return {"decision": "block", "reason": message}
            return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}
    except Exception as error:  # a gate that crashes must deny, never let the install through
        message = f"The package install gate could not check this command: {type(error).__name__}: {error}"
        if name == "PreToolUse":
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": message,
                }
            }
        return {"decision": "block", "reason": message}
    return None


def main(
    stdin: TextIO = sys.stdin,
    stdout: TextIO = sys.stdout,
    store: Store | None = None,
    opener: Opener = urllib.request.urlopen,
    sleep: Sleep = time.sleep,
    now: datetime | None = None,
) -> int:
    try:
        event = json.loads(stdin.read() or "{}")
    except ValueError:
        return 0
    checker = Checker(store or Store(), opener, sleep, now or datetime.now(UTC))
    output = respond(event, checker)
    if output is not None:
        stdout.write(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
