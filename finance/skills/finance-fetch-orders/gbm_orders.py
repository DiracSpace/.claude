# /// script
# requires-python = ">=3.14"
# dependencies = ["httpx>=0.28.1"]
#
# [tool.uv]
# exclude-newer = "7 days"
# ///
"""Read the filled GBM+ orders of a date range and save them, with commission and VAT, as JSON.

    uv run --script gbm_orders.py --output ~/.finance/orders.json [--since YYYY-MM-DD] [--until YYYY-MM-DD]

The orders request takes one day, so a range is one request per day. A past day never changes once read, so it is cached
with no expiry; today is read again after 5 minutes. Requests are paced and counted against the budgets in
`gbm_http.py`,
and a run reads at most 31 days. The days it did not read are in `pending_days`, and the next run reads them.

The output holds each filled order's date, time, ticker, side, units, price, commission and VAT, and its order id.
It holds
no contract, account or user id. `implied_commission_rate` is total commission over total amount; `vat_rate` is VAT over
commission.

Without `--since` the range starts at the last day already read (a past day comes from the cache, so the run reads only
what is new). With no earlier read, `--since` is required.

Exit codes: 0 done, 2 a wrong argument or no session, 3 the session was refused, 4 a request budget was reached
(partial result written), 5 the service failed (partial result written).
"""

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import gbm_http  # noqa: E402
import gbm_session  # noqa: E402
from gbm_http import Budget, Credentials, GbmClient, GbmError, Ledger, Pacer, RequestCapError, UsageError  # noqa: E402
from gbm_session import Session, VaultChoice  # noqa: E402

MEXICO_CITY = timezone(timedelta(hours=-6))  # fixed: Mexico has had no daylight saving time since 2022
FILLED = 7
TODAY_TTL = timedelta(minutes=5)
SOURCE = "GBM+ order blotter (unofficial web API)"
INSTRUMENT_TYPES = [0, 2]


def process_date(day: date) -> str:
    """The day boundary GBM uses: 06:00 UTC, midnight in Mexico City."""
    return datetime(day.year, day.month, day.day, 6, tzinfo=UTC).isoformat().replace("+00:00", "Z")


