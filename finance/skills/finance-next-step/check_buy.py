# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Check one planned purchase against the user's own limits, and show the arithmetic.

The check answers "does this buy fit the rules you set?", never "should you buy?". It reads
figures the user and the store already hold and prints JSON.

    check_buy.py --portfolio-value 2379.94 --position-value 0 --cash 2004.64 \\
        --price 85.10 --units 3 --limit 0.15 --verdict pass \\
        --researched-price 84.00 --researched-on 2026-11-20

Arguments:

    --portfolio-value  total value of the portfolio now, cash included
    --position-value   value of this ticker now (0 for a new position)
    --cash             cash available now
    --price            price per unit the user plans to pay
    --units            whole units to buy
    --commission-rate  fraction of the amount charged on a buy (default 0.0025, the GBM+ rate on a real order)
    --limit            largest share of the portfolio one position may hold (0.15 for short-term-growth)
    --verdict          the research verdict: pass, watch or avoid
    --researched-price price in the research report (optional)
    --researched-on    date of that price, YYYY-MM-DD (optional)

Output JSON:

    {
      "amount": 255.3, "commission": 0.64, "total": 255.94, "cash_after": 1748.7,
      "share_before": 0.0, "share_after": 0.1076, "limit": 0.15,
      "most_units_within_limit": 4, "most_units_with_cash": 23,
      "outcome": "fits" | "wait" | "does-not-fit",
      "findings": [{"level": "stop" | "wait" | "note", "code": "over-limit", "text": "..."}]
    }

`outcome` is `does-not-fit` when a finding is `stop`, `wait` when one is `wait`, otherwise `fits`.
Exit codes: 0 done, 2 an argument is wrong.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import UTC, date, datetime

PRICE_DRIFT = 0.05
RESEARCH_MAX_AGE_DAYS = 30
VERDICTS = ("pass", "watch", "avoid")


class CheckError(Exception):
    """An argument is wrong."""


def money(value: float) -> float:
    return round(value, 2)


def finding(level: str, code: str, text: str) -> dict[str, str]:
    return {"level": level, "code": code, "text": text}


def check(
    *,
    portfolio_value: float,
    position_value: float,
    cash: float,
    price: float,
    units: int,
    commission_rate: float,
    limit: float,
    verdict: str,
    researched_price: float | None,
    researched_on: date | None,
    today: date,
) -> dict:
    """Return the amounts, the shares before and after, and the findings for one purchase."""
    amount = price * units
    commission = amount * commission_rate
    total = amount + commission
    portfolio_after = portfolio_value - commission
    share_before = position_value / portfolio_value
    share_after = (position_value + amount) / portfolio_after
    unit_cost = price * (1 + commission_rate)
    most_with_cash = math.floor(cash / unit_cost)
    room = limit * portfolio_value - position_value
    most_within_limit = max(0, math.floor(room / price)) if room > 0 else 0
    findings: list[dict[str, str]] = []

    if verdict == "avoid":
        findings.append(finding("stop", "verdict-avoid", "The research found a red flag and marked this ticker avoid."))
    elif verdict == "watch":
        findings.append(finding("note", "verdict-watch", "The research marked this ticker watch, not pass."))
    if total > cash:
        findings.append(
            finding("stop", "not-enough-cash", f"The buy costs {money(total)} with commission. Cash is {money(cash)}.")
        )
    if share_after > limit:
        findings.append(
            finding(
                "wait",
                "over-limit",
                f"After the buy this ticker is {share_after:.1%} of the portfolio. Your limit is {limit:.1%}. "
                f"{most_within_limit} unit(s) would stay inside it.",
            )
        )
    if researched_price is not None:
        drift = (price - researched_price) / researched_price
        if abs(drift) > PRICE_DRIFT:
            findings.append(
                finding(
                    "wait",
                    "price-moved",
                    f"The price is {drift:+.1%} from the {researched_price} in the research. Research it again.",
                )
            )
    if researched_on is not None and (today - researched_on).days > RESEARCH_MAX_AGE_DAYS:
        findings.append(
            finding(
                "wait",
                "research-old",
                f"The research price is {(today - researched_on).days} days old. The limit is {RESEARCH_MAX_AGE_DAYS}.",
            )
        )

    levels = {item["level"] for item in findings}
    outcome = "does-not-fit" if "stop" in levels else "wait" if "wait" in levels else "fits"
    return {
        "amount": money(amount),
        "commission": money(commission),
        "total": money(total),
        "cash_after": money(cash - total),
        "share_before": round(share_before, 4),
        "share_after": round(share_after, 4),
        "limit": limit,
        "most_units_within_limit": most_within_limit,
        "most_units_with_cash": most_with_cash,
        "outcome": outcome,
        "findings": findings,
    }


def positive(name: str, value: float) -> float:
    if not math.isfinite(value) or value <= 0:
        raise CheckError(f"{name} must be a number above 0")
    return value


def parse_date(name: str, text: str | None) -> date | None:
    if text is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise CheckError(f"{name} must be a date as YYYY-MM-DD") from None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--portfolio-value", type=float, required=True)
    parser.add_argument("--position-value", type=float, required=True)
    parser.add_argument("--cash", type=float, required=True)
    parser.add_argument("--price", type=float, required=True)
    parser.add_argument("--units", type=int, required=True)
    parser.add_argument("--commission-rate", type=float, default=0.0025)
    parser.add_argument("--limit", type=float, required=True)
    parser.add_argument("--verdict", choices=VERDICTS, required=True)
    parser.add_argument("--researched-price", type=float)
    parser.add_argument("--researched-on")
    return parser


def main(argv: list[str] | None = None, *, today: date | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exit_:
        return 2 if exit_.code else 0
    try:
        portfolio_value = positive("--portfolio-value", args.portfolio_value)
        price = positive("--price", args.price)
        if args.units < 1:
            raise CheckError("--units must be a whole number of 1 or more")
        if args.position_value < 0 or not math.isfinite(args.position_value):
            raise CheckError("--position-value must be 0 or more")
        if args.cash < 0 or not math.isfinite(args.cash):
            raise CheckError("--cash must be 0 or more")
        if not 0 <= args.commission_rate < 0.1:
            raise CheckError("--commission-rate must be a fraction from 0 to 0.1")
        if not 0 < args.limit <= 1:
            raise CheckError("--limit must be a fraction above 0 and at most 1")
        if args.position_value > portfolio_value:
            raise CheckError("--position-value cannot exceed --portfolio-value")
        researched_price = args.researched_price
        if researched_price is not None:
            positive("--researched-price", researched_price)
        result = check(
            portfolio_value=portfolio_value,
            position_value=args.position_value,
            cash=args.cash,
            price=price,
            units=args.units,
            commission_rate=args.commission_rate,
            limit=args.limit,
            verdict=args.verdict,
            researched_price=researched_price,
            researched_on=parse_date("--researched-on", args.researched_on),
            today=today or datetime.now(UTC).date(),
        )
    except CheckError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
