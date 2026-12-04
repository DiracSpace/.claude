import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import diff_holdings  # noqa: E402

ENTRY_TEMPLATE = Path(__file__).resolve().parents[2] / "finance-checkpoint" / "ENTRY.md"
ENTRY_AT = datetime(2026, 11, 27, 23, 19, 52, tzinfo=UTC)  # 17:19:52 in Mexico City

ROWS = [
    "| KOFUBL | 5 | 224.72 | 233.90 | 1,169.50 | 48.32% |",
    "| NAFTRAC | 13 | 68.79 | 71.28 | 926.64 MXN | 38.29% |",
    "| FMTY14 | 19 | 16.24 | 16.81 | 319.39 | 13.20% |",
    "| Cash | - | - | - | 4.64 | 0.19% |",
]


def journal_text(rows: list[str] = ROWS) -> str:
    """The journal as `finance-checkpoint`'s ENTRY.md lays it out, with rows under its table header."""
    template = ENTRY_TEMPLATE.read_text(encoding="utf-8").splitlines()
    divider = next(index for index, text in enumerate(template) if text.startswith("| ------"))
    return "\n".join([*template[: divider + 1], *rows, *template[divider + 1 :]])


def live(positions: list[dict], cash: float = 4.64) -> dict:
    return {"fetched_at": "2026-12-04T15:00:00+00:00", "positions": positions, "cash": cash, "reconciles": True}


def position(symbol: str, series: str, quantity: float, average: float) -> dict:
    return {
        "symbol": symbol,
        "series": series,
        "quantity": quantity,
        "average_cost": average,
        "market_price": 1.0,
        "market_value": round(quantity, 2),
    }


KOFUBL = position("KOFUBL", "*", 5, 224.72)
NAFTRAC = position("NAFTRAC", "ISHRS", 13, 68.79)
FMTY = position("FMTY", "14", 19, 16.24)


def order(day: str, time: str, ticker: str, side: str, units: float, price: float) -> dict:
    return {
        "date": day,
        "time": time,
        "ticker": ticker,
        "side": side,
        "units": units,
        "price": price,
        "amount": round(units * price, 2),
    }


def rows_for(positions: list[dict], cash: float = 4.64, orders: list[dict] | None = None) -> dict:
    parsed, journal_cash = diff_holdings.journal_positions(journal_text())
    return diff_holdings.compare(live(positions, cash), parsed, journal_cash, orders, ENTRY_AT)


def status_by_ticker(result: dict) -> dict[str, str]:
    return {entry["ticker"]: entry["status"] for entry in result["positions"]}


def test_the_checkpoint_template_is_the_table_this_script_reads() -> None:
    rows, cash = diff_holdings.journal_positions(journal_text())

    assert [row["ticker"] for row in rows] == ["KOFUBL", "NAFTRAC", "FMTY14"]
    assert rows[0] == {"ticker": "KOFUBL", "quantity": 5.0, "average_cost": 224.72, "value": 1169.5}
    assert rows[1]["value"] == 926.64
    assert cash == 4.64


def test_a_journal_without_a_positions_table_is_an_input_error() -> None:
    with pytest.raises(diff_holdings.InputError, match="no `### Positions`"):
        diff_holdings.journal_positions("# Journal\n\n### Moves\n")
    with pytest.raises(diff_holdings.InputError, match="holds no rows"):
        diff_holdings.journal_positions(journal_text([]))


def test_entry_time_comes_from_the_file_name() -> None:
    assert diff_holdings.entry_time(Path("2026-11-27T23-19-52Z.md")) == ENTRY_AT
    with pytest.raises(diff_holdings.InputError):
        diff_holdings.entry_time(Path("notes.md"))


def test_identical_holdings_are_all_same_and_match_the_tickers_the_journal_uses() -> None:
    result = rows_for([KOFUBL, NAFTRAC, FMTY])

    assert status_by_ticker(result) == {"KOFUBL": "same", "NAFTRAC": "same", "FMTY14": "same"}
    assert result["summary"] == {"same": 3, "new": 0, "gone": 0, "changed": 0}
    assert result["cash"]["same"] is True
    assert result["orders_checked"] is False


def test_new_gone_and_changed_are_told_apart() -> None:
    result = rows_for([position("KOFUBL", "*", 7, 224.72), NAFTRAC, position("AMD", "*", 2, 7518.75)])

    assert status_by_ticker(result) == {"KOFUBL": "changed", "NAFTRAC": "same", "FMTY14": "gone", "AMD *": "new"}
    assert result["summary"] == {"same": 1, "new": 1, "gone": 1, "changed": 1}


