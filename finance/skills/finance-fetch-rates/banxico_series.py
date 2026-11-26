# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Fetch the latest value of Banco de México economic series from the SIE API.

Each series is one request to `/series/{id}/datos/oportuno`, which returns its latest
value. The API needs a token, sent in the `Bmx-Token` header. The token comes from the
`SIE_API_TOKEN` environment variable, or from the file given by `--token-file`. It is
never printed.

Series are named by alias or by SIE id:

    FIX      SF43718   USD/MXN exchange rate, FIX
    CETES28  SF60633   28-day CETES rate
    TIIE28   SF60648   28-day TIIE rate

An alias also states a word its series title must contain. A title that lacks it is
reported as a warning, because third-party sources disagree on some ids.

Cache. A value that was fetched recently is served from the cache file, with no request,
so the API is not queried for a number that has not changed. How long a value stays fresh
depends on how often Banxico publishes it: FIX and TIIE28 are published once per business
day (12 hours), CETES28 once per weekly auction (24 hours), any other id 12 hours.
`--max-age-hours` overrides all of them and `--refresh` ignores the cache. When a refresh
fails or is not allowed, the last cached value is served and marked `stale`.

Query limits. Banxico limits the "oportuna" queries this script sends to 80 requests per
minute and 40,000 per day, and blocks the token when a limit is exceeded. The source is
https://www.banxico.org.mx/SieAPIRest/service/v1/doc/limiteConsultas. A ledger file keeps
the time of every request, so the limits hold across runs. The script stays at half of
each limit, refuses a run that would pass it, and sends nothing while the service has the
token blocked. A value served from the cache is not a request and does not count. The day
is the calendar day in Mexico City.

Output JSON, on stdout and, with `--output`, in a file. Banxico asks that its data carry
its name and web address, so `source` and `source_url` are part of the output.

    {
      "source": "Banco de México, Sistema de Información Económica (SIE)",
      "source_url": "https://www.banxico.org.mx/SieAPIRest/service/v1/",
      "fetched_at": "2026-10-05T12:00:00Z",
      "series": [
        {"id": "SF43718", "alias": "FIX", "title": "...", "date": "2026-10-02", "value": 18.5,
         "queried_at": "2026-10-05T09:00:00Z", "cached": true, "stale": false}
      ],
      "errors": [],
      "warnings": []
    }

`fetched_at` is the time of this run. `queried_at` is when Banxico was last asked for that
series.

Exit codes: 0 every series served, 1 some series failed, 2 bad arguments or no usable
token, 3 the service refused or was unreachable for every series, 4 the request budget
would be exceeded, so nothing was sent. With exit 1, 3 or 4 a stale cached value is still
served, and the error says why it was not refreshed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

BASE_URL = "https://www.banxico.org.mx/SieAPIRest/service/v1"
SOURCE = "Banco de México, Sistema de Información Económica (SIE)"
SOURCE_URL = "https://www.banxico.org.mx/SieAPIRest/service/v1/"
TOKEN_ENV = "SIE_API_TOKEN"
TIMEOUT_SECONDS = 20

# Official limits for "oportuna" queries, from the limiteConsultas page.
OFFICIAL_PER_MINUTE = 80
OFFICIAL_PER_DAY = 40_000
SAFETY_FRACTION = 0.5
MINUTE_BUDGET = int(OFFICIAL_PER_MINUTE * SAFETY_FRACTION)
DAY_BUDGET = int(OFFICIAL_PER_DAY * SAFETY_FRACTION)
MINUTE = timedelta(minutes=1)
# Mexico abolished daylight saving time in 2022, so Mexico City is a fixed UTC-6.
MEXICO_CITY = timezone(timedelta(hours=-6))
LEDGER_KEEP = timedelta(days=2)

DEFAULT_TTL = timedelta(hours=12)
ALIAS_TTL = {"FIX": timedelta(hours=12), "CETES28": timedelta(hours=24), "TIIE28": timedelta(hours=12)}

ALIASES: dict[str, tuple[str, tuple[str, ...]]] = {
    "FIX": ("SF43718", ("fix", "dólar", "dolar")),
    "CETES28": ("SF60633", ("cetes",)),
    "TIIE28": ("SF60648", ("tiie",)),
}
DEFAULT_SERIES = tuple(ALIASES)

TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9]{64}$")
SERIES_ID_PATTERN = re.compile(r"^[A-Za-z]{2}\d{1,6}$")

Opener = Callable[..., Any]


class TokenError(ValueError):
    pass


class ServiceError(RuntimeError):
    def __init__(self, message: str, *, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path: Path | None) -> Any:
    if path is None or not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


