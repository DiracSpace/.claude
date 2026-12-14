"""Rebuild one timeline from a MongoDB dump: every document that mentions a seed id, in time order.

Read-only. Reads by file extension:
  .bson               natively, memory-mapped and in parallel; MongoDB Database Tools are not needed
  .json .jsonl        a JSON array, or one JSON document per line (mongoexport, Compass)
  .csv                a collection export; a dotted column such as Headers.eventname becomes a nested field
  .txt .log, other    text with one JSON document per line, such as saved bsondump output; other lines are skipped
Run as: python -I trace_dump.py <dump-dir | file> <seed> [<seed> ...] [--hops N] [--include REGEX] [--exclude REGEX]
        [--full] [--group] [--max-rows N] [--out FILE] [--pipeline]
        python -I trace_dump.py <dump-dir | file> --summary [--burst-min N] [--include REGEX] [--exclude REGEX]
        python -I trace_dump.py <dump-dir | file> --cohort EVENT [--then EVENT] [--key FIELD[,FIELD]] [--max-rows N]

Services and export tools name the same field differently (`eventName` or `Headers.eventname`, `correlationId` or
`CorrelationId`, `occurredAt` or `SentAt`). They are matched case-insensitively, and the event name falls back to
the class name in `MessageType`. A seed that is a GUID also matches its dashless form and its binary forms.

A seed scan runs one case-insensitive search over the raw bytes of each file and decodes only the documents it hits.
--summary and --cohort decode only the few fields they need. Large inputs are read on several processes at once.

Output is capped at --max-rows lines (40) so a caller that pays per token reads little. --group prints one line per
(collection, event) with a count, the first and last time and the distinct ids. --out FILE writes every line to
files of 300 lines as well, for cheaper models to read. stderr says roughly how many tokens stdout held when it is a lot.

--pipeline   one line per correlationId: the services and events it passed through, in time order.
--summary    rows and time range per collection, the most common events, and bursts: one event raised many times
             within one minute. A burst means the record under study is one of many, not a one-off.
--cohort     every record that raised EVENT. With --then, which of them later raised THEN and which never did.
             A record is its aggregateId unless --key names payload fields to use instead, first one present wins:
             events of one user often carry different aggregate ids, so `--key userId,id` follows the user.
"""
import argparse
import collections
import csv
import datetime
import functools
import glob
import heapq
import json
import os
import re
import sys
import uuid
from collections.abc import Iterator
from typing import Any, NamedTuple

sys.dont_write_bytecode = True  # keep the skill directory unchanged: it may be read-only
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fastio  # noqa: E402  the sibling module in the skill's own scripts directory

EVENT_FIELDS = ("eventName", "eventType")
CORRELATION_FIELDS = ("correlationId",)
AGGREGATE_FIELDS = ("aggregateId", "entityId")
EVENT_TIME_FIELDS = ("occurredAt", "sentAt", "producedDateTime", "processedAt", "createdDateTime", "lastModifiedDateTime")
STATE_TIME_FIELDS = ("lastModifiedDateTime",) + EVENT_TIME_FIELDS
PAYLOAD_FIELDS = ("serializedMessage", "eventPayload")
JSON_SUFFIXES = (".json", ".jsonl", ".ndjson")
TEXT_SUFFIXES = (".txt", ".log")
DUMP_SUFFIXES = (".bson", ".csv") + JSON_SUFFIXES + TEXT_SUFFIXES
# The only top-level fields a counting pass decodes: everything `describe` and `payload_key` read.
WANTED_FIELDS = frozenset(
    name.lower().encode()
    for name in (*EVENT_FIELDS, *CORRELATION_FIELDS, *AGGREGATE_FIELDS, *STATE_TIME_FIELDS, *PAYLOAD_FIELDS, "messageType", "headers", "_id")
)
GUID = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$")
NEVER_MATCHES = "(?!)"
MAX_SEEDS = 60
CHUNK_BYTES = 24_000_000  # a larger BSON file is counted in pieces of about this size, so no one file sets the pace
DETAIL_LIMIT = 420
TOP_EVENTS = 25
TOP_BURSTS = 15
NO_TIME = "(no timestamp)"
UTC = datetime.timezone.utc


class Entry(NamedTuple):
    when: datetime.datetime | None
    collection: str
    time_key: str | None
    event: str | None
    correlation: str | None
    aggregate: str | None
    doc: dict[str, Any]


