import io
import json
import sys
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import world_events  # noqa: E402

NOW = datetime(2026, 11, 26, 20, 0, 0, tzinfo=UTC)


class FakeResponse(io.BytesIO):
    def __init__(self, body: bytes, headers: dict | None = None) -> None:
        super().__init__(body)
        self.headers = headers or {}


def articles(count: int, domain: str = "example.com", country: str = "United States") -> bytes:
    items = [
        {
            "title": f"Headline {number}  with   spaces",
            "url": f"https://{domain}/{number}",
            "domain": domain if number % 2 == 0 else "other.org",
            "sourcecountry": country,
            "seendate": "20261126T190000Z",
        }
        for number in range(count)
    ]
    return json.dumps({"articles": items}).encode()


def aircraft_list(*items: dict) -> bytes:
    return json.dumps({"ac": list(items), "total": len(items)}).encode()


def plane(
    kind: str,
    latitude: float | None,
    longitude: float | None,
    callsign: str = "SECRET1",
    track: float | None = None,
    speed: float | None = None,
    altitude: object = 30000,
) -> dict:
    return {
        "t": kind,
        "lat": latitude,
        "lon": longitude,
        "flight": callsign,
        "hex": "abc123",
        "track": track,
        "gs": speed,
        "alt_baro": altitude,
    }


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://example.test", code, "x", {}, io.BytesIO(b""))  # ty: ignore[invalid-argument-type]


class Router:
    """Stands in for urlopen. Each service has a queue of answers: bytes, FakeResponse or an exception."""

    def __init__(self, gdelt=(), adsb=(), opensky=()) -> None:
        self.gdelt = list(gdelt)
        self.adsb = list(adsb)
        self.opensky = list(opensky)
        self.requests: list = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        if "gdeltproject" in request.full_url:
            queue = self.gdelt
        elif "opensky" in request.full_url:
            queue = self.opensky
        else:
            queue = self.adsb
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, FakeResponse) else FakeResponse(answer)

    def calls(self, service: str) -> list:
        return [r for r in self.requests if service in r.full_url]


class Sleeps:
    def __init__(self) -> None:
        self.waits: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def news(queries, router, cache_path=None, sleep=None, now=NOW, timespan="1d", limit=8, refresh=False):
    return world_events.collect_news(queries, timespan, limit, cache_path, now, router, sleep or Sleeps(), refresh)


@pytest.mark.parametrize("query", ["Iran Hormuz", "  Venezuela   oil  "])
def test_a_plain_query_is_accepted_and_tidied(query: str) -> None:
    assert "  " not in world_events.validate_query(query)


@pytest.mark.parametrize("query", ["", "   ", "x" * 101, "bad\x00query", "tab\tbell\x07"])
def test_a_bad_query_is_refused(query: str) -> None:
    with pytest.raises(ValueError):
        world_events.validate_query(query)


def test_news_summarizes_count_outlets_and_headlines() -> None:
    router = Router(gdelt=[articles(10)])

    result = news(["Iran"], router, limit=3)

    entry = result["queries"][0]
    assert result["source"] == "GDELT Project"
    assert result["source_url"] == "https://www.gdeltproject.org/"
    assert (entry["count"], entry["capped"], entry["outlets"]) == (10, False, 2)
    assert entry["top_outlets"] == [["example.com", 5], ["other.org", 5]]
    assert entry["top_source_countries"] == [["United States", 10]]
    assert len(entry["articles"]) == 3
    assert entry["articles"][0]["title"] == "Headline 0 with spaces"
    assert entry["cached"] is False


def test_a_count_of_250_is_reported_as_capped() -> None:
    result = news(["Iran"], Router(gdelt=[articles(250)]))

    assert result["queries"][0]["capped"] is True


def test_the_request_asks_for_english_articles_of_the_timespan() -> None:
    router = Router(gdelt=[articles(1)])

    news(["Iran Hormuz"], router, timespan="3d")

    url = router.calls("gdeltproject")[0].full_url
    assert "mode=artlist" in url
    assert "format=json" in url
    assert "timespan=3d" in url
    assert "maxrecords=250" in url
    assert "sort=HybridRel" in url
    assert "sourcelang%3Aenglish" in url
    assert "Iran+Hormuz" in url


