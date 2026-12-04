import json
import pickle
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gbm_http  # noqa: E402
from gbm_http import (  # noqa: E402
    Budget,
    Credentials,
    GbmClient,
    Ledger,
    Pacer,
    RequestCapError,
    Secret,
    ServiceError,
    SessionRefusedError,
    UnsafeRequestError,
    UsageError,
)

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c2lnbmF0dXJl"
ACCOUNT_URL = f"{gbm_http.API_HOST}/v2/contracts/0a1b2c3d-1111-2222-3333-444455556666/accounts"


def make_client(
    handler,
    tmp_path: Path,
    *,
    budget: Budget | None = None,
    ledger: Ledger | None = None,
    sleeps: list[float] | None = None,
) -> GbmClient:
    chosen: Budget = budget or Budget()
    recorded: list[float] = [] if sleeps is None else sleeps
    return GbmClient(
        Credentials(Secret(TOKEN), 19.4, -99.1),
        ledger=ledger or Ledger(path=tmp_path / "usage.json"),
        budget=chosen,
        pacer=Pacer(chosen, sleep=recorded.append, rng=random.Random(1)),
        transport=httpx.MockTransport(handler),
        now=lambda: NOW,
    )


def test_secret_never_shows_its_value() -> None:
    secret = Secret("hunter2-value")

    assert "hunter2" not in repr(secret)
    assert "hunter2" not in str(secret)
    assert f"{secret}" == "***"
    assert secret.reveal() == "hunter2-value"
    with pytest.raises(TypeError):
        json.dumps({"token": secret})
    with pytest.raises(TypeError):
        pickle.dumps(secret)


def test_redact_masks_tokens_emails_and_known_values() -> None:
    text = f'Authorization: Bearer {TOKEN} for jane@example.com, {{"password": "p4ss"}} account ABCD1234'

    cleaned = gbm_http.redact(text, known=("ABCD1234",))

    for leaked in (TOKEN, "jane@example.com", "p4ss", "ABCD1234"):
        assert leaked not in cleaned


def test_budget_from_env_can_only_lower_and_rejects_bad_values() -> None:
    assert Budget.from_env({"GBM_MAX_PER_MINUTE": "4"}).per_minute == 4
    assert Budget.from_env({"GBM_MAX_PER_MINUTE": "500"}).per_minute == 10
    assert Budget.from_env({}).per_day == 200
    with pytest.raises(UsageError, match="GBM_MAX_PER_DAY"):
        Budget.from_env({"GBM_MAX_PER_DAY": "0"})
    with pytest.raises(UsageError, match="whole number"):
        Budget.from_env({"GBM_MAX_DAYS_PER_RUN": "many"})


def test_ledger_refuses_the_eleventh_request_in_a_minute(tmp_path: Path) -> None:
    ledger = Ledger(path=tmp_path / "usage.json", requests=[NOW - timedelta(seconds=index) for index in range(10)])

    refusal = ledger.refusal(NOW, Budget())

    assert isinstance(refusal, RequestCapError)
    assert "10 requests a minute" in str(refusal)
    assert refusal.retry_after is not None and refusal.retry_after > NOW


def test_ledger_refuses_past_the_day_budget_and_allows_after_it() -> None:
    old = [NOW - timedelta(hours=2, minutes=index) for index in range(200)]
    assert Ledger(requests=old).refusal(NOW, Budget()) is not None
    assert Ledger(requests=old[:199]).refusal(NOW, Budget()) is None


def test_damaged_ledger_cuts_the_budget_to_a_quarter(tmp_path: Path) -> None:
    path = tmp_path / "usage.json"
    path.write_text("not json", encoding="utf-8")

    ledger = Ledger.load(path, NOW)
    ledger.requests = [NOW - timedelta(seconds=index) for index in range(2)]

    assert ledger.damaged is True
    assert ledger.refusal(NOW, Budget()) is not None


def test_ledger_roundtrips_and_a_block_holds(tmp_path: Path) -> None:
    path = tmp_path / "usage.json"
    ledger = Ledger(path=path)
    ledger.record(NOW)
    ledger.block(NOW + timedelta(minutes=15))

    loaded = Ledger.load(path, NOW)

    assert loaded.requests == [NOW]
    assert "asked us to wait" in str(loaded.refusal(NOW + timedelta(minutes=1), Budget()))
    assert loaded.refusal(NOW + timedelta(minutes=16), Budget()) is None


def test_pacer_waits_longer_after_the_first_request_and_stays_in_range() -> None:
    waits: list[float] = []
    pacer = Pacer(Budget(), sleep=waits.append, rng=random.Random(7))

    for _ in range(5):
        pacer.wait()

    assert 1.0 <= waits[0] <= 3.0
    assert all(3.0 <= value <= 9.0 for value in waits[1:])
    assert len(set(waits)) == 5


def test_client_sends_the_headers_and_returns_the_json(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"contract_id": "c"}])

    with make_client(handler, tmp_path) as client:
        body = client.get(gbm_http.CONTRACTS_URL)

    assert body == [{"contract_id": "c"}]
    request = seen[0]
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert request.headers["device-latitude"] == "19.4"
    assert request.headers["user-agent"] == "finance-skills/0.1"


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("GET", "https://api.gbm.com/v1/other"),
        ("POST", gbm_http.CONTRACTS_URL),
        ("GET", gbm_http.ORDERS_URL),
        ("POST", "https://homebroker-api.gbm.com/GBMP/api/Operation/CancelCapitalOrder"),
        ("POST", "https://evil.example/GBMP/api/Portfolio/GetPositionSummary"),
        ("GET", "https://api.gbm.com/v2/contracts/../../accounts"),
    ],
)
def test_client_refuses_a_request_outside_the_allowlist(method: str, url: str, tmp_path: Path) -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={})

    with make_client(handler, tmp_path) as client, pytest.raises(UnsafeRequestError):
        client.get(url) if method == "GET" else client.post(url, {})

    assert sent == []