@dataclass
class Ledger:
    """The time of every request, so the query limits hold across runs."""

    path: Path | None = None
    requests: list[datetime] = field(default_factory=list)
    blocked_until: datetime | None = None

    @classmethod
    def load(cls, path: Path | None, now: datetime) -> Ledger:
        ledger = cls(path=path)
        data = read_json(path)
        if not isinstance(data, dict):
            return ledger
        try:
            stamps = [datetime.fromisoformat(item) for item in data.get("requests", [])]
            blocked = data.get("blocked_until")
            ledger.blocked_until = datetime.fromisoformat(blocked) if blocked else None
        except ValueError, TypeError:
            return cls(path=path)
        ledger.requests = [item for item in stamps if now - item < LEDGER_KEEP]
        return ledger

    def refusal(self, now: datetime, count: int) -> str | None:
        """Explain why `count` more requests must not be sent now, or return None."""
        if self.blocked_until and now < self.blocked_until:
            return f"the service has the token blocked until {self.blocked_until.isoformat()}"
        in_minute = sum(1 for item in self.requests if now - item < MINUTE)
        if in_minute + count > MINUTE_BUDGET:
            return f"{in_minute} requests in the last minute and {count} more would pass the budget of {MINUTE_BUDGET}"
        today = now.astimezone(MEXICO_CITY).date()
        in_day = sum(1 for item in self.requests if item.astimezone(MEXICO_CITY).date() == today)
        if in_day + count > DAY_BUDGET:
            return f"{in_day} requests today and {count} more would pass the budget of {DAY_BUDGET}"
        return None

    def record(self, now: datetime) -> None:
        self.requests.append(now)

    def block(self, until: datetime) -> None:
        self.blocked_until = until

    def save(self) -> None:
        if self.path is None:
            return
        write_json(
            self.path,
            {
                "requests": [item.isoformat() for item in self.requests],
                "blocked_until": self.blocked_until.isoformat() if self.blocked_until else None,
            },
        )


@dataclass
class Cache:
    """The last value of each series, so a number that has not changed is not queried again."""

    path: Path | None = None
    entries: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None) -> Cache:
        data = read_json(path)
        if not isinstance(data, dict):
            return cls(path=path)
        entries: dict[str, dict] = {}
        for series_id, entry in data.items():
            try:
                datetime.fromisoformat(entry["queried_at"])
                float(entry["value"])
                entry["date"], entry["title"]
            except KeyError, TypeError, ValueError:
                continue
            entries[series_id] = entry
        return cls(path=path, entries=entries)

    def get(self, series_id: str) -> dict | None:
        return self.entries.get(series_id)

    def fresh(self, series_id: str, now: datetime, ttl: timedelta) -> dict | None:
        entry = self.get(series_id)
        if entry is None:
            return None
        age = now - datetime.fromisoformat(entry["queried_at"])
        return entry if timedelta(0) <= age < ttl else None

    def put(self, series_id: str, latest: dict, now: datetime) -> None:
        self.entries[series_id] = {
            "title": latest["title"],
            "date": latest["date"],
            "value": latest["value"],
            "queried_at": stamp(now),
        }

    def save(self) -> None:
        if self.path is not None:
            write_json(self.path, self.entries)


def load_token(token_file: Path | None, environment: Mapping[str, str] | None = None) -> str:
    environment = os.environ if environment is None else environment
    raw = environment.get(TOKEN_ENV, "").strip()
    if not raw and token_file is not None and token_file.is_file():
        raw = token_file.read_text(encoding="utf-8").strip()
    if not raw:
        raise TokenError(f"no token: set {TOKEN_ENV} or save the token in the token file")
    if not TOKEN_PATTERN.fullmatch(raw):
        raise TokenError("the token is not 64 letters and digits")
    return raw


def resolve_series(name: str) -> tuple[str, str | None, tuple[str, ...]]:
    """Return the SIE id, the alias if one was used, and the words the title must contain."""
    key = name.strip().upper()
    if key in ALIASES:
        series_id, words = ALIASES[key]
        return series_id, key, words
    if SERIES_ID_PATTERN.fullmatch(name.strip()):
        return name.strip().upper(), None, ()
    raise ValueError(f"not an alias or a series id: {name!r}")


def explain_http_error(error: urllib.error.HTTPError) -> ServiceError:
    if error.code in (401, 403):
        return ServiceError("the token was rejected")
    if error.code == 400:
        wait: int | None = None
        try:
            body = json.loads(error.read().decode("utf-8"))
            if isinstance(body, dict) and isinstance(body.get("secondsToReset"), int):
                wait = body["secondsToReset"]
        except ValueError, OSError:
            pass
        detail = f"; try again in {wait} seconds" if wait is not None else ""
        return ServiceError(f"the request was refused (query limit reached or token blocked){detail}", retry_after=wait)
    return ServiceError(f"the service answered HTTP {error.code}")


def fetch_latest(series_id: str, token: str, opener: Opener = urllib.request.urlopen) -> dict:
    request = urllib.request.Request(
        f"{BASE_URL}/series/{series_id}/datos/oportuno",
        headers={"Accept": "application/json", "Bmx-Token": token},
    )
    try:
        with opener(request, timeout=TIMEOUT_SECONDS) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise explain_http_error(error) from None
    except urllib.error.URLError, TimeoutError, OSError:
        raise ServiceError("the service could not be reached") from None
    except ValueError:
        raise ServiceError("the service answered with something that is not JSON") from None

    try:
        series = body["bmx"]["series"][0]
        latest = series["datos"][-1]
        raw_value = str(latest["dato"]).replace(",", "").strip()
        value = float(raw_value)
        date = datetime.strptime(latest["fecha"], "%d/%m/%Y").date().isoformat()
    except KeyError, IndexError, TypeError, ValueError:
        raise ServiceError("the series has no usable latest value") from None
    title = " ".join(str(series.get("titulo", "")).split())
    return {"id": series_id, "title": title, "date": date, "value": value}