def test_the_gdelt_gap_is_kept_between_two_requests_and_not_before_the_first() -> None:
    router = Router(gdelt=[articles(1), articles(1)])
    sleeps = Sleeps()

    news(["Iran", "Venezuela"], router, sleep=sleeps)

    assert sleeps.waits == [world_events.GDELT_GAP_SECONDS]


def test_a_cached_query_costs_no_request_and_no_wait(tmp_path: Path) -> None:
    cache = tmp_path / "gdelt.json"
    news(["Iran"], Router(gdelt=[articles(4)]), cache)
    router = Router()
    sleeps = Sleeps()

    result = news(["Iran"], router, cache, sleeps, NOW + timedelta(minutes=30))

    assert router.requests == []
    assert sleeps.waits == []
    assert result["queries"][0]["cached"] is True
    assert result["queries"][0]["count"] == 4


def test_a_query_older_than_an_hour_is_fetched_again(tmp_path: Path) -> None:
    cache = tmp_path / "gdelt.json"
    news(["Iran"], Router(gdelt=[articles(4)]), cache)
    router = Router(gdelt=[articles(7)])

    result = news(["Iran"], router, cache, now=NOW + timedelta(minutes=61))

    assert len(router.requests) == 1
    assert result["queries"][0]["count"] == 7


def test_refresh_ignores_the_cache(tmp_path: Path) -> None:
    cache = tmp_path / "gdelt.json"
    news(["Iran"], Router(gdelt=[articles(4)]), cache)
    router = Router(gdelt=[articles(5)])

    news(["Iran"], router, cache, refresh=True)

    assert len(router.requests) == 1


def test_the_cache_is_per_query_and_timespan(tmp_path: Path) -> None:
    cache = tmp_path / "gdelt.json"
    news(["Iran"], Router(gdelt=[articles(4)]), cache, timespan="1d")
    router = Router(gdelt=[articles(9)])

    news(["Iran"], router, cache, timespan="7d")

    assert len(router.requests) == 1


def test_a_refusal_to_serve_is_retried_after_a_wait() -> None:
    router = Router(gdelt=[http_error(429), articles(2)])
    sleeps = Sleeps()

    result = news(["Iran"], router, sleep=sleeps)

    assert sleeps.waits == [10]
    assert result["queries"][0]["count"] == 2
    assert result["errors"] == []


def test_two_refusals_are_retried_with_a_longer_second_wait() -> None:
    router = Router(gdelt=[http_error(429), http_error(429), articles(2)])
    sleeps = Sleeps()

    result = news(["Iran"], router, sleep=sleeps)

    assert sleeps.waits == [10, 15]
    assert result["queries"][0]["count"] == 2


def test_three_refusals_in_a_row_are_an_error_not_a_crash() -> None:
    router = Router(gdelt=[http_error(429), http_error(429), http_error(429)])
    sleeps = Sleeps()

    result = news(["Iran"], router, sleep=sleeps)

    assert result["queries"] == []
    assert "slow down" in result["errors"][0]
    assert sleeps.waits == [10, 15]
    assert len(router.requests) == 3


@pytest.mark.parametrize("failure", [http_error(500), urllib.error.URLError("offline")])
def test_a_service_failure_is_reported_and_the_other_queries_continue(failure) -> None:
    router = Router(gdelt=[failure, articles(3)])

    result = news(["Iran", "Venezuela"], router)

    assert [entry["query"] for entry in result["queries"]] == ["Venezuela"]
    assert result["errors"][0].startswith("Iran:")


def test_an_answer_that_is_not_json_is_an_error() -> None:
    result = news(["Iran"], Router(gdelt=[b"<html>nope</html>"]))

    assert "not JSON" in result["errors"][0]


