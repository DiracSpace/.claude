"""Fast readers shared by the investigation scripts. Imported by scan_logs.py and trace_dump.py; not run on its own.

- `parallel_map` runs one function per input file on a process pool, largest file first, and falls back to a plain
  loop when the inputs are too small for a pool to pay off.
- The BSON reader walks a memory-mapped `.bson` file by its length prefixes, so it needs no MongoDB Database Tools
  and decodes only what is asked for: whole documents for a hit, a few named fields for a counting pass.
"""
import atexit
import base64
import concurrent.futures
import datetime
import mmap
import os
import struct
import sys
import uuid
from collections.abc import Callable, Iterator, Sequence
from typing import Any, TypeVar

T = TypeVar("T")
R = TypeVar("R")

ROWS_PER_FILE = 300  # a file a cheaper model reads in one go: about 30,000 tokens
PARALLEL_MIN_BYTES = 48_000_000  # below this, starting processes costs more than it saves
MAX_WORKERS = 12
UTC = datetime.timezone.utc
EPOCH = datetime.datetime(1970, 1, 1, tzinfo=UTC)

_INT32 = struct.Struct("<i")
_INT64 = struct.Struct("<q")
_UINT32 = struct.Struct("<I")
_DOUBLE = struct.Struct("<d")
# What a reader can raise on a malformed file. Callers skip the file and report it instead of stopping.
CORRUPT = (ValueError, struct.error, IndexError)
_FIXED_SIZE = {0x01: 8, 0x06: 0, 0x07: 12, 0x08: 1, 0x09: 8, 0x0A: 0, 0x10: 4, 0x11: 8, 0x12: 8, 0x13: 16, 0x7F: 0, 0xFF: 0}
_LENGTH_PREFIXED = {0x02, 0x0D, 0x0E}


class _CountingStream:
    """Passes writes through to a stream and counts the characters."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self.characters = 0

    def write(self, text: str) -> int:
        self.characters += len(text)
        return self._stream.write(text)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def report_output_size(threshold_tokens: int = 1000) -> None:
    """On exit, say on stderr roughly how many tokens stdout held, when that is a lot.

    The run that reads this output pays for every token of it. The note tells it to stop pasting rows and to
    narrow the filters, or to write the rows to a file and give the file to a cheaper model.
    """
    counter = _CountingStream(sys.stdout)
    sys.stdout = counter

    def report() -> None:
        tokens = counter.characters // 4
        if tokens >= threshold_tokens:
            print(f"# stdout was about {tokens:,} tokens", file=sys.stderr)

    atexit.register(report)


def write_rows(path: str, header: str, lines: list[str], rows_per_file: int = ROWS_PER_FILE) -> list[str]:
    """Write rows to `path`, or to `stem-01.ext`, `stem-02.ext` and on when there are more than `rows_per_file`.

    Every file repeats the header, so each can be read on its own by a separate reader.
    """
    stem, extension = os.path.splitext(path)
    pieces = [lines[i : i + rows_per_file] for i in range(0, len(lines), rows_per_file)] or [[]]
    paths = [path] if len(pieces) == 1 else [f"{stem}-{number:02d}{extension}" for number in range(1, len(pieces) + 1)]
    for target, piece in zip(paths, pieces):
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(header + "\n" + "".join(line + "\n" for line in piece))
    return paths


def parallel_map(func: Callable[[T], R], items: Sequence[T], weights: Sequence[int]) -> list[R]:
    """Apply `func` to every item and return the results in item order. `weights` are the items' sizes in bytes."""
    if len(items) < 2 or sum(weights) < PARALLEL_MIN_BYTES:
        return [func(item) for item in items]
    order = sorted(range(len(items)), key=lambda index: -weights[index])
    workers = min(len(items), os.cpu_count() or 1, MAX_WORKERS)
    results: list[Any] = [None] * len(items)
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
        for index, result in zip(order, pool.map(func, [items[i] for i in order], chunksize=1)):
            results[index] = result
    return results


def file_sizes(paths: Sequence[str]) -> list[int]:
    return [os.path.getsize(path) for path in paths]


