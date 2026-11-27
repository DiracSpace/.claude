import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_buy  # noqa: E402

TODAY = date(2026, 11, 27)

BASE = [
    "--portfolio-value", "2379.94",
    "--position-value", "0",
    "--cash", "2004.64",
    "--price", "85.10",
    "--units", "3",
    "--limit", "0.15",
    "--verdict", "pass",
]  # fmt: skip


def run(capsys: pytest.CaptureFixture[str], *extra: str, base: list[str] | None = None) -> tuple[int, dict]:
    code = check_buy.main([*(BASE if base is None else base), *extra], today=TODAY)
    out = capsys.readouterr().out
    return code, json.loads(out) if out else {}


def codes(result: dict) -> list[str]:
    return [item["code"] for item in result["findings"]]


def test_a_buy_inside_every_limit_fits(capsys: pytest.CaptureFixture[str]) -> None:
    code, result = run(capsys)

    assert code == 0
    assert result["outcome"] == "fits"
    assert result["amount"] == 255.3
    assert result["commission"] == 0.64
    assert result["total"] == 255.94
    assert result["cash_after"] == 1748.7
    assert result["share_after"] == pytest.approx(0.1073, abs=0.0001)
    assert result["findings"] == []


def test_over_the_limit_waits_and_names_the_units_that_fit(capsys: pytest.CaptureFixture[str]) -> None:
    code, result = run(capsys, "--units", "5")

    assert code == 0
    assert result["outcome"] == "wait"
    assert codes(result) == ["over-limit"]
    assert result["most_units_within_limit"] == 4


def test_an_existing_position_counts_toward_the_limit(capsys: pytest.CaptureFixture[str]) -> None:
    base = [*BASE]
    base[base.index("--position-value") + 1] = "1139.55"

    _, result = run(capsys, base=base)

    assert "over-limit" in codes(result)
    assert result["share_before"] == pytest.approx(0.4788, abs=0.0001)
    assert result["most_units_within_limit"] == 0


def test_not_enough_cash_does_not_fit(capsys: pytest.CaptureFixture[str]) -> None:
    _, result = run(capsys, "--cash", "100")

    assert result["outcome"] == "does-not-fit"
    assert "not-enough-cash" in codes(result)
    assert result["most_units_with_cash"] == 1


def test_an_avoid_verdict_does_not_fit_and_a_watch_verdict_is_only_noted(capsys: pytest.CaptureFixture[str]) -> None:
    _, avoid = run(capsys, "--verdict", "avoid")
    _, watch = run(capsys, "--verdict", "watch")

    assert avoid["outcome"] == "does-not-fit"
    assert watch["outcome"] == "fits"
    assert codes(watch) == ["verdict-watch"]


def test_a_price_far_from_the_research_price_waits(capsys: pytest.CaptureFixture[str]) -> None:
    _, near = run(capsys, "--researched-price", "84.00")
    _, far = run(capsys, "--researched-price", "75.00")

    assert near["outcome"] == "fits"
    assert far["outcome"] == "wait"
    assert codes(far) == ["price-moved"]


def test_old_research_waits(capsys: pytest.CaptureFixture[str]) -> None:
    _, fresh = run(capsys, "--researched-on", "2026-11-01")
    _, old = run(capsys, "--researched-on", "2026-10-01")

    assert fresh["outcome"] == "fits"
    assert codes(old) == ["research-old"]


def test_a_stop_outranks_a_wait(capsys: pytest.CaptureFixture[str]) -> None:
    _, result = run(capsys, "--units", "5", "--cash", "100")

    assert result["outcome"] == "does-not-fit"
    assert {"over-limit", "not-enough-cash"} <= set(codes(result))


@pytest.mark.parametrize(
    "extra",
    [
        ("--units", "0"),
        ("--units", "1.5"),
        ("--price", "0"),
        ("--price", "nan"),
        ("--cash", "-1"),
        ("--limit", "0"),
        ("--limit", "1.5"),
        ("--commission-rate", "0.5"),
        ("--verdict", "buy"),
        ("--researched-on", "yesterday"),
        ("--position-value", "5000"),
    ],
)
def test_a_wrong_argument_exits_2_and_prints_nothing(
    capsys: pytest.CaptureFixture[str], extra: tuple[str, ...]
) -> None:
    code, result = run(capsys, *extra)

    assert code == 2
    assert result == {}
