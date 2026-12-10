import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import gbm_http  # noqa: E402
import gbm_names  # noqa: E402
import gbm_positions  # noqa: E402
from gbm_http import Secret  # noqa: E402
from gbm_session import FileVault, Session, VaultChoice  # noqa: E402

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
CONTRACT = "0a1b2c3d-1111-2222-3333-444455556666"
LEGACY = "ZZ99XX05"
USA_UUID = "9f8e7d6c-0000-1111-2222-333344445555"


def line(issue: str, quantity: float, average: float, last: float, value: float, cost: float | None = None) -> dict:
    return {
        "issueId": issue,
        "quantity": quantity,
        "averagePrice": average,
        "averageCost": cost if cost is not None else round(quantity * average, 2),
        "lastPrice": last,
        "marketValue": value,
    }


SUMMARY = {
    "mercadosGlobalesSIC": [
        line("AMD *", 2, 7518.75, 7280.1, 14560.2),
        {"issueId": "Subtotal", "marketValue": 14560.2},
    ],
    "mercadoCapitales": [
        line("NAFTRAC ISHRS", 13, 68.420769, 71.28, 926.64, 889.47),
        line("FMTY 14", 19, 16.24, 16.81, 319.39),
        {"issueId": "Subtotal", "marketValue": 1246.03},
    ],
    "sociedadesInversionDeuda": [],
    "efectivo": [
        {"issueId": "EFEC.  MISMO DIA", "marketValue": 4.64},
        {"issueId": "EFEC. 24 HRS.", "marketValue": 0.0},
        {"issueId": "Subtotal", "marketValue": 4.64},
    ],
    "totalPortfolioValue": [{"issueId": "Valor total de la cartera", "marketValue": 15810.87}],
}


class FakeGbm:
    def __init__(self, summary: dict | None = None) -> None:
        self.summary: dict = summary or SUMMARY
        self.requests: list[tuple[str, dict | None]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content) if request.content else None
        self.requests.append((url, body))
        if url == gbm_http.CONTRACTS_URL:
            return httpx.Response(200, json=[{"contract_id": CONTRACT}])
        if url.endswith("/accounts"):
            return httpx.Response(
                200,
                json=[
                    {"account_id": "u-main", "legacy_contract_id": LEGACY, "management_type_template": "trading"},
                    {
                        "account_id": USA_UUID,
                        "legacy_contract_id": "ZZ99XX03",
                        "management_type_template": "trading_usa",
                    },
                ],
            )
        return httpx.Response(200, json=self.summary)


def choice_for(tmp_path: Path) -> VaultChoice:
    vault = FileVault(tmp_path / "session.json")
    vault.save(
        Session(
            Secret("access-token-value"), Secret("refresh-token-value"), NOW - timedelta(minutes=1), 3600, 19.4, -99.1
        )
    )
    return VaultChoice(vault, "not_applicable")


def run(tmp_path: Path, fake: FakeGbm, *extra: str) -> int:
    return gbm_positions.main(
        ["--output", str(tmp_path / "live.json"), "--usage-file", str(tmp_path / "usage.json"), *extra],
        environ={},
        choice=choice_for(tmp_path),
        transport=httpx.MockTransport(fake.handler),
        pacer=gbm_http.Pacer(gbm_http.Budget(), sleep=lambda seconds: None),
        now=NOW,
        clock=lambda: NOW,
    )


@pytest.mark.parametrize(
    ("issue", "expected"),
    [
        ("AMD *", ("AMD", "*")),
        ("NAFTRAC ISHRS", ("NAFTRAC", "ISHRS")),
        ("FMTY 14", ("FMTY", "14")),
        ("VOO", ("VOO", "*")),
    ],
)
def test_split_issue(issue: str, expected: tuple[str, str]) -> None:
    assert gbm_names.split_issue(issue) == expected