def days_between(first: date, last: date) -> list[date]:
    return [first + timedelta(days=offset) for offset in range((last - first).days + 1)]


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def to_order(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    """One filled order, with no account id, or None when the order did not fill."""
    if raw.get("gbmIntProcessStatus") != FILLED:
        return None
    moment: str = str(raw.get("processDate", ""))
    units: float = _number(raw.get("assignedQuantity"))
    price: float = _number(raw.get("averagePrice"))
    return {
        "id": str(raw.get("sobId", "")),
        "date": moment[:10],
        "time": moment[11:19],
        "ticker": str(raw.get("issueId", "")),
        "side": "buy" if raw.get("bitBuy") else "sell",
        "units": units,
        "price": price,
        "amount": round(units * price, 2),
        "commission": _number(raw.get("commision")),
        "vat": _number(raw.get("iva")),
        "instrument_type": raw.get("instrumentType"),
    }


@dataclass
class OrderCache:
    """Each day read, with the orders it held and when it was read."""

    days: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> OrderCache:
        try:
            raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            days: dict[str, dict[str, Any]] = {
                day: {"read_at": entry["read_at"], "orders": list(entry["orders"])}
                for day, entry in raw["days"].items()
            }
        except OSError, ValueError, KeyError, TypeError, AttributeError:
            return cls()
        return cls(days=days)

    def fresh(self, day: date, today: date, now: datetime) -> bool:
        entry: dict[str, Any] | None = self.days.get(day.isoformat())
        if entry is None:
            return False
        if day < today:
            return True
        return now - datetime.fromisoformat(entry["read_at"]) < TODAY_TTL

    def put(self, day: date, orders: list[dict[str, Any]], now: datetime) -> None:
        self.days[day.isoformat()] = {"read_at": now.isoformat(), "orders": orders}

    def last_day(self) -> date | None:
        return max((date.fromisoformat(day) for day in self.days), default=None)


def implied_rates(orders: list[dict[str, Any]]) -> tuple[float | None, float | None]:
    amount: float = sum(order["amount"] for order in orders if order["commission"] > 0)
    commission: float = sum(order["commission"] for order in orders if order["commission"] > 0)
    vat: float = sum(order["vat"] for order in orders if order["commission"] > 0)
    if amount <= 0 or commission <= 0:
        return None, None
    return round(commission / amount, 6), round(vat / commission, 4)


def resolve_range(since: date | None, until: date | None, cache: OrderCache, today: date) -> tuple[date, date]:
    last: date = until or today
    if last > today:
        raise UsageError("--until is in the future")
    if since is None:
        previous: date | None = cache.last_day()
        if previous is None:
            raise UsageError("--since is required when no orders were read before")
        since = previous  # the last day read is read again if it was today; a past day comes from the cache
    if since > today:
        raise UsageError("--since is in the future")
    if since > last:
        raise UsageError("--since is after --until")
    return since, last


def primary_account(client: GbmClient) -> str:
    """The id of the `trading` account the orders request answers for. Never printed or saved."""
    contracts: Any = client.get(gbm_http.CONTRACTS_URL)
    if not isinstance(contracts, list) or not contracts or "contract_id" not in contracts[0]:
        raise gbm_http.ServiceError("GBM listed no contract")
    contract_id: str = str(contracts[0]["contract_id"])
    client.remember(contract_id)
    accounts: Any = client.get(f"{gbm_http.API_HOST}/v2/contracts/{contract_id}/accounts")
    if not isinstance(accounts, list):
        raise gbm_http.ServiceError("GBM listed no accounts")
    for account in accounts:
        if isinstance(account, dict) and account.get("management_type_template") == "trading":
            legacy: str = str(account.get("legacy_contract_id", ""))
            client.remember(legacy)
            return legacy
    raise gbm_http.ServiceError("the contract has no `trading` account")


def read_day(client: GbmClient, account: str, day: date) -> list[dict[str, Any]]:
    body: Any = client.post(
        gbm_http.ORDERS_URL,
        {"contractId": account, "instrumentTypes": INSTRUMENT_TYPES, "processDate": process_date(day)},
    )
    if not isinstance(body, dict):
        raise gbm_http.ServiceError("the orders answer is not an object")
    listed: Any = body.get("ordersList") or []
    if not isinstance(listed, list):
        raise gbm_http.ServiceError("the orders answer holds no list")
    return [order for item in listed if isinstance(item, dict) and (order := to_order(item)) is not None]


def fetch(
    client: GbmClient,
    cache: OrderCache,
    first: date,
    last: date,
    *,
    today: date,
    now: datetime,
    days_per_run: int,
) -> dict[str, Any]:
    """Reads the days not fresh in the cache, up to `days_per_run`. Stops at a budget or a service failure."""
    wanted: list[date] = days_between(first, last)
    stale: list[date] = [day for day in wanted if not cache.fresh(day, today, now)]
    result: dict[str, Any] = {
        "read_days": [],
        "cached_days": [day.isoformat() for day in wanted if day not in stale],
        "pending_days": [],
        "errors": [],
        "exit_code": gbm_http.EXIT_OK,
    }
    if not stale:
        return result
    account: str = primary_account(client)
    for position, day in enumerate(stale):
        if len(result["read_days"]) >= days_per_run:
            result["pending_days"] = [pending.isoformat() for pending in stale[position:]]
            result["errors"].append(f"stopped after {days_per_run} days in one run")
            result["exit_code"] = gbm_http.EXIT_CAP
            break
        try:
            cache.put(day, read_day(client, account, day), now)
            result["read_days"].append(day.isoformat())
        except RequestCapError as error:
            result["pending_days"] = [pending.isoformat() for pending in stale[position:]]
            result["errors"].append(str(error))
            result["exit_code"] = gbm_http.EXIT_CAP
            break
        except gbm_http.ServiceError as error:
            result["pending_days"] = [pending.isoformat() for pending in stale[position:]]
            result["errors"].append(gbm_http.redact(str(error)))
            result["exit_code"] = gbm_http.EXIT_SERVICE
            break
        except gbm_http.SessionRefusedError as error:
            result["pending_days"] = [pending.isoformat() for pending in stale[position:]]
            result["errors"].append(gbm_http.redact(str(error)))
            result["exit_code"] = gbm_http.EXIT_REFUSED
            break
    return result


def build_output(
    cache: OrderCache, first: date, last: date, outcome: Mapping[str, Any], now: datetime
) -> dict[str, Any]:
    orders: list[dict[str, Any]] = sorted(
        (
            order
            for day, entry in cache.days.items()
            if first.isoformat() <= day <= last.isoformat()
            for order in entry["orders"]
        ),
        key=lambda order: (order["date"], order["time"], order["id"]),
    )
    commission_rate, vat_rate = implied_rates(orders)
    return {
        "source": SOURCE,
        "fetched_at": now.isoformat(),
        "range": {"since": first.isoformat(), "until": last.isoformat()},
        "orders": orders,
        "read_days": outcome["read_days"],
        "cached_days": outcome["cached_days"],
        "pending_days": outcome["pending_days"],
        "implied_commission_rate": commission_rate,
        "vat_rate": vat_rate,
        "errors": outcome["errors"],
    }


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"'{text}' is not a date as YYYY-MM-DD") from error


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--since", type=_date, help="first day; default: the day after the last day read")
    parser.add_argument("--until", type=_date, help="last day; default: today in Mexico City")
    parser.add_argument("--output", type=Path, required=True, help="where to write the orders")
    parser.add_argument("--cache-file", type=Path, help="default: <store>/.cache/gbm-orders.json")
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
    variables: Mapping[str, str] = environ if environ is not None else os.environ
    cache_file: Path = args.cache_file or gbm_session.store_dir() / ".cache" / "gbm-orders.json"
    usage_file: Path = args.usage_file or gbm_session.store_dir() / ".cache" / "gbm-usage.json"
    try:
        budget: Budget = Budget.from_env(variables)
        cache: OrderCache = OrderCache.load(cache_file)
        today: date = moment.astimezone(MEXICO_CITY).date()
        first, last = resolve_range(args.since, args.until, cache, today)
        session: Session = gbm_session.fresh_session(
            choice or gbm_session.open_vault(), transport=transport, now=moment
        )
        ledger: Ledger = Ledger.load(usage_file, moment)
        with GbmClient(
            Credentials(session.access_token, session.latitude, session.longitude),
            ledger=ledger,
            budget=budget,
            pacer=pacer or Pacer(budget),
            transport=transport,
            now=clock,
        ) as client:
            outcome: dict[str, Any] = fetch(
                client, cache, first, last, today=today, now=moment, days_per_run=budget.days_per_run
            )
    except GbmError as error:
        print(f"error: {gbm_http.redact(str(error))}", file=sys.stderr)
        return error.exit_code
    gbm_http.write_json_atomic(cache_file, {"days": cache.days})
    output: dict[str, Any] = build_output(cache, first, last, outcome, moment)
    gbm_http.write_json_atomic(args.output, output)
    print(json.dumps(output, indent=2))
    return int(outcome["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
