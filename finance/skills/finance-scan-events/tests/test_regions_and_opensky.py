import io
import json
import sys
import urllib.error
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import world_events  # noqa: E402
from test_world_events import (  # noqa: E402
    NOW,
    FakeResponse,
    Router,
    air,
    aircraft_list,
    http_error,
    plane,
    run,
)

GULF = world_events.REGIONS["persian-gulf"]  # centre is 27.0 N, 53.5 E


# ---- geometry ----


def test_distance_of_one_degree_of_latitude_is_about_111_km() -> None:
    assert world_events.distance_km(0, 0, 1, 0) == pytest.approx(111.19, abs=0.1)
    assert world_events.distance_km(10, 20, 10, 20) == 0


@pytest.mark.parametrize(
    ("target", "expected"),
    [((1, 0), 0), ((0, 1), 90), ((-1, 0), 180), ((0, -1), 270)],
)
def test_bearing_points_to_the_compass_direction(target: tuple[float, float], expected: float) -> None:
    assert world_events.bearing_degrees(0, 0, *target) == pytest.approx(expected, abs=0.5)


@pytest.mark.parametrize(("first", "second", "expected"), [(350, 10, 20), (10, 350, 20), (90, 90, 0), (0, 180, 180)])
def test_angle_difference_wraps_around_north(first: float, second: float, expected: float) -> None:
    assert world_events.angle_difference(first, second) == expected


def test_the_centre_of_a_box() -> None:
    assert world_events.centre(GULF) == (27.0, 53.5)


def moving(latitude: float, longitude: float, track: float | None, speed: float | None = 400, ground: bool = False):
    return {"t": "KC135", "lat": latitude, "lon": longitude, "track": track, "speed_kt": speed, "ground": ground}


def test_a_plane_flying_toward_the_centre_is_approaching() -> None:
    assert world_events.is_approaching(moving(27.0, 44.5, 90), GULF) is True


def test_a_heading_within_twenty_degrees_counts_and_beyond_does_not() -> None:
    assert world_events.is_approaching(moving(27.0, 44.5, 105), GULF) is True
    assert world_events.is_approaching(moving(27.0, 44.5, 112), GULF) is False


@pytest.mark.parametrize(
    "candidate",
    [
        moving(27.0, 44.5, 270),
        moving(27.0, 44.5, 90, speed=150),
        moving(27.0, 44.5, 90, ground=True),
        moving(27.0, 44.5, None),
        moving(27.0, 44.5, 90, speed=None),
        moving(27.0, float("nan"), 90),
        moving(27.0, 53.5, 90),
        moving(27.0, 10.0, 90),
    ],
)
def test_planes_that_are_not_approaching(candidate: dict) -> None:
    assert world_events.is_approaching(candidate, GULF) is False


def test_region_metrics_separates_inside_from_approaching() -> None:
    aircraft = [
        moving(26.0, 52.0, 10),
        moving(27.0, 44.5, 90),
        moving(27.0, 44.5, 270),
        {"t": "C17", "lat": None, "lon": None},
    ]

    result = world_events.region_metrics(aircraft, {"gulf": GULF})["gulf"]

    assert sum(result["types"].values()) == 1
    assert result["approaching"] == 1


def test_adsb_aircraft_keep_heading_speed_and_ground_state(tmp_path: Path) -> None:
    flying = plane("KC135", 27.0, 44.5, track=90, speed=420)
    parked = plane("C17", 27.0, 44.5, track=90, speed=420, altitude="ground")

    region = air(Router(adsb=[aircraft_list(flying, parked)]), tmp_path)["regions"][0]

    assert region["approaching"] == 1


