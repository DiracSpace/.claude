# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Claude Code hook that keeps what would become public free of how the user's worlds are built.

Registered as a PreToolUse hook on the Bash and PowerShell tools. It does nothing unless the command commits, pushes or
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
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import takewhile
from pathlib import Path
from typing import TextIO

# The shell reader is shared with the package install gate.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "safe-install" / "scripts"))

from shell_command import (  # noqa: E402
    ASSIGNMENT,
    CHANGE_DIRECTORY,
    MASK,
    SHELL_COMMAND_FLAGS,
    SHELLS,
    UNMASK,
    WRAPPERS,
    executable,
    mask_literals,
)

REVIEWER_ENV = "PUBLIC_GUARD_REVIEWER"
SHELL_TOOLS = {"Bash", "PowerShell"}
HOOK_MATCHER = "Bash|PowerShell"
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
VARIABLE = re.compile(r"\$(?:env:(\w+)|\{(\w+)\}|(\w+))", re.IGNORECASE)
GIT_BASH_DRIVE = re.compile(r"^/([a-zA-Z])/")
# The program an npm `.cmd` shim starts, relative to the shim's folder.
SHIM_TARGET = re.compile(r'"%(?:~dp0|dp0%)\\?([^"%]*claude\.exe)"', re.IGNORECASE)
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

# A quoted string, a substitution, an escape or a run of plain characters; together they make up a word.
WORD_PARTS = (
    r"""\$\{\w+\}|\$\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)|"(?:ESC.|[^"ESC])*"|'[^']*'|ESC."""
    r"""|[^\s;|&(){}"'`ESC]"""
)
SEPARATORS = r"(?P<end>&&|\|\||[;|\n&(){}])"
POSIX_WORDS = re.compile(f"(?P<word>(?:{WORD_PARTS.replace('ESC', chr(92) * 2)}|`[^`]*`)+)|{SEPARATORS}")
POWERSHELL_WORDS = re.compile(f"(?P<word>(?:{WORD_PARTS.replace('ESC', '`')})+)|{SEPARATORS}")
SUBSTITUTION = re.compile(r"\$\((.*)\)|`([^`]*)`", re.DOTALL)
QUOTED = re.compile(r"""\"([^"]*)"|'([^']*)'""")
# The text of `"$(cat <<'EOF' ... )"` is written in the command, so the hook has read it.
HEREDOC_TEXT = re.compile(r"""\"?\$\(\s*cat\s+<<-?[ \t]*(?:'\w+'|"\w+"|\\\w+)\s*\)\"?""")
HERE_STRING = re.compile(r"""@(['"])[ \t]*\n(.*?)\n\1@""", re.DOTALL)
LIVE_DOLLAR = re.compile(r"(?<!`)\$")
COMMIT_FILE_CLUSTER = re.compile(r"-[A-Za-z]+F")
# Stands for a `$` the shell takes literally, while variables are expanded.
LITERAL_DOLLAR = "\ue100"
GIT_VALUE_OPTIONS = {"-c", "--git-dir", "--work-tree", "--namespace"}
POSTING = {"pr": {"create", "edit", "comment", "review"}, "issue": {"create", "edit", "comment"}}
# A here-document whose quoted delimiter keeps the shell from changing its text.
LITERAL_HEREDOC = re.compile(r"""<<-?[ \t]*(?:'\w+'|"\w+"|\\\w+)""")
SHORT_FLAGS = re.compile(r"-[A-Za-z]+")
POSIX_COMMAND_FLAG = re.compile(r"-[a-z]*c")
PUSH_DIRECTORY = {"pushd", "push-location"}
POP_DIRECTORY = {"popd", "pop-location"}
SHELL_KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!"}
# Commands that leave a body file as it was; anything else in front of one may have written it.
READS_ONLY = {"cat", "ls", "pwd", "echo", "true", "test", "[", "for", "done", "fi", "get-content", "get-childitem"}
GIT_KEEPS_FILES = {"add", "stage", "status", "diff", "log", "fetch", "commit", "push"}
# The account in `user@host:account/repo` or `scheme://host/account/repo`; a local path has none.
REMOTE_OWNER = re.compile(r"^(?:\w+://[^/]+/|(?:[\w.-]+@)?[\w.-]{2,}:)([\w.-]+)/[^/]+/?$")
# Starts the line that tells the reviewer whose repository this is; RUBRIC.md quotes it.
OWNER_HEADER = "Owner account of this repository:"
UNREADABLE_VALUE = "an option has no value written after it; write the text itself, not an expression in parentheses"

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


