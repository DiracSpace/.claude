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
ranking is used because sorting by date put articles that only mention the term first.
GDELT asks for at most one request every 5 seconds, so the script waits between requests
and keeps each answer for an hour. A request GDELT refuses is retried twice, after 10 and
15 seconds. GDELT's timeline modes answered "too many requests" in testing, so the script
does not use them.

Aircraft, from adsb.lol. One request to its military-aircraft list gives every
military-flagged aircraft that is broadcasting its position and is received by volunteer
ground stations. Each region is a rough box, counted from that one list. Two counts are
reported for it: `count`, the aircraft inside the box, and `approaching`, the aircraft
outside it, within 3,000 km of its centre, flying at 200 knots or more, with a heading
within 20 degrees of the direction to the centre. A heading is not a destination, and
routine transport and tanker flights also head toward busy regions, so only a change
against the baseline means anything. Regions are the built-in names (`--list-regions`) or
a box of your own, `--box name=south,west,north,east`, for a country the built-ins do not
cover. Only counts by aircraft type are printed: no callsign, position or heading. Each
fresh list is added to a history file, and a region is compared with the median of the
earlier snapshots once there are five. adsb.lol allows 500 requests a day without a key,
and the list is kept 15 minutes.

Aircraft, from OpenSky, only with `--opensky`. A second, independent receiver network.
OpenSky has no military flag, so only aircraft whose ICAO24 address is in the US military
block (AE0000 to AFFFFF) are counted, and no other country's military aircraft is
identified: the count is a floor of an unknown size. Each region costs one request over a
box 8 degrees wider on every side, which costs 1 to 4 of the 400 credits an anonymous user
gets per day (the page's table is by box area). The script keeps a ledger of credits spent
in the last 24 hours and stays at half of the allowance, stops when the header reports
fewer than 100 credits left, stops for the time OpenSky asks after a refusal, checks at
most 4 regions a run, and keeps each answer 15 minutes.

Public data misses many military flights: aircraft can switch their transponder off or be
out of range, so a low count is not evidence of calm, and a high one is not evidence of a
build-up.

Sources. GDELT Project, https://www.gdeltproject.org/ (cite it). adsb.lol, open data under
the ODbL 1.0, https://www.adsb.lol/. OpenSky Network, https://opensky-network.org/.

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
                                "approaching": 1, "baseline_median": 2.0,
                                "baseline_snapshots": 9, "versus_baseline": "within",
                                "approaching_baseline_median": 0.0,
                                "approaching_versus_baseline": "above"}],
                   "errors": []},
      "aircraft_opensky": {"source": "OpenSky Network", "identified_as": "...",
                           "regions": [{"region": "persian-gulf", "count": 1, "approaching": 0,
                                        "credits": 4, "cached": false}],
                           "credits_spent_this_run": 4, "credits_used_24h": 4,
                           "remaining_reported": 396, "errors": []}
    }

Exit codes: 0 done, 1 some source failed, 2 bad arguments.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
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
OPENSKY_URL = "https://opensky-network.org/api/states/all"
OPENSKY_SOURCE_URL = "https://opensky-network.org/"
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
APPROACH_RANGE_KM = 3000.0
APPROACH_ANGLE_DEGREES = 20.0
APPROACH_MIN_SPEED_KNOTS = 200.0
EARTH_RADIUS_KM = 6371.0
KNOTS_PER_METRE_PER_SECOND = 1.943844
COVERAGE_NOTE = (
    "Only military aircraft that broadcast their position and are received by volunteer stations appear. "
    "Many military flights do not. A low count is not evidence of calm and a high count is not evidence of a build-up. "
    "A heading is not a destination: routine flights also head toward busy regions."
)

OPENSKY_DAILY_CREDITS = 400
OPENSKY_SAFETY_FRACTION = 0.5
OPENSKY_BUDGET = int(OPENSKY_DAILY_CREDITS * OPENSKY_SAFETY_FRACTION)
OPENSKY_WINDOW = timedelta(hours=24)
OPENSKY_MIN_REMAINING = 100
OPENSKY_MAX_REGIONS = 4
OPENSKY_MARGIN_DEGREES = 8.0
OPENSKY_TTL = timedelta(minutes=15)
OPENSKY_CREDIT_TIERS = ((25.0, 1), (100.0, 2), (400.0, 3))
OPENSKY_TOP_TIER_CREDITS = 4
US_MILITARY_ICAO24 = range(0xAE0000, 0xB00000)
OPENSKY_NOTE = (
    "OpenSky has no military flag. Only aircraft in the US military address block are counted, and no other "
    "country's military aircraft is identified, so the count is a floor of an unknown size."
)