def test_approaching_aircraft_get_their_own_baseline(tmp_path: Path) -> None:
    history = [
        {
            "at": world_events.stamp(NOW - timedelta(days=number)),
            "regions": {"persian-gulf": {"count": 2, "approaching": 0}},
        }
        for number in range(1, 7)
    ]
    (tmp_path / "history.json").write_text(json.dumps(history), encoding="utf-8")
    planes = [plane("KC135", 27.0, 44.5, track=90, speed=420) for _ in range(5)]

    region = air(Router(adsb=[aircraft_list(*planes)]), tmp_path)["regions"][0]

    assert region["approaching"] == 5
    assert region["approaching_baseline_median"] == 0.0
    assert region["approaching_versus_baseline"] == "above"
    assert region["baseline_median"] == 2.0


def test_the_output_still_has_no_heading_speed_or_position(tmp_path: Path) -> None:
    router = Router(adsb=[aircraft_list(plane("KC135", 27.0, 44.5, track=91.5, speed=419.5))])

    rendered = json.dumps(air(router, tmp_path))

    for secret in ("91.5", "419.5", "44.5", "27.0", "SECRET1", "abc123"):
        assert secret not in rendered


# ---- custom regions ----


def test_a_custom_box_is_parsed() -> None:
    expected = ("chile-copper", (-30.0, -72.0, -20.0, -67.0))

    assert world_events.parse_box("chile-copper=-30.0,-72.0,-20.0,-67.0") == expected


@pytest.mark.parametrize(
    "spec",
    [
        "persian-gulf=1,1,2,2",
        "x=1,1,2,2",
        "Bad Name=1,1,2,2",
        "chile=1,1,2",
        "chile=a,b,c,d",
        "chile=5,1,2,2",
        "chile=1,5,2,2",
        "chile=-91,1,2,2",
        "chile=1,1,91,2",
        "chile=1,-181,2,2",
        "chile=1,1,2,181",
        "no-numbers",
        "=1,1,2,2",
    ],
)
def test_a_bad_custom_box_is_refused(spec: str) -> None:
    with pytest.raises(ValueError):
        world_events.parse_box(spec)


def test_a_custom_box_is_counted_and_recorded_in_the_history(tmp_path: Path) -> None:
    router = Router(adsb=[aircraft_list(plane("C17", -25.0, -70.0))])
    boxes = {"chile-copper": (-30.0, -72.0, -20.0, -67.0)}

    result = world_events.collect_aircraft(boxes, tmp_path / "adsb.json", tmp_path / "history.json", NOW, router, False)

    assert result["regions"][0]["region"] == "chile-copper"
    assert result["regions"][0]["count"] == 1
    history = json.loads((tmp_path / "history.json").read_text(encoding="utf-8"))
    assert "chile-copper" in history[0]["regions"]
    assert "persian-gulf" in history[0]["regions"]


def test_main_accepts_a_custom_box(tmp_path: Path, capsys) -> None:
    router = Router(adsb=[aircraft_list(plane("C17", -25.0, -70.0))])

    code = run(["--box", "chile-copper=-30,-72,-20,-67"], tmp_path, router)

    assert code == 0
    assert json.loads(capsys.readouterr().out)["aircraft"]["regions"][0]["count"] == 1


def test_main_refuses_a_region_name_used_twice(tmp_path: Path) -> None:
    assert run(["--box", "chile=-30,-72,-20,-67", "--box", "chile=1,1,2,2"], tmp_path) == 2


def test_main_refuses_a_built_in_name_for_a_box(tmp_path: Path) -> None:
    assert run(["--box", "persian-gulf=1,1,2,2"], tmp_path) == 2


def test_main_opensky_needs_a_region(tmp_path: Path) -> None:
    assert run(["--query", "Iran", "--opensky"], tmp_path) == 2


# ---- OpenSky ----


def state(icao24: str, longitude: float, latitude: float, velocity: float, track: float, ground: bool = False) -> list:
    return [
        icao24,
        "CALLSIGN",
        "United States",
        0,
        0,
        longitude,
        latitude,
        10000.0,
        ground,
        velocity,
        track,
        0.0,
        None,
        10000.0,
        None,
        False,
        0,
    ]


def opensky_body(*states) -> bytes:
    return json.dumps({"time": 1, "states": list(states)}).encode()


