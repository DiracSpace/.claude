import io
import json
import sys
import urllib.error
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import banxico_series  # noqa: E402

TOKEN = "a1B2" * 16
NOW = datetime(2026, 10, 5, 18, 0, 0, tzinfo=UTC)


def payload(series_id: str, title: str, date: str = "02/10/2026", value: str = "18.5123") -> bytes:
    body = {"bmx": {"series": [{"idSerie": series_id, "titulo": title, "datos": [{"fecha": date, "dato": value}]}]}}
    return json.dumps(body).encode("utf-8")


class Responder:
    """Stands in for urlopen: answers each series id from a table, and records what it was sent."""

    def __init__(self, answers: Mapping[str, bytes | Exception]) -> None:
        self.answers = answers
        self.requests: list = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        series_id = request.full_url.split("/series/")[1].split("/")[0]
        answer = self.answers[series_id]
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)


def http_error(code: int, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://example.test", code, "x", {}, io.BytesIO(body))  # ty: ignore[invalid-argument-type]


def all_answers() -> dict[str, bytes | Exception]:
    return {
        "SF43718": payload("SF43718", "Pesos por Dólar. FIX."),
        "SF60633": payload("SF60633", "Cetes a 28 días", value="7.1"),
        "SF60648": payload("SF60648", "TIIE a 28 días", value="7.5"),
    }


def cached_entry(value: float = 19.0, hours_ago: float = 1, title: str = "FIX") -> dict:
    return {
        "title": title,
        "date": "2026-10-05",
        "value": value,
        "queried_at": (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def test_collects_every_default_series_with_source_and_time() -> None:
    result, code = banxico_series.collect(list(banxico_series.DEFAULT_SERIES), TOKEN, Responder(all_answers()), NOW)

    assert code == 0
    assert result["source"].startswith("Banco de M")
    assert result["source_url"] == "https://www.banxico.org.mx/SieAPIRest/service/v1/"
    assert result["fetched_at"] == "2026-10-05T18:00:00Z"
    assert [(s["alias"], s["id"], s["date"], s["value"]) for s in result["series"]] == [
        ("FIX", "SF43718", "2026-10-02", 18.5123),
        ("CETES28", "SF60633", "2026-10-02", 7.1),
        ("TIIE28", "SF60648", "2026-10-02", 7.5),
    ]
    assert all(s["cached"] is False and s["stale"] is False for s in result["series"])
    assert all(s["queried_at"] == "2026-10-05T18:00:00Z" for s in result["series"])
    assert result["errors"] == []
    assert result["warnings"] == []


def test_sends_the_token_in_the_header_and_never_in_the_output() -> None:
    responder = Responder(all_answers())

    result, _ = banxico_series.collect(["FIX"], TOKEN, responder, NOW)

    assert responder.requests[0].get_header("Bmx-token") == TOKEN
    assert TOKEN not in json.dumps(result)
    assert responder.requests[0].full_url.endswith("/series/SF43718/datos/oportuno")


def test_warns_when_a_title_does_not_match_the_alias() -> None:
    answers = all_answers()
    answers["SF60648"] = payload("SF60648", "Reservas internacionales")

    result, code = banxico_series.collect(["TIIE28"], TOKEN, Responder(answers), NOW)

    assert code == 0
    assert any("TIIE28" in warning for warning in result["warnings"])


def test_a_plain_series_id_has_no_alias_and_no_title_check() -> None:
    answers = {"SF43783": payload("SF43783", "Anything")}

    result, code = banxico_series.collect(["sf43783"], TOKEN, Responder(answers), NOW)

    assert code == 0
    assert result["series"][0]["alias"] is None
    assert result["warnings"] == []


def test_some_series_failing_exits_one_and_keeps_the_others() -> None:
    answers = all_answers()
    answers["SF60633"] = http_error(500)

    result, code = banxico_series.collect(["FIX", "CETES28"], TOKEN, Responder(answers), NOW)

    assert code == 1
    assert [s["alias"] for s in result["series"]] == ["FIX"]
    assert "SF60633" in result["errors"][0]


def test_every_series_failing_exits_three() -> None:
    answers = {sid: http_error(403) for sid in ("SF43718", "SF60633", "SF60648")}

    result, code = banxico_series.collect(list(banxico_series.DEFAULT_SERIES), TOKEN, Responder(answers), NOW)

    assert code == 3
    assert result["series"] == []
    assert all("token was rejected" in error for error in result["errors"])


def test_limit_response_tells_how_long_to_wait() -> None:
    answers = {"SF43718": http_error(400, json.dumps({"secondsToReset": 120}).encode())}

    result, _ = banxico_series.collect(["FIX"], TOKEN, Responder(answers), NOW)

    assert "try again in 120 seconds" in result["errors"][0]


def test_network_failure_is_reported_without_a_traceback() -> None:
    answers = {"SF43718": urllib.error.URLError("offline")}

    result, code = banxico_series.collect(["FIX"], TOKEN, Responder(answers), NOW)

    assert code == 3
    assert "could not be reached" in result["errors"][0]


@pytest.mark.parametrize("value", ["N/E", "", "abc"])
def test_unavailable_value_is_an_error_not_a_zero(value: str) -> None:
    answers = {"SF43718": payload("SF43718", "FIX", value=value)}

    result, code = banxico_series.collect(["FIX"], TOKEN, Responder(answers), NOW)

    assert code == 3
    assert "no usable latest value" in result["errors"][0]


def test_title_whitespace_is_collapsed() -> None:
    padded = "Tipo de cambio          Pesos por dólar   FIX \n"
    answers = {"SF43718": payload("SF43718", padded)}

    result, _ = banxico_series.collect(["FIX"], TOKEN, Responder(answers), NOW)

    assert result["series"][0]["title"] == "Tipo de cambio Pesos por dólar FIX"


def test_value_with_thousands_separator_is_read() -> None:
    answers = {"SF43718": payload("SF43718", "FIX", value="1,234.50")}

    result, _ = banxico_series.collect(["FIX"], TOKEN, Responder(answers), NOW)

    assert result["series"][0]["value"] == 1234.5


@pytest.mark.parametrize("name", ["../x", "SF", "SF1234567", "a/b", "", "FIX2"])
def test_rejects_a_name_that_is_neither_alias_nor_id(name: str) -> None:
    with pytest.raises(ValueError):
        banxico_series.resolve_series(name)


def test_token_comes_from_the_environment_before_the_file(tmp_path: Path) -> None:
    file = tmp_path / "token"
    file.write_text("b" * 64, encoding="utf-8")

    assert banxico_series.load_token(file, {"SIE_API_TOKEN": TOKEN}) == TOKEN
    assert banxico_series.load_token(file, {}) == "b" * 64


@pytest.mark.parametrize("raw", ["", "short", "x" * 63, "x" * 65, "x" * 63 + "!"])
def test_a_missing_or_malformed_token_is_refused(tmp_path: Path, raw: str) -> None:
    with pytest.raises(banxico_series.TokenError) as error:
        banxico_series.load_token(tmp_path / "none", {"SIE_API_TOKEN": raw})

    assert raw not in str(error.value) or raw == ""


def test_budgets_stay_at_half_of_the_official_limits() -> None:
    assert banxico_series.OFFICIAL_PER_MINUTE == 80
    assert banxico_series.OFFICIAL_PER_DAY == 40_000
    assert banxico_series.MINUTE_BUDGET == 40
    assert banxico_series.DAY_BUDGET == 20_000


def test_refuses_a_run_that_would_pass_the_minute_budget() -> None:
    ledger = banxico_series.Ledger(requests=[NOW - timedelta(seconds=10)] * banxico_series.MINUTE_BUDGET)
    responder = Responder(all_answers())

    result, code = banxico_series.collect(["FIX"], TOKEN, responder, NOW, ledger)

    assert code == 4
    assert responder.requests == []
    assert "nothing was sent" in result["errors"][0]


def test_requests_older_than_a_minute_do_not_count_against_the_minute_budget() -> None:
    ledger = banxico_series.Ledger(requests=[NOW - timedelta(minutes=2)] * banxico_series.MINUTE_BUDGET)

    _, code = banxico_series.collect(["FIX"], TOKEN, Responder(all_answers()), NOW, ledger)

    assert code == 0


def test_refuses_a_run_that_would_pass_the_daily_budget() -> None:
    earlier_today = NOW - timedelta(hours=3)
    ledger = banxico_series.Ledger(requests=[earlier_today] * banxico_series.DAY_BUDGET)
    responder = Responder(all_answers())

    result, code = banxico_series.collect(["FIX"], TOKEN, responder, NOW, ledger)

    assert code == 4
    assert responder.requests == []
    assert "today" in result["errors"][0]


def test_the_day_is_the_calendar_day_in_mexico_city() -> None:
    # 05:00 UTC is 23:00 of the previous day in Mexico City, so these requests belong to another day.
    now = datetime(2026, 10, 5, 8, 0, 0, tzinfo=UTC)  # 02:00 in Mexico City
    yesterday_in_mexico = datetime(2026, 10, 5, 5, 0, 0, tzinfo=UTC)
    ledger = banxico_series.Ledger(requests=[yesterday_in_mexico] * banxico_series.DAY_BUDGET)

    _, code = banxico_series.collect(["FIX"], TOKEN, Responder(all_answers()), now, ledger)

    assert code == 0


def test_every_request_is_recorded_in_the_ledger() -> None:
    ledger = banxico_series.Ledger()

    banxico_series.collect(list(banxico_series.DEFAULT_SERIES), TOKEN, Responder(all_answers()), NOW, ledger)

    assert ledger.requests == [NOW, NOW, NOW]


def test_a_refused_query_blocks_further_requests_until_the_reset() -> None:
    ledger = banxico_series.Ledger()
    answers = {"SF43718": http_error(400, json.dumps({"secondsToReset": 300}).encode())}
    banxico_series.collect(["FIX"], TOKEN, Responder(answers), NOW, ledger)
    responder = Responder(all_answers())

    result, code = banxico_series.collect(["FIX"], TOKEN, responder, NOW + timedelta(seconds=60), ledger)

    assert code == 4
    assert responder.requests == []
    assert "blocked" in result["errors"][0]


def test_the_block_ends_at_the_reset() -> None:
    ledger = banxico_series.Ledger(blocked_until=NOW + timedelta(seconds=300))

    _, code = banxico_series.collect(["FIX"], TOKEN, Responder(all_answers()), NOW + timedelta(seconds=301), ledger)

    assert code == 0


def test_ledger_survives_a_save_and_load(tmp_path: Path) -> None:
    path = tmp_path / "cache" / "usage.json"
    ledger = banxico_series.Ledger(path=path, requests=[NOW], blocked_until=NOW + timedelta(seconds=30))
    ledger.save()

    loaded = banxico_series.Ledger.load(path, NOW)

    assert loaded.requests == [NOW]
    assert loaded.blocked_until == NOW + timedelta(seconds=30)


def test_ledger_drops_requests_older_than_two_days(tmp_path: Path) -> None:
    path = tmp_path / "usage.json"
    old = NOW - timedelta(days=3)
    banxico_series.Ledger(path=path, requests=[old, NOW]).save()

    assert banxico_series.Ledger.load(path, NOW).requests == [NOW]


@pytest.mark.parametrize("content", ["not json", '{"requests": ["nope"]}', "[]", '{"requests": 5}'])
def test_a_damaged_ledger_starts_empty_instead_of_crashing(tmp_path: Path, content: str) -> None:
    path = tmp_path / "usage.json"
    path.write_text(content, encoding="utf-8")

    loaded = banxico_series.Ledger.load(path, NOW)

    assert loaded.requests == []
    assert loaded.blocked_until is None


def test_a_fresh_cached_value_is_served_without_a_request() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(19.0, hours_ago=1)})
    ledger = banxico_series.Ledger()
    responder = Responder({})

    result, code = banxico_series.collect(["FIX"], TOKEN, responder, NOW, ledger, cache)

    assert code == 0
    assert responder.requests == []
    assert ledger.requests == []
    assert result["series"][0]["value"] == 19.0
    assert result["series"][0]["cached"] is True
    assert result["series"][0]["stale"] is False


def test_an_expired_cached_value_is_fetched_again_and_replaced() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(19.0, hours_ago=13)})
    responder = Responder(all_answers())

    result, _ = banxico_series.collect(["FIX"], TOKEN, responder, NOW, banxico_series.Ledger(), cache)

    assert len(responder.requests) == 1
    assert result["series"][0]["value"] == 18.5123
    assert result["series"][0]["cached"] is False
    assert cache.entries["SF43718"]["queried_at"] == "2026-10-05T18:00:00Z"
    assert cache.entries["SF43718"]["value"] == 18.5123


