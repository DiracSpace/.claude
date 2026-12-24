"""The `elasticsearch` kind: read-only ES|QL over the log streams a target lists. Initial version.

The key itself is read-only and limited to the same streams. The checks here refuse a query before it is sent, name
the reason, and keep one query from scanning the whole cluster: only `FROM` an allowed stream, only commands that read
what `FROM` returned, always a time window and always a row limit.
"""

import base64
import binascii
import datetime as dt
import fnmatch
import importlib
import re
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from model import MAX_ROWS, Environment, LogTarget, QueryError, RefusedError, UsageError, mask, mask_values
from output import MAX_ERROR_CHARS, fit, hint, redact

KIND = "elasticsearch"
DEFAULT_SINCE = "1h"
DEFAULT_CELL_CHARS = 2_000
MAX_EXPORT_ROWS = 10_000  # the cluster's own ceiling for one ES|QL query (esql.query.result_truncation_max_size)
REQUEST_TIMEOUT_SECONDS = 60
KEY_WARNING_DAYS = 14
KEY_DAYS = 90  # how long the Kibana steps ask for

STREAM_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._*-]*$")
NESTED_FROM = re.compile(r"\(\s*from\b", re.IGNORECASE)
RELATIVE_TIME = re.compile(r"^(\d{1,5})(m|h|d)$")
UNITS = {"m": "minutes", "h": "hours", "d": "days"}
# Commands that only transform the rows FROM returned. Left out on purpose: ENRICH and LOOKUP JOIN read other
# indices, COMPLETION and RERANK send rows to a model, FORK nests whole pipelines this check does not read.
ALLOWED_COMMANDS = frozenset(
    {"where", "stats", "eval", "keep", "drop", "rename", "sort", "limit", "grok", "dissect", "mv_expand"}
)
ESQL_TOKEN = re.compile(
    r"""(?P<line>//[^\n]*)"""
    r"""|(?P<block>/\*)"""
    r'''|(?P<triple>""".*?"""+)'''
    r"""|(?P<string>"(?:[^"\\\n]|\\.)*")"""
    r"""|(?P<identifier>`(?:[^`]|``)*`)""",
    re.DOTALL,
)


@dataclass(frozen=True)
class Window:
    since: dt.datetime
    until: dt.datetime

    def as_filter(self) -> dict[str, Any]:
        return {"range": {"@timestamp": {"gte": stamp(self.since), "lte": stamp(self.until)}}}


# --- the target ----------------------------------------------------------------------------------------------------


def parse_target(label: str, name: str, spec: dict[str, Any], tier: str) -> tuple[LogTarget | None, list[str]]:
    problems: list[str] = []
    unknown: set[str] = set(spec) - {"kind", "url", "streams"}
    if unknown:
        problems.append(f"{label}: unknown keys: {', '.join(sorted(unknown))}")
    url: Any = spec.get("url")
    url_problem: str | None = check_url(url, tier)
    if url_problem:
        return None, [*problems, f"{label}: {url_problem}"]
    streams: Any = spec.get("streams")
    if not isinstance(streams, list) or not streams or not all(is_stream(stream) for stream in streams):
        return None, [
            *problems,
            f"{label}: streams must list the data streams it may read, lowercase, each with a name before any '*'",
        ]
    return LogTarget(name, KIND, url, tuple(streams)), problems


def check_url(url: Any, tier: str) -> str | None:
    if not isinstance(url, str):
        return "missing url"
    try:
        parts = urlsplit(url)
        host: str | None = parts.hostname
        _ = parts.port
    except ValueError:
        return "url is not valid"
    if parts.username or parts.password or parts.query or parts.fragment:
        return "url must hold no user, password, query or fragment"
    # Plain HTTP would send the key in the clear.
    if parts.scheme != "https" and not (tier == "local" and parts.scheme == "http"):
        return "url must start with https://"
    return None if host else "url has no host"


def is_stream(value: Any) -> bool:
    return isinstance(value, str) and STREAM_PATTERN.match(value) is not None