Box = tuple[float, float, float, float]

# Rough boxes: (south, west, north, east) in degrees. They are approximations for counting, not borders.
REGIONS: dict[str, Box] = {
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
REGION_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]{1,30}$")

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


def load_json(path: Path | None) -> Any:
    return read_json(path) if path is not None and path.is_file() else None


class FetchError(RuntimeError):
    pass


class RateLimitedError(FetchError):
    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def http_get(url: str, opener: Opener) -> tuple[dict[str, str], str]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with opener(request, timeout=TIMEOUT_SECONDS) as response:
            headers = {key.lower(): value for key, value in response.headers.items()}
            return headers, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        if error.code == 429:
            wait = error.headers.get("X-Rate-Limit-Retry-After-Seconds") if error.headers else None
            raise RateLimitedError(
                "the service asked to slow down (HTTP 429)", int(wait) if wait and wait.isdigit() else None
            ) from None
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
        except RateLimitedError:
            if not waits:
                raise
            sleep(waits.pop(0))
            continue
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
    cache = load_json(cache_path)
    cache = cache if isinstance(cache, dict) else {}
    result: dict = {"source": "GDELT Project", "source_url": GDELT_SOURCE_URL, "queries": [], "errors": []}
    waited = False
    for query in queries:
        key = f"{query}|{timespan}"
        entry = cache.get(key)
        if not refresh and isinstance(entry, dict):
            try:
                if timedelta(0) <= now - datetime.fromisoformat(entry["fetched_at"]) < NEWS_TTL:
                    kept = entry["result"]
                    result["queries"].append({**kept, "articles": kept["articles"][:limit], "cached": True})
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


# ---- regions and geometry ----


def parse_box(spec: str) -> tuple[str, Box]:
    """Read `name=south,west,north,east`, refusing a built-in name and a box that is not valid."""
    name, _, numbers = spec.partition("=")
    if not REGION_NAME_PATTERN.fullmatch(name):
        raise ValueError(f"a box name is 2 to 31 lowercase letters, digits or hyphens: {name!r}")
    if name in REGIONS:
        raise ValueError(f"{name!r} is a built-in region; choose another name")
    try:
        south, west, north, east = (float(part) for part in numbers.split(","))
    except ValueError:
        raise ValueError(f"a box is name=south,west,north,east, four numbers: {spec!r}") from None
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ValueError(f"box {name!r} must have south < north within +/-90 and west < east within +/-180")
    return name, (south, west, north, east)


def inside(box: Box, latitude: float, longitude: float) -> bool:
    south, west, north, east = box
    return south <= latitude <= north and west <= longitude <= east