class UnreadableCommandError(ReviewError):
    """What the command would publish cannot be read. The author of the command can fix it."""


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
    problem: str = ""
    body_words: tuple[str, ...] = ()  # the body file paths as the command writes them


def resolve(base: Path, raw: str, environ: Mapping[str, str]) -> Path:
    """The path the shell would open. An unknown variable is an error, never a literal folder name."""
    # Windows names variables without regard to case.
    fold = str.upper if os.name == "nt" else str
    known = {fold(name): value for name, value in environ.items()}
    expanded = VARIABLE.sub(lambda match: known.get(fold(match[1] or match[2] or match[3]), match[0]), raw)
    if "$" in expanded:
        raise UnreadableCommandError(f"the path {raw} holds a variable this hook cannot see; pass a literal path")
    if os.name == "nt":
        expanded = GIT_BASH_DRIVE.sub(r"\1:/", expanded)
    path = Path(os.path.expanduser(expanded.replace(LITERAL_DOLLAR, "$")))
    return Path(os.path.normpath(path if path.is_absolute() else base / path))


def shell_commands(text: str, *, powershell: bool) -> Iterator[list[str]]:
    """The words of each command in a line whose literals are masked, with their quotes left on.

    A substitution stays part of its word, and the commands inside it are given as commands of their own.
    """
    words: list[str] = []
    for match in (POWERSHELL_WORDS if powershell else POSIX_WORDS).finditer(text):
        word = match["word"]
        if word is None:
            if words:
                yield words
            words = []
            continue
        words.append(word)
        for inner in SUBSTITUTION.finditer("" if word.startswith("'") else word):
            yield from shell_commands(inner[1] or inner[2] or "", powershell=powershell)
    if words:
        yield words


def unquote(word: str, *, powershell: bool) -> str:
    """The value the shell would pass on for a masked word."""
    text = word.translate(UNMASK)
    if powershell:
        return QUOTED.sub(lambda match: match[1] if match[1] is not None else match[2], text)
    try:
        return "".join(shlex.split(text))
    except ValueError:
        return text


def commit_stages_everything(arguments: Sequence[str]) -> bool:
    return any(
        argument == "--all" or (SHORT_FLAGS.fullmatch(argument) is not None and "a" in argument)
        for argument in arguments
    )


def option_values(words: Sequence[str], long: str, short: str) -> list[str]:
    """Every value given to an option, in each spelling: `--x v`, `--x=v`, `-x v`, `-xv` and `-x=v`.

    An option the line ends after has an empty value: what follows it is not a word the hook can read.
    """
    values: list[str] = []
    for position, word in enumerate(words):
        if word in (long, short):
            values.append(words[position + 1] if position + 1 < len(words) else "")
        elif word.startswith(f"{long}="):
            values.append(word.removeprefix(f"{long}="))
        elif word.startswith(short):
            values.append(word.removeprefix(short).removeprefix("="))
    return values


def is_filled_at_run_time(value: str, *, powershell: bool) -> bool:
    """Whether the shell puts text into a masked word that is not written in the command."""
    if HEREDOC_TEXT.fullmatch(value.translate(UNMASK)):
        return False
    if powershell:
        return "$" in value or value.startswith("@")
    return "$" in value or "`" in value


def stand_in_for_here_string(match: re.Match[str]) -> str:
    """A PowerShell here-string as one word. The command still holds its text, so only expansion matters."""
    expands = match[1] == '"' and LIVE_DOLLAR.search(match[2])
    return '"$filled"' if expands else "'here-string'"


def path_text(word: str, *, powershell: bool) -> str:
    """A masked word as a path, keeping a quoted or escaped `$` from being read as a variable."""
    path = unquote(word.replace(MASK["$"], LITERAL_DOLLAR), powershell=powershell)
    # PowerShell takes a backslash as a folder separator on every system.
    return path.replace("\\", "/") if powershell else path


