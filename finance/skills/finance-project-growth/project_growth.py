# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Simulate the outcome range of a portfolio over a short window.

A model, not a forecast. Each position follows geometric Brownian motion with the
annual return and annual volatility the input gives. Positions share one pairwise
correlation (a single common factor). The run is seeded, so the same input gives the
same output.

Input JSON:

    {
      "capital": 10000,
      "currency": "USD",
      "days": 63,
      "correlation": 0.5,
      "paths": 10000,
      "seed": 42,
      "positions": [
        {"ticker": "VOO", "weight": 0.5, "annual_return": 0.07, "annual_volatility": 0.16}
      ]
    }

`weight` is the fraction of capital; what the weights leave out is cash, which earns
nothing. `days`, `correlation`, `paths` and `seed` are optional.

Output JSON, on stdout and, with `--output`, in a file: the assumptions, then for each
position and for the portfolio the expected, 5th, 50th and 95th percentile return, the
probability of a gain and the probability of a loss of 10% or more.

Exit codes: 0 done, 2 invalid input.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import SupportsFloat

TRADING_DAYS_PER_YEAR = 252
DEFAULT_DAYS = 63
DEFAULT_CORRELATION = 0.5
DEFAULT_PATHS = 10_000
DEFAULT_SEED = 42
LOSS_THRESHOLD = -0.10
MAX_PATHS = 200_000
MAX_DAYS = 2520
MAX_VOLATILITY = 5.0
MAX_ABS_RETURN = 10.0


class InputError(ValueError):
    pass


