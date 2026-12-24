"""Reads a Bash or PowerShell command line the way the shell would, for the hooks that judge commands."""

import re
import shlex
from pathlib import Path

# A lone `&` separates commands in bash, but not inside `2>&1` or `&>`. A backtick substitutes a
# command in bash and only escapes in PowerShell.
POSIX_SEPARATORS = re.compile(r"&&|\|\||(?<![<>&])&(?![&>])|\$\(|[;|\n()`{}]")
POWERSHELL_SEPARATORS = re.compile(r"&&|\|\||(?<![<>&])&(?![&>])|\$\(|[;|\n(){}]")
# Separators inside a literal (single quotes, an escape) are swapped for private-use characters
# while the line is split, then swapped back. `<` is hidden too, so a quoted `<<` is no here-document.
MASK = {char: chr(0xE000 + ord(char)) for char in ";&|\n(){}`$<"}
UNMASK = {ord(masked): char for char, masked in MASK.items()}
HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
CHANGE_DIRECTORY = {"cd", "set-location", "sl", "pushd", "chdir"}
WRAPPERS = {"&", "sudo", "command", "call", "env", "time", "nohup", "exec", "nice", "xargs"}
SHELL_COMMAND_FLAGS = {"-c", "-command", "/c", "/k"}
SHELLS = {"bash", "sh", "zsh", "dash", "pwsh", "powershell", "cmd"}


def separators(powershell: bool) -> re.Pattern[str]:
    return POWERSHELL_SEPARATORS if powershell else POSIX_SEPARATORS


def command_tokens(segment: str, *, powershell: bool) -> list[str]:
    """The segment's words without leading `VAR=value` assignments and wrappers such as `env` or `sudo`."""
    tokens = split_tokens(segment.translate(UNMASK), powershell=powershell)
    while tokens and (tokens[0].lower() in WRAPPERS or ASSIGNMENT.match(tokens[0])):
        tokens = tokens[1:]
    return tokens


def feeds_a_shell(line: str, *, powershell: bool) -> bool:
    return any(
        (tokens := command_tokens(segment, powershell=powershell)) and executable(tokens[0]) in SHELLS
        for segment in separators(powershell).split(line)
    )


def mask_literals(command: str, *, powershell: bool) -> str:
    """Hide what the shell runs nothing from, so splitting the command never reads data as commands.

    That is the inside of single quotes, an escaped character, a comment, a PowerShell `@'...'@`
    here-string, and the body of a here-document, which is dropped unless a shell reads it
    (`bash <<EOF`, `cat <<EOF | sh`). Quotes and `$(` substitutions are tracked as a stack, because
    `"$(cat <<'EOF' ... EOF)"` starts a command, and so a here-document, inside double quotes.
    The scan is one pass, line by line, so an apostrophe inside a body never opens a quote that
    would hide the commands after it.
    """
    escape = "`" if powershell else "\\"
    output: list[str] = []
    stack: list[str] = []  # open quotes ("'" or '"') and parentheses ("("); empty is plain command text
    lines = command.split("\n")
    index = 0
    line_start = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        in_code = not stack or stack[-1] == "("
        here_string = powershell and in_code and line.rstrip()[-2:] in {"@'", '@"'}
        if here_string:
            line = line.rstrip()[:-2]
        escaped = False
        comment = False
        for position, char in enumerate(line):
            context = stack[-1] if stack else "("
            previous = line[position - 1] if position else " "
            if comment or escaped:
                # A quote in a comment opens nothing, so it must not reach the word reader.
                output.append(" " if comment and char in "'\"" else MASK.get(char, char))
                escaped = False
            elif context == "'":
                if char == "'":
                    stack.pop()
                output.append(char if char == "'" else MASK.get(char, char))
            elif char == escape:
                escaped = True
                output.append(char)
            elif context == '"':
                if char == '"':
                    stack.pop()
                elif char == "(" and previous == "$":
                    stack.append("(")
                output.append(MASK["<"] if char == "<" else char)
            elif char == "#" and previous in " \t;&|(":
                comment = True
                output.append(MASK.get(char, char))
            else:
                if char in "'\"(":
                    stack.append(char)
                elif char == ")" and stack:
                    stack.pop()
                output.append(char)
        if escaped:  # a line continuation joins the next line
            output.append(" ")
            continue
        if stack and stack[-1] != "(":  # a newline inside quotes is part of the text
            output.append(MASK["\n"])
            continue
        if here_string:
            end = next((i for i in range(index, len(lines)) if lines[i].startswith(("'@", '"@'))), len(lines))
            index = end
            if end < len(lines):  # the command goes on after the closing mark
                lines[end] = lines[end][2:]
                output.append(" ")
                continue
        else:
            logical = "".join(output[line_start:])
            for match in [] if powershell else HEREDOC.finditer(logical):
                end = next((i for i in range(index, len(lines)) if lines[i].strip() == match[2]), len(lines))
                if feeds_a_shell(logical, powershell=False):
                    output.append("\n" + mask_literals("\n".join(lines[index:end]), powershell=False))
                index = min(end + 1, len(lines))
        output.append("\n")
        line_start = len(output)
    return "".join(output)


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