def written_words(values: Sequence[str]) -> tuple[str, ...]:
    return tuple(value.translate(UNMASK) for value in values if value not in {"", "-"})


def without_paths(command: str, paths: Sequence[str]) -> str:
    """The command without its body file paths: they stay on this machine, and the files' text is reviewed."""
    for path in paths:
        command = re.sub(rf"((?:--body-file|--file|-[A-Za-z]*F)(?:=|\s*)){re.escape(path)}", r"\1<file>", command)
    return command


def skip_options(words: Sequence[str], position: int) -> int:
    """The position of the next word of a `gh` command that is not an option or an option's value."""
    while position < len(words) and words[position].startswith("-"):
        position += 2 if words[position] in {"-R", "--repo"} else 1
    return position


@dataclass
class Walk:
    """What is known while the commands of one line are read in order."""

    directory: Path
    environ: Mapping[str, str]
    powershell: bool
    pushed: list[Path] = field(default_factory=list)
    stages: bool = False
    may_change_files: bool = False
    actions: list[Action] = field(default_factory=list)

    def target(self, base: Path, word: str) -> Path:
        """The folder a word names, or `base` when it cannot be worked out: the guard keeps watching that one."""
        try:
            return resolve(base, path_text(word, powershell=self.powershell), self.environ)
        except UnreadableCommandError:
            return base

    def body_paths(self, values: Sequence[str], arguments: Sequence[str], base: Path) -> tuple[tuple[Path, ...], str]:
        """The files the text is read from, and why the text cannot be read, if it cannot."""
        paths: list[Path] = []
        problem = ""
        for value in values:
            text = path_text(value, powershell=self.powershell)
            if not text:
                problem = UNREADABLE_VALUE
            elif text == "-":
                if not LITERAL_HEREDOC.search(" ".join(arguments).translate(UNMASK)):
                    problem = "the text comes from standard input; use a quoted here-document or a file path"
            else:
                try:
                    paths.append(resolve(base, text, self.environ))
                except UnreadableCommandError as error:
                    problem = str(error)
        if paths and self.may_change_files:
            problem = "the command may change the file before it is read; write it in a separate command first"
        return tuple(paths), problem

    def change_directory(self, tool: str, words: Sequence[str]) -> None:
        if tool in POP_DIRECTORY:
            self.directory = self.pushed.pop() if self.pushed else self.directory
            return
        if tool in PUSH_DIRECTORY:
            self.pushed.append(self.directory)
        targets = [word for word in words[1:] if not word.startswith("-")]
        if targets:
            self.directory = self.target(self.directory, targets[0])

    def git(self, words: Sequence[str], tokens: Sequence[str]) -> bool:
        """Note what a `git` command publishes. Return whether it leaves the files as they are."""
        where = self.directory
        index = 1
        while index < len(tokens) and tokens[index].startswith("-"):
            if tokens[index] == "-C" and index + 1 < len(tokens):
                where = self.target(where, words[index + 1])
                index += 2
            else:
                index += 2 if tokens[index] in GIT_VALUE_OPTIONS else 1
        subcommand = tokens[index] if index < len(tokens) else ""
        if subcommand in {"add", "stage"}:
            self.stages = True
        elif subcommand == "commit":
            spelled = ["-F" if COMMIT_FILE_CLUSTER.fullmatch(word) else word for word in words[index + 1 :]]
            files, problem = self.body_paths(option_values(spelled, "--file", "-F"), words, where)
            everything = self.stages or commit_stages_everything(tokens[index + 1 :])
            paths = written_words(option_values(spelled, "--file", "-F"))
            self.actions.append(Action("commit", where, everything, files, problem, paths))
        elif subcommand == "push":
            self.actions.append(Action("push", where))
        return subcommand in GIT_KEEPS_FILES

    def gh(self, words: Sequence[str], tokens: Sequence[str]) -> bool:
        """Note what a `gh` command posts. Return whether it is one that posts."""
        noun = skip_options(tokens, 1)
        verb = skip_options(tokens, noun + 1)
        if verb >= len(tokens) or tokens[verb] not in POSTING.get(tokens[noun], set()):
            return False
        arguments = words[noun + 1 :]
        body_files = option_values(arguments, "--body-file", "-F")
        written = option_values(arguments, "--title", "-t") + option_values(arguments, "--body", "-b")
        files, problem = self.body_paths(body_files, arguments, self.directory)
        if "" in written:
            problem = UNREADABLE_VALUE
        elif any(is_filled_at_run_time(value, powershell=self.powershell) for value in written):
            problem = "the title or body is filled in at run time; write it literally or pass it with --body-file"
        paths = written_words(body_files)
        self.actions.append(Action("text", self.directory, body_files=files, problem=problem, body_words=paths))
        return True

    def other_shell(self, tool: str, tokens: Sequence[str]) -> None:
        """Read the command line handed to another shell, as in `bash -c "..."`."""
        for position, token in enumerate(tokens[1:-1], start=1):
            if token.lower() in SHELL_COMMAND_FLAGS or POSIX_COMMAND_FLAG.fullmatch(token):
                takes_the_rest = tool in {"cmd", "pwsh", "powershell"}
                inner = " ".join(tokens[position + 1 :]) if takes_the_rest else tokens[position + 1]
                powershell = tool in {"pwsh", "powershell"}
                self.actions.extend(classify(inner, self.directory, self.environ, powershell=powershell))
                return

    def read(self, words: list[str]) -> None:
        assigned = False
        while words and (words[0].lower() in WRAPPERS | SHELL_KEYWORDS or ASSIGNMENT.match(words[0])):
            assigned = assigned or bool(ASSIGNMENT.match(words[0]))
            words = words[1:]
        words = list(takewhile(lambda word: not word.startswith("#"), words))
        if not words:
            # An assignment on its own changes what a later path means.
            self.may_change_files = self.may_change_files or assigned
            return
        tokens = [unquote(word, powershell=self.powershell) for word in words]
        tool = executable(tokens[0])
        keeps_files = tool in READS_ONLY
        if tool in CHANGE_DIRECTORY | PUSH_DIRECTORY | POP_DIRECTORY:
            self.change_directory(tool, words)
            keeps_files = True
        elif tool == "git":
            keeps_files = self.git(words, tokens)
        elif tool == "gh":
            keeps_files = self.gh(words, tokens)
        elif tool in SHELLS:
            self.other_shell(tool, tokens)
        redirects = any(
            ">" in word and not word.startswith(('"', "'")) and not word.endswith("/dev/null") for word in words
        )
        self.may_change_files = self.may_change_files or redirects or not keeps_files


