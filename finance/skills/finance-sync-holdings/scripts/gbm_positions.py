# /// script
# requires-python = ">=3.14"
# dependencies = ["httpx>=0.28.1"]
#
# [tool.uv]
# exclude-newer = "7 days"
# ///
"""Read the positions and cash GBM+ shows now, as JSON in the shape `parse_gbm_statement.py` prints.

    uv run --script gbm_positions.py --output ~/.finance/.cache/live-positions.json [--account trading | usa]

Three requests: the contracts, the accounts, and the position summary. The output holds each position's symbol, series,
quantity, average cost, total cost, market price and market value, the cash, the portfolio value, and `source: "live"`
with the time it was read. It holds no contract, account or user id.

`symbol` and `series` come from GBM's `issueId`, which joins them with a space (`AMD *`, `FMTY 14`). The script splits
at the first space and never guesses which ticker the user's journal uses; `diff_holdings.py` and the import skill match
and ask. `reconciles` is true when the positions and the cash add up to the portfolio value.

The Trading USA account lists positions only, and GBM prices them in pesos.

Exit codes: 0 done, 2 a wrong argument or no session, 3 the session was refused, 4 a request budget was reached,
5 the service failed.
"""

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import gbm_http  # noqa: E402
import gbm_session  # noqa: E402
from gbm_http import Budget, Credentials, GbmClient, GbmError, Ledger, Pacer  # noqa: E402
from gbm_names import split_issue  # noqa: E402
from gbm_session import Session, VaultChoice  # noqa: E402

ACCOUNT_TEMPLATES = {"trading": "trading", "usa": "trading_usa"}
INVESTMENT_SECTIONS = (
    "mercadosGlobalesSIC",
    "mercadoCapitales",
    "sociedadesInversionDeuda",
    "sociedadesInversionComun",
    "mercadoExtranjero",
)
RECONCILIATION_TOLERANCE = 0.01
SOURCE = "live"


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def to_position(raw: Mapping[str, Any], section: str) -> dict[str, Any] | None:
    issue: str = str(raw.get("issueId", "")).strip()
    if not issue or issue.lower() == "subtotal":
        return None
    symbol, series = split_issue(issue)
    quantity: float = _number(raw.get("quantity"))
    average: float = _number(raw.get("averagePrice"))
    total: float = _number(raw.get("averageCost")) or round(quantity * average, 2)
    return {
        "symbol": symbol,
        "series": series,
        "quantity": quantity,
        "average_cost": average,
        "total_cost": total,
        "market_price": _number(raw.get("lastPrice")),
        "market_value": _number(raw.get("marketValue")),
        "section": section,
    }


def parse_summary(body: Mapping[str, Any], now: datetime, *, account: str) -> dict[str, Any]:
    """The summary as the statement parser's shape, with the warnings that say what could not be read."""
    positions: list[dict[str, Any]] = []
    warnings: list[str] = []
    for section in INVESTMENT_SECTIONS:
        lines: Any = body.get(section) or []
        if not isinstance(lines, list):
            warnings.append(f"section {section} is not a list")
            continue
        positions.extend(
            position
            for line in lines
            if isinstance(line, dict) and (position := to_position(line, section)) is not None
        )
    cash_lines: list[Any] = [line for line in body.get("efectivo") or [] if isinstance(line, dict)]
    cash: float = round(
        sum(
            _number(line.get("marketValue"))
            for line in cash_lines
            if str(line.get("issueId", "")).lower() != "subtotal"
        ),
        2,
    )
    totals: list[Any] = body.get("totalPortfolioValue") or []
    portfolio_value: float | None = (
        _number(totals[0].get("marketValue")) if totals and isinstance(totals[0], dict) else None
    )
    if portfolio_value is None:
        warnings.append("the summary holds no portfolio value")
    difference: float = (portfolio_value or 0.0) - cash - sum(position["market_value"] for position in positions)
    if account == "usa":
        warnings.append("Trading USA prices are in pesos, with no dollar price or exchange rate")
    return {
        "institution": "GBM",
        "source": SOURCE,
        "statement_date": now.date().isoformat(),
        "fetched_at": now.isoformat(),
        "currency": "MXN",
        "positions": positions,
        "cash": cash,
        "portfolio_value": portfolio_value,
        "reconciles": portfolio_value is not None and abs(difference) <= RECONCILIATION_TOLERANCE,
        "warnings": warnings,
        "age_days": 0,
    }


def find_account(client: GbmClient, account: str) -> tuple[str, str | None]:
    """The id the summary request takes, and the account's UUID when the account is not the default. Never printed."""
    contracts: Any = client.get(gbm_http.CONTRACTS_URL)
    if not isinstance(contracts, list) or not contracts or "contract_id" not in contracts[0]:
        raise gbm_http.ServiceError("GBM listed no contract")
    contract_id: str = str(contracts[0]["contract_id"])
    client.remember(contract_id)
    accounts: Any = client.get(f"{gbm_http.API_HOST}/v2/contracts/{contract_id}/accounts")
    if not isinstance(accounts, list):
        raise gbm_http.ServiceError("GBM listed no accounts")
    for item in accounts:
        if isinstance(item, dict) and item.get("management_type_template") == ACCOUNT_TEMPLATES[account]:
            legacy: str = str(item.get("legacy_contract_id", ""))
            uuid: str = str(item.get("account_id", ""))
            client.remember(legacy)
            client.remember(uuid)
            return legacy, (uuid if account != "trading" else None)
    raise gbm_http.ServiceError(f"the contract has no `{ACCOUNT_TEMPLATES[account]}` account")


def fetch_positions(client: GbmClient, account: str, now: datetime) -> dict[str, Any]:
    legacy, uuid = find_account(client, account)
    request: dict[str, Any] = {"request": legacy}
    if uuid:
        request["accountId"] = uuid
    body: Any = client.post(gbm_http.POSITIONS_URL, request)
    if not isinstance(body, dict):
        raise gbm_http.ServiceError("the position summary is not an object")
    return parse_summary(body, now, account=account)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--account", choices=sorted(ACCOUNT_TEMPLATES), default="trading")
    parser.add_argument("--output", type=Path, required=True, help="where to write the positions")
    parser.add_argument("--usage-file", type=Path, help="default: <store>/.cache/gbm-usage.json")
    return parser.parse_args(argv)


def main(
    argv: list[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    choice: VaultChoice | None = None,
    transport: httpx.BaseTransport | None = None,
    pacer: Pacer | None = None,
    now: datetime | None = None,
    clock: Callable[[], datetime] = gbm_http.utc_now,
) -> int:
    args: argparse.Namespace = parse_args(argv)
    moment: datetime = now or datetime.now(UTC)
    usage_file: Path = args.usage_file or gbm_session.store_dir() / ".cache" / "gbm-usage.json"
    try:
        budget: Budget = Budget.from_env(environ if environ is not None else os.environ)
        session: Session = gbm_session.fresh_session(
            choice or gbm_session.open_vault(), transport=transport, now=moment
        )
        with GbmClient(
            Credentials(session.access_token, session.latitude, session.longitude),
            ledger=Ledger.load(usage_file, moment),
            budget=budget,
            pacer=pacer or Pacer(budget),
            transport=transport,
            now=clock,
        ) as client:
            result: dict[str, Any] = fetch_positions(client, args.account, moment)
    except GbmError as error:
        print(f"error: {gbm_http.redact(str(error))}", file=sys.stderr)
        return error.exit_code
    gbm_http.write_json_atomic(args.output, result)
    print(json.dumps(result, indent=2))
    return gbm_http.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
