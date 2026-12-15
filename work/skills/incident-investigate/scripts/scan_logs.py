"""Read log exports: Kibana / Elasticsearch CSV, JSON or NDJSON, and plain text logs. Read-only.

Run as:
  python -I scan_logs.py offset <file> [<file> ...]
  python -I scan_logs.py digest <file> [<file> ...] --out DIR [--utc-offset HOURS]
  python -I scan_logs.py find   <file> [<file> ...] [--utc-offset HOURS] [--grep REGEX] [--level L,L]
        [--service REGEX] [--trace ID] [--from UTC] [--to UTC] [--traces] [--full] [--group] [--max-rows N] [--out FILE]

Formats, by extension:
  .csv                  a Kibana Discover export. Columns use ECS names: @timestamp, message, log.level, ...
  .json .jsonl .ndjson  a JSON array, an Elasticsearch response (hits.hits[]._source), or one JSON object per line.
                        ECS fields, flat or nested, and Serilog compact JSON (@t, @m, @mt, @l, @x) are understood.
  anything else         plain text. A line that starts with a date and time begins a record; the lines that
                        follow it (a stack trace) belong to it. Level words such as ERR, WARN, Error are read.

Large inputs are parsed on several processes at once, one file each.

`find` prints at most --max-rows rows (40) so a caller that pays per token reads little. --group prints one line
per (service, level, message template) with a count, the first and last time and a sample trace.id: thousands of
rows become a few dozen lines. --out FILE writes every row to a file as well, in files of 300 rows, for cheaper
models to read. stderr says roughly how many tokens stdout held when it
is a lot.

A timestamp with a zone (`Z`, `+01:00`) is UTC-exact. A timestamp without one, such as Kibana's CSV, is in the
browser's zone. --utc-offset is that zone's offset in hours (-6 for UTC-6). When omitted, it is detected from the
`unix timestamp: <ms>` that Kafka consumer lines carry. It applies only to timestamps that carry no zone.
"""
import argparse
import collections
import csv
import datetime
import json
import os
import re
import statistics
import sys
from collections.abc import Iterator
from typing import Any, Callable

sys.dont_write_bytecode = True  # keep the skill directory unchanged: it may be read-only
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fastio  # noqa: E402  the sibling module in the skill's own scripts directory

Row = dict[str, Any]
JSON_SUFFIXES = (".json", ".jsonl", ".ndjson")
LEVEL_NAMES = {
    "trc": "Trace", "trace": "Trace", "vrb": "Verbose", "verbose": "Verbose", "dbg": "Debug", "debug": "Debug",
    "inf": "Information", "info": "Information", "information": "Information", "wrn": "Warning", "warn": "Warning",
    "warning": "Warning", "err": "Error", "error": "Error", "crit": "Critical", "critical": "Critical",
    "ftl": "Fatal", "fatal": "Fatal",
}
TEXT_START = re.compile(r"^\[?(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:[.,](\d+))?\s*(Z|[+-]\d{2}:?\d{2})?\]?\s*(.*)$")
TEXT_LEVEL = re.compile(r"^\[?([A-Za-z]{3,11})\]?:?\s+(.*)$")
SERILOG_ALIASES = {"@t": "@timestamp", "@l": "log.level", "@x": "error.stack_trace", "@mt": "labels.MessageTemplate", "@m": "message"}
KIBANA_TIMESTAMP = re.compile(r"^([A-Z][a-z]{2}) (\d{1,2}), (\d{4}) @ (\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?$")
MONTHS = {name: number for number, name in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), start=1)}
WARNING_AND_UP = {"warning", "error", "critical", "fatal"}
UNIX_STAMP = re.compile(r"unix timestamp: (\d{13})")
UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
LONG_HEX = re.compile(r"\b[0-9a-fA-F]{16,}\b")
QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
NUMBER = re.compile(r"\b\d+(?:\.\d+)?\b")
ERROR_GROUPS_PER_FILE = 40
TEMPLATES_PER_FILE = 250
STACK_HEAD_LINES = 4
SAMPLE_TRACES = 3
DETAIL_LIMIT = 300


def clean(value: str | None) -> str:
    value = (value or "").strip()
    return "" if value in ("-", "(empty)") else value


def one_line(value: str | None) -> str:
    return " ".join(clean(value).split())


