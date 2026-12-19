# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Claude Code hook that keeps what would become public free of how the user's worlds are built.

Registered as a PreToolUse hook on the Bash tool. It does nothing unless the command commits, pushes or
posts pull request or issue text, and the repository is `~/.claude` (or one of its worktrees).

For such a command it collects what would become public (the staged or changed lines, the commits about to be
pushed, or the title and body being posted) and checks it twice:

1. Format checks with no list to maintain: secret formats, IP addresses, tailnet names, secret-named variables
   with a value, and files that should never be committed.
2. A fresh model review (`claude -p`, no tools, no conversation) that follows RUBRIC.md and flags diagrams,
   names and versions of what runs where, locations, access mechanics and host state.

A finding denies the command, with the reasons. If the review cannot run, the command is denied too: a broken
gate must not let anything through.

Verbs: `hook` (reads the hook JSON on stdin), `scan [--push]` (the same check by hand, on the working tree or
on the commits not yet pushed) and `register` (adds the hook to the user's settings, replacing an earlier one).
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

REVIEWER_ENV = "PUBLIC_GUARD_REVIEWER"
RUBRIC_PATH = Path(__file__).resolve().parent.parent / "RUBRIC.md"
REVIEW_MODEL = "haiku"
REVIEW_TIMEOUT_SECONDS = 90
GIT_TIMEOUT_SECONDS = 30
HOOK_TIMEOUT_SECONDS = 600
CHUNK_CHARS = 40_000
MAX_CHUNKS = 5
MAX_LINE_CHARS = 500
MAX_UNTRACKED_BYTES = 200_000
MAX_PUSH_COMMITS = 50
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "block"]},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string"},
                    "line": {"type": "integer"},
                    "category": {"type": "string"},
                    "why": {"type": "string"},
                },
                "required": ["file", "category", "why"],
            },
        },
    },
    "required": ["verdict", "findings"],
}

SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|\n&]|\$\(|`|[()]")
ASSIGNMENT = re.compile(r"\w+=\S*")
WRAPPERS = {"sudo", "env", "command", "time", "nohup", "exec", "nice"}
GIT_VALUE_OPTIONS = {"-c", "--git-dir", "--work-tree", "--namespace"}
POSTING = {"pr": {"create", "edit", "comment", "review"}, "issue": {"create", "edit", "comment"}}
BODY_FILE_OPTIONS = {"--body-file", "-F"}
SHORT_FLAGS = re.compile(r"-[A-Za-z]+")

HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)")
SENSITIVE_FILE = re.compile(
    r"(^|/)(\.env(\.(?!example$|sample$|template$)[^/]+)?|[^/]*\.(pem|key|p12|pfx)|id_(rsa|ed25519|ecdsa))$"
)
IPV4 = re.compile(r"(?<![\w.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\w.])")
IPV4_ALLOWED_PREFIXES = ("127.", "0.", "255.", "192.0.2.", "198.51.100.", "203.0.113.")
IPV6 = re.compile(r"(?<![\w:])(?:[0-9a-f]{1,4}:){4,7}[0-9a-f]{1,4}(?![\w:])", re.IGNORECASE)
IPV6_DOCUMENTATION_PREFIX = "2001:db8:"
TAILNET_SUFFIX = ".ts.net"
TAILNET_NAME = re.compile(r"\b[\w-]+(?:\.[\w-]+)*" + re.escape(TAILNET_SUFFIX) + r"\b", re.IGNORECASE)
SECRET_FORMATS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("a GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("an AWS access key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("a Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("an API key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("a JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
)
SECRET_ASSIGNMENT = re.compile(
    r"\b[\w.-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key|credential)[\w.-]*[\"']?\s*[:=]\s*[\"']?"
    r"([^\s\"'`,;)}\]]{16,})",
    re.IGNORECASE,
)
PLACEHOLDER_PREFIXES = ("<", "$", "{", "%", "os.", "your", "example", "xxx", "***", "changeme")

type Line = tuple[str, str]
type Reviewer = Callable[[str], Mapping[str, object]]