def test_an_empty_answer_counts_zero_articles() -> None:
    result = news(["Iran"], Router(gdelt=[b'{"articles": []}']))

    assert result["queries"][0]["count"] == 0


def test_an_error_is_not_cached(tmp_path: Path) -> None:
    cache = tmp_path / "gdelt.json"
    news(["Iran"], Router(gdelt=[http_error(500)]), cache)
    router = Router(gdelt=[articles(1)])

    news(["Iran"], router, cache)

    assert len(router.requests) == 1


# ---- aircraft ----


def air(router, tmp_path: Path, regions=("persian-gulf",), now=NOW, refresh=False) -> dict:
    boxes = {name: world_events.REGIONS[name] for name in regions}
    return world_events.collect_aircraft(boxes, tmp_path / "adsb.json", tmp_path / "history.json", now, router, refresh)


def snapshot(at: datetime, **regions: int) -> dict:
    every = dict.fromkeys(world_events.REGIONS, 0) | regions
    return {"at": world_events.stamp(at), "regions": every}


def test_aircraft_are_counted_by_region_and_type(tmp_path: Path) -> None:
    router = Router(
        adsb=[
            aircraft_list(
                plane("KC135", 26.0, 52.0),
                plane("KC135", 27.0, 55.0),
                plane("E3TF", 25.0, 50.0),
                plane("C17", 40.0, -100.0),
            )
        ]
    )

    result = air(router, tmp_path)

    gulf = result["regions"][0]
    assert gulf["count"] == 3
    assert gulf["types"] == {"KC135": 2, "E3TF": 1}
    assert result["military_visible_worldwide"] == 4


def test_no_position_or_callsign_is_ever_printed(tmp_path: Path) -> None:
    router = Router(adsb=[aircraft_list(plane("KC135", 26.0, 52.0, callsign="SECRET1"))])

    result = air(router, tmp_path)

    rendered = json.dumps(result)
    assert "SECRET1" not in rendered
    assert "abc123" not in rendered
    assert "26.0" not in rendered
    assert "52.0" not in rendered


def test_an_aircraft_without_a_position_is_ignored(tmp_path: Path) -> None:
    router = Router(adsb=[aircraft_list(plane("KC135", None, None), plane("C17", None, 52.0))])

    assert air(router, tmp_path)["regions"][0]["count"] == 0


def test_an_aircraft_without_a_type_is_counted_as_unknown(tmp_path: Path) -> None:
    router = Router(adsb=[aircraft_list({"lat": 26.0, "lon": 52.0})])

    assert air(router, tmp_path)["regions"][0]["types"] == {"unknown": 1}


def test_the_coverage_note_and_licence_are_part_of_the_output(tmp_path: Path) -> None:
    result = air(Router(adsb=[aircraft_list()]), tmp_path)

    assert result["license"] == "ODbL 1.0"
    assert result["source"] == "adsb.lol"
    assert "not evidence of calm" in result["coverage_note"]


def test_the_rate_limit_left_is_reported(tmp_path: Path) -> None:
    router = Router(adsb=[FakeResponse(aircraft_list(), {"X-RateLimit-Remaining": "431"})])

    assert air(router, tmp_path)["rate_limit_remaining"] == 431


def test_a_missing_rate_limit_header_is_none(tmp_path: Path) -> None:
    assert air(Router(adsb=[aircraft_list()]), tmp_path)["rate_limit_remaining"] is None


def test_the_list_is_kept_for_fifteen_minutes(tmp_path: Path) -> None:
    air(Router(adsb=[aircraft_list(plane("C17", 26.0, 52.0))]), tmp_path)
    router = Router()

    result = air(router, tmp_path, now=NOW + timedelta(minutes=14))

    assert router.requests == []
    assert result["regions"][0]["count"] == 1


def test_the_list_is_fetched_again_after_fifteen_minutes(tmp_path: Path) -> None:
    air(Router(adsb=[aircraft_list(plane("C17", 26.0, 52.0))]), tmp_path)
    router = Router(adsb=[aircraft_list()])

    result = air(router, tmp_path, now=NOW + timedelta(minutes=16))

    assert len(router.requests) == 1
    assert result["regions"][0]["count"] == 0