def centre(box: Box) -> tuple[float, float]:
    south, west, north, east = box
    return (south + north) / 2, (west + east) / 2


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi, delta_lambda = phi2 - phi1, math.radians(lon2 - lon1)
    a = math.sin(delta_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def bearing_degrees(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_lambda = math.radians(lon2 - lon1)
    y = math.sin(delta_lambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(delta_lambda)
    return math.degrees(math.atan2(y, x)) % 360


def angle_difference(first: float, second: float) -> float:
    return abs((first - second + 180) % 360 - 180)


def as_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


def is_number(value: object) -> bool:
    return as_float(value) is not None


def is_approaching(plane: dict, box: Box) -> bool:
    """Whether a plane outside the box flies toward its centre, in range, at cruising speed."""
    latitude, longitude = as_float(plane.get("lat")), as_float(plane.get("lon"))
    track, speed = as_float(plane.get("track")), as_float(plane.get("speed_kt"))
    if latitude is None or longitude is None or track is None or speed is None or plane.get("ground"):
        return False
    if speed < APPROACH_MIN_SPEED_KNOTS or inside(box, latitude, longitude):
        return False
    target_latitude, target_longitude = centre(box)
    if distance_km(latitude, longitude, target_latitude, target_longitude) > APPROACH_RANGE_KM:
        return False
    toward = bearing_degrees(latitude, longitude, target_latitude, target_longitude)
    return angle_difference(track, toward) <= APPROACH_ANGLE_DEGREES


def region_metrics(aircraft: list[dict], boxes: dict[str, Box]) -> dict[str, dict]:
    metrics: dict[str, dict] = {name: {"types": Counter(), "approaching": 0} for name in boxes}
    for plane in aircraft:
        latitude, longitude = as_float(plane.get("lat")), as_float(plane.get("lon"))
        if latitude is None or longitude is None:
            continue
        for name, box in boxes.items():
            if inside(box, latitude, longitude):
                metrics[name]["types"][str(plane.get("t") or "unknown")] += 1
            elif is_approaching(plane, box):
                metrics[name]["approaching"] += 1
    return metrics


def versus_baseline(count: int, baseline: float | None) -> str:
    if baseline is None:
        return "no baseline"
    if count >= max(baseline * 1.5, baseline + 3):
        return "above"
    if baseline >= 3 and count <= baseline * 0.5:
        return "below"
    return "within"


def snapshot_value(snapshot: dict, region: str, key: str) -> int | None:
    """Read one region's number from a snapshot, in the current form or the older one (a bare count)."""
    value = snapshot["regions"][region]
    if isinstance(value, dict):
        return value.get(key)
    return value if key == "count" and isinstance(value, int) else None


def baseline_for(history: list[dict], region: str, now: datetime, key: str = "count") -> tuple[float | None, int]:
    values = []
    for snapshot in history:
        try:
            if timedelta(0) <= now - datetime.fromisoformat(snapshot["at"]) <= BASELINE_WINDOW:
                value = snapshot_value(snapshot, region, key)
                if value is not None:
                    values.append(value)
        except KeyError, TypeError, ValueError:
            continue
    if len(values) < BASELINE_MIN_SNAPSHOTS:
        return None, len(values)
    return float(statistics.median(values)), len(values)


def load_history(path: Path | None, now: datetime) -> list[dict]:
    data = load_json(path)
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


# ---- aircraft: adsb.lol ----


def fetch_aircraft(opener: Opener) -> tuple[list[dict], str | None]:
    headers, body = http_get(ADSB_MIL_URL, opener)
    try:
        listed = json.loads(body).get("ac", [])
    except ValueError, AttributeError:
        raise FetchError("adsb.lol answered with something that is not JSON") from None
    kept = [
        {
            "t": item.get("t"),
            "lat": item.get("lat"),
            "lon": item.get("lon"),
            "track": item.get("track"),
            "speed_kt": item.get("gs"),
            "ground": item.get("alt_baro") == "ground",
        }
        for item in listed
        if isinstance(item, dict)
    ]
    return kept, headers.get("x-ratelimit-remaining")


def collect_aircraft(
    boxes: dict[str, Box],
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
    cached = load_json(cache_path)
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

    tracked = {**REGIONS, **boxes}
    metrics = region_metrics(aircraft, tracked)
    history = load_history(history_path, now)
    result["military_visible_worldwide"] = len(aircraft)
    result["rate_limit_remaining"] = int(remaining) if remaining and remaining.isdigit() else None
    for name in boxes:
        count = sum(metrics[name]["types"].values())
        approaching = metrics[name]["approaching"]
        baseline, snapshots = baseline_for(history, name, now, "count")
        approach_baseline, _ = baseline_for(history, name, now, "approaching")
        result["regions"].append(
            {
                "region": name,
                "count": count,
                "types": dict(metrics[name]["types"].most_common()),
                "approaching": approaching,
                "baseline_median": baseline,
                "baseline_snapshots": snapshots,
                "versus_baseline": versus_baseline(count, baseline),
                "approaching_baseline_median": approach_baseline,
                "approaching_versus_baseline": versus_baseline(approaching, approach_baseline),
            }
        )
    if fresh_fetch and history_path:
        history.append(
            {
                "at": stamp(now),
                "regions": {
                    name: {"count": sum(item["types"].values()), "approaching": item["approaching"]}
                    for name, item in metrics.items()
                },
            }
        )
        try:
            write_json(history_path, history[-HISTORY_MAX:])
        except OSError:
            result["errors"].append("the aircraft history could not be saved")
    return result


# ---- aircraft: OpenSky ----


def expanded(box: Box, margin: float = OPENSKY_MARGIN_DEGREES) -> Box:
    south, west, north, east = box
    return max(-90.0, south - margin), max(-180.0, west - margin), min(90.0, north + margin), min(180.0, east + margin)


def credit_cost(box: Box) -> int:
    """Credits one /states/all request over the box costs, from OpenSky's table by area in square degrees."""
    south, west, north, east = box
    area = (north - south) * (east - west)
    for limit, credits in OPENSKY_CREDIT_TIERS:
        if area <= limit:
            return credits
    return OPENSKY_TOP_TIER_CREDITS


def is_us_military(icao24: object) -> bool:
    try:
        return int(str(icao24), 16) in US_MILITARY_ICAO24
    except ValueError:
        return False


def parse_opensky(body: str) -> list[dict]:
    try:
        states = json.loads(body).get("states") or []
    except ValueError, AttributeError:
        raise FetchError("OpenSky answered with something that is not JSON") from None
    planes = []
    for state in states:
        if not isinstance(state, list) or len(state) < 11 or not is_us_military(state[0]):
            continue
        speed = state[9]
        planes.append(
            {
                "t": None,
                "lat": state[6],
                "lon": state[5],
                "track": state[10],
                "speed_kt": speed * KNOTS_PER_METRE_PER_SECOND if is_number(speed) else None,
                "ground": state[8] is True,
            }
        )
    return planes


def fetch_opensky(box: Box, opener: Opener) -> tuple[list[dict], int | None]:
    south, west, north, east = box
    query = urllib.parse.urlencode({"lamin": south, "lomin": west, "lamax": north, "lomax": east})
    headers, body = http_get(f"{OPENSKY_URL}?{query}", opener)
    remaining = headers.get("x-rate-limit-remaining", "")
    return parse_opensky(body), int(remaining) if remaining.isdigit() else None


class CreditLedger:
    """OpenSky credits spent in the last 24 hours, so the daily allowance holds across runs."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.spends: list[tuple[datetime, int]] = []
        self.blocked_until: datetime | None = None
        self.remaining: int | None = None
        self.remaining_at: datetime | None = None
        self.damaged = False

    @classmethod
    def load(cls, path: Path | None, now: datetime) -> CreditLedger:
        ledger = cls(path)
        if path is None or not path.is_file():
            return ledger
        data = read_json(path)
        try:
            ledger.spends = [
                (datetime.fromisoformat(at), int(credits))
                for at, credits in data["spends"]
                if now - datetime.fromisoformat(at) < OPENSKY_WINDOW
            ]
            blocked = data.get("blocked_until")
            ledger.blocked_until = datetime.fromisoformat(blocked) if blocked else None
            ledger.remaining = data.get("remaining")
            at = data.get("remaining_at")
            ledger.remaining_at = datetime.fromisoformat(at) if at else None
        except KeyError, TypeError, ValueError:
            fresh = cls(path)
            fresh.damaged = True
            return fresh
        return ledger

    def used(self, now: datetime) -> int:
        return sum(credits for at, credits in self.spends if now - at < OPENSKY_WINDOW)

    def refusal(self, now: datetime, cost: int) -> str | None:
        scale = 0.25 if self.damaged else 1
        budget = int(OPENSKY_BUDGET * scale)
        if self.blocked_until and now < self.blocked_until:
            return f"OpenSky asked for a pause until {self.blocked_until.isoformat()}"
        used = self.used(now)
        if used + cost > budget:
            return f"{used} credits used in the last 24 hours and {cost} more would pass the budget of {budget}"
        if (
            self.remaining is not None
            and self.remaining_at is not None
            and now - self.remaining_at < OPENSKY_WINDOW
            and self.remaining - cost < OPENSKY_MIN_REMAINING
        ):
            return f"OpenSky reported {self.remaining} credits left, and the script keeps {OPENSKY_MIN_REMAINING}"
        return None

    def spend(self, now: datetime, cost: int, remaining: int | None) -> None:
        self.spends.append((now, cost))
        if remaining is not None:
            self.remaining, self.remaining_at = remaining, now

    def block(self, until: datetime) -> None:
        self.blocked_until = until

    def save(self) -> None:
        if self.path is None:
            return
        write_json(
            self.path,
            {
                "spends": [(at.isoformat(), credits) for at, credits in self.spends],
                "blocked_until": self.blocked_until.isoformat() if self.blocked_until else None,
                "remaining": self.remaining,
                "remaining_at": self.remaining_at.isoformat() if self.remaining_at else None,
            },
        )


def collect_opensky(
    boxes: dict[str, Box],
    cache_path: Path | None,
    ledger_path: Path | None,
    now: datetime,
    opener: Opener,
    refresh: bool,
) -> dict:
    result: dict = {
        "source": "OpenSky Network",
        "source_url": OPENSKY_SOURCE_URL,
        "identified_as": "aircraft in the US military ICAO24 block (AE0000 to AFFFFF) only",
        "coverage_note": OPENSKY_NOTE + " " + COVERAGE_NOTE,
        "regions": [],
        "errors": [],
        "credits_spent_this_run": 0,
    }
    ledger = CreditLedger.load(ledger_path, now)
    if ledger.damaged:
        result["errors"].append(
            "the credit ledger was damaged, so past usage is unknown; the budget is cut to a quarter"
        )
    cache = load_json(cache_path)
    cache = cache if isinstance(cache, dict) else {}

    names = list(boxes)
    if len(names) > OPENSKY_MAX_REGIONS:
        result["errors"].append(f"only the first {OPENSKY_MAX_REGIONS} regions were checked, to save credits")
        names = names[:OPENSKY_MAX_REGIONS]

    for name in names:
        box = boxes[name]
        wide = expanded(box)
        cost = credit_cost(wide)
        key = f"{name}|{wide}"
        entry = cache.get(key)
        if not refresh and isinstance(entry, dict):
            try:
                if timedelta(0) <= now - datetime.fromisoformat(entry["fetched_at"]) < OPENSKY_TTL:
                    result["regions"].append({"region": name, **entry["metrics"], "credits": 0, "cached": True})
                    continue
            except KeyError, TypeError, ValueError:
                pass
        reason = ledger.refusal(now, cost)
        if reason:
            result["errors"].append(f"{name}: nothing was sent: {reason}")
            break
        try:
            planes, remaining = fetch_opensky(wide, opener)
        except RateLimitedError as error:
            ledger.block(now + timedelta(seconds=error.retry_after if error.retry_after else 3600))
            result["errors"].append(f"{name}: {error}")
            break
        except FetchError as error:
            result["errors"].append(f"{name}: {error}")
            continue
        ledger.spend(now, cost, remaining)
        result["credits_spent_this_run"] += cost
        found = region_metrics(planes, {name: box})[name]
        metrics = {"count": sum(found["types"].values()), "approaching": found["approaching"]}
        cache[key] = {"fetched_at": stamp(now), "metrics": metrics}
        result["regions"].append({"region": name, **metrics, "credits": cost, "cached": False})

    result["credits_used_24h"] = ledger.used(now)
    result["remaining_reported"] = ledger.remaining
    try:
        ledger.save()
    except OSError:
        result["errors"].append("the credit ledger could not be saved")
    if cache_path is not None:
        try:
            write_json(cache_path, cache)
        except OSError:
            result["errors"].append("the OpenSky cache could not be saved")
    return result


# ---- command line ----


def default_cache_dir() -> Path:
    return Path.home() / ".finance" / ".cache"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--query", action="append", default=[], help=f"news query, repeatable, at most {MAX_QUERIES}")
    parser.add_argument("--timespan", choices=TIMESPANS, default="1d", help="how far back the news goes")
    parser.add_argument("--articles", type=int, default=8, help="headlines to print for each query")
    parser.add_argument("--region", action="append", default=[], help="built-in aircraft region, repeatable")
    parser.add_argument(
        "--box", action="append", default=[], help="a region of your own: name=south,west,north,east, repeatable"
    )
    parser.add_argument("--opensky", action="store_true", help="also ask OpenSky, within its credit budget")
    parser.add_argument("--list-regions", action="store_true", help="print the region names and exit")
    parser.add_argument("--cache-dir", type=Path, default=default_cache_dir(), help="where caches and history live")
    parser.add_argument("--refresh", action="store_true", help="ignore the caches")
    parser.add_argument("--output", type=Path, help="also write the result to this file")
    return parser.parse_args(argv)


def fail(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 2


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
        return fail(f"unknown region {', '.join(unknown)}; see --list-regions")
    boxes: dict[str, Box] = {name: REGIONS[name] for name in args.region}
    try:
        for spec in args.box:
            name, box = parse_box(spec)
            if name in boxes:
                return fail(f"the region name {name!r} is used twice")
            boxes[name] = box
        queries = [validate_query(query) for query in args.query]
    except ValueError as error:
        return fail(str(error))
    if not queries and not boxes:
        return fail("give at least one --query, --region or --box")
    if args.opensky and not boxes:
        return fail("--opensky needs at least one --region or --box")
    if len(queries) > MAX_QUERIES:
        return fail(f"at most {MAX_QUERIES} queries")
    if not 1 <= args.articles <= 25:
        return fail("--articles must be from 1 to 25")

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
    if boxes:
        result["aircraft"] = collect_aircraft(
            boxes,
            args.cache_dir / "adsb-military.json",
            args.cache_dir / "aircraft-history.json",
            moment,
            opener,
            args.refresh,
        )
    if args.opensky:
        result["aircraft_opensky"] = collect_opensky(
            boxes,
            args.cache_dir / "opensky-regions.json",
            args.cache_dir / "opensky-credits.json",
            moment,
            opener,
            args.refresh,
        )
    rendered = json.dumps(result, indent=2, ensure_ascii=False)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    sections = (result.get("news", {}), result.get("aircraft", {}), result.get("aircraft_opensky", {}))
    return 1 if any(section.get("errors") for section in sections) else 0


if __name__ == "__main__":
    sys.exit(main())
