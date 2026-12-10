# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Compare the live positions with the journal's, and say whether the orders explain each difference.

Reads files and sends nothing.

    uv run --script diff_holdings.py --live live.json --journal journal/2026-11-27T23-19-52Z.md [--orders orders.json]

Each position is `same`, `new` (live only), `gone` (journal only) or `changed` (quantity or average cost differs). The
cash is compared too. With `--orders`, the orders after the journal entry's time are replayed on the journal's position:

- quantity: journal units + units bought - units sold, against the live units;
- average cost: known when the orders only buy (a weighted average) or only sell (unchanged); unknown for a mix. The
  match allows 0.5%, which is wider than GBM's commission, because the live cost may or may not include it.

The journal's Positions table is read as `finance-checkpoint`'s `ENTRY.md` writes it: a table under `### Positions` with
the columns Ticker, Quantity, Average cost, Last price, Value, Share, and a final Cash row. The entry's time is in its
file name (`YYYY-MM-DDTHH-MM-SSZ.md`, UTC).

Exit codes: 0 done, 2 a wrong argument, or a journal with no Positions table.
"""

import argparse
import json
import re
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

from gbm_names import same_instrument, split_issue  # noqa: E402

MEXICO_CITY = timezone(timedelta(hours=-6))
QUANTITY_TOLERANCE = 1e-6
COST_TOLERANCE = 0.005
CASH_TOLERANCE = 0.01
ENTRY_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})Z\.md$")


class InputError(ValueError):
    pass


def number(text: str) -> float | None:
    """The first number in a table cell (`1,169.50 MXN` is 1169.5), or None when the cell holds none."""
    match = re.search(r"-?\d[\d,]*(?:\.\d+)?", text)
    return float(match.group(0).replace(",", "")) if match else None


def entry_time(path: Path) -> datetime:
    match = ENTRY_NAME.match(path.name)
    if match is None:
        raise InputError(f"the journal file name '{path.name}' is not YYYY-MM-DDTHH-MM-SSZ.md")
    day, hour, minute, second = match.groups()
    return datetime.fromisoformat(f"{day}T{hour}:{minute}:{second}+00:00")


def journal_positions(text: str) -> tuple[list[dict[str, Any]], float | None]:
    """The rows of the `### Positions` table, and the Cash row's value."""
    lines: list[str] = text.splitlines()
    try:
        start: int = next(index for index, line in enumerate(lines) if line.strip().lower() == "### positions")
    except StopIteration as error:
        raise InputError("the journal entry has no `### Positions` section") from error
    rows: list[dict[str, Any]] = []
    cash: float | None = None
    for line in lines[start + 1 :]:
        stripped: str = line.strip()
        if stripped.startswith("#"):
            break
        if not stripped.startswith("|"):
            continue
        cells: list[str] = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 5 or cells[0].lower() == "ticker" or set(cells[0]) <= {"-", " ", ":"}:
            continue
        if cells[0].lower() == "cash":
            cash = number(cells[4])
            continue
        quantity, average = number(cells[1]), number(cells[2])
        if quantity is None:
            continue
        rows.append({"ticker": cells[0], "quantity": quantity, "average_cost": average, "value": number(cells[4])})
    if not rows and cash is None:
        raise InputError("the journal entry's Positions table holds no rows")
    return rows, cash