def test_cetes_stays_fresh_for_a_day_but_fix_and_tiie_for_half_of_one() -> None:
    entries = {
        "SF43718": cached_entry(hours_ago=13),
        "SF60633": cached_entry(hours_ago=13),
        "SF60648": cached_entry(hours_ago=13),
    }
    responder = Responder(all_answers())

    banxico_series.collect(
        list(banxico_series.DEFAULT_SERIES),
        TOKEN,
        responder,
        NOW,
        banxico_series.Ledger(),
        banxico_series.Cache(entries=entries),
    )

    queried = sorted(request.full_url.split("/series/")[1].split("/")[0] for request in responder.requests)
    assert queried == ["SF43718", "SF60648"]


def test_a_plain_series_id_uses_the_default_freshness() -> None:
    cache = banxico_series.Cache(entries={"SF61745": cached_entry(hours_ago=11)})

    _, code = banxico_series.collect(["SF61745"], TOKEN, Responder({}), NOW, banxico_series.Ledger(), cache)

    assert code == 0


def test_max_age_overrides_every_freshness() -> None:
    cache = banxico_series.Cache(entries={"SF60633": cached_entry(hours_ago=2)})
    responder = Responder(all_answers())

    banxico_series.collect(
        ["CETES28"], TOKEN, responder, NOW, banxico_series.Ledger(), cache, max_age=timedelta(hours=1)
    )

    assert len(responder.requests) == 1