def sky(router, tmp_path: Path, boxes=None, now=NOW, refresh=False) -> dict:
    boxes = boxes or {"persian-gulf": GULF}
    return world_events.collect_opensky(
        boxes, tmp_path / "regions.json", tmp_path / "credits.json", now, router, refresh
    )


def reply(credits_left: int, body: bytes | None = None) -> FakeResponse:
    return FakeResponse(body or opensky_body(), {"X-Rate-Limit-Remaining": str(credits_left)})


def refused(headers: dict) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://opensky-network.org", 429, "x", headers, io.BytesIO(b""))  # ty: ignore[invalid-argument-type]


@pytest.mark.parametrize(
    ("area_box", "credits"),
    [
        ((0, 0, 5, 5), 1),
        ((0, 0, 1, 26), 2),
        ((0, 0, 10, 10), 2),
        ((0, 0, 10, 10.1), 3),
        ((0, 0, 20, 20), 3),
        ((0, 0, 20, 20.1), 4),
        ((-90, -180, 90, 180), 4),
    ],
)
def test_the_credit_cost_follows_the_area_tiers(area_box, credits: int) -> None:
    assert world_events.credit_cost(area_box) == credits


def test_the_box_is_widened_and_clipped_to_the_globe() -> None:
    assert world_events.expanded((10, 20, 12, 22), 8) == (2, 12, 20, 30)
    assert world_events.expanded((-85, -175, 85, 175), 8) == (-90, -180, 90, 180)


@pytest.mark.parametrize(
    ("icao24", "expected"),
    [
        ("ae0000", True),
        ("AE1234", True),
        ("afffff", True),
        ("adffff", False),
        ("b00000", False),
        ("80ffff", False),
        ("zzzzzz", False),
        ("", False),
    ],
)
def test_only_the_us_military_block_is_identified(icao24: str, expected: bool) -> None:
    assert world_events.is_us_military(icao24) is expected


def test_only_us_military_states_are_kept_and_converted() -> None:
    body = opensky_body(
        state("ae1111", 44.5, 27.0, 200.0, 90.0),
        state("a00001", 44.5, 27.0, 200.0, 90.0),
        state("ae2222", 44.5, 27.0, 200.0, 90.0, ground=True),
        ["ae3333"],
        "not a state",
    )

    planes = world_events.parse_opensky(body.decode())

    assert len(planes) == 2
    assert planes[0]["speed_kt"] == pytest.approx(200 * 1.943844)
    assert planes[0]["track"] == 90.0
    assert [p["ground"] for p in planes] == [False, True]


def test_a_missing_state_list_is_empty_and_a_bad_body_is_an_error() -> None:
    assert world_events.parse_opensky('{"time": 1, "states": null}') == []
    with pytest.raises(world_events.FetchError):
        world_events.parse_opensky("nope")


def test_opensky_counts_inside_and_approaching_us_military_aircraft(tmp_path: Path) -> None:
    body = opensky_body(
        state("ae0001", 52.0, 26.0, 200.0, 10.0),
        state("ae0002", 44.5, 27.0, 200.0, 90.0),
        state("a00003", 52.0, 26.0, 200.0, 10.0),
    )

    result = sky(Router(opensky=[reply(396, body)]), tmp_path)

    region = result["regions"][0]
    assert (region["count"], region["approaching"], region["cached"]) == (1, 1, False)
    assert result["source"] == "OpenSky Network"
    assert "US military" in result["identified_as"]
    assert "floor" in result["coverage_note"]


def test_one_request_per_region_over_the_widened_box_and_the_credits_are_recorded(tmp_path: Path) -> None:
    router = Router(opensky=[reply(396)])

    result = sky(router, tmp_path)

    assert len(router.requests) == 1
    url = router.requests[0].full_url
    assert "lamin=15.0" in url
    assert "lomax=68.0" in url
    assert result["regions"][0]["credits"] == 4
    assert result["credits_spent_this_run"] == 4
    assert result["credits_used_24h"] == 4
    assert result["remaining_reported"] == 396