class ReviewError(Exception):
    """The model review could not produce a usable verdict."""


@dataclass(frozen=True)
class Finding:
    file: str
    line: int | None
    category: str
    why: str

    def render(self) -> str:
        where = f"{self.file}:{self.line}" if self.line else self.file
        return f"- {where} [{self.category}] {self.why}"


@dataclass(frozen=True)
class Action:
    kind: str  # "commit", "push" or "text"
    directory: Path
    stages: bool = False
    body_files: tuple[Path, ...] = ()


def resolve(base: Path, raw: str) -> Path:
    path = Path(os.path.expanduser(raw))
    return Path(os.path.normpath(path if path.is_absolute() else base / path))


def words(segment: str) -> list[str]:
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def commit_stages_everything(arguments: Sequence[str]) -> bool:
    return any(
        argument == "--all" or (SHORT_FLAGS.fullmatch(argument) is not None and "a" in argument)
        for argument in arguments
    )


def classify(command: str, cwd: Path) -> list[Action]:
    """The publishing actions in a shell command line, each with the directory it runs in."""
    actions: list[Action] = []
    directory = cwd
    stages = False
    for segment in SEGMENT_SPLIT.split(command):
        tokens = words(segment.strip())
        while tokens and (tokens[0] in WRAPPERS or ASSIGNMENT.fullmatch(tokens[0])):
            tokens = tokens[1:]
        if not tokens:
            continue
        if tokens[0] == "cd" and len(tokens) > 1:
            directory = resolve(directory, tokens[1])
        elif tokens[0] == "git":
            where = directory
            index = 1
            while index < len(tokens) and tokens[index].startswith("-"):
                if tokens[index] == "-C" and index + 1 < len(tokens):
                    where = resolve(where, tokens[index + 1])
                    index += 2
                else:
                    index += 2 if tokens[index] in GIT_VALUE_OPTIONS else 1
            subcommand = tokens[index] if index < len(tokens) else ""
            rest = tokens[index + 1 :]
            if subcommand in {"add", "stage"}:
                stages = True
            elif subcommand == "commit":
                actions.append(Action("commit", where, stages or commit_stages_everything(rest)))
            elif subcommand == "push":
                actions.append(Action("push", where))
        elif tokens[0] == "gh" and len(tokens) > 2 and tokens[2] in POSTING.get(tokens[1], set()):
            body_files = tuple(
                resolve(directory, tokens[position + 1])
                for position, token in enumerate(tokens[:-1])
                if token in BODY_FILE_OPTIONS
            )
            actions.append(Action("text", directory, body_files=body_files))
    return actions


def run_git(directory: Path, *arguments: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(directory), *arguments],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    return done.stdout if done.returncode == 0 else None


def git_output(directory: Path, *arguments: str) -> str:
    """Git's output for something the review depends on. A failure is an error, never an empty answer."""
    output = run_git(directory, *arguments)
    if output is None:
        raise ReviewError(f"git {arguments[0]} failed, so what would be published could not be read")
    return output