def open_map(path: str) -> mmap.mmap | bytes:
    """Map a file read-only. An empty file cannot be mapped, so it reads as no bytes."""
    with open(path, "rb") as handle:
        empty = os.fstat(handle.fileno()).st_size == 0
        mapped = b"" if empty else mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    return mapped


def document_starts(buf: Any, low: int = 0, high: int | None = None) -> Iterator[int]:
    """Offset of every top-level document in [low, high). Each starts with its own length, so none needs decoding."""
    position, size = low, len(buf) if high is None else min(high, len(buf))
    while position + 4 <= size:
        length = _INT32.unpack_from(buf, position)[0]
        if length < 5 or position + length > len(buf):
            raise ValueError(f"corrupt or truncated BSON at byte {position}")
        yield position
        position += length


def split_ranges(path: str, target_bytes: int) -> list[tuple[int, int]]:
    """Cut a BSON file into byte ranges of about `target_bytes` that begin and end on document boundaries."""
    buf = open_map(path)
    ranges: list[tuple[int, int]] = []
    low = 0
    for start in document_starts(buf):
        if start - low >= target_bytes:
            ranges.append((low, start))
            low = start
    ranges.append((low, len(buf)))
    return ranges


def hit_document_starts(buf: Any, offsets: Iterator[int], low: int = 0) -> list[int]:
    """Map ascending byte offsets of matches to the start of the document that holds each one. `low` is a document start."""
    starts: list[int] = []
    position, end = low, low
    for offset in offsets:
        if offset < end:
            continue
        while True:
            length = _INT32.unpack_from(buf, position)[0]
            if length < 5 or position + length > len(buf):
                raise ValueError(f"corrupt or truncated BSON at byte {position}")
            end = position + length
            if offset < end:
                break
            position = end
        starts.append(position)
        position = end
    return starts


def _cstring_end(buf: Any, position: int) -> int:
    end = buf.find(b"\x00", position)
    if end < 0:
        raise ValueError("unterminated BSON name")
    return end


def _skip(buf: Any, position: int, kind: int) -> int:
    """Position just after a value of this type, without decoding it."""
    fixed = _FIXED_SIZE.get(kind)
    if fixed is not None:
        return position + fixed
    if kind in _LENGTH_PREFIXED:
        return position + 4 + _INT32.unpack_from(buf, position)[0]
    if kind in (0x03, 0x04, 0x0F):
        return position + _INT32.unpack_from(buf, position)[0]
    if kind == 0x05:
        return position + 5 + _INT32.unpack_from(buf, position)[0]
    if kind == 0x0B:
        return _cstring_end(buf, _cstring_end(buf, position) + 1) + 1
    if kind == 0x0C:
        return position + 4 + _INT32.unpack_from(buf, position)[0] + 12
    raise ValueError(f"unknown BSON type 0x{kind:02x}")