def key_problem(key: str) -> str | None:
    """Why this is not Kibana's `Encoded` API key, which is base64 of `id:secret`. Never quotes the key."""
    try:
        decoded: str = base64.b64decode(key, validate=True).decode("ascii")
    except binascii.Error, ValueError:
        return "that is not an encoded API key; in Kibana, copy the key with the format set to Encoded"
    return None if ":" in decoded else "that is not an encoded API key; it does not hold an id and a secret"


def key_state(expires: dt.date | None, today: dt.date) -> tuple[bool, str]:
    """Whether the key is still good, and what to say about it."""
    if expires is None:
        return True, "API key with no expiry date"
    days: int = (expires - today).days
    if days < 0:
        return False, f"the API key expired on {expires}; create a new one (onboard-service)"
    if days <= KEY_WARNING_DAYS:
        return True, f"the API key expires on {expires}, in {days} days; create a new one soon"
    return True, f"the API key expires on {expires}"


# --- the gate ------------------------------------------------------------------------------------------------------


def blank_literals(query: str) -> str:
    """The query with comments, strings and quoted identifiers blanked to the same length, so a `|` or a command name
    inside them is not mistaken for code and every position still matches the original."""
    out: list[str] = []
    position: int = 0
    while (match := ESQL_TOKEN.search(query, position)) is not None:
        out.append(query[position : match.start()])
        end: int = match.end()
        if match.lastgroup == "block":
            closing: int = query.find("*/", end)
            if closing < 0 or "/*" in query[end:closing]:
                raise RefusedError("the query has a comment that never ends, or one inside another")
            end = closing + 2
        filler: str = " " if match.lastgroup in ("line", "block") else "_"
        out.append(filler * (end - match.start()))
        position = end
    out.append(query[position:])
    blanked: str = "".join(out)
    if '"' in blanked or "`" in blanked:
        raise RefusedError("the query has a quote that never closes")
    return blanked


def split_commands(query: str) -> list[tuple[str, str]]:
    """Each piped command as its original text and its blanked text."""
    blanked: str = blank_literals(query)
    commands: list[tuple[str, str]] = []
    start: int = 0
    for end in [*(match.start() for match in re.finditer(r"\|", blanked)), len(blanked)]:
        commands.append((query[start:end], blanked[start:end]))
        start = end + 1
    return commands


def sources_of(original: str, blanked: str) -> list[str]:
    # Only as a word of its own: `FROM logs-metadata,other` names two sources, and both must be checked.
    metadata: re.Match[str] | None = re.search(r"\smetadata\s", blanked, re.IGNORECASE)
    end: int = metadata.start() if metadata else len(blanked)
    # Comments are blank in `blanked` but quoted names are not, so take the text of anything that is not blank there.
    text: str = "".join(raw if shown != " " else " " for raw, shown in zip(original[:end], blanked[:end], strict=True))
    listed: str = text.strip()[len("from") :]
    return [source.strip().strip('"') for source in listed.split(",")]


def gate(environment: Environment, target: LogTarget, query: str, *, approved: bool) -> None:
    """Raises RefusedError unless the tier allows the call and the query only reads the target's streams."""
    label: str = f"{environment.world}/{environment.name}"
    if environment.tier == "production" and not approved:
        raise RefusedError(f"{label} is production: ask the user once this session, naming it, then pass --approved")
    (first_text, first_blanked), *rest = split_commands(query)
    if not re.match(r"\s*from\s", first_blanked, re.IGNORECASE):
        raise RefusedError("the query must start with FROM and a log stream")
    for source in sources_of(first_text, first_blanked):
        # A `*` in the source can only be matched by a `*` in the pattern, so a match means the source is no wider.
        if not is_stream(source) or not any(fnmatch.fnmatchcase(source, allowed) for allowed in target.streams):
            raise RefusedError(
                f"{source or 'an empty source'!r} is outside this target's log streams: {', '.join(target.streams)}"
            )
    if any(NESTED_FROM.search(blanked) for _, blanked in rest):
        raise RefusedError("a FROM inside another command is not allowed: this check reads only the first one")
    for _, blanked in rest:
        found: re.Match[str] | None = re.match(r"\s*([a-z_]+)", blanked, re.IGNORECASE)
        command: str = found.group(1).lower() if found else ""
        if command not in ALLOWED_COMMANDS:
            raise RefusedError(
                f"the command {command.upper() or '(empty)'} is not allowed; use {', '.join(sorted(ALLOWED_COMMANDS))}"
            )