def order_time(order: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(f"{order['date']}T{order['time'] or '00:00:00'}").replace(tzinfo=MEXICO_CITY)


def replay(journal: dict[str, Any] | None, orders: list[dict[str, Any]], live: dict[str, Any] | None) -> dict[str, Any]:
    """What the orders since the entry predict, against the live position."""
    bought: float = sum(order["units"] for order in orders if order["side"] == "buy")
    sold: float = sum(order["units"] for order in orders if order["side"] == "sell")
    spent: float = sum(order["amount"] for order in orders if order["side"] == "buy")
    start_units: float = journal["quantity"] if journal else 0.0
    start_cost: float | None = journal["average_cost"] if journal else None
    expected_units: float = round(start_units + bought - sold, 6)
    expected_cost: float | None = None
    if bought and not sold and (start_cost is not None or start_units == 0):
        expected_cost = (
            round(((start_units * (start_cost or 0.0)) + spent) / expected_units, 6) if expected_units else None
        )
    elif sold and not bought:
        expected_cost = start_cost
    result: dict[str, Any] = {
        "orders": len(orders),
        "bought": bought,
        "sold": sold,
        "expected_quantity": expected_units,
        "expected_average_cost": expected_cost,
        "quantity_explained": None,
        "cost_explained": None,
    }
    live_units: float = live["quantity"] if live else 0.0
    result["quantity_explained"] = abs(expected_units - live_units) <= QUANTITY_TOLERANCE
    if live and expected_cost is not None and live["average_cost"]:
        result["cost_explained"] = abs(expected_cost - live["average_cost"]) <= COST_TOLERANCE * live["average_cost"]
    return result


def status_of(live: dict[str, Any] | None, journal: dict[str, Any] | None) -> str:
    if live is None:
        return "gone"
    if journal is None:
        return "new"
    if abs(live["quantity"] - journal["quantity"]) > QUANTITY_TOLERANCE:
        return "changed"
    if (
        journal["average_cost"]
        and abs(live["average_cost"] - journal["average_cost"]) > COST_TOLERANCE * journal["average_cost"]
    ):
        return "changed"
    return "same"


def compare(
    live_doc: dict[str, Any],
    rows: list[dict[str, Any]],
    journal_cash: float | None,
    orders: list[dict[str, Any]] | None,
    since: datetime,
) -> dict[str, Any]:
    live_positions: list[dict[str, Any]] = list(live_doc["positions"])
    after: list[dict[str, Any]] = [order for order in orders or [] if order_time(order) > since]
    matched_live: set[int] = set()
    entries: list[dict[str, Any]] = []
    for row in rows:
        index: int | None = next(
            (
                position
                for position, live in enumerate(live_positions)
                if position not in matched_live and same_instrument(row["ticker"], live["symbol"], live["series"])
            ),
            None,
        )
        live: dict[str, Any] | None = live_positions[index] if index is not None else None
        if index is not None:
            matched_live.add(index)
        entries.append(_entry(row["ticker"], live, row, after, orders is not None))
    for index, live in enumerate(live_positions):
        if index not in matched_live:
            entries.append(_entry(f"{live['symbol']} {live['series']}".strip(), live, None, after, orders is not None))
    summary: dict[str, int] = {"same": 0, "new": 0, "gone": 0, "changed": 0}
    for entry in entries:
        summary[entry["status"]] += 1
    live_cash: float = live_doc["cash"]
    return {
        "live_fetched_at": live_doc.get("fetched_at"),
        "journal_entry_at": since.astimezone(UTC).isoformat(),
        "positions": entries,
        "cash": {
            "live": live_cash,
            "journal": journal_cash,
            "same": journal_cash is not None and abs(live_cash - journal_cash) <= CASH_TOLERANCE,
        },
        "summary": summary,
        "orders_checked": orders is not None,
        "reconciles": live_doc.get("reconciles"),
    }


def _entry(
    ticker: str,
    live: dict[str, Any] | None,
    journal: dict[str, Any] | None,
    after: list[dict[str, Any]],
    with_orders: bool,
) -> dict[str, Any]:
    status: str = status_of(live, journal)
    entry: dict[str, Any] = {
        "ticker": ticker,
        "status": status,
        "live": None
        if live is None
        else {"quantity": live["quantity"], "average_cost": live["average_cost"], "market_value": live["market_value"]},
        "journal": None
        if journal is None
        else {"quantity": journal["quantity"], "average_cost": journal["average_cost"], "value": journal["value"]},
    }
    if status != "same" and with_orders:
        matching: list[dict[str, Any]] = [
            order for order in after if same_instrument(ticker, *split_issue(order["ticker"]))
        ]
        entry["orders"] = replay(journal, matching, live)
    return entry


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--live", type=Path, required=True, help="live positions from gbm_positions.py")
    parser.add_argument("--journal", type=Path, required=True, help="the latest journal entry")
    parser.add_argument("--orders", type=Path, help="orders from gbm_orders.py; omit when there are none")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args: argparse.Namespace = parse_args(argv)
    try:
        live_doc: dict[str, Any] = json.loads(args.live.read_text(encoding="utf-8"))
        rows, journal_cash = journal_positions(args.journal.read_text(encoding="utf-8"))
        orders: list[dict[str, Any]] | None = (
            list(json.loads(args.orders.read_text(encoding="utf-8")).get("orders", [])) if args.orders else None
        )
        result: dict[str, Any] = compare(live_doc, rows, journal_cash, orders, entry_time(args.journal))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