def test_a_cached_region_costs_no_request_and_no_credits(tmp_path: Path) -> None:
    sky(Router(opensky=[reply(396)]), tmp_path)
    router = Router()

    result = sky(router, tmp_path, now=NOW + timedelta(minutes=14))

    assert router.requests == []
    assert result["regions"][0]["cached"] is True
    assert result["regions"][0]["credits"] == 0
    assert result["credits_spent_this_run"] == 0


def test_a_region_is_asked_again_after_fifteen_minutes_or_on_refresh(tmp_path: Path) -> None:
    sky(Router(opensky=[reply(396)]), tmp_path)
    later = Router(opensky=[reply(392)])
    sky(later, tmp_path, now=NOW + timedelta(minutes=16))
    forced = Router(opensky=[reply(388)])

    sky(forced, tmp_path, now=NOW + timedelta(minutes=17), refresh=True)

    assert len(later.requests) == 1
    assert len(forced.requests) == 1


def test_the_budget_is_half_of_the_daily_allowance() -> None:
    assert world_events.OPENSKY_BUDGET == 200


def test_credits_spent_in_the_last_day_stop_a_new_request_at_the_budget(tmp_path: Path) -> None:
    ledger = world_events.CreditLedger(tmp_path / "credits.json")
    ledger.spends = [(NOW - timedelta(hours=2), 198)]
    ledger.save()
    router = Router(opensky=[reply(396)])

    result = sky(router, tmp_path)

    assert router.requests == []
    assert "budget of 200" in result["errors"][0]
    assert result["regions"] == []


def test_credits_older_than_a_day_do_not_count(tmp_path: Path) -> None:
    ledger = world_events.CreditLedger(tmp_path / "credits.json")
    ledger.spends = [(NOW - timedelta(hours=25), 198)]
    ledger.save()

    result = sky(Router(opensky=[reply(396)]), tmp_path)

    assert result["errors"] == []
    assert result["credits_used_24h"] == 4


def test_the_script_keeps_a_hundred_credits_by_the_headers_count(tmp_path: Path) -> None:
    ledger = world_events.CreditLedger(tmp_path / "credits.json")
    ledger.remaining, ledger.remaining_at = 102, NOW - timedelta(hours=1)
    ledger.save()
    router = Router(opensky=[reply(98)])

    result = sky(router, tmp_path)

    assert router.requests == []
    assert "keeps 100" in result["errors"][0]


def test_a_remaining_count_older_than_a_day_is_ignored(tmp_path: Path) -> None:
    ledger = world_events.CreditLedger(tmp_path / "credits.json")
    ledger.remaining, ledger.remaining_at = 5, NOW - timedelta(hours=30)
    ledger.save()

    result = sky(Router(opensky=[reply(396)]), tmp_path)

    assert result["errors"] == []


def test_a_refusal_with_a_wait_blocks_further_requests_until_then(tmp_path: Path) -> None:
    first = sky(Router(opensky=[refused({"X-Rate-Limit-Retry-After-Seconds": "600"})]), tmp_path)
    router = Router(opensky=[reply(396)])

    second = sky(router, tmp_path, now=NOW + timedelta(minutes=5))
    third = sky(Router(opensky=[reply(396)]), tmp_path, now=NOW + timedelta(minutes=11))

    assert "slow down" in first["errors"][0]
    assert router.requests == []
    assert "asked for a pause" in second["errors"][0]
    assert third["errors"] == []


def test_a_refusal_without_a_wait_blocks_for_an_hour(tmp_path: Path) -> None:
    sky(Router(opensky=[http_error(429)]), tmp_path)
    router = Router(opensky=[reply(396)])

    blocked = sky(router, tmp_path, now=NOW + timedelta(minutes=59))
    free = sky(Router(opensky=[reply(396)]), tmp_path, now=NOW + timedelta(minutes=61))

    assert router.requests == []
    assert "asked for a pause" in blocked["errors"][0]
    assert free["errors"] == []


