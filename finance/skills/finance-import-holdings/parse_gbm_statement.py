# /// script
# requires-python = ">=3.14"
# dependencies = ["pypdf>=5"]
# ///
"""Read a GBM Casa de Bolsa monthly account statement (PDF) and print its positions as JSON.

The output holds positions, cash, the portfolio value and the statement date, and
nothing that identifies the holder: no name, contract number, tax id, CLABE or address.

Run it with `uv run --script parse_gbm_statement.py <statement.pdf>`; uv installs pypdf.

Output JSON:

    {
      "institution": "GBM",
      "statement_date": "2026-09-30",
      "currency": "MXN",
      "positions": [
        {"symbol": "IAU", "series": "*", "quantity": 1, "average_cost": 1389.72,
         "total_cost": 1389.72, "market_price": 1411.20452, "market_value": 1411.2}
      ],
      "cash": 6.25,
      "portfolio_value": 1417.45,
      "reconciles": true,
      "warnings": [],
      "age_days": 57
    }

`age_days` is the number of days from the statement date to today, in UTC. The script only
reports it; the finance guidelines say how old is too old.

`symbol` is the issuer name without its series; `*` is the series of a foreign security
listed on Mexico's SIC. Prices and costs are in the statement's currency, so a security
that trades abroad in dollars still shows its price in pesos here.

Only the RENTA VARIABLE (equities and ETFs) section is parsed into positions. Any other
section with a closing balance is named in `warnings`, and `reconciles` is false when the
positions and cash do not add up to the portfolio value.

Exit codes: 0 done, 2 not a readable GBM statement.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

MONTHS = {
    "ENE": 1,
    "FEB": 2,
    "MAR": 3,
    "ABR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AGO": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DIC": 12,
}

AMOUNT = r"\(?-?[\d,]+(?:\.\d+)?\)?"
CLOSING_DATE = re.compile(r"\bAL (\d{2})-([A-Z]{3})-(\d{2})\b")
SUMMARY_LINE = re.compile(
    r"^\s*(?P<name>\D+?)\s+(?P<opening>[\d,]+\.\d{2})\s+(?P<closing>[\d,]+\.\d{2})\s+(?P<share>[\d,]+\.\d{2})\b"
)
POSITION_ROW = re.compile(
    rf"^\s*(?P<symbol>[A-Z0-9.&]+)\s+(?P<series>\S+)\s+(?P<previous>{AMOUNT})\s+(?P<quantity>{AMOUNT})"
    rf"\s+(?P<lent>{AMOUNT})\s+(?P<average_cost>{AMOUNT})\s+(?P<total_cost>{AMOUNT})"
    rf"\s+(?P<market_price>{AMOUNT})\s+(?P<previous_price>{AMOUNT})\s+(?P<market_value>{AMOUNT})"
    rf"\s+(?P<gain>{AMOUNT})\s+(?P<share>{AMOUNT})\s*$"
)
NUMBERS_ONLY_ROW = re.compile(
    rf"^\s*(?P<previous>{AMOUNT})\s+(?P<quantity>{AMOUNT})"
    rf"\s+(?P<lent>{AMOUNT})\s+(?P<average_cost>{AMOUNT})\s+(?P<total_cost>{AMOUNT})"
    rf"\s+(?P<market_price>{AMOUNT})\s+(?P<previous_price>{AMOUNT})\s+(?P<market_value>{AMOUNT})"
    rf"\s+(?P<gain>{AMOUNT})\s+(?P<share>{AMOUNT})\s*$"
)
NAME_LINE = re.compile(r"^\s*[A-Z0-9.&*]+\s*$")
KNOWN_SECTIONS = ("DEUDA", "VALORES EN CORTO", "FONDO DE FONDOS", "GARANT", "DERIVADOS", "EFECTIVO MARGEN")
SECTION_START = "DESGLOSE DEL PORTAFOLIO"
SECTION_ENDS = ("TOTAL: RENTA VARIABLE", "EFECTIVO VALOR", "DESGLOSE DE MOVIMIENTOS")
PARSED_CATEGORIES = ("RENTA VARIABLE", "EFECTIVO", "VALOR DEL PORTAFOLIO")
RECONCILIATION_TOLERANCE = 0.01


class StatementError(ValueError):
    pass


def number(text: str) -> float:
    negative = text.startswith("-") or (text.startswith("(") and text.endswith(")"))
    value = float(text.strip("()-").replace(",", ""))
    return -value if negative else value


def closing_date(text: str) -> str:
    matches = CLOSING_DATE.findall(text)
    if not matches:
        raise StatementError("no closing date found")
    day, month, year = matches[-1]
    if month not in MONTHS:
        raise StatementError(f"unknown month {month!r}")
    return f"{2000 + int(year):04d}-{MONTHS[month]:02d}-{int(day):02d}"


def summary_categories(lines: list[str]) -> dict[str, tuple[float, float]]:
    categories: dict[str, tuple[float, float]] = {}
    for line in lines:
        match = SUMMARY_LINE.match(line)
        if match and not match["name"].strip().upper().startswith("TOTAL"):
            categories[match["name"].strip()] = (number(match["opening"]), number(match["closing"]))
    return categories


def closing_of(categories: dict[str, tuple[float, float]], prefix: str) -> float | None:
    for name, (_, closing) in categories.items():
        if name == prefix or name.startswith(prefix):
            return closing
    return None


def parse_positions(lines: list[str], warnings: list[str]) -> list[dict]:
    positions: list[dict] = []
    in_section = False
    names: list[str] = []
    for line in lines:
        if SECTION_START in line:
            in_section = True
            continue
        if not in_section:
            continue
        if line.strip().startswith(SECTION_ENDS):
            break
        match = POSITION_ROW.match(line)
        symbol, series = (match["symbol"], match["series"]) if match else (None, None)
        if match is None and len(names) == 2:
            # Mexican-exchange rows print the issuer and the series on the two lines above the figures.
            match = NUMBERS_ONLY_ROW.match(line)
            symbol, series = names[0], names[1]
        names = [*names, line.strip()][-2:] if NAME_LINE.match(line) else []
        if match:
            positions.append(
                {
                    "symbol": symbol,
                    "series": series,
                    "quantity": number(match["quantity"]),
                    "average_cost": number(match["average_cost"]),
                    "total_cost": number(match["total_cost"]),
                    "market_price": number(match["market_price"]),
                    "market_value": number(match["market_value"]),
                }
            )
        elif re.search(r"\d", line) and not line.strip().startswith(("Total", "TOTAL")) and len(line.split()) > 6:
            figures = " ".join(token for token in line.split() if re.fullmatch(AMOUNT, token))
            warnings.append(f"row not parsed, figures: {figures}")
    return positions


def parse_statement(text: str) -> dict:
    upper = text.upper()
    if "RESUMEN DEL PORTAFOLIO" not in upper or SECTION_START not in upper:
        raise StatementError("not a GBM monthly statement: no portfolio summary found")

    lines = text.splitlines()
    warnings: list[str] = []
    categories = summary_categories(lines)
    positions = parse_positions(lines, warnings)

    cash = closing_of(categories, "EFECTIVO") or 0.0
    portfolio_value = closing_of(categories, "VALOR DEL PORTAFOLIO")
    if portfolio_value is None:
        raise StatementError("no portfolio value found")

    for name, (_, closing) in categories.items():
        if closing > 0 and not name.startswith(PARSED_CATEGORIES):
            label = name if name.upper().startswith(KNOWN_SECTIONS) else "a line that is not a known section"
            warnings.append(f"section not parsed, closing balance {closing:.2f}: {label}")

    difference = round(portfolio_value - cash - sum(position["market_value"] for position in positions), 2)
    currency = "MXN" if "MONEDA NACIONAL" in upper else None
    if currency is None:
        warnings.append("currency not stated; assume nothing")

    return {
        "institution": "GBM",
        "statement_date": closing_date(text),
        "currency": currency,
        "positions": positions,
        "cash": cash,
        "portfolio_value": portfolio_value,
        "reconciles": abs(difference) <= RECONCILIATION_TOLERANCE,
        "warnings": warnings,
    }


def extract_text(path: Path) -> str:
    from pypdf import PdfReader

    return "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("statement", type=Path, help="the statement PDF")
    return parser.parse_args(argv)


def age_in_days(statement_date: str, today: date) -> int:
    return (today - date.fromisoformat(statement_date)).days


def main(argv: list[str] | None = None, today: date | None = None) -> int:
    path = parse_args(argv).statement
    if path.suffix.lower() != ".pdf":
        print(
            f"error: {path.name} is not a PDF. A CFDI .xml is the invoice for commissions, not the positions.",
            file=sys.stderr,
        )
        return 2
    try:
        result = parse_statement(extract_text(path))
    except (OSError, StatementError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    result["age_days"] = age_in_days(result["statement_date"], today or datetime.now(UTC).date())
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
