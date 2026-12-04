import json
import random
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import gbm_http  # noqa: E402
import gbm_orders  # noqa: E402
import gbm_session  # noqa: E402
from gbm_http import Budget, Pacer, Secret  # noqa: E402
from gbm_session import FileVault, Session, VaultChoice  # noqa: E402

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)  # 09:00 on 2026-12-04 in Mexico City
CONTRACT = "0a1b2c3d-1111-2222-3333-444455556666"
LEGACY = "ZZ99XX05"


def order(
    sob: int, day: str, issue: str, *, buy: bool = True, units: float = 1, price: float = 100.0, status: int = 7
) -> dict:
    amount = units * price
    return {
        "sobId": sob,
        "accountId": LEGACY,
        "issueId": issue,
        "bitBuy": buy,
        "assignedQuantity": units,
        "averagePrice": price,
        "commision": round(amount * 0.0025, 2),
        "iva": round(amount * 0.0025 * 0.16, 2),
        "processDate": f"{day}T08:30:49.64-06:00",
        "gbmIntProcessStatus": status,
        "instrumentType": 0,
    }


class FakeGbm:
    """Answers the three requests the script sends, with orders by day."""

    def __init__(self, by_day: dict[str, list[dict]] | None = None) -> None:
        self.by_day: dict[str, list[dict]] = by_day or {}
        self.order_days: list[str] = []
        self.fail_on: str | None = None
        self.status_on_fail: int = 500

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == gbm_http.REFRESH_URL:  # a run made days later renews the session first
            return httpx.Response(200, json={"accessToken": "renewed-access-token", "expiresIn": 3600})
        if url == gbm_http.CONTRACTS_URL:
            return httpx.Response(200, json=[{"contract_id": CONTRACT, "legacy_contract_id": "ZZ99XX"}])
        if url.endswith("/accounts"):
            return httpx.Response(
                200,
                json=[
                    {
                        "account_id": "u-usa",
                        "legacy_contract_id": "ZZ99XX03",
                        "management_type_template": "trading_usa",
                    },
                    {"account_id": "u-main", "legacy_contract_id": LEGACY, "management_type_template": "trading"},
                ],
            )
        body = json.loads(request.content)
        day = body["processDate"][:10]
        assert body["contractId"] == LEGACY
        self.order_days.append(day)
        if day == self.fail_on:
            return httpx.Response(self.status_on_fail)
        return httpx.Response(200, json={"ordersList": self.by_day.get(day, [])})


def make_session(vault: FileVault) -> VaultChoice:
    vault.save(
        Session(
            access_token=Secret("access-token-value"),
            refresh_token=Secret("refresh-token-value"),
            obtained_at=NOW - timedelta(minutes=1),
            expires_in=3600,
            latitude=19.4,
            longitude=-99.1,
        )
    )
    return VaultChoice(vault, "not_applicable")


class FakeClock:
    """A clock the pacer's sleeps move forward, so a minute budget plays out without waiting."""

    def __init__(self, start: datetime) -> None:
        self.moment: datetime = start

    def now(self) -> datetime:
        return self.moment

    def sleep(self, seconds: float) -> None:
        self.moment += timedelta(seconds=seconds)


def run(tmp_path: Path, fake: FakeGbm, *extra: str, environ: dict[str, str] | None = None, now: datetime = NOW) -> int:
    clock = FakeClock(now)
    choice = make_session(FileVault(tmp_path / "session.json"))
    budget = Budget.from_env(environ or {})
    return gbm_orders.main(
        [
            "--output",
            str(tmp_path / "orders.json"),
            "--cache-file",
            str(tmp_path / "cache.json"),
            "--usage-file",
            str(tmp_path / "usage.json"),
            *extra,
        ],
        environ=environ or {},
        choice=choice,
        transport=httpx.MockTransport(fake.handler),
        pacer=Pacer(budget, sleep=clock.sleep, rng=random.Random(3)),
        now=now,
        clock=clock.now,
    )


def output(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "orders.json").read_text(encoding="utf-8"))


def test_process_date_is_six_utc_the_start_of_the_mexico_city_day() -> None:
    assert gbm_orders.process_date(date(2026, 10, 8)) == "2026-10-08T06:00:00Z"