class FileStats(NamedTuple):
    """What one file contributes to --summary and --cohort. Small, so it crosses a process boundary cheaply."""

    collection: str
    rows: int
    first: datetime.datetime | None
    last: datetime.datetime | None
    events: collections.Counter
    buckets: dict[tuple[str, str], list[Any]]
    records: list[tuple[str, str, datetime.datetime]]


def unflatten(record: dict[str | None, str]) -> dict[str, Any]:
    """A CSV column `Headers.eventname` becomes `{"Headers": {"eventname": ...}}`, the shape a document has."""
    nested: dict[str, Any] = {}
    for key, value in record.items():
        if key is None:
            continue
        *parents, leaf = key.split(".")
        target = nested
        for part in parents:
            child = target.setdefault(part, {})
            if not isinstance(child, dict):
                break
            target = child
        else:
            target[leaf] = value
    return nested


def read_texts(path: str) -> Iterator[str]:
    """Yield each document of a CSV, JSON or text file as one line of JSON."""
    lowered = path.lower()
    if lowered.endswith(".csv"):
        csv.field_size_limit(sys.maxsize)
        with open(path, newline="", encoding="utf-8-sig") as handle:
            for record in csv.DictReader(handle):
                yield json.dumps(unflatten(record), ensure_ascii=False)
        return
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        text = handle.read()
    if lowered.endswith(".json") and text.lstrip().startswith("["):
        try:
            documents = json.loads(text)
        except ValueError as error:
            sys.exit(f"{path} is not valid JSON: {error}")
    else:
        documents, skipped = [], 0
        for line in text.splitlines():
            try:
                documents.append(json.loads(line))
            except ValueError:
                skipped += line.strip() != ""
        if skipped or not documents:
            print(f"# {path}: {skipped} line(s) were not JSON documents and {len(documents)} were", file=sys.stderr)
    for document in documents:
        if isinstance(document, dict):
            yield json.dumps(document, ensure_ascii=False)


def find_dump_files(path: str) -> list[str]:
    if os.path.isfile(path):
        return [path]
    found = glob.glob(os.path.join(path, "**", "*"), recursive=True)
    return sorted(p for p in found if os.path.isfile(p) and p.lower().endswith(DUMP_SUFFIXES) and not p.lower().endswith(".metadata.json"))


def collection_name(path: str) -> str:
    """`db.collection.json` and `collection.bson` both name the collection."""
    name = os.path.splitext(os.path.basename(path))[0]
    return name.split(".", 1)[1] if "." in name else name


def service_of(collection: str) -> str:
    return collection.split("-svc-")[0]


def fold(doc: dict[str, Any]) -> dict[str, Any]:
    """Lower-case the top-level names once, and surface the `Headers` entries beside them."""
    folded = {key.lower(): value for key, value in doc.items()}
    headers = folded.get("headers")
    if isinstance(headers, dict):
        for key, value in headers.items():
            folded.setdefault(key.lower(), value)
    return folded


def pick(folded: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        value = folded.get(name.lower())
        if value not in (None, ""):
            return value
    return None


def lookup(doc: dict[str, Any], names: tuple[str, ...]) -> Any:
    return pick(fold(doc), names)


def to_time(value: Any) -> datetime.datetime | None:
    if isinstance(value, datetime.datetime):
        return value
    if isinstance(value, dict) and "$date" in value:
        value = value["$date"]
    if isinstance(value, dict) and "$numberLong" in value:
        try:
            return fastio.EPOCH + datetime.timedelta(milliseconds=int(value["$numberLong"]))
        except (OverflowError, ValueError):
            return None  # a sentinel such as year 1 or 9999 is not a time worth placing
    if isinstance(value, str):
        try:
            parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def describe(collection: str, doc: dict[str, Any]) -> Entry:
    folded = fold(doc)
    event = pick(folded, EVENT_FIELDS)
    if event is None:
        message_type = pick(folded, ("messageType",))
        if isinstance(message_type, str):
            event = message_type.split(",")[0].rsplit(".", 1)[-1]
    # A state document is placed where it last changed; an event where it occurred.
    when, time_key = None, None
    for name in EVENT_TIME_FIELDS if event else STATE_TIME_FIELDS:
        when = to_time(pick(folded, (name,)))
        if when:
            time_key = name
            break
    correlation = pick(folded, CORRELATION_FIELDS)
    aggregate = pick(folded, AGGREGATE_FIELDS)
    return Entry(
        when,
        collection,
        time_key,
        str(event) if event else None,
        str(correlation) if correlation else None,
        str(aggregate) if aggregate else None,
        doc,
    )


def fmt(when: datetime.datetime | None, millis: bool = False) -> str:
    if when is None:
        return NO_TIME
    return when.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] if millis else when.strftime("%Y-%m-%d %H:%M:%S")