def test_a_fresh_list_is_added_to_the_history_for_every_region(tmp_path: Path) -> None:
    air(Router(adsb=[aircraft_list(plane("C17", 26.0, 52.0))]), tmp_path)

    history = json.loads((tmp_path / "history.json").read_text(encoding="utf-8"))

    assert len(history) == 1
    assert set(history[0]["regions"]) == set(world_events.REGIONS)
    assert history[0]["regions"]["persian-gulf"] == {"count": 1, "approaching": 0}


def test_a_cached_list_does_not_add_a_history_entry(tmp_path: Path) -> None:
    air(Router(adsb=[aircraft_list()]), tmp_path)

    air(Router(), tmp_path, now=NOW + timedelta(minutes=5))

    assert len(json.loads((tmp_path / "history.json").read_text(encoding="utf-8"))) == 1


def test_history_is_trimmed_to_its_maximum(tmp_path: Path) -> None:
    old = [snapshot(NOW - timedelta(hours=number)) for number in range(1, world_events.HISTORY_MAX + 10)]
    (tmp_path / "history.json").write_text(json.dumps(old), encoding="utf-8")

    air(Router(adsb=[aircraft_list()]), tmp_path)

    assert len(json.loads((tmp_path / "history.json").read_text(encoding="utf-8"))) == world_events.HISTORY_MAX


def test_history_older_than_sixty_days_is_dropped(tmp_path: Path) -> None:
    (tmp_path / "history.json").write_text(json.dumps([snapshot(NOW - timedelta(days=61))]), encoding="utf-8")

    air(Router(adsb=[aircraft_list()]), tmp_path)

    assert len(json.loads((tmp_path / "history.json").read_text(encoding="utf-8"))) == 1


def test_no_baseline_with_fewer_than_five_snapshots(tmp_path: Path) -> None:
    history = [snapshot(NOW - timedelta(days=number), **{"persian-gulf": 2}) for number in range(1, 5)]
    (tmp_path / "history.json").write_text(json.dumps(history), encoding="utf-8")

    region = air(Router(adsb=[aircraft_list(plane("C17", 26.0, 52.0))]), tmp_path)["regions"][0]

    assert region["baseline_median"] is None
    assert region["baseline_snapshots"] == 4
    assert region["versus_baseline"] == "no baseline"


def test_a_baseline_is_the_median_of_the_last_thirty_days(tmp_path: Path) -> None:
    history = [
        snapshot(NOW - timedelta(days=number), **{"persian-gulf": count})
        for number, count in enumerate([2, 4, 6, 8, 10], 1)
    ]
    history.append(snapshot(NOW - timedelta(days=40), **{"persian-gulf": 99}))
    (tmp_path / "history.json").write_text(json.dumps(history), encoding="utf-8")

    region = air(Router(adsb=[aircraft_list(plane("C17", 26.0, 52.0))]), tmp_path)["regions"][0]

    assert region["baseline_median"] == 6.0
    assert region["baseline_snapshots"] == 5
    assert region["versus_baseline"] == "below"


@pytest.mark.parametrize(
    ("count", "baseline", "expected"),
    [
        (None, None, "no baseline"),
        (10, 4.0, "above"),
        (7, 4.0, "above"),
        (6, 4.0, "within"),
        (2, 4.0, "below"),
        (3, 4.0, "within"),
        (0, 2.0, "within"),
        (3, 0.0, "above"),
        (2, 0.0, "within"),
    ],
)
def test_the_comparison_with_the_baseline(count, baseline, expected) -> None:
    assert world_events.versus_baseline(count if count is not None else 0, baseline) == expected


def test_an_aircraft_failure_is_reported_and_nothing_is_cached(tmp_path: Path) -> None:
    result = air(Router(adsb=[http_error(429)]), tmp_path)

    assert "slow down" in result["errors"][0]
    assert result["regions"] == []
    assert not (tmp_path / "adsb.json").exists()