def test_refresh_asks_banxico_even_for_a_fresh_value() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(hours_ago=0.1)})
    responder = Responder(all_answers())

    result, _ = banxico_series.collect(["FIX"], TOKEN, responder, NOW, banxico_series.Ledger(), cache, refresh=True)

    assert len(responder.requests) == 1
    assert result["series"][0]["cached"] is False


def test_refresh_still_obeys_the_budget() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(hours_ago=0.1)})
    ledger = banxico_series.Ledger(requests=[NOW] * banxico_series.MINUTE_BUDGET)
    responder = Responder(all_answers())

    result, code = banxico_series.collect(["FIX"], TOKEN, responder, NOW, ledger, cache, refresh=True)

    assert code == 4
    assert responder.requests == []
    assert result["series"][0]["value"] == 19.0


def test_a_failed_refresh_serves_the_last_value_marked_stale() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(19.0, hours_ago=30)})
    responder = Responder({"SF43718": urllib.error.URLError("offline")})

    result, code = banxico_series.collect(["FIX"], TOKEN, responder, NOW, banxico_series.Ledger(), cache)

    assert code == 3
    assert result["series"][0]["value"] == 19.0
    assert result["series"][0]["stale"] is True
    assert "could not be reached" in result["errors"][0]


def test_one_fresh_and_one_failed_refresh_exits_one() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(hours_ago=1), "SF60648": cached_entry(hours_ago=30)})
    responder = Responder({"SF60648": http_error(500)})

    result, code = banxico_series.collect(["FIX", "TIIE28"], TOKEN, responder, NOW, banxico_series.Ledger(), cache)

    assert code == 1
    assert [(s["alias"], s["stale"]) for s in result["series"]] == [("FIX", False), ("TIIE28", True)]


