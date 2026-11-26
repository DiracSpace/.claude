# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Collect public context on world events: news coverage and aircraft that broadcast their position.

A context tool, never a trading signal. It reports what public sources show and how much,
and leaves judgment to the reader.

News. For each `--query`, one request to the GDELT DOC 2.0 API in article-list mode, for
English-language articles in the `--timespan`. The output has the article count (the API
returns at most 250, so a count of 250 means "at least 250"), the number of outlets, the
top outlets and source countries, and the most relevant headlines. The API's relevance
ranking is used because sorting by date put articles that only mention the term first. GDELT asks for at most one
request every 5 seconds, so the script waits between requests and keeps each answer for an
hour. A request GDELT refuses is retried twice, after 10 and 15 seconds. GDELT's timeline
modes answered "too many requests" in testing, so the script does not use them.

Aircraft. One request to adsb.lol's military-aircraft list gives every military-flagged
aircraft that is broadcasting its position and is received by volunteer ground stations.
Each `--region` is a rough box, counted from that one list, and reported by aircraft type
only. Positions and callsigns are not printed. Each fresh list is added to a history file,
and a region's count is compared with the median of earlier snapshots once there are five.
Public data misses many military flights: aircraft can switch their transponder off or be
out of range, so a low count is not evidence of calm, and a high one is not evidence of a
build-up. adsb.lol allows 500 requests a day without a key, and the list is kept 15 minutes.

Sources. GDELT Project, https://www.gdeltproject.org/ (cite it). adsb.lol, open data under
the ODbL 1.0, https://www.adsb.lol/.

Output JSON, on stdout and, with `--output`, in a file:

    {
      "generated_at": "2026-11-26T20:00:00Z",
      "news": {"source": "GDELT Project", "source_url": "https://www.gdeltproject.org/",
               "queries": [{"query": "...", "timespan": "1d", "count": 87, "capped": false,
                            "outlets": 40, "top_outlets": [["example.com", 5]],
                            "top_source_countries": [["United States", 30]],
                            "articles": [{"title": "...", "url": "...", "domain": "...",
                                          "seen": "20261126T190000Z"}],
                            "cached": false}],
               "errors": []},
      "aircraft": {"source": "adsb.lol", "license": "ODbL 1.0", "coverage_note": "...",
                   "military_visible_worldwide": 67, "rate_limit_remaining": 499,
                   "regions": [{"region": "persian-gulf", "count": 3, "types": {"KC135": 2},
                                "baseline_median": 2.0, "baseline_snapshots": 9,
                                "versus_baseline": "within"}],
                   "errors": []}
    }

Exit codes: 0 done, 1 some source failed, 2 bad arguments.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_SOURCE_URL = "https://www.gdeltproject.org/"
ADSB_MIL_URL = "https://api.adsb.lol/v2/mil"
ADSB_SOURCE_URL = "https://www.adsb.lol/"
USER_AGENT = "personal-finance-research-script"
TIMEOUT_SECONDS = 25

GDELT_GAP_SECONDS = 5.5
GDELT_RETRY_WAITS = (10, 15)
GDELT_MAX_RECORDS = 250
NEWS_TTL = timedelta(hours=1)
MAX_QUERIES = 8
MAX_QUERY_LENGTH = 100
TIMESPANS = ("6h", "12h", "1d", "3d", "7d", "14d")

AIRCRAFT_TTL = timedelta(minutes=15)
HISTORY_KEEP = timedelta(days=60)
HISTORY_MAX = 400
BASELINE_WINDOW = timedelta(days=30)
BASELINE_MIN_SNAPSHOTS = 5
COVERAGE_NOTE = (
    "Only military aircraft that broadcast their position and are received by volunteer stations appear. "
    "Many military flights do not. A low count is not evidence of calm and a high count is not evidence of a build-up."
)