def shorten(value: Any, limit: int = 180) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "…"
    if isinstance(value, dict):
        return {k: shorten(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [shorten(v, limit) for v in value[:12]]
    return value


def summarize(doc: dict[str, Any], full: bool) -> Any:
    payload = lookup(doc, PAYLOAD_FIELDS)
    if isinstance(payload, str):
        try:
            body = json.loads(payload)
        except ValueError:
            body = payload
        if isinstance(body, dict):
            body = {k: v for k, v in body.items() if k not in ("id", "tenantId")}
    else:
        body = {k: v for k, v in doc.items() if k != "tenantId"}
        if not full:
            body = {k: (f"[{len(v)} items]" if isinstance(v, list) and len(v) > 2 else v) for k, v in body.items()}
    return body if full else shorten(body)


def seed_forms(seeds: frozenset[str]) -> set[str]:
    """A GUID is written with dashes in a payload and without them in a header; match both."""
    forms = set(seeds)
    for seed in seeds:
        if GUID.match(seed):
            bare = seed.replace("-", "").lower()
            forms.update((bare, f"{bare[:8]}-{bare[8:12]}-{bare[12:16]}-{bare[16:20]}-{bare[20:]}"))
    return forms


def text_pattern(seeds: frozenset[str]) -> re.Pattern[str]:
    forms = sorted(seed_forms(seeds), key=len, reverse=True)
    return re.compile("|".join(map(re.escape, forms)) if forms else NEVER_MATCHES, re.IGNORECASE)


def folded_literal(text: str) -> bytes:
    """A regex for `text` as UTF-8. Case-insensitive search folds ASCII only, so each other letter allows both cases."""
    parts = []
    for character in text:
        if character.isascii():
            parts.append(re.escape(character.encode()))
        else:
            variants = sorted({character, character.lower(), character.upper(), character.casefold()})
            parts.append(b"(?:" + b"|".join(re.escape(v.encode("utf-8")) for v in variants) + b")")
    return b"".join(parts)


def match_offsets(buf: Any, seeds: frozenset[str], low: int, high: int) -> Iterator[int]:
    """Ascending byte offsets in [low, high) where any seed occurs in a BSON file.

    The text forms are one case-insensitive search. The 16 raw bytes a GUID takes in BSON binary (standard and .NET
    legacy order) are a second, case-sensitive one: mixing them into the first makes the whole search several times slower.
    """
    text = sorted(seed_forms(seeds), key=len, reverse=True)
    binary = set()
    for seed in seeds:
        if GUID.match(seed):
            guid = uuid.UUID(seed)
            binary.update((guid.bytes, guid.bytes_le))
    searches = []
    if text:
        searches.append(re.compile(b"|".join(map(folded_literal, text)), re.IGNORECASE))
    if binary:
        searches.append(re.compile(b"|".join(map(re.escape, sorted(binary)))))
    return heapq.merge(*((match.start() for match in search.finditer(buf, low, high)) for search in searches))


def normalize_id(value: Any) -> str:
    text = str(value)
    return text.replace("-", "").lower() if GUID.match(text) else text


def payload_key(doc: dict[str, Any], key_fields: tuple[str, ...]) -> str | None:
    payload = lookup(doc, PAYLOAD_FIELDS)
    try:
        body = json.loads(payload) if isinstance(payload, str) else payload
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    value = lookup(body, key_fields)
    return normalize_id(value) if value is not None else None


def scan_file(task: tuple[str, int, int], seeds: frozenset[str]) -> list[Entry]:
    """The documents of one file (or one byte range of it) that mention a seed. BSON is searched as bytes; only hits are decoded."""
    path, low, high = task
    collection = collection_name(path)
    entries: list[Entry] = []
    try:
        if path.lower().endswith(".bson"):
            buf = fastio.open_map(path)
            for start in fastio.hit_document_starts(buf, match_offsets(buf, seeds, low, high), low):
                entries.append(describe(collection, fastio.decode_document(buf, start)))
        else:
            pattern = text_pattern(seeds)
            entries = [describe(collection, json.loads(text)) for text in read_texts(path) if pattern.search(text)]
    except fastio.CORRUPT as error:
        print(f"# {path}: {error}", file=sys.stderr)
    return entries


def read_light(task: tuple[str, int, int]) -> Iterator[dict[str, Any]]:
    """The documents in a byte range of a file, with only the fields `describe` and `payload_key` read."""
    path, low, high = task
    if path.lower().endswith(".bson"):
        buf = fastio.open_map(path)
        read = fastio.field_reader(WANTED_FIELDS)
        for start in fastio.document_starts(buf, low, high):
            yield read(buf, start)
    else:
        for text in read_texts(path):
            yield json.loads(text)


def read_tasks(files: list[str]) -> list[tuple[str, int, int]]:
    """One (path, low, high) task per file, and several for a large BSON file."""
    tasks: list[tuple[str, int, int]] = []
    for path in files:
        size = os.path.getsize(path)
        if path.lower().endswith(".bson") and size >= 2 * CHUNK_BYTES:
            tasks += [(path, low, high) for low, high in fastio.split_ranges(path, CHUNK_BYTES)]
        else:
            tasks.append((path, 0, size))
    return tasks


def stats_file(task: tuple[str, int, int], summary: bool, cohort_events: frozenset[str], key_fields: tuple[str, ...]) -> FileStats:
    path = task[0]
    collection = collection_name(path)
    rows, first, last = 0, None, None
    events: collections.Counter = collections.Counter()
    buckets: dict[tuple[str, str], list[Any]] = {}
    records: list[tuple[str, str, datetime.datetime]] = []
    try:
        for doc in read_light(task):
            entry = describe(collection, doc)
            rows += 1
            when = entry.when
            if when:
                first = when if first is None or when < first else first
                last = when if last is None or when > last else last
            if summary and entry.event:
                events[entry.event] += 1
                if when:
                    bucket = buckets.setdefault((when.strftime("%Y-%m-%d %H:%M"), entry.event), [0, set()])
                    bucket[0] += 1
                    bucket[1].add(entry.aggregate)
            if entry.event in cohort_events and when:
                record = payload_key(doc, key_fields) if key_fields else normalize_id(entry.aggregate) if entry.aggregate else None
                if record:
                    records.append((entry.event, record, when))
    except fastio.CORRUPT as error:
        print(f"# {path}: {error}", file=sys.stderr)
    return FileStats(collection, rows, first, last, events, buckets, records)


def emit(header: str, lines: list[str], limit: int, out: str | None, noun: str) -> None:
    """Print the header and the first `limit` lines. With `out`, every line also goes to that file."""
    if out:
        paths = fastio.write_rows(out, header, lines)
        print(f"# wrote {len(lines)} {noun}(s) to {', '.join(paths)}", file=sys.stderr)
    print(header)
    for line in lines[:limit]:
        print(line)
    if len(lines) > limit:
        print(f"# {len(lines) - limit} more {noun}(s) not shown. Narrow the seeds, add --group, or use --out FILE and give each file to a Haiku subagent.", file=sys.stderr)


def group_lines(entries: list[Entry], full: bool) -> list[str]:
    """One line per (collection, kind): how many, when first and last, how many distinct ids, one sample."""
    groups: dict[tuple[str, str], list[Entry]] = {}
    for entry in entries:
        groups.setdefault((entry.collection, entry.event or f"STATE@{entry.time_key or '?'}"), []).append(entry)
    lines = []
    for (collection, kind), items in groups.items():
        sample = json.dumps(summarize(items[0].doc, full), ensure_ascii=False, default=str)
        ids = len({e.aggregate or str(e.doc.get("_id")) for e in items})
        lines.append(f"{len(items)}\t{fmt(items[0].when)}\t{fmt(items[-1].when)}\t{collection}\t{kind}\t{ids}\t{sample[:DETAIL_LIMIT]}")
    return lines


def print_pipeline(entries: list[Entry], limit: int, out: str | None) -> None:
    chains: dict[str, list[tuple[datetime.datetime | None, str, str]]] = {}
    for entry in entries:
        if entry.event is None:
            continue
        chains.setdefault(entry.correlation or "-", []).append((entry.when, f"{service_of(entry.collection)}:{entry.event}", entry.collection))
    ordered = sorted(chains.items(), key=lambda item: item[1][0][0] or datetime.datetime.max.replace(tzinfo=UTC))
    lines = []
    for correlation, steps in ordered:
        collapsed: list[list[Any]] = []
        for _, label, collection in steps:
            kind = "in" if collection.endswith("inbox") else "log" if collection.endswith("logs") else "out"
            label = f"{label}({kind})"
            if collapsed and collapsed[-1][0] == label:
                collapsed[-1][1] += 1
            else:
                collapsed.append([label, 1])
        chain = " -> ".join(label + (f" x{count}" if count > 1 else "") for label, count in collapsed)
        lines.append(f"{fmt(steps[0][0])}\t{fmt(steps[-1][0])}\t{correlation}\t{chain}")
    emit("first(UTC)\tlast(UTC)\tcorrelationId\tchain", lines, limit, out, "chain")


def print_summary(stats: list[FileStats], burst_min: int) -> None:
    print("collection\trows\tfirst(UTC)\tlast(UTC)")
    merged: dict[str, list[Any]] = {}
    for stat in stats:
        slot = merged.setdefault(stat.collection, [0, None, None])
        slot[0] += stat.rows
        if stat.first and (slot[1] is None or stat.first < slot[1]):
            slot[1] = stat.first
        if stat.last and (slot[2] is None or stat.last > slot[2]):
            slot[2] = stat.last
    for collection, (rows, first, last) in sorted(merged.items()):
        print(f"{collection}\t{rows}\t{fmt(first)}\t{fmt(last)}")

    events: collections.Counter = collections.Counter()
    buckets: dict[tuple[str, str], list[Any]] = {}
    for stat in stats:
        events.update(stat.events)
        for key, (count, aggregates) in stat.buckets.items():
            bucket = buckets.setdefault(key, [0, set()])
            bucket[0] += count
            bucket[1] |= aggregates
    print("\nevent\trows")
    for name, count in events.most_common(TOP_EVENTS):
        print(f"{name}\t{count}")
    bursts = sorted(((rows, minute, event, len(aggregates)) for (minute, event), (rows, aggregates) in buckets.items() if rows >= burst_min), reverse=True)
    print(f"\nbursts: one event, one minute, at least {burst_min} rows")
    print("minute(UTC)\tevent\trows\tdistinct aggregates")
    for rows, minute, event, aggregates in bursts[:TOP_BURSTS]:
        print(f"{minute}\t{event}\t{rows}\t{aggregates}")
    if not bursts:
        print("(none)")


def print_cohort(stats: list[FileStats], event: str, then: str | None, limit: int, out: str | None) -> None:
    records = sorted((when, kind, record) for stat in stats for kind, record, when in stat.records)
    first: dict[str, datetime.datetime] = {}
    for when, kind, record in records:
        if kind == event:
            first.setdefault(record, when)
    if not first:
        sys.exit(f"no {event} rows with a record id and a time")
    print(f"cohort {event}: {len(first)} record(s), {fmt(min(first.values()))} .. {fmt(max(first.values()))} UTC")
    if not then:
        return
    later = {record for when, kind, record in records if kind == then and record in first and when > first[record]}
    print(f"{len(later)} of them have a later {then}; {len(first) - len(later)} do not")
    rows = sorted(((record in later), when, record) for record, when in first.items())
    lines = [f"{'yes' if has_later else 'no'}\t{fmt(when)}\t{record}" for has_later, when, record in sorted(rows, key=lambda row: (not row[0], row[1]))]
    emit(f"later {then}\tfirst {event}(UTC)\trecord id", lines, limit, out, "record")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # a Windows pipe defaults to cp1252
    fastio.report_output_size()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dumps", help="a directory of dump files, or one file")
    parser.add_argument("seeds", nargs="*")
    parser.add_argument("--hops", type=int, default=1, help="rounds of widening by correlationId/aggregateId (default 1)")
    parser.add_argument("--include", help="regex on the collection name")
    parser.add_argument("--exclude", help="regex on the collection name")
    parser.add_argument("--full", action="store_true", help="print whole payloads instead of shortened ones")
    parser.add_argument("--max-rows", type=int, default=40, help="lines printed to stdout (default 40)")
    parser.add_argument("--out", metavar="FILE", help="also write every line to FILE, in files of 300 lines, for cheaper models to read")
    parser.add_argument("--group", action="store_true", help="timeline: one line per collection and event, with a count")
    parser.add_argument("--pipeline", action="store_true", help="print one chain per correlationId instead of the timeline")
    parser.add_argument("--summary", action="store_true", help="print counts per collection and event, and bursts")
    parser.add_argument("--burst-min", type=int, default=20, help="rows of one event in one minute that count as a burst")
    parser.add_argument("--cohort", metavar="EVENT", help="list the records that raised EVENT")
    parser.add_argument("--then", metavar="EVENT", help="with --cohort: which of them later raised this event")
    parser.add_argument("--key", metavar="FIELD[,FIELD]", help="with --cohort: payload fields that identify the record, first present wins")
    args = parser.parse_args()
    if not (args.summary or args.cohort or args.seeds):
        parser.error("give at least one seed, or --summary, or --cohort")

    files = find_dump_files(args.dumps)
    if args.include:
        files = [f for f in files if re.search(args.include, collection_name(f))]
    if args.exclude:
        files = [f for f in files if not re.search(args.exclude, collection_name(f))]
    if not files:
        sys.exit(f"no dump files (.bson, .json, .jsonl, .csv, .txt) under {args.dumps}")
    tasks = read_tasks(files)
    weights = [high - low for _, low, high in tasks]

    if args.summary or args.cohort:
        key_fields = tuple(f.strip() for f in args.key.split(",")) if args.key else ()
        cohort_events = frozenset(e for e in (args.cohort, args.then) if e)
        stats = fastio.parallel_map(functools.partial(stats_file, summary=args.summary, cohort_events=cohort_events, key_fields=key_fields), tasks, weights)
        if args.summary:
            print_summary(stats, args.burst_min)
        if args.cohort:
            print_cohort(stats, args.cohort, args.then, args.max_rows, args.out)
        return

    seeds = frozenset(args.seeds)
    hits: dict[tuple[str, str], Entry] = {}
    for hop in range(args.hops + 1):
        found = fastio.parallel_map(functools.partial(scan_file, seeds=seeds), tasks, weights)
        hits = {(entry.collection, str(entry.doc.get("_id"))): entry for entries in found for entry in entries}
        print(f"# hop {hop}: {len(seeds)} seed(s) -> {len(hits)} document(s)", file=sys.stderr)
        if hop == args.hops:
            break
        wider = set(seeds)
        for entry in hits.values():
            if entry.event:
                wider.update(value for value in (entry.correlation, entry.aggregate) if value)
        if wider == seeds:
            break
        if len(wider) > MAX_SEEDS:
            print(f"# widening stopped: {len(wider)} seeds exceeds {MAX_SEEDS}", file=sys.stderr)
            break
        seeds = frozenset(wider)

    far_future = datetime.datetime.max.replace(tzinfo=UTC)
    rows = sorted(hits.values(), key=lambda e: (e.when or far_future, e.collection))
    print(f"seeds: {', '.join(sorted(seeds))}")
    if args.pipeline:
        print_pipeline(rows, args.max_rows, args.out)
        return
    if args.group:
        emit("count\tfirst(UTC)\tlast(UTC)\tcollection\tkind\tdistinct ids\tsample", group_lines(rows, args.full), args.max_rows, args.out, "group")
        return
    lines = []
    for entry in rows:
        kind = entry.event or f"STATE@{entry.time_key or '?'}"
        detail = json.dumps(summarize(entry.doc, args.full), ensure_ascii=False, default=str)
        if not args.full and len(detail) > DETAIL_LIMIT:
            detail = detail[:DETAIL_LIMIT] + "…"
        lines.append(f"{fmt(entry.when, millis=True)}\t{entry.collection}\t{kind}\t{entry.correlation or '-'}\t[{entry.aggregate or entry.doc.get('_id')}] {detail}")
    emit("time(UTC)\tcollection\tkind\tcorrelationId\tdetail", lines, args.max_rows, args.out, "row")

if __name__ == "__main__":
    main()