def test_a_budget_refusal_still_serves_cached_values() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(19.0, hours_ago=30)})
    ledger = banxico_series.Ledger(blocked_until=NOW + timedelta(hours=1))
    responder = Responder({})

    result, code = banxico_series.collect(["FIX"], TOKEN, responder, NOW, ledger, cache)

    assert code == 4
    assert responder.requests == []
    assert result["series"][0]["stale"] is True


def test_fresh_values_are_served_even_while_the_token_is_blocked() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(hours_ago=1)})
    ledger = banxico_series.Ledger(blocked_until=NOW + timedelta(hours=1))

    result, code = banxico_series.collect(["FIX"], TOKEN, Responder({}), NOW, ledger, cache)

    assert code == 0
    assert result["errors"] == []


def test_only_the_series_that_need_fetching_count_against_the_budget() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(hours_ago=1), "SF60633": cached_entry(hours_ago=1)})
    ledger = banxico_series.Ledger(requests=[NOW] * (banxico_series.MINUTE_BUDGET - 1))

    _, code = banxico_series.collect(
        list(banxico_series.DEFAULT_SERIES), TOKEN, Responder(all_answers()), NOW, ledger, cache
    )

    assert code == 0


def test_cache_survives_a_save_and_load(tmp_path: Path) -> None:
    path = tmp_path / "cache" / "series.json"
    cache = banxico_series.Cache(path=path, entries={"SF43718": cached_entry(19.0)})
    cache.save()

    assert banxico_series.Cache.load(path).entries == cache.entries