def _date(milliseconds: int) -> dict[str, Any]:
    try:
        moment = EPOCH + datetime.timedelta(milliseconds=milliseconds)
    except OverflowError:
        return {"$date": {"$numberLong": str(milliseconds)}}
    stamp = f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}T{moment:%H:%M:%S}.{moment.microsecond // 1000:03d}Z"
    return {"$date": stamp}


def _value(buf: Any, position: int, kind: int, native: bool = False) -> tuple[Any, int]:
    """Decode one value to extended JSON, and return it with the position after it. `native` keeps dates as datetimes."""
    after = _skip(buf, position, kind)
    if kind == 0x02 or kind == 0x0D:
        return bytes(buf[position + 4 : after - 1]).decode("utf-8", "replace"), after
    if kind == 0x03:
        return dict(_pairs(buf, position, native)), after
    if kind == 0x04:
        return [value for _, value in _pairs(buf, position, native)], after
    if kind == 0x10:
        return _INT32.unpack_from(buf, position)[0], after
    if kind == 0x12:
        return _INT64.unpack_from(buf, position)[0], after
    if kind == 0x08:
        return buf[position] == 1, after
    if kind == 0x0A:
        return None, after
    if kind == 0x09:
        milliseconds = _INT64.unpack_from(buf, position)[0]
        if native:
            try:
                return EPOCH + datetime.timedelta(milliseconds=milliseconds), after
            except OverflowError:
                return None, after
        return _date(milliseconds), after
    if kind == 0x07:
        return {"$oid": bytes(buf[position:after]).hex()}, after
    if kind == 0x01:
        return _DOUBLE.unpack_from(buf, position)[0], after
    if kind == 0x05:
        subtype, data = buf[position + 4], bytes(buf[position + 5 : after])
        if subtype == 4 and len(data) == 16:
            return {"$uuid": str(uuid.UUID(bytes=data))}, after
        if subtype == 3 and len(data) == 16:
            return {"$uuid": str(uuid.UUID(bytes_le=data))}, after
        return {"$binary": base64.b64encode(data).decode("ascii"), "$type": f"{subtype:02x}"}, after
    if kind == 0x11:
        return {"$timestamp": {"t": _UINT32.unpack_from(buf, position + 4)[0], "i": _UINT32.unpack_from(buf, position)[0]}}, after
    if kind == 0x13:
        return {"$numberDecimalBytes": bytes(buf[position:after]).hex()}, after
    if kind == 0x0E:
        return {"$symbol": bytes(buf[position + 4 : after - 1]).decode("utf-8", "replace")}, after
    if kind == 0x0B:
        pattern_end = _cstring_end(buf, position)
        options_end = _cstring_end(buf, pattern_end + 1)
        return {"$regularExpression": {"pattern": bytes(buf[position:pattern_end]).decode("utf-8", "replace"), "options": bytes(buf[pattern_end + 1 : options_end]).decode("ascii", "replace")}}, after
    if kind == 0x06:
        return {"$undefined": True}, after
    if kind == 0xFF:
        return {"$minKey": 1}, after
    if kind == 0x7F:
        return {"$maxKey": 1}, after
    return {"$unsupportedBsonType": f"{kind:02x}"}, after


def _pairs(buf: Any, start: int, native: bool = False) -> Iterator[tuple[str, Any]]:
    end = start + _INT32.unpack_from(buf, start)[0] - 1
    position = start + 4
    while position < end:
        element = position
        kind = buf[position]
        name_end = buf.find(b"\x00", position + 1, end)
        if name_end < 0:
            raise ValueError(f"corrupt BSON: unterminated field name at byte {element}")
        name = buf[position + 1 : name_end].decode("utf-8", "replace")
        value, position = _value(buf, name_end + 1, kind, native)
        if position <= element or position > end:
            raise ValueError(f"corrupt BSON: field at byte {element} does not end inside its document")
        yield name, value


def decode_document(buf: Any, start: int) -> dict[str, Any]:
    """Decode the whole document at `start` to extended JSON."""
    return dict(_pairs(buf, start))


def field_reader(wanted: frozenset[bytes]) -> Callable[[Any, int], dict[str, Any]]:
    """Return a function that decodes only the top-level fields whose lower-cased name is in `wanted`.

    The rest are skipped by their sizes. Dates come back as datetimes. The decision for a field name is made once.
    """
    decisions: dict[bytes, bool] = {}
    unpack = _INT32.unpack_from
    sizes = [-1] * 256
    for kind, size in _FIXED_SIZE.items():
        sizes[kind] = size

    def read(buf: Any, start: int) -> dict[str, Any]:
        end = start + unpack(buf, start)[0] - 1
        position = start + 4
        found: dict[str, Any] = {}
        while position < end:
            element = position
            kind = buf[position]
            name_end = buf.find(b"\x00", position + 1, end)
            if name_end < 0:
                raise ValueError(f"corrupt BSON: unterminated field name at byte {element}")
            raw = buf[position + 1 : name_end]
            take = decisions.get(raw)
            if take is None:
                take = decisions[raw] = raw.lower() in wanted
            position = name_end + 1
            if take:
                found[raw.decode("utf-8", "replace")], position = _value(buf, position, kind, True)
            elif sizes[kind] >= 0:
                position += sizes[kind]
            elif kind in _LENGTH_PREFIXED:
                position += 4 + unpack(buf, position)[0]
            elif kind == 0x03 or kind == 0x04:
                position += unpack(buf, position)[0]
            else:
                position = _skip(buf, position, kind)
            if position <= element or position > end:
                raise ValueError(f"corrupt BSON: field at byte {element} does not end inside its document")
        return found

    return read