# Rough boxes: (south, west, north, east) in degrees. They are approximations for counting, not borders.
REGIONS: dict[str, tuple[float, float, float, float]] = {
    "persian-gulf": (23.0, 47.0, 31.0, 60.0),
    "red-sea": (12.0, 32.0, 28.0, 44.0),
    "eastern-mediterranean": (30.0, 25.0, 38.0, 37.0),
    "black-sea": (40.0, 27.0, 47.0, 42.0),
    "baltic": (53.0, 9.0, 60.0, 30.0),
    "caribbean": (8.0, -90.0, 23.0, -60.0),
    "venezuela": (0.5, -73.5, 12.5, -59.5),
    "greenland": (59.0, -73.0, 84.0, -11.0),
    "taiwan-strait": (21.0, 117.0, 27.0, 123.0),
    "south-china-sea": (5.0, 105.0, 23.0, 121.0),
    "korean-peninsula": (33.0, 124.0, 43.0, 131.0),
}

Opener = Callable[..., Any]
Sleeper = Callable[[float], None]


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


# Same two helpers as banxico_series.py: each script stays alone so `uv run --script` runs it anywhere.
def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


class FetchError(RuntimeError):
    pass


def http_get(url: str, opener: Opener) -> tuple[dict[str, str], str]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with opener(request, timeout=TIMEOUT_SECONDS) as response:
            headers = {key.lower(): value for key, value in response.headers.items()}
            return headers, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        if error.code == 429:
            raise FetchError("the service asked to slow down (HTTP 429)") from None
        raise FetchError(f"the service answered HTTP {error.code}") from None
    except urllib.error.URLError, TimeoutError, OSError:
        raise FetchError("the service could not be reached") from None


# ---- news ----


def validate_query(query: str) -> str:
    cleaned = " ".join(query.split())
    if not cleaned or len(cleaned) > MAX_QUERY_LENGTH or any(ord(char) < 32 for char in query):
        raise ValueError(f"a query must be 1 to {MAX_QUERY_LENGTH} characters of plain text: {query!r}")
    return cleaned


def top_pairs(counter: Counter, limit: int = 5) -> list[list]:
    return [[name, number] for name, number in counter.most_common(limit)]


def summarize_articles(query: str, timespan: str, articles: list[dict], limit: int) -> dict:
    count = len(articles)
    return {
        "query": query,
        "timespan": timespan,
        "count": count,
        "capped": count >= GDELT_MAX_RECORDS,
        "outlets": len({item.get("domain", "") for item in articles}),
        "top_outlets": top_pairs(Counter(item.get("domain", "") for item in articles)),
        "top_source_countries": top_pairs(Counter(item.get("sourcecountry", "") for item in articles)),
        "articles": [
            {
                "title": " ".join(str(item.get("title", "")).split()),
                "url": item.get("url", ""),
                "domain": item.get("domain", ""),
                "seen": item.get("seendate", ""),
            }
            for item in articles[:limit]
        ],
    }


def fetch_news(query: str, timespan: str, limit: int, opener: Opener, sleep: Sleeper) -> dict:
    parameters = urllib.parse.urlencode(
        {
            "query": f"{query} sourcelang:english",
            "mode": "artlist",
            "format": "json",
            "timespan": timespan,
            "maxrecords": GDELT_MAX_RECORDS,
            "sort": "HybridRel",
        }
    )
    waits = list(GDELT_RETRY_WAITS)
    while True:
        try:
            _, body = http_get(f"{GDELT_URL}?{parameters}", opener)
        except FetchError as error:
            if waits and "slow down" in str(error):
                sleep(waits.pop(0))
                continue
            raise
        try:
            articles = json.loads(body).get("articles", [])
        except ValueError, AttributeError:
            raise FetchError("GDELT answered with something that is not JSON") from None
        return summarize_articles(query, timespan, articles, limit)