@pytest.mark.parametrize("content", ["not json", "[]", "5", '{"SF43718": "nope"}', '{"SF43718": {"value": 1}}'])
def test_a_damaged_cache_starts_empty_instead_of_crashing(tmp_path: Path, content: str) -> None:
    path = tmp_path / "series.json"
    path.write_text(content, encoding="utf-8")

    assert banxico_series.Cache.load(path).entries == {}


def test_a_bad_entry_is_dropped_and_a_good_one_kept(tmp_path: Path) -> None:
    path = tmp_path / "series.json"
    path.write_text(json.dumps({"SF43718": cached_entry(), "SF60633": {"value": "x"}}), encoding="utf-8")

    assert list(banxico_series.Cache.load(path).entries) == ["SF43718"]


def test_a_cached_entry_dated_in_the_future_is_not_fresh() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(hours_ago=-5)})

    assert cache.fresh("SF43718", NOW, timedelta(hours=12)) is None


def test_cache_holds_no_token(tmp_path: Path) -> None:
    cache = banxico_series.Cache(path=tmp_path / "series.json")

    banxico_series.collect(["FIX"], TOKEN, Responder(all_answers()), NOW, banxico_series.Ledger(), cache)

    assert TOKEN not in (tmp_path / "series.json").read_text(encoding="utf-8")


def files(tmp_path: Path) -> list[str]:
    return [
        "--usage-file",
        str(tmp_path / "usage.json"),
        "--cache-file",
        str(tmp_path / "series.json"),
    ]


def test_main_prints_json_writes_the_output_and_returns_zero(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("SIE_API_TOKEN", TOKEN)
    target = tmp_path / "out" / "rates.json"

    code = banxico_series.main(["--series", "FIX", "--output", str(target), *files(tmp_path)], Responder(all_answers()))

    printed = json.loads(capsys.readouterr().out)
    assert code == 0
    assert printed["series"][0]["alias"] == "FIX"
    assert json.loads(target.read_text(encoding="utf-8")) == printed
    assert TOKEN not in target.read_text(encoding="utf-8")
    assert len(json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))["requests"]) == 1


def test_main_serves_the_second_run_from_the_cache(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("SIE_API_TOKEN", TOKEN)
    first = Responder(all_answers())
    second = Responder({})

    banxico_series.main(["--series", "FIX", *files(tmp_path)], first)
    capsys.readouterr()
    code = banxico_series.main(["--series", "FIX", *files(tmp_path)], second)

    printed = json.loads(capsys.readouterr().out)
    assert code == 0
    assert len(first.requests) == 1
    assert second.requests == []
    assert printed["series"][0]["cached"] is True
    assert len(json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))["requests"]) == 1