def classify(
    command: str, cwd: Path, environ: Mapping[str, str] = os.environ, *, powershell: bool = False
) -> list[Action]:
    """The publishing actions in a shell command line, each with the directory it runs in."""
    continuation = "`" if powershell else "\\"
    joined = command.replace("\r\n", "\n").replace(f"{continuation}\n", " ")
    if powershell:
        joined = HERE_STRING.sub(stand_in_for_here_string, joined)
    walk = Walk(cwd, environ, powershell)
    for words in shell_commands(mask_literals(joined, powershell=powershell), powershell=powershell):
        walk.read(words)
    return walk.actions


def run_git(directory: Path, *arguments: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(directory), *arguments],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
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
    if not path.exists():
        raise UnreadableCommandError(f"{path} does not exist; give the path of the file as it is now")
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
    lines.extend(body_lines(action))
    return lines, files


def body_lines(action: Action) -> list[Line]:
    """The text of the files a command publishes from."""
    return [
        line
        for body_file in action.body_files
        if (content := read_text_file(body_file)) is not None
        for line in text_lines(body_file.name, content)
    ]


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
        if action.problem:
            raise UnreadableCommandError(action.problem)
        published = without_paths(command, action.body_words)
        if action.kind == "push":
            found, names = gather_push(action)
        elif action.kind == "commit":
            found, names = gather_commit(action)
            found.extend(text_lines("command", published))
        else:
            found, names = [*text_lines("command", published), *body_lines(action)], []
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


def origin_owners(directories: Sequence[Path]) -> list[str]:
    """The accounts that own the `origin` remotes. Other remotes may belong to anyone, so they do not count."""
    owners: set[str] = set()
    for directory in directories:
        url = run_git(directory, "config", "--get", "remote.origin.url")
        match = REMOTE_OWNER.match(url.strip()) if url else None
        if match:
            owners.add(match[1])
    return sorted(owners)


