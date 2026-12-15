"""Pull the checkable facts out of pasted text: exceptions, stack frames, ids, times, requests and names.

Run as: python -I extract_facts.py <file>      (or `-` to read stdin)

Prints one fact per line as `kind<TAB>value<TAB>context`, deduplicated, in the order each kind first appears. Reading
a pasted exception or a bug report is pattern matching, so a script does it for no tokens at all.

kind       what it is
exception  a type that ends in Exception or Error, with its message when the line has one
frame      a stack frame: `method<TAB>file:line`, from .NET, Python, Java, JavaScript or a bare `File.cs:57`
id         a GUID (with or without dashes), a 24-hex object id or a hex trace id, lower-cased and dashless
time       an ISO 8601 or Kibana timestamp, as written
request    an HTTP verb and path, a gRPC method path, or a URL
status     an HTTP status code the text names
name       a PascalCase name that ends in Event, Command, Query, Handler, Repository or Service
commit     a 7 to 12 character commit hash, when the text says commit, hash, sha or PR
ticket     a work item number written as AB#123, bug 123, task 123 or work item 123
"""
import re
import sys
from collections.abc import Iterator

sys.dont_write_bytecode = True  # keep the skill directory unchanged

EXCEPTION = re.compile(r"\b((?:[A-Za-z_]\w{0,79}\.){0,12}[A-Z][A-Za-z0-9_]{0,79}(?:Exception|Error))\b(?::\s*([^\r\n]{0,200}))?")
FRAME_DOTNET = re.compile(r"\bat\s+(?P<method>[^\r\n]+?)\s+in\s+(?P<file>[^\r\n]+?):line\s+(?P<line>\d+)")
FRAME_PYTHON = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<method>\S+)')
FRAME_JAVA = re.compile(r"\bat\s+(?P<method>[\w$.<>]+)\((?P<file>[\w$.-]+\.(?:java|kt|scala)):(?P<line>\d+)\)")
FRAME_JS = re.compile(r"\bat\s+(?P<method>[^\s(]+)\s+\((?P<file>[^()\s]+\.(?:js|ts|tsx|jsx|mjs)):(?P<line>\d+):\d+\)")
FRAME_BARE = re.compile(r"(?<![\w/\\.-])(?P<file>[\w.-]+\.(?:cs|py|ts|tsx|js|java|kt|go|rs|dart|rb|php)):(?:line\s+)?(?P<line>\d+)\b")
GUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
HEX = re.compile(r"(?<![0-9a-zA-Z])(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{24})(?![0-9a-zA-Z])")
ISO_TIME = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:\s?(?:Z|[+-]\d{2}:?\d{2}))?")
KIBANA_TIME = re.compile(r"\b[A-Z][a-z]{2} \d{1,2}, \d{4} @ \d{2}:\d{2}:\d{2}(?:\.\d+)?")
VERB_PATH = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(/[^\s\"'<>)]*|https?://[^\s\"'<>)]+)")
GRPC_PATH = re.compile(r"(?<![\w.])(/[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)+/[A-Za-z_]\w*)\b")
URL = re.compile(r"https?://[^\s\"'<>)]+")
STATUS = re.compile(r"\b(?:HTTP(?:/\d(?:\.\d)?)?|status(?: code)?|returned|response)\W{0,3}([1-5]\d\d)\b", re.IGNORECASE)
# Every repetition below has a fixed upper bound, so no pasted text can make a pattern backtrack for long.
NAME = re.compile(r"\b([A-Z][a-z0-9][A-Za-z0-9]{0,78}(?:Event|Command|Query|Handler|Repository|Service))\b")
COMMIT = re.compile(r"\b(?:commit|hash|sha|pr)\W{0,3}([0-9a-f]{7,12})\b", re.IGNORECASE)
TICKET = re.compile(r"(?:\bAB#|\b(?:bug|task|work item|user story)\s*#?)(\d{3,6})\b", re.IGNORECASE)


def one_line(text: str) -> str:
    return " ".join(text.split())


def facts(text: str) -> Iterator[tuple[str, str, str]]:
    for match in EXCEPTION.finditer(text):
        yield "exception", match.group(1), one_line(match.group(2) or "")
    for pattern in (FRAME_DOTNET, FRAME_PYTHON, FRAME_JAVA, FRAME_JS):
        for match in pattern.finditer(text):
            name = match["file"].replace("\\", "/").rsplit("/", 1)[-1]
            yield "frame", f"{name}:{match['line']}", one_line(match["method"])
    for match in FRAME_BARE.finditer(text):
        yield "frame", f"{match['file']}:{match['line']}", ""
    for pattern in (GUID, HEX):
        for match in pattern.finditer(text):
            yield "id", match.group(0).replace("-", "").lower(), ""
    for pattern in (ISO_TIME, KIBANA_TIME):
        for match in pattern.finditer(text):
            yield "time", one_line(match.group(0)), ""
    for match in VERB_PATH.finditer(text):
        yield "request", match.group(2), match.group(1)
    for match in GRPC_PATH.finditer(text):
        yield "request", match.group(1), "gRPC"
    for match in URL.finditer(text):
        yield "request", match.group(0).rstrip(".,;"), "URL"
    for match in STATUS.finditer(text):
        yield "status", match.group(1), ""
    for match in NAME.finditer(text):
        yield "name", match.group(1), ""
    for match in COMMIT.finditer(text):
        yield "commit", match.group(1).lower(), ""
    for match in TICKET.finditer(text):
        yield "ticket", match.group(1), ""


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # a Windows pipe defaults to cp1252
    if len(sys.argv) != 2:
        sys.exit("usage: python -I extract_facts.py <file | ->")
    source = sys.argv[1]
    if source == "-":
        text = sys.stdin.buffer.read().decode("utf-8", "replace")
    else:
        with open(source, encoding="utf-8-sig", errors="replace") as handle:
            text = handle.read()
    seen: set[tuple[str, str]] = set()
    for kind, value, context in facts(text):
        if (kind, value) in seen:
            continue
        seen.add((kind, value))
        print(f"{kind}\t{value}\t{context}")
    if not seen:
        print("# no exception, frame, id, time, request or name found", file=sys.stderr)


if __name__ == "__main__":
    main()