@pytest.mark.parametrize(
    ("ticker", "symbol", "series", "same"),
    [
        ("NAFTRAC", "NAFTRAC", "ISHRS", True),
        ("FMTY14", "FMTY", "14", True),
        ("fmty 14", "FMTY", "14", True),
        ("AMD", "AMD", "*", True),
        ("KOFUBL", "NAFTRAC", "ISHRS", False),
        ("FMTY14", "FMTY", "15", False),
    ],
)
def test_ticker_matching(ticker: str, symbol: str, series: str, same: bool) -> None:
    assert gbm_names.same_instrument(ticker, symbol, series) is same


def test_parse_summary_drops_subtotals_and_keeps_every_investment_section() -> None:
    result = gbm_positions.parse_summary(SUMMARY, NOW, account="trading")

    assert [(p["symbol"], p["series"]) for p in result["positions"]] == [
        ("AMD", "*"),
        ("NAFTRAC", "ISHRS"),
        ("FMTY", "14"),
    ]
    naftrac = result["positions"][1]
    assert (naftrac["quantity"], naftrac["average_cost"], naftrac["total_cost"]) == (13, 68.420769, 889.47)
    assert naftrac["market_price"] == 71.28
    assert result["cash"] == 4.64
    assert result["portfolio_value"] == 15810.87
    assert result["reconciles"] is True
    assert result["source"] == "live"
    assert result["age_days"] == 0
    assert result["warnings"] == []


def test_parse_summary_does_not_reconcile_when_a_section_is_missing() -> None:
    broken = {**SUMMARY, "mercadoCapitales": []}

    result = gbm_positions.parse_summary(broken, NOW, account="trading")

    assert result["reconciles"] is False


def test_parse_summary_warns_about_a_missing_total_and_a_usa_price() -> None:
    result = gbm_positions.parse_summary(
        {"mercadoExtranjero": [line("AAPL *", 0.5, 3000, 3100, 1550)]}, NOW, account="usa"
    )

    assert any("no portfolio value" in warning for warning in result["warnings"])
    assert any("pesos" in warning for warning in result["warnings"])
    assert result["reconciles"] is False


def test_main_writes_the_file_and_prints_no_id_or_token(tmp_path: Path, capsys) -> None:
    fake = FakeGbm()

    code = run(tmp_path, fake)

    printed = capsys.readouterr().out
    written = (tmp_path / "live.json").read_text(encoding="utf-8")
    assert code == 0
    for text in (printed, written):
        for leaked in (LEGACY, CONTRACT, USA_UUID, "access-token-value"):
            assert leaked not in text
    assert fake.requests[-1] == (gbm_http.POSITIONS_URL, {"request": LEGACY})


def test_the_usa_account_sends_its_uuid_and_the_trading_account_does_not(tmp_path: Path) -> None:
    fake = FakeGbm()

    run(tmp_path, fake, "--account", "usa")

    assert fake.requests[-1] == (gbm_http.POSITIONS_URL, {"request": "ZZ99XX03", "accountId": USA_UUID})


def test_a_contract_with_no_matching_account_exits_5(tmp_path: Path, capsys) -> None:
    fake = FakeGbm()
    original = fake.handler

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/accounts"):
            return httpx.Response(200, json=[])
        return original(request)

    code = gbm_positions.main(
        ["--output", str(tmp_path / "live.json"), "--usage-file", str(tmp_path / "usage.json")],
        environ={},
        choice=choice_for(tmp_path),
        transport=httpx.MockTransport(handler),
        pacer=gbm_http.Pacer(gbm_http.Budget(), sleep=lambda seconds: None),
        now=NOW,
        clock=lambda: NOW,
    )

    assert code == 5
    assert "no `trading` account" in capsys.readouterr().err
    assert not (tmp_path / "live.json").exists()


def test_a_refused_session_exits_3(tmp_path: Path) -> None:
    code = gbm_positions.main(
        ["--output", str(tmp_path / "live.json"), "--usage-file", str(tmp_path / "usage.json")],
        environ={},
        choice=choice_for(tmp_path),
        transport=httpx.MockTransport(lambda request: httpx.Response(401)),
        pacer=gbm_http.Pacer(gbm_http.Budget(), sleep=lambda seconds: None),
        now=NOW,
        clock=lambda: NOW,
    )

    assert code == 3