def review_lines(lines: Sequence[Line], reviewer: Reviewer, owners: Sequence[str]) -> list[Finding]:
    chunks = chunk_lines(lines)
    if len(chunks) > MAX_CHUNKS:
        raise ReviewError("the change is too large to review in one go; commit it in smaller pieces")
    header = f"{OWNER_HEADER} {', '.join(owners)}\n" if owners else ""
    found: list[Finding] = []
    for chunk in chunks:
        found.extend(findings_from(reviewer(header + chunk)))
    return found


def reviewer_unavailable(why: str) -> ReviewError:
    return ReviewError(
        f"the reviewer did not run: {why}. Check by hand in your own terminal: "
        f'uv run --script "{Path(__file__).resolve().as_posix()}" scan'
    )


def find_claude() -> str:
    """The program to start. A `.cmd` shim is not it: cmd.exe would mangle a multi-line argument."""
    # Windows otherwise looks in the current folder first, where a project could plant its own `claude`.
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")
    found = shutil.which("claude")
    if found is None:
        searched = os.environ.get("PATH", "")
        raise reviewer_unavailable(f"no `claude` program in this hook's PATH ({searched})")
    shim = Path(found)
    if shim.suffix.lower() not in {".cmd", ".bat"}:
        return found
    target = SHIM_TARGET.search(shim.read_text(encoding="utf-8", errors="replace"))
    if target is None:
        raise reviewer_unavailable(f"the shim {shim} does not name a claude.exe")
    return str(shim.parent / target.group(1))


def claude_reviewer(rubric_path: Path) -> Reviewer:
    """A reviewer backed by a fresh headless model run: no tools, no settings from the project, no conversation."""

    def command() -> list[str]:
        try:
            rubric = rubric_path.read_text(encoding="utf-8")
        except OSError as error:
            raise ReviewError(f"the review rubric could not be read: {error}") from error
        return [
            find_claude(),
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
            arguments = command()
            try:
                done = subprocess.run(
                    arguments,
                    input=f"Review these added lines:\n{text}",
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=REVIEW_TIMEOUT_SECONDS,
                    cwd=workdir,
                    env={**os.environ, REVIEWER_ENV: "1"},
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                raise reviewer_unavailable(f"{arguments[0]}: {error}") from error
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
        found = review_lines(lines, reviewer, origin_owners([action.directory for action in actions]))
    return found, len(lines)


def decide(event: Mapping[str, object], environ: Mapping[str, str], home: Path, reviewer: Reviewer) -> dict | None:
    if environ.get(REVIEWER_ENV) or event.get("tool_name") not in SHELL_TOOLS:
        return None
    tool_input = event.get("tool_input")
    command = str(tool_input.get("command", "")) if isinstance(tool_input, dict) else ""
    cwd = Path(str(event.get("cwd") or "."))
    variables = {"HOME": str(home), **environ}
    powershell = event.get("tool_name") == "PowerShell"
    actions = [
        action
        for action in classify(command, cwd, variables, powershell=powershell)
        if is_guarded(action.directory, home)
    ]
    if not actions:
        return None
    try:
        found, _ = check(actions, command, reviewer)
    except UnreadableCommandError as error:
        return deny(
            f"public-guard cannot read what this would publish: {error}. Nothing was published; fix the "
            "command and run it again. Do not reword the text to slip past the check."
        )
    except ReviewError as error:
        return deny(
            f"public-guard could not review this ({error}). Nothing was published. Tell the user, and do not try "
            "another way to commit or push."
        )
    return deny(block_reason(found)) if found else None


def register_hook(settings_path: Path, command: str) -> bool:
    """Add the hook to PreToolUse on both shell tools, replacing an earlier one. Return whether the file changed."""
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
        {"matcher": HOOK_MATCHER, "hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT_SECONDS}]}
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
            actions = classify(command, cwd, powershell=event.get("tool_name") == "PowerShell")
            if not any(is_guarded(action.directory, home) for action in actions):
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
    # The hook's JSON is UTF-8 whatever the console's code page is.
    for stream in (sys.stdin, sys.stdout):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:], sys.stdin, sys.stdout))