def parse_time(text: str) -> tuple[datetime.datetime | None, bool]:
    """Return the time and whether it is already UTC. A time without a zone is the browser's local time."""
    kibana = KIBANA_TIMESTAMP.match(text)
    if kibana and kibana.group(1) in MONTHS:
        month, day, year, hour, minute, second, fraction = kibana.groups()
        try:
            return datetime.datetime(int(year), MONTHS[month], int(day), int(hour), int(minute), int(second), int((fraction or "0").ljust(6, "0"))), False
        except ValueError:
            return None, False
    try:
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None, False
    if parsed.tzinfo is None:
        return parsed, False
    return parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None), True


def flatten(value: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Nested ECS objects become dotted keys, the form a CSV export uses. Every value becomes text."""
    flat: dict[str, str] = {}
    for key, item in value.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(item, dict):
            flat.update(flatten(item, name))
        elif item is None:
            flat[name] = ""
        elif isinstance(item, str):
            flat[name] = item
        elif isinstance(item, list):
            flat[name] = json.dumps(item)
        else:
            flat[name] = str(item)
    return flat


def json_record(item: dict[str, Any]) -> dict[str, str]:
    source = item["_source"] if isinstance(item.get("_source"), dict) else item
    record = flatten(source)
    for alias, name in SERILOG_ALIASES.items():
        if alias in record:
            record.setdefault(name, record[alias])
    if "@t" in source:
        record.setdefault("log.level", "Information")
        if "@mt" in source and "@m" not in source:
            record["message"] = re.sub(r"\{(\w+)(?:[:,][^}]*)?\}", lambda m: record.get(m.group(1), m.group(0)), source["@mt"])
    if "_id" in item:
        record["_id"] = str(item["_id"])
    return record


def json_items(path: str, text: str) -> list[Any]:
    """A JSON array, an Elasticsearch response, a single object, or one object per line."""
    if not path.lower().endswith(".json") or not text.lstrip().startswith(("[", "{")):
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        # mongoexport and elasticdump write one document per line into a .json file
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(body, list):
        return body
    hits = body.get("hits")
    if isinstance(hits, dict) and isinstance(hits.get("hits"), list):
        return hits["hits"]
    return [body]


def read_json(path: str) -> Iterator[tuple[str, dict[str, str]]]:
    with open(path, encoding="utf-8-sig") as handle:
        text = handle.read()
    try:
        items = json_items(path, text)
    except ValueError as error:
        sys.exit(f"{path} is not valid JSON: {error}")
    service = os.path.splitext(os.path.basename(path))[0]
    for number, item in enumerate(items, start=1):
        if isinstance(item, dict):
            record = json_record(item)
            record.setdefault("service.name", service)
            yield record.get("_id") or f"{path}:{number}", record


def read_text(path: str) -> Iterator[tuple[str, dict[str, str]]]:
    """A line that starts with a date and time opens a record; the lines after it are its stack trace."""
    current: dict[str, str] | None = None
    service = os.path.splitext(os.path.basename(path))[0]
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        for number, line in enumerate(handle, start=1):
            line = line.rstrip("\r\n")
            start = TEXT_START.match(line)
            if start:
                if current is not None:
                    yield f"{path}:{current['_line']}", current
                date, clock, fraction, zone, rest = start.groups()
                zone = "" if not zone else "+00:00" if zone == "Z" else zone if ":" in zone else f"{zone[:3]}:{zone[3:]}"
                level = "?"
                named = TEXT_LEVEL.match(rest)
                if named and named.group(1).lower() in LEVEL_NAMES:
                    level, rest = LEVEL_NAMES[named.group(1).lower()], named.group(2)
                current = {
                    "@timestamp": f"{date}T{clock}.{((fraction or '') + '000000')[:6]}{zone}",
                    "log.level": level,
                    "message": rest,
                    "service.name": service,
                    "_line": str(number),
                }
            elif current is not None and line.strip():
                current["error.stack_trace"] = current.get("error.stack_trace", "") + line + "\n"
    if current is None:
        sys.exit(f"{path} has no line that starts with a date and time. Put pasted exceptions in the problem description instead.")
    yield f"{path}:{current['_line']}", current


def read_records(path: str) -> Iterator[tuple[str, dict[str, str]]]:
    lowered = path.lower()
    if lowered.endswith(".csv"):
        with open(path, newline="", encoding="utf-8-sig") as handle:
            for number, record in enumerate(csv.DictReader(handle), start=1):
                yield record.get("_id") or f"{path}:{number}", record
    elif lowered.endswith(JSON_SUFFIXES):
        yield from read_json(path)
    else:
        yield from read_text(path)


def template_of(row: Row) -> str:
    declared = row["template"]
    if declared:
        return declared
    text = row["message"]
    for pattern, token in ((UUID, "<id>"), (LONG_HEX, "<id>"), (QUOTED, "'<s>'"), (NUMBER, "<n>")):
        text = pattern.sub(token, text)
    return text[:200]


def parse_file(path: str) -> list[tuple[str, Row]]:
    """Parse one log file into (dedupe key, row) pairs, in file order."""
    csv.field_size_limit(sys.maxsize)
    source = os.path.basename(path)
    parsed: list[tuple[str, Row]] = []
    unreadable = 0
    example = ""
    for key, raw in read_records(path):
        local, utc_known = parse_time(clean(raw.get("@timestamp")))
        if local is None:
            unreadable += 1
            example = example or clean(raw.get("@timestamp"))
            continue
        row: Row = {
            "local": local,
            "utc_known": utc_known,
            "service": clean(raw.get("service.name")) or clean(raw.get("process.name")) or "(unknown)",
            "host": clean(raw.get("host.name")),
            "level": clean(raw.get("log.level")) or "?",
            "logger": clean(raw.get("log.logger")),
            "message": one_line(raw.get("message")),
            "template": one_line(raw.get("labels.MessageTemplate")),
            "trace": clean(raw.get("trace.id")),
            "error_type": clean(raw.get("error.type")),
            "error_message": one_line(raw.get("error.message")),
            "stack": clean(raw.get("error.stack_trace")),
            "path": clean(raw.get("url.path")),
            "endpoint": clean(raw.get("labels.EndpointName")),
            "status": clean(raw.get("http.response.status_code")),
            "user": clean(raw.get("user.name")) or clean(raw.get("labels.x-edgraph-Username")),
            "source": source,
        }
        row["template_key"] = template_of(row)
        parsed.append((key, row))
    if unreadable:
        reason = f"{unreadable} row(s) have no readable @timestamp (the first reads {example!r})"
        if not parsed:
            sys.exit(f"{path}: {reason}. Check the column name and the date format of the export.")
        print(f"# {path}: {reason} and were skipped", file=sys.stderr)
    return parsed


def load(paths: list[str]) -> list[Row]:
    """Return the deduplicated rows of every export. Exports overlap, so `_id` is the key; a later file wins."""
    rows: dict[str, Row] = {}
    for parsed in fastio.parallel_map(parse_file, paths, fastio.file_sizes(paths)):
        rows.update(parsed)
    return list(rows.values())


def apply_offset(rows: list[Row], offset_hours: float) -> None:
    """Set `utc` on every row, applying the offset only to times that carry no zone, then order by it."""
    shift = datetime.timedelta(hours=offset_hours)
    for row in rows:
        row["utc"] = row["local"] if row["utc_known"] else row["local"] - shift
    rows.sort(key=lambda r: r["utc"])


def detect_offset(rows: list[Row]) -> tuple[float | None, int]:
    """Median gap between a row's local time and the unix timestamp its message quotes, rounded to 15 minutes."""
    gaps = []
    for row in rows:
        if row["utc_known"]:
            continue
        match = UNIX_STAMP.search(row["message"])
        if match:
            produced = datetime.datetime.fromtimestamp(int(match.group(1)) / 1000, datetime.timezone.utc).replace(tzinfo=None)
            gaps.append((row["local"] - produced).total_seconds() / 3600)
    if not gaps:
        return None, 0
    return round(statistics.median(gaps) * 4) / 4, len(gaps)


def resolve_offset(args: argparse.Namespace, rows: list[Row]) -> float:
    if all(row["utc_known"] for row in rows):
        return 0.0
    if args.utc_offset is not None:
        return args.utc_offset
    found, samples = detect_offset(rows)
    if found is None:
        sys.exit("cannot detect the time-zone offset: no 'unix timestamp:' lines. Pass --utc-offset HOURS.")
    print(f"# detected --utc-offset {found:g} from {samples} Kafka line(s)", file=sys.stderr)
    return found


def stamp(moment: datetime.datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def is_warning(row: Row) -> bool:
    return row["level"].lower() in WARNING_AND_UP


def cmd_offset(args: argparse.Namespace) -> int:
    rows = load(args.files)
    if all(row["utc_known"] for row in rows):
        print("offset: 0 hours (every timestamp carries its own zone, so none needs an offset)")
        return 0
    found, samples = detect_offset(rows)
    if found is None:
        print("offset: unknown (no 'unix timestamp:' lines in the timestamps that carry no zone)")
        return 1
    print(f"offset: {found:g} hours (Kibana local = UTC{found:+g}), from {samples} Kafka line(s)")
    return 0


def cmd_digest(args: argparse.Namespace) -> int:
    rows = load(args.files)
    offset = resolve_offset(args, rows)
    apply_offset(rows, offset)
    os.makedirs(args.out, exist_ok=True)
    written = []

    def write(name: str, lines: list[str]) -> None:
        path = os.path.join(args.out, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        written.append((name, len(lines)))

    by_service = collections.defaultdict(list)
    for row in rows:
        by_service[row["service"]].append(row)

    overview = [
        f"files: {', '.join(sorted({r['source'] for r in rows}))}",
        f"rows: {len(rows)}",
        f"utc range: {stamp(rows[0]['utc'])} .. {stamp(rows[-1]['utc'])}" if rows else "utc range: (empty)",
        f"utc offset applied: {offset:g} hours",
        f"distinct trace ids: {len({r['trace'] for r in rows if r['trace']})}",
        "",
        "service / level counts:",
    ]
    for service, items in sorted(by_service.items()):
        levels = collections.Counter(r["level"] for r in items)
        hosts = sorted({r["host"] for r in items if r["host"]})
        overview.append(f"  {service}: " + ", ".join(f"{k}={v}" for k, v in sorted(levels.items())) + f"  (hosts: {', '.join(hosts[:3])})")
    first_bad = next((r for r in rows if r["level"].lower() in ("error", "critical", "fatal")), None)
    overview.append("")
    overview.append(f"first error-level row: {stamp(first_bad['utc'])} {first_bad['service']} {first_bad['template_key'][:120]}" if first_bad else "first error-level row: none")
    write("overview.txt", overview)

    groups = collections.OrderedDict()
    for row in rows:
        if not is_warning(row):
            continue
        groups.setdefault((row["service"], row["level"], row["template_key"]), []).append(row)
    blocks = []
    for (service, level, key), items in groups.items():
        sample = items[0]
        block = [f"[{service}] {level} x{len(items)}  {stamp(items[0]['utc'])} .. {stamp(items[-1]['utc'])} UTC", f"  template: {key[:DETAIL_LIMIT]}"]
        if sample["message"] != key:
            block.append(f"  example: {sample['message'][:DETAIL_LIMIT]}")
        if sample["error_type"] or sample["error_message"]:
            block.append(f"  error: {sample['error_type']}: {sample['error_message'][:DETAIL_LIMIT]}")
        if sample["stack"]:
            block.extend("  | " + line.strip()[:200] for line in sample["stack"].splitlines()[:STACK_HEAD_LINES])
        traces = list(dict.fromkeys(r["trace"] for r in items if r["trace"]))[:SAMPLE_TRACES]
        if traces:
            block.append(f"  trace.id: {', '.join(traces)}")
        blocks.append(block)
    for index in range(0, max(len(blocks), 1), ERROR_GROUPS_PER_FILE):
        chunk = blocks[index:index + ERROR_GROUPS_PER_FILE]
        write(f"errors-{index // ERROR_GROUPS_PER_FILE + 1:02d}.txt", [line for block in chunk for line in block] or ["(no warning-level or error-level rows)"])

    for service, items in sorted(by_service.items()):
        seen = collections.OrderedDict()
        for row in items:
            seen.setdefault((row["level"], row["template_key"]), []).append(row["utc"])
        lines = [f"x{len(times)}\t{level}\t{stamp(times[0])}..{stamp(times[-1])}\t{key[:DETAIL_LIMIT]}" for (level, key), times in seen.items()]
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", service)
        for index in range(0, len(lines), TEMPLATES_PER_FILE):
            write(f"templates-{safe}-{index // TEMPLATES_PER_FILE + 1:02d}.txt", lines[index:index + TEMPLATES_PER_FILE])

    print("file\tlines")
    for name, count in written:
        print(f"{os.path.join(args.out, name)}\t{count}")
    return 0


def parse_utc(text: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(text.replace("Z", ""))


def detail(row: Row, full: bool) -> str:
    text = row["message"] or row["template_key"]
    if not full:
        text = text[:DETAIL_LIMIT]
    extras = []
    if row["error_type"] or row["error_message"]:
        extras.append(f"error={row['error_type']}: {row['error_message']}"[: None if full else DETAIL_LIMIT])
    for label in ("endpoint", "path", "status", "user"):
        if row[label]:
            extras.append(f"{label}={row[label]}")
    return text + ("  | " + " ".join(extras) if extras else "")


def group_lines(rows: list[Row]) -> list[str]:
    """One line per (service, level, template), in the order each first appears: count, first and last time, a sample trace."""
    groups: dict[tuple[str, str, str], list[Row]] = {}
    for row in rows:
        groups.setdefault((row["service"], row["level"], row["template_key"]), []).append(row)
    lines = []
    for (service, level, template), items in groups.items():
        trace = next((r["trace"] for r in items if r["trace"]), "-")
        lines.append(f"{len(items)}\t{stamp(items[0]['utc'])}\t{stamp(items[-1]['utc'])}\t{service}\t{level}\t{template[:DETAIL_LIMIT]}\t{trace}")
    return lines


def cmd_find(args: argparse.Namespace) -> int:
    rows = load(args.files)
    offset = resolve_offset(args, rows)
    apply_offset(rows, offset)

    wanted_levels = {x.strip().lower() for x in args.level.split(",")} if args.level else None
    pattern = re.compile(args.grep, re.IGNORECASE) if args.grep else None
    service = re.compile(args.service, re.IGNORECASE) if args.service else None
    start = parse_utc(args.start) if args.start else None
    end = parse_utc(args.end) if args.end else None

    def matches(row: Row) -> bool:
        if wanted_levels and row["level"].lower() not in wanted_levels:
            return False
        if service and not service.search(row["service"]):
            return False
        if args.trace and not row["trace"].startswith(args.trace):
            return False
        if (start and row["utc"] < start) or (end and row["utc"] > end):
            return False
        if pattern:
            haystack = " ".join((row["message"], row["template_key"], row["error_message"], row["path"], row["endpoint"], row["logger"]))
            return bool(pattern.search(haystack))
        return True

    hits = [row for row in rows if matches(row)]
    if args.traces:
        wanted = {row["trace"] for row in hits if row["trace"]}
        matched = {id(row) for row in hits}
        hits = [row for row in rows if id(row) in matched or (row["trace"] and row["trace"] in wanted)]

    if args.group:
        header = "count\tfirst(UTC)\tlast(UTC)\tservice\tlevel\ttemplate\tsample trace.id"
        lines = group_lines(hits)
        noun = "group"
    else:
        header = "time(UTC)\tservice\tlevel\ttrace.id\tdetail"
        lines = [f"{stamp(row['utc'])}\t{row['service']}\t{row['level']}\t{row['trace'] or '-'}\t{detail(row, args.full)}" for row in hits]
        noun = "row"
    if args.out:
        paths = fastio.write_rows(args.out, header, lines)
        print(f"# wrote {len(lines)} {noun}(s) to {', '.join(paths)}", file=sys.stderr)
    print(header)
    for line in lines[: args.max_rows]:
        print(line)
    if len(lines) > args.max_rows:
        print(f"# {len(lines) - args.max_rows} more {noun}(s) not shown. Narrow the filters, add --group, or use --out FILE and give each file to a Haiku subagent.", file=sys.stderr)
    print(f"# {len(hits)} row(s) matched", file=sys.stderr)
    return 0


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # a Windows pipe defaults to cp1252
    fastio.report_output_size()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    offset = sub.add_parser("offset", help="detect the time-zone offset of timestamps that carry no zone")
    offset.add_argument("files", nargs="+", metavar="FILE")

    digest = sub.add_parser("digest", help="write overview, error and template digests for triage")
    digest.add_argument("files", nargs="+", metavar="FILE")
    digest.add_argument("--out", required=True)
    digest.add_argument("--utc-offset", type=float)

    find = sub.add_parser("find", help="print matching rows as a UTC timeline")
    find.add_argument("files", nargs="+", metavar="FILE")
    find.add_argument("--utc-offset", type=float)
    find.add_argument("--grep", help="regex over message, template, error, path, endpoint, logger")
    find.add_argument("--level", help="comma-separated levels, e.g. Warning,Error")
    find.add_argument("--service", help="regex on service.name")
    find.add_argument("--trace", help="trace.id or a prefix of it")
    find.add_argument("--from", dest="start", help="UTC, e.g. 2026-10-28T20:41")
    find.add_argument("--to", dest="end", help="UTC, e.g. 2026-10-28T20:45")
    find.add_argument("--traces", action="store_true", help="also print every row of each trace.id a match belongs to")
    find.add_argument("--full", action="store_true", help="do not shorten messages")
    find.add_argument("--group", action="store_true", help="one line per service, level and message template, with a count")
    find.add_argument("--max-rows", type=int, default=40, help="rows printed to stdout (default 40)")
    find.add_argument("--out", metavar="FILE", help="also write every row to FILE, in files of 300 rows, for cheaper models to read")

    args = parser.parse_args()
    commands: dict[str, Callable[[argparse.Namespace], int]] = {"offset": cmd_offset, "digest": cmd_digest, "find": cmd_find}
    sys.exit(commands[args.command](args))


if __name__ == "__main__":
    main()