def test_to_order_keeps_a_filled_order_without_any_account_id() -> None:
    result = gbm_orders.to_order(order(109142599, "2026-10-08", "NAFTRAC ISHRS", units=2, price=64.41))

    assert result == {
        "id": "109142599",
        "date": "2026-10-08",
        "time": "08:30:49",
        "ticker": "NAFTRAC ISHRS",
        "side": "buy",
        "units": 2,
        "price": 64.41,
        "amount": 128.82,
        "commission": 0.32,
        "vat": 0.05,
        "instrument_type": 0,
    }
    assert LEGACY not in json.dumps(result)


def test_to_order_skips_a_cancelled_order_and_reads_a_sell() -> None:
    assert gbm_orders.to_order(order(1, "2026-10-08", "AAA", status=5)) is None
    sold = gbm_orders.to_order(order(2, "2026-10-08", "AAA", buy=False))
    assert sold is not None and sold["side"] == "sell"


def test_fetch_writes_only_filled_orders_with_the_implied_rates(tmp_path: Path, capsys) -> None:
    fake = FakeGbm(
        {
            "2026-10-08": [
                order(1, "2026-10-08", "NAFTRAC ISHRS", units=2, price=64.41),
                order(2, "2026-10-08", "X", status=5),
            ],
            "2026-10-20": [order(3, "2026-10-20", "NAFTRAC ISHRS", units=11, price=69.15)],
        }
    )

    code = run(tmp_path, fake, "--since", "2026-10-07", "--until", "2026-10-21")

    result = output(tmp_path)
    assert code == 0
    assert [item["id"] for item in result["orders"]] == ["1", "3"]
    assert result["implied_commission_rate"] == pytest.approx(0.0025, abs=0.00005)  # cents are rounded in the fake
    assert result["vat_rate"] == pytest.approx(0.16, abs=0.01)
    assert result["pending_days"] == []
    assert len(result["read_days"]) == 15
    assert result["source"].startswith("GBM+")
    text = (tmp_path / "orders.json").read_text(encoding="utf-8")
    for leaked in (LEGACY, CONTRACT, "access-token-value"):
        assert leaked not in text
        assert leaked not in capsys.readouterr().out


def test_a_second_run_reads_nothing_old_again(tmp_path: Path) -> None:
    fake = FakeGbm({"2026-10-08": [order(1, "2026-10-08", "AAA")]})
    run(tmp_path, fake, "--since", "2026-10-07", "--until", "2026-10-09")
    first_reads = list(fake.order_days)

    run(tmp_path, fake, "--since", "2026-10-07", "--until", "2026-10-09")

    assert fake.order_days == first_reads
    assert output(tmp_path)["cached_days"] == ["2026-10-07", "2026-10-08", "2026-10-09"]
    assert output(tmp_path)["read_days"] == []


def test_today_is_read_again_only_after_five_minutes(tmp_path: Path) -> None:
    fake = FakeGbm()
    run(tmp_path, fake, "--since", "2026-12-04", "--until", "2026-12-04")
    run(tmp_path, fake, "--since", "2026-12-04", "--until", "2026-12-04", now=NOW + timedelta(minutes=2))
    assert fake.order_days == ["2026-12-04"]

    run(tmp_path, fake, "--since", "2026-12-04", "--until", "2026-12-04", now=NOW + timedelta(minutes=6))

    assert fake.order_days == ["2026-12-04", "2026-12-04"]


def test_a_day_read_while_it_was_today_is_read_again_once_it_is_past(tmp_path: Path) -> None:
    fake = FakeGbm()
    run(tmp_path, fake, "--since", "2026-12-04", "--until", "2026-12-04")  # read on the day itself
    fake.order_days.clear()

    run(tmp_path, fake, "--since", "2026-12-04", "--until", "2026-12-05", now=NOW + timedelta(days=1))

    assert "2026-12-04" in fake.order_days  # orders filled after the first read would be missing otherwise
    fake.order_days.clear()
    run(tmp_path, fake, "--since", "2026-12-04", "--until", "2026-12-05", now=NOW + timedelta(days=2))
    assert "2026-12-04" not in fake.order_days  # read after the day ended, so it is final


def test_without_since_the_range_starts_at_the_last_day_read(tmp_path: Path) -> None:
    fake = FakeGbm()
    run(tmp_path, fake, "--since", "2026-12-01", "--until", "2026-12-02")
    fake.order_days.clear()

    code = run(tmp_path, fake)

    assert code == 0
    assert fake.order_days == ["2026-12-03", "2026-12-04"]


def test_without_since_and_no_earlier_read_the_run_refuses(tmp_path: Path, capsys) -> None:
    assert run(tmp_path, FakeGbm()) == 2
    assert "--since is required" in capsys.readouterr().err