def test_a_cost_that_moves_more_than_half_a_percent_is_a_change() -> None:
    small = rows_for([KOFUBL, position("NAFTRAC", "ISHRS", 13, 68.79 * 1.004), FMTY])
    large = rows_for([KOFUBL, position("NAFTRAC", "ISHRS", 13, 68.79 * 1.01), FMTY])

    assert status_by_ticker(small)["NAFTRAC"] == "same"
    assert status_by_ticker(large)["NAFTRAC"] == "changed"


def test_cash_that_differs_is_reported() -> None:
    result = rows_for([KOFUBL, NAFTRAC, FMTY], cash=2004.64)

    assert result["cash"] == {"live": 2004.64, "journal": 4.64, "same": False}


def test_orders_after_the_entry_explain_a_bigger_position() -> None:
    bought = [order("2026-11-30", "09:15:00", "KOFUBL", "buy", 2, 230.0)]
    expected_cost = round((5 * 224.72 + 460.0) / 7, 6)

    result = rows_for([position("KOFUBL", "*", 7, expected_cost), NAFTRAC, FMTY], orders=bought)

    replay = result["positions"][0]["orders"]
    assert result["positions"][0]["status"] == "changed"
    assert replay["quantity_explained"] is True
    assert replay["cost_explained"] is True
    assert replay["expected_quantity"] == 7
    assert result["orders_checked"] is True


def test_orders_that_do_not_add_up_are_not_called_an_explanation() -> None:
    bought = [order("2026-11-30", "09:15:00", "KOFUBL", "buy", 1, 230.0)]

    result = rows_for([position("KOFUBL", "*", 7, 224.72), NAFTRAC, FMTY], orders=bought)

    replay = result["positions"][0]["orders"]
    assert replay["quantity_explained"] is False
    assert replay["expected_quantity"] == 6


def test_a_sale_keeps_the_average_cost_and_a_sold_out_position_is_gone_and_explained() -> None:
    sold = [order("2026-12-01", "10:00:00", "FMTY 14", "sell", 19, 17.0)]

    result = rows_for([KOFUBL, NAFTRAC], orders=sold)

    entry = next(item for item in result["positions"] if item["ticker"] == "FMTY14")
    assert entry["status"] == "gone"
    assert entry["orders"]["quantity_explained"] is True
    assert entry["orders"]["expected_quantity"] == 0


def test_orders_before_the_entry_are_ignored() -> None:
    # 17:00 in Mexico City on the 27th is 23:00 UTC, before the entry's 23:19:52 UTC
    early = [order("2026-11-27", "17:00:00", "KOFUBL", "buy", 2, 230.0)]
    late = [order("2026-11-27", "17:30:00", "KOFUBL", "buy", 2, 230.0)]

    before = rows_for([position("KOFUBL", "*", 7, 226.0), NAFTRAC, FMTY], orders=early)
    after = rows_for([position("KOFUBL", "*", 7, 226.0), NAFTRAC, FMTY], orders=late)

    assert before["positions"][0]["orders"]["orders"] == 0
    assert after["positions"][0]["orders"]["orders"] == 1


def test_a_mix_of_buys_and_sells_leaves_the_cost_unknown() -> None:
    mixed = [
        order("2026-12-01", "10:00:00", "KOFUBL", "buy", 3, 230.0),
        order("2026-12-02", "10:00:00", "KOFUBL", "sell", 1, 235.0),
    ]

    result = rows_for([position("KOFUBL", "*", 7, 226.0), NAFTRAC, FMTY], orders=mixed)

    replay = result["positions"][0]["orders"]
    assert replay["expected_average_cost"] is None
    assert replay["cost_explained"] is None
    assert replay["quantity_explained"] is True


def test_main_prints_json_and_exits_2_on_bad_input(tmp_path: Path, capsys) -> None:
    journal = tmp_path / "2026-11-27T23-19-52Z.md"
    journal.write_text(journal_text(), encoding="utf-8")
    live_path = tmp_path / "live.json"
    live_path.write_text(json.dumps(live([KOFUBL, NAFTRAC, FMTY])), encoding="utf-8")
    orders_path = tmp_path / "orders.json"
    orders_path.write_text(json.dumps({"orders": []}), encoding="utf-8")

    ok = diff_holdings.main(["--live", str(live_path), "--journal", str(journal), "--orders", str(orders_path)])
    printed = json.loads(capsys.readouterr().out)
    bad = diff_holdings.main(["--live", str(live_path), "--journal", str(tmp_path / "missing.md")])

    assert ok == 0
    assert printed["summary"]["same"] == 3
    assert printed["orders_checked"] is True
    assert bad == 2
    assert "error" in capsys.readouterr().err