def test_a_failed_request_costs_no_credits_and_the_next_region_is_still_tried(tmp_path: Path) -> None:
    router = Router(opensky=[http_error(500), reply(396)])
    boxes = {"persian-gulf": GULF, "red-sea": world_events.REGIONS["red-sea"]}

    result = sky(router, tmp_path, boxes)

    assert [r["region"] for r in result["regions"]] == ["red-sea"]
    assert result["credits_spent_this_run"] == 4
    assert result["errors"][0].startswith("persian-gulf:")


def test_at_most_four_regions_are_checked_a_run(tmp_path: Path) -> None:
    names = ["persian-gulf", "red-sea", "baltic", "black-sea", "greenland"]
    boxes = {name: world_events.REGIONS[name] for name in names}
    router = Router(opensky=[reply(396) for _ in names])

    result = sky(router, tmp_path, boxes)

    assert len(router.requests) == 4
    assert len(result["regions"]) == 4
    assert any("only the first 4" in error for error in result["errors"])


def test_a_damaged_credit_ledger_cuts_the_budget_to_a_quarter(tmp_path: Path) -> None:
    (tmp_path / "credits.json").write_text("garbage", encoding="utf-8")
    ledger = world_events.CreditLedger.load(tmp_path / "credits.json", NOW)
    ledger.spends = [(NOW, 48)]

    assert ledger.damaged is True
    assert "budget of 50" in (ledger.refusal(NOW, 4) or "")
    assert ledger.refusal(NOW, 2) is None


def test_a_damaged_credit_ledger_is_named_in_the_result(tmp_path: Path) -> None:
    (tmp_path / "credits.json").write_text("garbage", encoding="utf-8")

    result = sky(Router(opensky=[reply(396)]), tmp_path)

    assert any("ledger was damaged" in error for error in result["errors"])


def test_the_credit_ledger_survives_a_save_and_load(tmp_path: Path) -> None:
    ledger = world_events.CreditLedger(tmp_path / "credits.json")
    ledger.spend(NOW, 4, 396)
    ledger.block(NOW + timedelta(minutes=10))
    ledger.save()

    loaded = world_events.CreditLedger.load(tmp_path / "credits.json", NOW)

    assert loaded.used(NOW) == 4
    assert loaded.remaining == 396
    assert loaded.blocked_until == NOW + timedelta(minutes=10)


def test_the_opensky_output_has_no_position_callsign_or_address(tmp_path: Path) -> None:
    body = opensky_body(state("ae0001", 52.0, 26.0, 200.0, 10.0))

    rendered = json.dumps(sky(Router(opensky=[reply(396, body)]), tmp_path))

    for secret in ("CALLSIGN", "ae0001", "52.0", "26.0"):
        assert secret not in rendered


def test_main_with_opensky_asks_both_networks_and_reports_both(tmp_path: Path, capsys) -> None:
    router = Router(adsb=[aircraft_list(plane("C17", 26.0, 52.0))], opensky=[reply(396)])

    code = run(["--region", "persian-gulf", "--opensky"], tmp_path, router)

    printed = json.loads(capsys.readouterr().out)
    assert code == 0
    assert printed["aircraft"]["regions"][0]["count"] == 1
    assert printed["aircraft_opensky"]["regions"][0]["region"] == "persian-gulf"
    assert len(router.calls("opensky")) == 1


def test_main_without_opensky_never_calls_it(tmp_path: Path) -> None:
    router = Router(adsb=[aircraft_list()])

    run(["--region", "persian-gulf"], tmp_path, router)

    assert router.calls("opensky") == []


def test_main_exits_one_when_opensky_failed(tmp_path: Path) -> None:
    router = Router(adsb=[aircraft_list()], opensky=[http_error(500)])

    assert run(["--region", "persian-gulf", "--opensky"], tmp_path, router) == 1
