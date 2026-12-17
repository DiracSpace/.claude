# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""A deterministic first pass over a patch script: what it destroys, restarts, reconfigures or touches that must stay.

    scan SCRIPT [--protected TERM ...]            findings and the static verdict floor, as JSON
    write SCRIPT --verdict V --downtime TEXT [--protected TERM ...] [--notes FILE]
                                                  write `<SCRIPT>.review.md`, which the remote-env runner reads

The scan is a floor, not a ceiling. A command it has no rule for is reported as `unrecognised`, so the list never has to
cover every command: the patch-review skill reads those lines itself and weighs the whole script against the
architecture. `write` refuses a verdict below the floor (a Blocked floor cannot be written as Safe).

The review file carries `sha256:` and `verdict:` lines. The runner refuses a script whose hash differs from the
recorded one, so any edit after the review invalidates it.
"""

import argparse
import hashlib
import json
import re
import shlex
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

VERDICTS = ("Safe", "Needs attention", "Blocked")
# What a patch must never touch on a host that is reached over Tailscale SSH, whatever the descriptor lists.
DEFAULT_PROTECTED = ("tailscale", "tailscaled", "tailscale0", "sshd", "sshd_config", "ssh.service")
SEVERITY_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3}

RULES: tuple[tuple[str, str, re.Pattern[str], str], ...] = tuple(
    (category, severity, re.compile(pattern), message)
    for category, severity, pattern, message in (
        (
            "destructive",
            "high",
            r"\brm\s+(?:-\w*[rf]|--recursive|--force)",
            "removes files recursively or without asking",
        ),
        ("destructive", "high", r"\b(?:dd|shred|truncate|wipefs|mkfs(?:\.\w+)?)\b", "overwrites data in place"),
        ("destructive", "high", r"\bapt(?:-get)?\s+(?:remove|purge|autoremove|autopurge)\b", "removes packages"),
        ("destructive", "high", r"\bdpkg\s+(?:-r|-P|--remove|--purge)\b", "removes packages"),
        ("destructive", "high", r"\bpacman\s+-\w*R", "removes packages"),
        (
            "destructive",
            "high",
            r"\bdocker\s+(?:(?:system|volume|network|image|container)\s+(?:prune|rm)|rm|rmi|prune|compose\s+down)\b",
            "removes containers, images, volumes or networks",
        ),
        (
            "destructive",
            "high",
            r"\bufw\s+(?:reset|disable|delete)\b",
            "removes firewall rules or turns the firewall off",
        ),
        (
            "destructive",
            "high",
            r"\b(?:iptables|ip6tables)\s+(?:-F|--flush|-X)|\bnft\s+flush\b",
            "flushes firewall rules",
        ),
        ("destructive", "high", r"\b(?:rmmod|modprobe\s+-r)\b", "unloads a kernel module while it may be in use"),
        ("destructive", "high", r"\b(?:chmod|chown)\s+-\w*R", "changes permissions or owners recursively"),
        ("destructive", "high", r"\bsystemctl\s+(?:disable|mask)\b", "stops a service from starting at boot"),
        ("destructive", "high", r"\b(?:userdel|deluser|usermod|passwd)\b", "changes accounts"),
        ("destructive", "high", r"\bgit\s+(?:reset\s+--hard|clean\s+-\w*f)", "discards local work"),
        (
            "downtime",
            "medium",
            r"\bsystemctl\s+(?:restart|stop|kill|try-restart|reload-or-restart)\b",
            "restarts or stops a service",
        ),
        ("downtime", "medium", r"\bservice\s+\S+\s+(?:restart|stop)\b", "restarts or stops a service"),
        ("downtime", "medium", r"\bdocker\s+(?:restart|stop|kill)\b", "restarts or stops containers"),
        (
            "downtime",
            "high",
            r"\b(?:reboot|shutdown|poweroff|halt|kexec)\b|\binit\s+[06]\b",
            "reboots or halts the machine",
        ),
        ("downtime", "medium", r"\bneedrestart\b", "can restart services on its own"),
        ("network", "medium", r"\bufw\s+(?:allow|deny|limit|reject|enable|route|insert)\b", "changes firewall rules"),
        (
            "network",
            "medium",
            r"\b(?:iptables|ip6tables)\b|\bnft\s+(?:add|insert|delete|-f)\b",
            "changes firewall rules",
        ),
        (
            "network",
            "medium",
            r"\bip\s+(?:-\d\s+)?(?:link|addr|address|route|rule)\s+(?:set|add|del|delete|flush|change)\b",
            "changes network setup",
        ),
        (
            "network",
            "medium",
            r"\bsysctl\s+(?:-w|--write|-p|--system|--load)\b|\bsysctl\s+[\w.]+=",
            "changes a kernel setting at runtime",
        ),
        ("network", "medium", r"\b(?:netplan|networkctl|resolvectl)\b", "changes network setup"),
        (
            "remote-exec",
            "high",
            r"\b(?:curl|wget)\b[^|;]*\|\s*(?:sudo\s+)?(?:ba|z)?sh\b|\bbash\s+<\(\s*(?:curl|wget)|\beval\b",
            "runs code fetched or built at run time",
        ),
        (
            "system-write",
            "medium",
            r">>?\s*/(?:etc|usr|boot|lib|opt|root|var)/|\btee\s+(?:-a\s+)?/(?:etc|usr|boot|lib|opt|root|var)/",
            "writes a system file",
        ),
        (
            "system-write",
            "medium",
            r"\bsed\s+-\w*i|\binstall\s+-\w*m|\b(?:cp|mv|ln)\b[^|;]*\s/(?:etc|usr|boot|lib|opt)/",
            "changes a system file",
        ),
        ("system-write", "medium", r"\bchmod\s+(?:\S*\+s|[0-7]*[2367][0-7]{2}\b)", "sets a risky permission"),
        (
            "package-change",
            "low",
            r"\bapt(?:-get)?\s+(?:install|upgrade|dist-upgrade|full-upgrade)\b|\bpacman\s+-\w*S",
            "installs or upgrades packages",
        ),
    )
)
READ_ONLY = re.compile(
    r"^(?:sudo\s+(?:-n\s+)?)?(?:tailscale\s+(?:status|ip|ping|version|netcheck)|systemctl\s+(?:is-active|is-enabled|status|show)"
    r"|ufw\s+status|ss|grep|cat|echo|printf|journalctl|dpkg-query|apt-cache|uname)\b"
)
# Commands the rules need not flag and that are not worth reporting as unrecognised.
KNOWN = frozenset(
    (
        "echo printf set true false test [ [[ exit return local export readonly trap cd pwd cat grep egrep awk head"
        " tail wc sort uniq cut tr tee date id uname hostname mkdir touch sleep command type which source . unset"
        " shift read declare dpkg-query dpkg apt apt-get apt-cache pacman systemctl sysctl service modprobe lsmod"
        " modinfo ss ufw iptables ip6tables nft ip docker tailscale journalctl install cp mv ln chmod chown sed rm"
        " sudo if then else elif fi for do done while until case esac in function { } ! needrestart curl wget"
    ).split()
)
HEREDOC = re.compile(r"(?<!<)<<(?![<(])-?\s*(['\"]?)(\w+)\1")
QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'")
SPLIT = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")


@dataclass(frozen=True)
class Finding:
    line: int
    text: str
    category: str
    severity: str
    message: str


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def protected_patterns(terms: Sequence[str]) -> list[tuple[str, re.Pattern[str]]]:
    """A pattern per protected term. A port such as udp/41641 matches its number, but only on a line about ports."""
    patterns: list[tuple[str, re.Pattern[str]]] = []
    for term in (*DEFAULT_PROTECTED, *terms):
        port: re.Match[str] | None = re.fullmatch(r"(?:(?:tcp|udp)/)?(\d{1,5})(?:/(?:tcp|udp))?", term)
        if port:
            number: str = port.group(1)
            patterns.append(
                (
                    term,
                    re.compile(
                        rf"(?<![\d.]){number}(?![\d.])(?=.*\b(?:port|ufw|iptables|nft|tcp|udp|allow|deny|ss)\b)|\b(?:port|ufw|iptables|nft|allow|deny)\b.*(?<![\d.]){number}(?![\d.])"
                    ),
                )
            )
        else:
            patterns.append((term, re.compile(rf"(?<![\w-]){re.escape(term)}(?![\w-])", re.IGNORECASE)))
    return patterns


def logical_lines(text: str) -> tuple[list[tuple[int, str]], tuple[int, str] | None]:
    """Command lines with their number: comments, blank lines and heredoc bodies dropped, `\\` continuations joined.

    The second value is the heredoc still open at the end of the text, as (line, delimiter): the lines after it
    were never scanned.
    """
    lines: list[tuple[int, str]] = []
    heredoc: tuple[int, str] | None = None
    pending: str = ""
    start: int = 0
    for number, raw in enumerate(text.splitlines(), start=1):
        if heredoc is not None:
            if raw.strip() == heredoc[1]:
                heredoc = None
            continue
        stripped: str = raw.strip()
        if not pending and (not stripped or stripped.startswith("#")):
            continue
        if not pending:
            start = number
        if stripped.endswith("\\"):
            pending += stripped[:-1] + " "
            continue
        command: str = (pending + stripped).strip()
        pending = ""
        lines.append((start, command))
        # `(( 1 << 2 ))` is arithmetic, not a heredoc.
        marker: re.Match[str] | None = None if "((" in command else HEREDOC.search(command)
        if marker:
            heredoc = (start, marker.group(2))
    if pending:
        lines.append((start, pending.strip()))
    return lines, heredoc


def first_word(command: str) -> str:
    try:
        words: list[str] = shlex.split(command, comments=True)
    except ValueError:
        words = command.split()
    while words and (re.fullmatch(r"\w+=\S*", words[0]) or words[0] in {"sudo", "-n", "exec", "time", "nohup"}):
        words = words[1:]
    return words[0] if words else ""


def rule_text(line: str) -> str:
    """What the rules read. The quoted words of an echo or printf are only text, unless they hide a substitution."""
    if first_word(line) in {"echo", "printf"} and "$(" not in line and "`" not in line:
        return QUOTED.sub('""', line)
    return line


def is_read_only(line: str) -> bool:
    """Every command of the line only looks. `tailscale status; tailscale down` does not."""
    parts: list[str] = [part.strip() for part in SPLIT.split(line) if part.strip()]
    return bool(parts) and all(READ_ONLY.match(part) for part in parts)


def scan(text: str, protected: Sequence[str] = ()) -> list[Finding]:
    findings: list[Finding] = []
    patterns = protected_patterns(protected)
    lines, open_heredoc = logical_lines(text)
    if open_heredoc is not None:
        line_number, delimiter = open_heredoc
        findings.append(
            Finding(
                line_number,
                "<<" + delimiter,
                "unscannable",
                "high",
                f"the heredoc '{delimiter}' is never closed, so every line after it was not scanned",
            )
        )
    for number, line in lines:
        shown: str = line if len(line) <= 140 else line[:137] + "..."
        readable: str = rule_text(line)
        matched: list[Finding] = []
        for category, severity, pattern, message in RULES:
            if pattern.search(readable):
                matched.append(Finding(number, shown, category, severity, message))
        read_only: bool = is_read_only(line)
        for term, pattern in patterns:
            if pattern.search(line):
                # Looking at a protected service (`tailscale status`) is fine; anything else on it is not.
                severity = "low" if read_only and not matched else "high"
                action = "looks at" if severity == "low" else "changes or may change"
                matched.append(
                    Finding(number, shown, "protected", severity, f"{action} '{term}', which must stay as it is")
                )
        if not matched:
            word: str = first_word(line)
            if word and word not in KNOWN and not re.fullmatch(r"\w+\(\)", word) and not word.startswith(("(", "}")):
                matched.append(
                    Finding(number, shown, "unrecognised", "info", f"no rule for '{word}': read this line yourself")
                )
            for part in SPLIT.split(line)[1:]:
                part_word: str = first_word(part)
                if part_word and part_word not in KNOWN and not part_word.startswith(("(", "}")):
                    matched.append(
                        Finding(
                            number, shown, "unrecognised", "info", f"no rule for '{part_word}': read this line yourself"
                        )
                    )
        findings += matched
    return findings


def static_verdict(findings: Sequence[Finding]) -> str:
    """The lowest verdict the findings allow."""
    if any(
        (f.category == "protected" and f.severity == "high") or f.category in {"remote-exec", "unscannable"}
        for f in findings
    ):
        return "Blocked"
    if any(SEVERITY_ORDER[f.severity] >= SEVERITY_ORDER["medium"] for f in findings):
        return "Needs attention"
    return "Safe"


def report(path: Path, protected: Sequence[str]) -> dict[str, object]:
    findings: list[Finding] = scan(path.read_text(encoding="utf-8"), protected)
    return {
        "file": str(path),
        "sha256": sha256_of(path),
        "static_verdict": static_verdict(findings),
        "findings": [asdict(finding) for finding in findings],
    }


def review_text(path: Path, verdict: str, downtime: str, findings: Sequence[Finding], notes: str) -> str:
    rows: list[str] = [
        f"| {f.line} | {f.category} | {f.severity} | `{f.text.replace('|', chr(92) + '|')}` | {f.message} |"
        for f in findings
    ] or ["| | | | none | |"]
    return "\n".join(
        [
            f"# Review of {path.name}",
            "",
            f"sha256: {sha256_of(path)}",
            f"verdict: {verdict}",
            f"downtime: {downtime}",
            f"reviewed: {date.today().isoformat()}",
            "",
            "## What the scan found",
            "",
            "| Line | Category | Severity | Command | Why |",
            "| --- | --- | --- | --- | --- |",
            *rows,
            "",
            "## Assessment against the architecture",
            "",
            notes.strip() or "No notes.",
            "",
        ]
    )


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="script_review.py", description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest="verb", required=True)
    for name in ("scan", "write"):
        verb = verbs.add_parser(name)
        verb.add_argument("script")
        verb.add_argument(
            "--protected", nargs="*", default=[], help="services, ports and interfaces the descriptor protects"
        )
        if name == "write":
            verb.add_argument("--verdict", required=True, choices=VERDICTS)
            verb.add_argument("--downtime", required=True)
            verb.add_argument("--notes", help="a file holding the architecture assessment")
    options = parser.parse_args(sys.argv[1:] if arguments is None else arguments)
    path = Path(options.script)
    if not path.is_file():
        print(f"error: {path} is not a file", file=sys.stderr)
        return 2
    if options.verb == "scan":
        print(json.dumps(report(path, options.protected), indent=2))
        return 0
    findings: list[Finding] = scan(path.read_text(encoding="utf-8"), options.protected)
    floor: str = static_verdict(findings)
    if VERDICTS.index(options.verdict) < VERDICTS.index(floor):
        print(f"error: the scan allows {floor} at best, so {options.verdict} cannot be written", file=sys.stderr)
        return 1
    notes: str = Path(options.notes).read_text(encoding="utf-8") if options.notes else ""
    target: Path = path.with_name(path.name + ".review.md")
    target.write_text(review_text(path, options.verdict, options.downtime, findings, notes), encoding="utf-8")
    print(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