def test_an_answer_that_is_not_json_is_an_aircraft_error(tmp_path: Path) -> None:
    assert "not JSON" in air(Router(adsb=[b"nope"]), tmp_path)["errors"][0]


def test_a_damaged_cache_or_history_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "adsb.json").write_text("garbage", encoding="utf-8")
    (tmp_path / "history.json").write_text("garbage", encoding="utf-8")

    result = air(Router(adsb=[aircraft_list(plane("C17", 26.0, 52.0))]), tmp_path)

    assert result["regions"][0]["count"] == 1
    assert result["regions"][0]["baseline_median"] is None


def test_every_region_box_is_well_formed() -> None:
    for name, (south, west, north, east) in world_events.REGIONS.items():
        assert -90 <= south < north <= 90, name
        assert -180 <= west < east <= 180, name


def test_a_point_just_outside_a_box_is_not_counted() -> None:
    assert world_events.inside(world_events.REGIONS["persian-gulf"], 26.0, 52.0) is True
    assert world_events.inside(world_events.REGIONS["persian-gulf"], 22.9, 52.0) is False


# ---- command line ----


def run(argv, tmp_path: Path, router=None, sleep=None) -> int:
    return world_events.main([*argv, "--cache-dir", str(tmp_path)], router or Router(), sleep or Sleeps(), NOW)


def test_main_prints_news_and_aircraft_and_writes_the_output(tmp_path: Path, capsys) -> None:
    router = Router(gdelt=[articles(3)], adsb=[aircraft_list(plane("C17", 26.0, 52.0))])
    target = tmp_path / "out" / "events.json"

    code = run(["--query", "Iran", "--region", "persian-gulf", "--output", str(target)], tmp_path, router)

    printed = json.loads(capsys.readouterr().out)
    assert code == 0
    assert printed["generated_at"] == "2026-11-26T20:00:00Z"
    assert printed["news"]["queries"][0]["count"] == 3
    assert printed["aircraft"]["regions"][0]["count"] == 1
    assert json.loads(target.read_text(encoding="utf-8")) == printed


def test_main_with_only_a_region_makes_no_news_request(tmp_path: Path, capsys) -> None:
    router = Router(adsb=[aircraft_list()])

    run(["--region", "red-sea"], tmp_path, router)

    assert router.calls("gdeltproject") == []
    assert "news" not in json.loads(capsys.readouterr().out)


def test_main_with_only_a_query_makes_no_aircraft_request(tmp_path: Path, capsys) -> None:
    router = Router(gdelt=[articles(1)])

    run(["--query", "Iran"], tmp_path, router)

    assert router.calls("adsb.lol") == []
    assert "aircraft" not in json.loads(capsys.readouterr().out)


def test_main_exits_one_when_a_source_failed(tmp_path: Path) -> None:
    assert run(["--query", "Iran"], tmp_path, Router(gdelt=[http_error(500)])) == 1


def test_main_lists_the_regions(tmp_path: Path, capsys) -> None:
    code = run(["--list-regions"], tmp_path)

    out = capsys.readouterr().out
    assert code == 0
    assert all(name in out for name in world_events.REGIONS)


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--region", "narnia"],
        ["--query", ""],
        ["--query", "x" * 101],
        [
            "--query",
            "a",
            "--query",
            "b",
            "--query",
            "c",
            "--query",
            "d",
            "--query",
            "e",
            "--query",
            "f",
            "--query",
            "g",
            "--query",
            "h",
            "--query",
            "i",
        ],
        ["--query", "Iran", "--articles", "0"],
        ["--query", "Iran", "--articles", "26"],
    ],
)
def test_main_exits_two_for_bad_arguments(tmp_path: Path, argv) -> None:
    assert run(argv, tmp_path) == 2


def test_main_rejects_a_timespan_it_does_not_know(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exit_info:
        run(["--query", "Iran", "--timespan", "90d"], tmp_path)

    assert exit_info.value.code == 2