# --- the window ----------------------------------------------------------------------------------------------------


def stamp(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_moment(text: str, now: dt.datetime) -> dt.datetime:
    """`30m`, `6h` or `2d` ago, or an ISO time. A time without a zone is UTC, as the logs are."""
    relative: re.Match[str] | None = RELATIVE_TIME.match(text)
    if relative:
        return now - dt.timedelta(**{UNITS[relative.group(2)]: int(relative.group(1))})
    try:
        moment: dt.datetime = dt.datetime.fromisoformat(text)
    except ValueError:
        raise UsageError(f"{text!r} is not a time: use 30m, 6h, 2d or 2026-01-31T10:00:00Z") from None
    return moment if moment.tzinfo else moment.replace(tzinfo=dt.UTC)


def parse_window(since: str | None, until: str | None, now: dt.datetime) -> Window:
    window = Window(parse_moment(since or DEFAULT_SINCE, now), parse_moment(until, now) if until else now)
    if window.since >= window.until:
        raise UsageError(f"the window is empty: it starts at {stamp(window.since)} and ends at {stamp(window.until)}")
    return window


# --- the query -----------------------------------------------------------------------------------------------------


def client_factory() -> Callable[..., Any]:
    # Imported only here, so list, check and the tests run without the client installed.
    return importlib.import_module("elasticsearch").Elasticsearch


def fetch(
    target: LogTarget, key: str, query: str, window: Window, limit: int, connect: Callable[..., Any] | None = None
) -> dict[str, Any]:
    """At most `limit` rows as dictionaries, without empty fields, and with the key and secret-named fields hidden."""
    # On its own line, so a trailing `// comment` cannot swallow it.
    limited: str = f"{query}\n| LIMIT {limit}"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            factory: Callable[..., Any] = connect or client_factory()
            with factory(target.url, api_key=key, request_timeout=REQUEST_TIMEOUT_SECONDS, max_retries=0) as client:
                body: Any = client.esql.query(
                    query=limited, format="json", filter=window.as_filter(), drop_null_columns=True
                )
    except Exception as error:  # the client's own errors: report them masked, never with the key
        raise QueryError(mask(f"{type(error).__name__}: {error}", key)[:MAX_ERROR_CHARS]) from None
    columns: list[str] = [column["name"] for column in body["columns"]]
    kept: frozenset[str] = frozenset(without_multifields(columns))
    rows: list[dict[str, Any]] = [
        {name: value for name, value in zip(columns, values, strict=True) if name in kept and value is not None}
        for values in body["values"]
    ]
    return mask_values({"rows": redact(rows), "is_partial": bool(body.get("is_partial"))}, key)


def without_multifields(columns: list[str]) -> list[str]:
    """`message.keyword` repeats `message`: drop a sub-field Elasticsearch indexed twice."""
    present: set[str] = set(columns)
    return [
        name for name in columns if not (name.endswith((".keyword", ".text")) and name.rsplit(".", 1)[0] in present)
    ]


def shorten(value: Any, limit: int) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return f"{value[:limit]}… [{len(value) - limit} more characters]"
    if isinstance(value, dict):  # METADATA _source returns the whole document
        return {name: shorten(item, limit) for name, item in value.items()}
    return [shorten(item, limit) for item in value] if isinstance(value, list) else value


def run(
    target: LogTarget,
    key: str,
    query: str,
    window: Window,
    *,
    cell_chars: int = DEFAULT_CELL_CHARS,
    connect: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    fetched: dict[str, Any] = fetch(target, key, query, window, MAX_ROWS + 1, connect)
    found: list[dict[str, Any]] = [shorten(row, cell_chars) for row in fetched["rows"]]
    rows: list[dict[str, Any]] = fit(found[:MAX_ROWS])
    result: dict[str, Any] = {
        "rows": rows,
        "row_count": len(rows),
        "truncated": len(rows) < len(found),
        "is_partial": fetched["is_partial"],
    }
    if len(rows) < min(len(found), MAX_ROWS):
        advice: str = "KEEP fewer columns, aggregate with STATS, narrow the window, or lower --cell-chars"
        result["hint"] = hint(len(rows), len(found), advice)
    return result