def test_main_refresh_flag_asks_again(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("SIE_API_TOKEN", TOKEN)
    banxico_series.main(["--series", "FIX", *files(tmp_path)], Responder(all_answers()))
    capsys.readouterr()
    again = Responder(all_answers())

    banxico_series.main(["--series", "FIX", "--refresh", *files(tmp_path)], again)

    assert len(again.requests) == 1


@pytest.mark.parametrize("hours", ["0", "-1", "abc"])
def test_main_rejects_a_bad_max_age(tmp_path: Path, monkeypatch, hours: str) -> None:
    monkeypatch.setenv("SIE_API_TOKEN", TOKEN)

    with pytest.raises(SystemExit) as exit_info:
        banxico_series.main(["--series", "FIX", "--max-age-hours", hours, *files(tmp_path)], Responder({}))

    assert exit_info.value.code == 2


def test_main_writes_nothing_when_every_series_failed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SIE_API_TOKEN", TOKEN)
    target = tmp_path / "rates.json"

    code = banxico_series.main(
        ["--series", "FIX", "--output", str(target), *files(tmp_path)],
        Responder({"SF43718": http_error(403)}),
    )

    assert code == 3
    assert not target.exists()


def test_main_exits_two_without_a_token(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("SIE_API_TOKEN", raising=False)

    code = banxico_series.main(["--token-file", str(tmp_path / "none"), *files(tmp_path)], Responder({}))

    assert code == 2
    assert "no token" in capsys.readouterr().err


def test_main_exits_two_for_a_bad_series_name(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SIE_API_TOKEN", TOKEN)

    assert banxico_series.main(["--series", "../etc", *files(tmp_path)], Responder({})) == 2


def test_a_wrong_title_on_a_fresh_cached_value_still_warns() -> None:
    wrong = cached_entry(1.0, hours_ago=1, title="Reservas internacionales")
    cache = banxico_series.Cache(entries={"SF60648": wrong})

    result, code = banxico_series.collect(["TIIE28"], TOKEN, Responder({}), NOW, banxico_series.Ledger(), cache)

    assert code == 0
    assert result["series"][0]["cached"] is True
    assert any("TIIE28" in warning and "Reservas" in warning for warning in result["warnings"])


def test_a_wrong_title_on_a_stale_cached_value_still_warns() -> None:
    wrong = cached_entry(1.0, hours_ago=30, title="Reservas internacionales")
    cache = banxico_series.Cache(entries={"SF60648": wrong})

    result, _ = banxico_series.collect(
        ["TIIE28"], TOKEN, Responder({"SF60648": http_error(500)}), NOW, banxico_series.Ledger(), cache
    )

    assert result["series"][0]["stale"] is True
    assert any("TIIE28" in warning for warning in result["warnings"])


def test_a_wrong_title_warns_when_a_refusal_serves_the_cache() -> None:
    wrong = cached_entry(1.0, hours_ago=30, title="Reservas internacionales")
    cache = banxico_series.Cache(entries={"SF60648": wrong})
    ledger = banxico_series.Ledger(blocked_until=NOW + timedelta(hours=1))

    result, code = banxico_series.collect(["TIIE28"], TOKEN, Responder({}), NOW, ledger, cache)

    assert code == 4
    assert any("TIIE28" in warning for warning in result["warnings"])


def test_a_correct_title_on_a_cached_value_does_not_warn() -> None:
    cache = banxico_series.Cache(entries={"SF43718": cached_entry(hours_ago=1, title="Pesos por dólar FIX")})

    result, _ = banxico_series.collect(["FIX"], TOKEN, Responder({}), NOW, banxico_series.Ledger(), cache)

    assert result["warnings"] == []


def test_a_missing_state_file_is_not_damaged(tmp_path: Path) -> None:
    assert banxico_series.Ledger.load(tmp_path / "none.json", NOW).damaged is False
    assert banxico_series.Cache.load(tmp_path / "none.json").damaged is False


@pytest.mark.parametrize("content", ["not json", "[]", '{"requests": ["nope"]}', '{"requests": 5}'])
def test_a_damaged_ledger_is_flagged(tmp_path: Path, content: str) -> None:
    path = tmp_path / "usage.json"
    path.write_text(content, encoding="utf-8")

    assert banxico_series.Ledger.load(path, NOW).damaged is True


def test_a_damaged_ledger_is_reported_and_the_budget_is_cut_to_a_quarter() -> None:
    ledger = banxico_series.Ledger(damaged=True)
    answers = {f"SF{number}": payload(f"SF{number}", "x") for number in range(100, 112)}
    names = [f"SF{number}" for number in range(100, 112)]

    result, code = banxico_series.collect(names, TOKEN, Responder(answers), NOW, ledger)

    assert code == 4
    assert any("ledger was damaged" in warning for warning in result["warnings"])
    assert "budget of 10" in result["errors"][0]


def test_a_damaged_ledger_still_allows_a_small_run() -> None:
    ledger = banxico_series.Ledger(damaged=True)

    result, code = banxico_series.collect(
        list(banxico_series.DEFAULT_SERIES), TOKEN, Responder(all_answers()), NOW, ledger
    )

    assert code == 0
    assert any("ledger was damaged" in warning for warning in result["warnings"])


@pytest.mark.parametrize("content", ["not json", "[]", "5"])
def test_a_damaged_cache_is_flagged_and_reported(tmp_path: Path, content: str) -> None:
    path = tmp_path / "series.json"
    path.write_text(content, encoding="utf-8")
    cache = banxico_series.Cache.load(path)

    result, code = banxico_series.collect(["FIX"], TOKEN, Responder(all_answers()), NOW, banxico_series.Ledger(), cache)

    assert cache.damaged is True
    assert code == 0
    assert any("cache was damaged" in warning for warning in result["warnings"])


def test_a_dropped_cache_entry_marks_the_cache_damaged(tmp_path: Path) -> None:
    path = tmp_path / "series.json"
    path.write_text(json.dumps({"SF43718": cached_entry(), "SF60633": {"value": "x"}}), encoding="utf-8")

    assert banxico_series.Cache.load(path).damaged is True


def test_a_series_named_by_alias_and_by_id_is_fetched_once() -> None:
    responder = Responder(all_answers())
    ledger = banxico_series.Ledger()

    result, _ = banxico_series.collect(["FIX", "SF43718"], TOKEN, responder, NOW, ledger)

    assert len(responder.requests) == 1
    assert len(ledger.requests) == 1
    assert [(s["id"], s["alias"]) for s in result["series"]] == [("SF43718", "FIX")]


def test_deduplication_keeps_the_alias_even_when_the_id_comes_first() -> None:
    result, _ = banxico_series.collect(["sf43718", "FIX"], TOKEN, Responder(all_answers()), NOW)

    assert [(s["id"], s["alias"]) for s in result["series"]] == [("SF43718", "FIX")]


def test_saving_state_leaves_no_temporary_file(tmp_path: Path) -> None:
    path = tmp_path / "cache" / "series.json"

    banxico_series.Cache(path=path, entries={"SF43718": cached_entry()}).save()

    assert sorted(item.name for item in path.parent.iterdir()) == ["series.json"]


def test_a_failed_write_keeps_the_old_file_and_removes_the_temporary_one(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "series.json"
    path.write_text('{"keep": true}', encoding="utf-8")

    def broken_replace(source, destination):
        raise OSError("disk full")

    monkeypatch.setattr(banxico_series.os, "replace", broken_replace)

    with pytest.raises(OSError):
        banxico_series.write_json(path, {"new": 1})

    assert json.loads(path.read_text(encoding="utf-8")) == {"keep": True}
    assert sorted(item.name for item in tmp_path.iterdir()) == ["series.json"]


def test_state_that_cannot_be_saved_is_a_warning_and_does_not_stop_the_run(tmp_path: Path, monkeypatch) -> None:
    def broken_replace(source, destination):
        raise OSError("read-only")

    monkeypatch.setattr(banxico_series.os, "replace", broken_replace)
    ledger = banxico_series.Ledger(path=tmp_path / "usage.json")
    cache = banxico_series.Cache(path=tmp_path / "series.json")

    result, code = banxico_series.collect(["FIX"], TOKEN, Responder(all_answers()), NOW, ledger, cache)

    assert code == 0
    assert result["series"][0]["value"] == 18.5123
    assert sum("could not be saved" in warning for warning in result["warnings"]) == 2


@pytest.mark.parametrize("entry", ["text", 5, None, {"title": "x"}, {"title": "x", "date": "d", "value": 1}])
def test_a_cache_entry_that_is_not_complete_is_dropped(tmp_path: Path, entry) -> None:
    path = tmp_path / "series.json"
    path.write_text(json.dumps({"SF43718": entry}), encoding="utf-8")

    assert banxico_series.Cache.load(path).entries == {}