def collect_news(
    queries: list[str],
    timespan: str,
    limit: int,
    cache_path: Path | None,
    now: datetime,
    opener: Opener,
    sleep: Sleeper,
    refresh: bool,
) -> dict:
    cache = read_json(cache_path) if cache_path and cache_path.is_file() else None
    cache = cache if isinstance(cache, dict) else {}
    result: dict = {"source": "GDELT Project", "source_url": GDELT_SOURCE_URL, "queries": [], "errors": []}
    waited = False
    for query in queries:
        key = f"{query}|{timespan}"
        entry = cache.get(key)
        if not refresh and isinstance(entry, dict):
            try:
                if timedelta(0) <= now - datetime.fromisoformat(entry["fetched_at"]) < NEWS_TTL:
                    result["queries"].append(
                        {**entry["result"], "articles": entry["result"]["articles"][:limit], "cached": True}
                    )
                    continue
            except KeyError, TypeError, ValueError:
                pass
        if waited:
            sleep(GDELT_GAP_SECONDS)
        waited = True
        try:
            fetched = fetch_news(query, timespan, limit, opener, sleep)
        except FetchError as error:
            result["errors"].append(f"{query}: {error}")
            continue
        cache[key] = {"fetched_at": stamp(now), "result": fetched}
        result["queries"].append({**fetched, "cached": False})
    if cache_path:
        try:
            write_json(cache_path, cache)
        except OSError:
            result["errors"].append("the news cache could not be saved")
    return result


# ---- aircraft ----


def inside(box: tuple[float, float, float, float], latitude: float, longitude: float) -> bool:
    south, west, north, east = box
    return south <= latitude <= north and west <= longitude <= east


def count_regions(aircraft: list[dict]) -> dict[str, Counter]:
    counts: dict[str, Counter] = {name: Counter() for name in REGIONS}
    for item in aircraft:
        latitude, longitude = item.get("lat"), item.get("lon")
        if not isinstance(latitude, int | float) or not isinstance(longitude, int | float):
            continue
        for name, box in REGIONS.items():
            if inside(box, latitude, longitude):
                counts[name][str(item.get("t") or "unknown")] += 1
    return counts


def versus_baseline(count: int, baseline: float | None) -> str:
    if baseline is None:
        return "no baseline"
    if count >= max(baseline * 1.5, baseline + 3):
        return "above"
    if baseline >= 3 and count <= baseline * 0.5:
        return "below"
    return "within"


def baseline_for(history: list[dict], region: str, now: datetime) -> tuple[float | None, int]:
    values = []
    for snapshot in history:
        try:
            if timedelta(0) <= now - datetime.fromisoformat(snapshot["at"]) <= BASELINE_WINDOW:
                values.append(snapshot["regions"][region])
        except KeyError, TypeError, ValueError:
            continue
    if len(values) < BASELINE_MIN_SNAPSHOTS:
        return None, len(values)
    return float(statistics.median(values)), len(values)


def load_history(path: Path | None, now: datetime) -> list[dict]:
    data = read_json(path) if path and path.is_file() else None
    if not isinstance(data, list):
        return []
    kept = []
    for snapshot in data:
        try:
            if now - datetime.fromisoformat(snapshot["at"]) < HISTORY_KEEP:
                kept.append(snapshot)
        except KeyError, TypeError, ValueError:
            continue
    return kept[-HISTORY_MAX:]


def fetch_aircraft(opener: Opener) -> tuple[list[dict], str | None]:
    headers, body = http_get(ADSB_MIL_URL, opener)
    try:
        listed = json.loads(body).get("ac", [])
    except ValueError, AttributeError:
        raise FetchError("adsb.lol answered with something that is not JSON") from None
    kept = [{key: item.get(key) for key in ("t", "lat", "lon")} for item in listed if isinstance(item, dict)]
    return kept, headers.get("x-ratelimit-remaining")