@pytest.mark.parametrize(
    "arguments",
    [
        ("--since", "2026-12-05"),
        ("--since", "2026-10-02", "--until", "2026-10-01"),
        ("--since", "2026-10-01", "--until", "2026-12-09"),
    ],
)
def test_future_and_backwards_ranges_are_refused_before_any_request(tmp_path: Path, arguments: tuple[str, ...]) -> None:
    fake = FakeGbm()

    assert run(tmp_path, fake, *arguments) == 2
    assert fake.order_days == []


def test_the_run_stops_at_the_days_per_run_cap_and_names_the_rest(tmp_path: Path) -> None:
    fake = FakeGbm()

    code = run(tmp_path, fake, "--since", "2026-10-01", "--until", "2026-10-10", environ={"GBM_MAX_DAYS_PER_RUN": "4"})

    result = output(tmp_path)
    assert code == 4
    assert len(result["read_days"]) == 4
    assert result["pending_days"][0] == "2026-10-05"
    assert len(result["pending_days"]) == 6
    # the next run picks up exactly the pending days
    fake.order_days.clear()
    run(tmp_path, fake, "--since", "2026-10-01", "--until", "2026-10-10", environ={"GBM_MAX_DAYS_PER_RUN": "4"})
    assert fake.order_days[0] == "2026-10-05"


def test_the_day_budget_stops_the_run_with_a_partial_result(tmp_path: Path) -> None:
    fake = FakeGbm()

    code = run(tmp_path, fake, "--since", "2026-10-01", "--until", "2026-10-10", environ={"GBM_MAX_PER_DAY": "4"})

    result = output(tmp_path)
    assert code == 4
    assert len(fake.order_days) == 2  # two of the four requests went to the contract and the accounts
    assert result["pending_days"][0] == "2026-10-03"
    assert "requests a day reached" in result["errors"][0]


def test_the_minute_budget_makes_the_run_wait_instead_of_stopping(tmp_path: Path) -> None:
    fake = FakeGbm()

    code = run(tmp_path, fake, "--since", "2026-10-01", "--until", "2026-10-15")

    assert code == 0
    assert len(output(tmp_path)["read_days"]) == 15


def test_a_service_failure_keeps_the_days_already_read(tmp_path: Path) -> None:
    fake = FakeGbm({"2026-10-01": [order(1, "2026-10-01", "AAA")]})
    fake.fail_on = "2026-10-03"

    code = run(tmp_path, fake, "--since", "2026-10-01", "--until", "2026-10-05")

    result = output(tmp_path)
    assert code == 5
    assert result["read_days"] == ["2026-10-01", "2026-10-02"]
    assert result["pending_days"][0] == "2026-10-03"
    assert [item["id"] for item in result["orders"]] == ["1"]


def test_a_refused_session_mid_run_exits_3_and_keeps_what_was_read(tmp_path: Path) -> None:
    fake = FakeGbm()
    fake.fail_on = "2026-10-02"
    fake.status_on_fail = 401

    code = run(tmp_path, fake, "--since", "2026-10-01", "--until", "2026-10-03")

    assert code == 3
    assert output(tmp_path)["read_days"] == ["2026-10-01"]


def test_no_session_exits_2_and_sends_nothing(tmp_path: Path, capsys) -> None:
    fake = FakeGbm()

    code = gbm_orders.main(
        [
            "--output",
            str(tmp_path / "o.json"),
            "--cache-file",
            str(tmp_path / "c.json"),
            "--usage-file",
            str(tmp_path / "u.json"),
            "--since",
            "2026-10-01",
        ],
        environ={},
        choice=VaultChoice(FileVault(tmp_path / "none.json"), "not_applicable"),
        transport=httpx.MockTransport(fake.handler),
        now=NOW,
    )

    assert code == 2
    assert "run the login" in capsys.readouterr().err
    assert fake.order_days == []


def test_implied_rates_ignore_orders_with_no_commission() -> None:
    orders = [
        {"amount": 1000.0, "commission": 2.5, "vat": 0.4},
        {"amount": 500.0, "commission": 0.0, "vat": 0.0},
    ]

    assert gbm_orders.implied_rates(orders) == (0.0025, 0.16)
    assert gbm_orders.implied_rates([]) == (None, None)


def test_the_cache_ignores_a_damaged_file(tmp_path: Path) -> None:
    path = tmp_path / "cache.json"
    path.write_text("{broken", encoding="utf-8")

    assert gbm_orders.OrderCache.load(path).days == {}
    assert gbm_session is not None