def served(series_id: str, alias: str | None, entry: dict, *, cached: bool, stale: bool) -> dict:
    return {
        "id": series_id,
        "alias": alias,
        "title": entry["title"],
        "date": entry["date"],
        "value": float(entry["value"]),
        "queried_at": entry["queried_at"],
        "cached": cached,
        "stale": stale,
    }


def ttl_for(alias: str | None, override: timedelta | None) -> timedelta:
    if override is not None:
        return override
    return ALIAS_TTL.get(alias or "", DEFAULT_TTL)


def collect(
    names: list[str],
    token: str,
    opener: Opener = urllib.request.urlopen,
    now: datetime | None = None,
    ledger: Ledger | None = None,
    cache: Cache | None = None,
    max_age: timedelta | None = None,
    refresh: bool = False,
) -> tuple[dict, int]:
    moment = now or datetime.now(UTC)
    ledger = ledger if ledger is not None else Ledger()
    cache = cache if cache is not None else Cache()
    result: dict = {
        "source": SOURCE,
        "source_url": SOURCE_URL,
        "fetched_at": stamp(moment),
        "series": [],
        "errors": [],
        "warnings": [],
    }

    plan = []
    for name in names:
        series_id, alias, words = resolve_series(name)
        fresh = None if refresh else cache.fresh(series_id, moment, ttl_for(alias, max_age))
        plan.append((series_id, alias, words, fresh))
    to_fetch = [item for item in plan if item[3] is None]

    reason = ledger.refusal(moment, len(to_fetch)) if to_fetch else None
    if reason:
        result["errors"].append(f"nothing was sent: {reason}")
        for series_id, alias, _, fresh in plan:
            entry = fresh or cache.get(series_id)
            if entry:
                result["series"].append(served(series_id, alias, entry, cached=True, stale=fresh is None))
        return result, 4

    for series_id, alias, words, fresh in plan:
        if fresh is not None:
            result["series"].append(served(series_id, alias, fresh, cached=True, stale=False))
            continue
        ledger.record(moment)
        try:
            latest = fetch_latest(series_id, token, opener)
        except ServiceError as error:
            result["errors"].append(f"{series_id}: {error}")
            if error.retry_after is not None:
                ledger.block(moment + timedelta(seconds=error.retry_after))
            old = cache.get(series_id)
            if old:
                result["series"].append(served(series_id, alias, old, cached=True, stale=True))
            continue
        if words and not any(word in latest["title"].lower() for word in words):
            result["warnings"].append(f"{series_id} is titled {latest['title']!r}, which does not look like {alias}")
        cache.put(series_id, latest, moment)
        result["series"].append(served(series_id, alias, cache.entries[series_id], cached=False, stale=False))
    ledger.save()
    cache.save()

    if not result["errors"]:
        return result, 0
    return result, 3 if not any(not item["stale"] for item in result["series"]) else 1


def default_store() -> Path:
    return Path.home() / ".finance"


def default_token_file() -> Path:
    return default_store() / ".credentials" / "banxico.token"


def default_usage_file() -> Path:
    return default_store() / ".cache" / "banxico-usage.json"


def default_cache_file() -> Path:
    return default_store() / ".cache" / "banxico-series.json"


def positive_hours(text: str) -> timedelta:
    hours = float(text)
    if not hours > 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return timedelta(hours=hours)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--series",
        action="append",
        help=f"alias ({', '.join(ALIASES)}) or SIE id, repeatable; default: all aliases",
    )
    parser.add_argument("--token-file", type=Path, default=default_token_file(), help="file holding the token")
    parser.add_argument(
        "--usage-file", type=Path, default=default_usage_file(), help="ledger of requests, for the query limits"
    )
    parser.add_argument("--cache-file", type=Path, default=default_cache_file(), help="cache of the latest values")
    parser.add_argument(
        "--max-age-hours", type=positive_hours, help="how long a cached value stays fresh; default: per series"
    )
    parser.add_argument("--refresh", action="store_true", help="ignore the cache and ask Banxico again")
    parser.add_argument("--output", type=Path, help="also write the result to this file")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, opener: Opener = urllib.request.urlopen) -> int:
    args = parse_args(argv)
    names = args.series or list(DEFAULT_SERIES)
    try:
        for name in names:
            resolve_series(name)
        token = load_token(args.token_file)
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    now = datetime.now(UTC)
    result, code = collect(
        names,
        token,
        opener,
        now,
        Ledger.load(args.usage_file, now),
        Cache.load(args.cache_file),
        args.max_age_hours,
        args.refresh,
    )
    rendered = json.dumps(result, indent=2, ensure_ascii=False)
    print(rendered)
    if args.output and result["series"]:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