def collect_aircraft(
    regions: list[str],
    cache_path: Path | None,
    history_path: Path | None,
    now: datetime,
    opener: Opener,
    refresh: bool,
) -> dict:
    result: dict = {
        "source": "adsb.lol",
        "license": "ODbL 1.0",
        "source_url": ADSB_SOURCE_URL,
        "coverage_note": COVERAGE_NOTE,
        "regions": [],
        "errors": [],
    }
    cached = read_json(cache_path) if cache_path and cache_path.is_file() else None
    aircraft: list[dict] | None = None
    remaining: str | None = None
    fresh_fetch = False
    if not refresh and isinstance(cached, dict):
        try:
            if timedelta(0) <= now - datetime.fromisoformat(cached["fetched_at"]) < AIRCRAFT_TTL:
                aircraft, remaining = cached["aircraft"], cached.get("remaining")
        except KeyError, TypeError, ValueError:
            aircraft = None
    if aircraft is None:
        try:
            aircraft, remaining = fetch_aircraft(opener)
        except FetchError as error:
            result["errors"].append(str(error))
            return result
        fresh_fetch = True
        if cache_path:
            try:
                write_json(cache_path, {"fetched_at": stamp(now), "aircraft": aircraft, "remaining": remaining})
            except OSError:
                result["errors"].append("the aircraft cache could not be saved")

    counts = count_regions(aircraft)
    history = load_history(history_path, now)
    result["military_visible_worldwide"] = len(aircraft)
    result["rate_limit_remaining"] = int(remaining) if remaining and remaining.isdigit() else None
    for name in regions:
        count = sum(counts[name].values())
        baseline, snapshots = baseline_for(history, name, now)
        result["regions"].append(
            {
                "region": name,
                "count": count,
                "types": dict(counts[name].most_common()),
                "baseline_median": baseline,
                "baseline_snapshots": snapshots,
                "versus_baseline": versus_baseline(count, baseline),
            }
        )
    if fresh_fetch and history_path:
        history.append({"at": stamp(now), "regions": {name: sum(counts[name].values()) for name in REGIONS}})
        try:
            write_json(history_path, history[-HISTORY_MAX:])
        except OSError:
            result["errors"].append("the aircraft history could not be saved")
    return result


# ---- command line ----


def default_cache_dir() -> Path:
    return Path.home() / ".finance" / ".cache"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--query", action="append", default=[], help=f"news query, repeatable, at most {MAX_QUERIES}")
    parser.add_argument("--timespan", choices=TIMESPANS, default="1d", help="how far back the news goes")
    parser.add_argument("--articles", type=int, default=8, help="headlines to print for each query")
    parser.add_argument("--region", action="append", default=[], help="aircraft region, repeatable")
    parser.add_argument("--list-regions", action="store_true", help="print the region names and exit")
    parser.add_argument("--cache-dir", type=Path, default=default_cache_dir(), help="where cache and history live")
    parser.add_argument("--refresh", action="store_true", help="ignore the caches")
    parser.add_argument("--output", type=Path, help="also write the result to this file")
    return parser.parse_args(argv)


def main(
    argv: list[str] | None = None,
    opener: Opener = urllib.request.urlopen,
    sleep: Sleeper = time.sleep,
    now: datetime | None = None,
) -> int:
    args = parse_args(argv)
    if args.list_regions:
        for name, (south, west, north, east) in REGIONS.items():
            print(f"{name}  south {south} west {west} north {north} east {east}")
        return 0

    unknown = [name for name in args.region if name not in REGIONS]
    if unknown:
        print(f"error: unknown region {', '.join(unknown)}; see --list-regions", file=sys.stderr)
        return 2
    if not args.query and not args.region:
        print("error: give at least one --query or --region", file=sys.stderr)
        return 2
    if len(args.query) > MAX_QUERIES:
        print(f"error: at most {MAX_QUERIES} queries", file=sys.stderr)
        return 2
    if not 1 <= args.articles <= 25:
        print("error: --articles must be from 1 to 25", file=sys.stderr)
        return 2
    try:
        queries = [validate_query(query) for query in args.query]
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    moment = now or datetime.now(UTC)
    result: dict = {"generated_at": stamp(moment)}
    if queries:
        result["news"] = collect_news(
            queries,
            args.timespan,
            args.articles,
            args.cache_dir / "gdelt-news.json",
            moment,
            opener,
            sleep,
            args.refresh,
        )
    if args.region:
        result["aircraft"] = collect_aircraft(
            args.region,
            args.cache_dir / "adsb-military.json",
            args.cache_dir / "aircraft-history.json",
            moment,
            opener,
            args.refresh,
        )
    rendered = json.dumps(result, indent=2, ensure_ascii=False)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    failed = any(section.get("errors") for section in (result.get("news", {}), result.get("aircraft", {})))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