def is_guarded(directory: Path, home: Path) -> bool:
    """Only the user's `~/.claude` repository, including its worktrees, is guarded."""
    common = run_git(directory, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return common is not None and Path(common.strip()).resolve() == (home / ".claude" / ".git").resolve()


def added_lines(diff: str) -> tuple[list[Line], list[str]]:
    """The added lines of a `-U0` diff as (file:line, text), and the names of the files it touches."""
    lines: list[Line] = []
    files: list[str] = []
    current = ""
    number = 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            current = raw.removeprefix("+++ ").removeprefix("b/")
            if current != "/dev/null":
                files.append(current)
        elif raw.startswith("@@"):
            hunk = HUNK.match(raw)
            number = int(hunk.group(1)) if hunk else 0
        elif raw.startswith("+"):
            lines.append((f"{current}:{number}", raw[1:]))
            number += 1
    return lines, files


def text_lines(label: str, text: str) -> list[Line]:
    return [(f"{label}:{number}", line) for number, line in enumerate(text.splitlines(), start=1)]


def read_text_file(path: Path) -> str | None:
    """The text of a file, or None for a binary one. A file that cannot be read or is too big is an error."""
    try:
        if path.stat().st_size > MAX_UNTRACKED_BYTES:
            raise ReviewError(f"{path.name} is too large to review; commit it separately by hand after checking it")
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None
    except OSError as error:
        raise ReviewError(f"{path.name} could not be read: {error}") from error


def gather_commit(action: Action) -> tuple[list[Line], list[str]]:
    base = "HEAD" if action.stages else "--cached"
    diff = git_output(action.directory, "diff", base, "-U0", "--no-color", "--no-ext-diff")
    lines, files = added_lines(diff)
    if action.stages:
        untracked = git_output(action.directory, "ls-files", "--others", "--exclude-standard")
        for name in untracked.splitlines():
            files.append(name)
            content = read_text_file(action.directory / name)
            if content is not None:
                lines.extend(text_lines(name, content))
    return lines, files


def gather_push(action: Action) -> tuple[list[Line], list[str]]:
    revisions = git_output(action.directory, "rev-list", "HEAD", "--not", "--remotes").split()
    if len(revisions) > MAX_PUSH_COMMITS:
        raise ReviewError(f"{len(revisions)} commits are not pushed yet; review and push them in smaller groups")
    lines: list[Line] = []
    files: list[str] = []
    for revision in revisions:
        message = git_output(action.directory, "show", "-s", "--format=%B", revision)
        lines.extend(text_lines(f"commit {revision[:8]} message", message))
        diff = git_output(action.directory, "show", "-U0", "--format=", "--no-color", "--no-ext-diff", revision)
        diff_lines, diff_files = added_lines(diff)
        lines.extend(diff_lines)
        files.extend(diff_files)
    return lines, files


def gather(actions: Sequence[Action], command: str) -> tuple[list[Line], list[str]]:
    lines: list[Line] = []
    files: list[str] = []
    for action in actions:
        if action.kind == "push":
            found, names = gather_push(action)
        elif action.kind == "commit":
            found, names = gather_commit(action)
            found.extend(text_lines("command", command))
        else:
            found, names = text_lines("command", command), []
            for body_file in action.body_files:
                content = read_text_file(body_file)
                if content is not None:
                    found.extend(text_lines(body_file.name, content))
        lines.extend(found)
        files.extend(names)
    return lines, files


def locate(location: str) -> tuple[str, int | None]:
    name, _, number = location.rpartition(":")
    return (name, int(number)) if number.isdigit() and name else (location, None)


def line_findings(location: str, text: str) -> list[Finding]:
    name, number = locate(location)
    found: list[Finding] = []
    for match in IPV4.finditer(text):
        octets = [int(group) for group in match.groups()]
        address = match.group(0)
        if max(octets) <= 255 and not address.startswith(IPV4_ALLOWED_PREFIXES):
            found.append(Finding(name, number, "location", "an IPv4 address"))
    for match in IPV6.finditer(text):
        if not match.group(0).lower().startswith(IPV6_DOCUMENTATION_PREFIX):
            found.append(Finding(name, number, "location", "an IPv6 address"))
    if TAILNET_NAME.search(text):
        found.append(Finding(name, number, "location", "a tailnet host name"))
    for label, pattern in SECRET_FORMATS:
        if pattern.search(text):
            found.append(Finding(name, number, "secret", f"looks like {label}"))
    for match in SECRET_ASSIGNMENT.finditer(text):
        value = match.group(1)
        is_placeholder = value.lower().startswith(PLACEHOLDER_PREFIXES) or "(" in value
        if not is_placeholder and any(c.isdigit() for c in value) and any(c.isalpha() for c in value):
            found.append(Finding(name, number, "secret", "a secret-named variable with a literal value"))
    return found


def scan_formats(lines: Sequence[Line], files: Sequence[str]) -> list[Finding]:
    found = [
        Finding(name, None, "secret", "a file that must never be committed")
        for name in files
        if SENSITIVE_FILE.search(name)
    ]
    for location, text in lines:
        found.extend(line_findings(location, text))
    return found


def chunk_lines(lines: Sequence[Line]) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for location, text in lines:
        item = f"{location}: {text[:MAX_LINE_CHARS]}"
        if current and size + len(item) + 1 > CHUNK_CHARS:
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(item)
        size += len(item) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


def findings_from(result: Mapping[str, object]) -> list[Finding]:
    verdict = result.get("verdict")
    raw = result.get("findings")
    if verdict not in {"pass", "block"} or not isinstance(raw, list):
        raise ReviewError("the verdict was not in the expected shape")
    found: list[Finding] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        line = item.get("line")
        found.append(
            Finding(
                str(item.get("file", "?")),
                line if isinstance(line, int) else None,
                str(item.get("category", "?")),
                str(item.get("why", "")),
            )
        )
    if verdict == "block" and not found:
        found.append(Finding("?", None, "review", "the reviewer blocked without giving a reason"))
    return found


def review_lines(lines: Sequence[Line], reviewer: Reviewer) -> list[Finding]:
    chunks = chunk_lines(lines)
    if len(chunks) > MAX_CHUNKS:
        raise ReviewError("the change is too large to review in one go; commit it in smaller pieces")
    found: list[Finding] = []
    for chunk in chunks:
        found.extend(findings_from(reviewer(chunk)))
    return found


def claude_reviewer(rubric_path: Path) -> Reviewer:
    """A reviewer backed by a fresh headless model run: no tools, no settings from the project, no conversation."""

    def command() -> list[str]:
        try:
            rubric = rubric_path.read_text(encoding="utf-8")
        except OSError as error:
            raise ReviewError(f"the review rubric could not be read: {error}") from error
        return [
            "claude",
            "-p",
            "--model",
            REVIEW_MODEL,
            "--tools",
            "",
            "--no-session-persistence",
            "--disable-slash-commands",
            "--setting-sources",
            "local",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(REVIEW_SCHEMA),
            "--system-prompt",
            rubric,
        ]

    def review(text: str) -> Mapping[str, object]:
        with tempfile.TemporaryDirectory() as workdir:
            try:
                done = subprocess.run(
                    command(),
                    input=f"Review these added lines:\n{text}",
                    capture_output=True,
                    text=True,
                    timeout=REVIEW_TIMEOUT_SECONDS,
                    cwd=workdir,
                    env={**os.environ, REVIEWER_ENV: "1"},
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                raise ReviewError(f"the reviewer did not run: {error}") from error
        if done.returncode != 0:
            raise ReviewError(f"the reviewer exited with {done.returncode}: {done.stderr.strip()[:200]}")
        try:
            payload = json.loads(done.stdout)
        except json.JSONDecodeError as error:
            raise ReviewError("the reviewer's output was not JSON") from error
        result = payload.get("structured_output") if isinstance(payload, dict) else None
        if not isinstance(result, dict) or payload.get("is_error"):
            raise ReviewError("the reviewer returned no verdict")
        return result

    return review


def deny(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def block_reason(findings: Sequence[Finding]) -> str:
    listed = "\n".join(finding.render() for finding in findings)
    return (
        "public-guard blocked this: the repository is public and the text below would reveal how the user's "
        f"worlds are built or what they hold.\n{listed}\n"
        "Move the detail to Personal-Vault/<World>/Architecture/ and leave a role word or a pointer "
        "(rules/sensitive-architecture.md), then run the command again. Do not reword it to slip past the check."
    )


def check(actions: Sequence[Action], command: str, reviewer: Reviewer) -> tuple[list[Finding], int]:
    """Findings for what the actions would publish, and how many lines were looked at."""
    lines, files = gather(actions, command)
    found = scan_formats(lines, files)
    if not found and lines:
        found = review_lines(lines, reviewer)
    return found, len(lines)


def decide(event: Mapping[str, object], environ: Mapping[str, str], home: Path, reviewer: Reviewer) -> dict | None:
    if environ.get(REVIEWER_ENV) or event.get("tool_name") != "Bash":
        return None
    tool_input = event.get("tool_input")
    command = str(tool_input.get("command", "")) if isinstance(tool_input, dict) else ""
    cwd = Path(str(event.get("cwd") or "."))
    actions = [action for action in classify(command, cwd) if is_guarded(action.directory, home)]
    if not actions:
        return None
    try:
        found, _ = check(actions, command, reviewer)
    except ReviewError as error:
        return deny(
            f"public-guard could not review this ({error}). Nothing was published. Tell the user, and do not try "
            "another way to commit or push."
        )
    return deny(block_reason(found)) if found else None


def register_hook(settings_path: Path, command: str) -> bool:
    """Add the hook to PreToolUse on Bash, replacing an earlier one. Return whether the file changed."""
    settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError(f"{settings_path} cannot be read as a JSON object")
    hooks = settings.get("hooks", {})
    groups = []
    for group in hooks.get("PreToolUse", []):
        kept = [hook for hook in group.get("hooks", []) if "public_guard.py" not in str(hook.get("command", ""))]
        if kept:
            groups.append({**group, "hooks": kept})
    groups.append(
        {"matcher": "Bash", "hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT_SECONDS}]}
    )
    updated = {**settings, "hooks": {**hooks, "PreToolUse": groups}}
    if updated == settings:
        return False
    settings_path.write_text(json.dumps(updated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def hook_command() -> str:
    return f'uv run --script "{Path(__file__).resolve().as_posix()}" hook'


def scan_by_hand(push: bool, stdout: TextIO, reviewer: Reviewer) -> int:
    action = Action("push", Path.cwd()) if push else Action("commit", Path.cwd(), stages=True)
    try:
        found, reviewed = check([action], "", reviewer)
    except ReviewError as error:
        print(f"public-guard could not review this: {error}", file=stdout)
        return 2
    if found:
        print(block_reason(found), file=stdout)
        return 1
    print(f"public-guard: {reviewed} added lines checked, nothing to move to the Vault.", file=stdout)
    return 0


def failure_decision(event: object, home: Path, error: Exception) -> dict | None:
    """What to do when the gate itself broke: allow only what clearly does not publish from the guarded repository."""
    try:
        if isinstance(event, dict):
            tool_input = event.get("tool_input")
            command = str(tool_input.get("command", "")) if isinstance(tool_input, dict) else ""
            cwd = Path(str(event.get("cwd") or "."))
            if not any(is_guarded(action.directory, home) for action in classify(command, cwd)):
                return None
    except Exception:  # noqa: BLE001 - if even this fails, nothing can be told about the command: refuse it
        pass
    return deny(f"public-guard failed ({error}); nothing was published. Tell the user, and do not try another way.")


def run_hook(stdin: TextIO, stdout: TextIO, environ: Mapping[str, str], home: Path, reviewer: Reviewer) -> int:
    """The hook entry point. It always ends in a decision: an unexpected error is a denial, never a crash."""
    event: object = None
    try:
        event = json.loads(stdin.read() or "{}")
        decision = decide(event, environ, home, reviewer)
    except Exception as error:  # noqa: BLE001 - a broken gate must not wave a publishing command through
        decision = failure_decision(event, home, error)
    if decision is not None:
        print(json.dumps(decision), file=stdout)
    return 0


def main(
    argv: Sequence[str],
    stdin: TextIO,
    stdout: TextIO,
    environ: Mapping[str, str] = os.environ,
    home: Path | None = None,
    reviewer: Reviewer | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("hook")
    scan = verbs.add_parser("scan")
    scan.add_argument("--push", action="store_true", help="check the commits not yet pushed")
    verbs.add_parser("register")
    options = parser.parse_args(argv)
    base = home or Path.home()
    if options.verb == "register":
        changed = register_hook(base / ".claude" / "settings.json", hook_command())
        print("registered" if changed else "already registered", file=stdout)
        return 0
    active = reviewer or claude_reviewer(RUBRIC_PATH)
    if options.verb == "scan":
        return scan_by_hand(options.push, stdout, active)
    return run_hook(stdin, stdout, environ, base, active)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin, sys.stdout))
