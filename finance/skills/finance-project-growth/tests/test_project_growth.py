import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import project_growth  # noqa: E402


def scenario(**overrides) -> dict:
    data = {
        "capital": 10_000,
        "currency": "USD",
        "positions": [
            {"ticker": "AAA", "weight": 0.5, "annual_return": 0.08, "annual_volatility": 0.2},
            {"ticker": "BBB", "weight": 0.3, "annual_return": 0.06, "annual_volatility": 0.15},
        ],
        "paths": 2000,
    }
    data.update(overrides)
    return data


def test_same_seed_gives_same_result() -> None:
    first = project_growth.project(project_growth.parse_scenario(scenario()))
    second = project_growth.project(project_growth.parse_scenario(scenario()))

    assert first == second


def test_zero_volatility_grows_at_the_assumed_return() -> None:
    data = scenario(
        positions=[{"ticker": "AAA", "weight": 1.0, "annual_return": 0.10, "annual_volatility": 0.0}],
        days=252,
    )

    result = project_growth.project(project_growth.parse_scenario(data))

    assert result["portfolio"]["p50_return"] == pytest.approx(math.exp(0.10) - 1, abs=1e-4)
    assert result["portfolio"]["probability_gain"] == 1.0
    assert result["portfolio"]["probability_loss_10pct"] == 0.0


def test_cash_earns_nothing() -> None:
    data = scenario(
        positions=[{"ticker": "AAA", "weight": 0.2, "annual_return": 0.0, "annual_volatility": 0.0}],
    )

    result = project_growth.project(project_growth.parse_scenario(data))

    assert result["portfolio"]["expected_return"] == 0.0
    assert result["portfolio"]["probability_gain"] == 0.0


def test_percentiles_are_ordered() -> None:
    result = project_growth.project(project_growth.parse_scenario(scenario()))

    portfolio = result["portfolio"]
    assert portfolio["p05_return"] <= portfolio["p50_return"] <= portfolio["p95_return"]


def test_higher_correlation_widens_the_portfolio_range() -> None:
    low = project_growth.project(project_growth.parse_scenario(scenario(correlation=0.0, paths=20_000)))
    high = project_growth.project(project_growth.parse_scenario(scenario(correlation=1.0, paths=20_000)))

    low_range = low["portfolio"]["p95_return"] - low["portfolio"]["p05_return"]
    high_range = high["portfolio"]["p95_return"] - high["portfolio"]["p05_return"]
    assert high_range > low_range


def test_position_amount_is_capital_times_weight() -> None:
    result = project_growth.project(project_growth.parse_scenario(scenario()))

    assert result["positions"][0]["amount"] == 5000.0
    assert result["positions"][1]["amount"] == 3000.0


@pytest.mark.parametrize(
    "overrides",
    [
        {"capital": 0},
        {"positions": []},
        {"correlation": 1.5},
        {"days": 0},
        {"paths": 0},
        {
            "positions": [
                {"ticker": "A", "weight": 0.7, "annual_return": 0, "annual_volatility": 0.1},
                {"ticker": "B", "weight": 0.5, "annual_return": 0, "annual_volatility": 0.1},
            ]
        },
        {"positions": [{"ticker": "A", "weight": 0.5, "annual_return": 0, "annual_volatility": -0.1}]},
        {"positions": [{"ticker": "A", "weight": 0.5}]},
        {"days": "abc"},
        {"days": 2521},
        {"days": 1.5},
        {"paths": "many"},
        {"correlation": "high"},
        {"correlation": float("nan")},
        {"capital": float("nan")},
        {"capital": float("inf")},
        {"capital": "ten"},
        {"seed": "x"},
        {"positions": [{"ticker": "A", "weight": 0.5, "annual_return": 1e9, "annual_volatility": 0.2}]},
        {"positions": [{"ticker": "A", "weight": 0.5, "annual_return": 0.05, "annual_volatility": float("nan")}]},
        {"positions": [{"ticker": "A", "weight": 0.5, "annual_return": 0.05, "annual_volatility": 6}]},
        {"positions": [{"ticker": "A", "weight": float("nan"), "annual_return": 0.05, "annual_volatility": 0.2}]},
        {"positions": [{"ticker": "A", "weight": 0.5, "annual_return": "x", "annual_volatility": 0.2}]},
        {"positions": ["not a position"]},
    ],
)
def test_invalid_scenario_raises(overrides: dict) -> None:
    with pytest.raises(project_growth.InputError):
        project_growth.parse_scenario(scenario(**overrides))


def test_main_writes_output_and_exits_zero(tmp_path: Path, capsys) -> None:
    source = tmp_path / "input.json"
    target = tmp_path / "out" / "projection.json"
    source.write_text(json.dumps(scenario()), encoding="utf-8")

    code = project_growth.main(["--input", str(source), "--output", str(target)])

    assert code == 0
    assert json.loads(target.read_text(encoding="utf-8")) == json.loads(capsys.readouterr().out)


def test_main_exits_two_on_invalid_input(tmp_path: Path) -> None:
    source = tmp_path / "input.json"
    source.write_text(json.dumps(scenario(capital=-1)), encoding="utf-8")

    assert project_growth.main(["--input", str(source)]) == 2


def test_main_exits_two_on_missing_file(tmp_path: Path) -> None:
    assert project_growth.main(["--input", str(tmp_path / "nope.json")]) == 2