def finite(value: SupportsFloat | str | bytes, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise InputError(f"{name} must be a number") from error
    if not math.isfinite(number):
        raise InputError(f"{name} must be finite")
    return number


def whole(value: SupportsFloat | str | bytes, name: str) -> int:
    number = finite(value, name)
    if number != int(number):
        raise InputError(f"{name} must be a whole number")
    return int(number)


@dataclass(frozen=True)
class Position:
    ticker: str
    weight: float
    annual_return: float
    annual_volatility: float


@dataclass(frozen=True)
class Scenario:
    capital: float
    currency: str
    days: int
    correlation: float
    paths: int
    seed: int
    positions: tuple[Position, ...]


def parse_scenario(data: dict) -> Scenario:
    try:
        raw_capital = data["capital"]
        raw_positions = data["positions"]
    except (KeyError, TypeError) as error:
        raise InputError(f"missing required field: {error}") from error
    capital = finite(raw_capital, "capital")

    if capital <= 0:
        raise InputError("capital must be positive")
    if not raw_positions:
        raise InputError("positions must not be empty")

    positions = []
    for raw in raw_positions:
        try:
            ticker = str(raw["ticker"])
            raw_fields = (raw["weight"], raw["annual_return"], raw["annual_volatility"])
        except (KeyError, TypeError) as error:
            raise InputError(f"invalid position {raw!r}: missing {error}") from error
        position = Position(
            ticker=ticker,
            weight=finite(raw_fields[0], f"{ticker}: weight"),
            annual_return=finite(raw_fields[1], f"{ticker}: annual_return"),
            annual_volatility=finite(raw_fields[2], f"{ticker}: annual_volatility"),
        )
        if not 0 < position.weight <= 1:
            raise InputError(f"{ticker}: weight must be in (0, 1]")
        if not 0 <= position.annual_volatility <= MAX_VOLATILITY:
            raise InputError(f"{ticker}: annual_volatility must be in [0, {MAX_VOLATILITY}]")
        if abs(position.annual_return) > MAX_ABS_RETURN:
            raise InputError(f"{ticker}: annual_return must be within +/-{MAX_ABS_RETURN}")
        positions.append(position)

    if sum(position.weight for position in positions) > 1 + 1e-9:
        raise InputError("weights sum to more than 1")

    days = whole(data.get("days", DEFAULT_DAYS), "days")
    correlation = finite(data.get("correlation", DEFAULT_CORRELATION), "correlation")
    paths = whole(data.get("paths", DEFAULT_PATHS), "paths")
    if not 1 <= days <= MAX_DAYS:
        raise InputError(f"days must be in [1, {MAX_DAYS}]")
    if not 0 <= correlation <= 1:
        raise InputError("correlation must be in [0, 1]")
    if not 1 <= paths <= MAX_PATHS:
        raise InputError(f"paths must be in [1, {MAX_PATHS}]")

    return Scenario(
        capital=capital,
        currency=str(data.get("currency", "")),
        days=days,
        correlation=correlation,
        paths=paths,
        seed=whole(data.get("seed", DEFAULT_SEED), "seed"),
        positions=tuple(positions),
    )


def simulate(scenario: Scenario) -> tuple[list[list[float]], list[float]]:
    """Return each position's simulated returns, and the portfolio's, one value per path."""
    rng = random.Random(scenario.seed)
    horizon = scenario.days / TRADING_DAYS_PER_YEAR
    common = math.sqrt(scenario.correlation)
    idiosyncratic = math.sqrt(1 - scenario.correlation)
    cash_weight = 1 - sum(position.weight for position in scenario.positions)

    position_returns: list[list[float]] = [[] for _ in scenario.positions]
    portfolio_returns: list[float] = []
    for _ in range(scenario.paths):
        factor = rng.gauss(0, 1)
        portfolio = cash_weight
        for index, position in enumerate(scenario.positions):
            shock = common * factor + idiosyncratic * rng.gauss(0, 1)
            drift = (position.annual_return - position.annual_volatility**2 / 2) * horizon
            growth = math.exp(drift + position.annual_volatility * math.sqrt(horizon) * shock)
            position_returns[index].append(growth - 1)
            portfolio += position.weight * growth
        portfolio_returns.append(portfolio - 1)
    return position_returns, portfolio_returns


def percentile(sorted_values: list[float], fraction: float) -> float:
    index = min(len(sorted_values) - 1, max(0, round(fraction * (len(sorted_values) - 1))))
    return sorted_values[index]


def summarize(returns: list[float], amount: float) -> dict:
    ordered = sorted(returns)
    count = len(ordered)
    return {
        "amount": round(amount, 2),
        "expected_return": round(sum(ordered) / count, 4),
        "p05_return": round(percentile(ordered, 0.05), 4),
        "p50_return": round(percentile(ordered, 0.50), 4),
        "p95_return": round(percentile(ordered, 0.95), 4),
        "p05_value": round(amount * (1 + percentile(ordered, 0.05)), 2),
        "p50_value": round(amount * (1 + percentile(ordered, 0.50)), 2),
        "p95_value": round(amount * (1 + percentile(ordered, 0.95)), 2),
        "probability_gain": round(sum(value > 0 for value in ordered) / count, 4),
        "probability_loss_10pct": round(sum(value <= LOSS_THRESHOLD for value in ordered) / count, 4),
    }


def project(scenario: Scenario) -> dict:
    position_returns, portfolio_returns = simulate(scenario)
    return {
        "assumptions": {
            "capital": scenario.capital,
            "currency": scenario.currency,
            "days": scenario.days,
            "correlation": scenario.correlation,
            "paths": scenario.paths,
            "seed": scenario.seed,
            "model": "geometric Brownian motion, one common correlation, cash earns nothing",
        },
        "positions": [
            {
                "ticker": position.ticker,
                "weight": position.weight,
                "annual_return": position.annual_return,
                "annual_volatility": position.annual_volatility,
                **summarize(returns, scenario.capital * position.weight),
            }
            for position, returns in zip(scenario.positions, position_returns, strict=True)
        ],
        "portfolio": summarize(portfolio_returns, scenario.capital),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--input", type=Path, required=True, help="scenario JSON file")
    parser.add_argument("--output", type=Path, help="also write the result to this file")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        scenario = parse_scenario(json.loads(args.input.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, InputError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    result = json.dumps(project(scenario), indent=2)
    print(result)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(result + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