def test_client_never_follows_a_redirect(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://evil.example/"})

    with make_client(handler, tmp_path) as client, pytest.raises(ServiceError):
        client.get(gbm_http.CONTRACTS_URL)


@pytest.mark.parametrize("status", [401, 403, 422])
def test_a_refusal_is_not_retried(status: int, tmp_path: Path) -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(status, text=f"denied {TOKEN}")

    with make_client(handler, tmp_path) as client, pytest.raises(SessionRefusedError) as error:
        client.get(gbm_http.CONTRACTS_URL)

    assert calls == [1]
    assert TOKEN not in str(error.value)


def test_a_429_stops_the_run_and_blocks_the_ledger(tmp_path: Path) -> None:
    ledger = Ledger(path=tmp_path / "usage.json")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "120"})

    with make_client(handler, tmp_path, ledger=ledger) as client, pytest.raises(RequestCapError):
        client.get(gbm_http.CONTRACTS_URL)

    assert ledger.blocked_until is not None
    assert Ledger.load(tmp_path / "usage.json", NOW).blocked_until is not None


def test_a_5xx_is_tried_once_more_and_each_try_is_counted_and_paced(tmp_path: Path) -> None:
    answers = [httpx.Response(503), httpx.Response(200, json={"ok": True})]
    sleeps: list[float] = []
    ledger = Ledger(path=tmp_path / "usage.json")

    with make_client(lambda request: answers.pop(0), tmp_path, ledger=ledger, sleeps=sleeps) as client:
        assert client.get(gbm_http.CONTRACTS_URL) == {"ok": True}

    assert len(ledger.requests) == 2
    assert len(sleeps) == 2


def test_two_failures_end_in_a_service_error(tmp_path: Path) -> None:
    with make_client(lambda request: httpx.Response(500), tmp_path) as client, pytest.raises(ServiceError):
        client.get(gbm_http.CONTRACTS_URL)


def test_the_budget_is_enforced_before_anything_is_sent(tmp_path: Path) -> None:
    sent: list[int] = []
    ledger = Ledger(requests=[NOW - timedelta(seconds=index) for index in range(10)])

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(1)
        return httpx.Response(200, json={})

    with make_client(handler, tmp_path, ledger=ledger) as client, pytest.raises(RequestCapError):
        client.get(gbm_http.CONTRACTS_URL)

    assert sent == []


def test_a_known_contract_id_is_masked_in_errors(tmp_path: Path) -> None:
    with make_client(lambda request: httpx.Response(500, text="bad EP47NC05 account"), tmp_path) as client:
        client.remember("EP47NC05")
        with pytest.raises(ServiceError) as error:
            client.get(gbm_http.CONTRACTS_URL)

    assert "EP47NC05" not in str(error.value)


def test_accounts_url_with_a_uuid_is_allowed(tmp_path: Path) -> None:
    with make_client(lambda request: httpx.Response(200, json=[]), tmp_path) as client:
        assert client.get(ACCOUNT_URL) == []


def test_a_trailing_newline_does_not_pass_the_allowlist(tmp_path: Path) -> None:
    url = gbm_http.CONTRACTS_URL + chr(10)
    with make_client(lambda request: httpx.Response(200, json=[]), tmp_path) as client:
        with pytest.raises(UnsafeRequestError):
            client.get(url)


def test_a_huge_retry_after_blocks_for_at_most_a_day(tmp_path: Path) -> None:
    ledger = Ledger(path=tmp_path / "usage.json")
    huge = httpx.Response(429, headers={"Retry-After": "9" * 30})

    with make_client(lambda request: huge, tmp_path, ledger=ledger) as client, pytest.raises(RequestCapError):
        client.get(gbm_http.CONTRACTS_URL)

    assert ledger.blocked_until is not None
    assert ledger.blocked_until - gbm_http.utc_now() <= timedelta(hours=24, minutes=1)


def test_a_ledger_with_a_timestamp_that_has_no_zone_counts_as_damaged(tmp_path: Path) -> None:
    path = tmp_path / "usage.json"
    path.write_text(json.dumps({"requests": ["2026-12-04T14:59:00"], "blocked_until": None}), encoding="utf-8")

    assert Ledger.load(path, NOW).damaged is True


def test_post_auth_refuses_other_urls_and_does_not_retry() -> None:
    with pytest.raises(UnsafeRequestError):
        gbm_http.post_auth(gbm_http.CONTRACTS_URL, {}, latitude=1, longitude=1)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(422, json={"id": "NotAuthorizedException"})

    with pytest.raises(SessionRefusedError):
        gbm_http.post_auth(gbm_http.LOGIN_URL, {}, latitude=1, longitude=1, transport=httpx.MockTransport(handler))
    assert calls == [1]


def test_write_json_atomic_replaces_the_file_whole(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "file.json"
    gbm_http.write_json_atomic(path, {"a": 1})
    gbm_http.write_json_atomic(path, {"a": 2})

    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 2}
    assert [item.name for item in path.parent.iterdir()] == ["file.json"]
