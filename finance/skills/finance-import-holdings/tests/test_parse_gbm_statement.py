import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_sample_pdf  # noqa: E402
import parse_gbm_statement  # noqa: E402

STATEMENT = """RESUMEN DEL PORTAFOLIO
 SALDO SALDO % DE
PORTAFOLIO AL 31-AGO-26 AL 30-SEP-26  PORTAFOLIO MOVIMIENTOS DEL 1 AL 30 DE SEPTIEMBRE DE 2026
DEUDA  0.00  0.00  0.00 ENTRADAS DE EFECTIVO  500.00
RENTA VARIABLE  0.00  2,105.00  95.00 SALIDAS DE EFECTIVO  0.00
VALORES EN CORTO / PR�STAMO DE VALORES  0.00  0.00  0.00
FONDO DE FONDOS  0.00  0.00  0.00
EFECTIVO  0.00  110.50  5.00
EFECTIVO MARGEN INICIAL Y VARIACION  0.00  0.00  0.00
VALOR DEL PORTAFOLIO ¹  0.00  2,215.50  100.00
DESGLOSE DEL PORTAFOLIO
RENTA VARIABLE
ACCIONES DEL SIC
EMISORA NO. T�TULOS MES
 AAA *  0  2  0  900.000000  1,800.00  1,000.000000  990.000000  2,000.00  200.00  90.00
 BBB *  1  1  0  100.500000  100.50  105.000000  101.000000  105.00  4.50  5.00
 Total: ACCIONES DEL SIC  2,105.00  204.50  95.00
 TOTAL: RENTA VARIABLE  2,105.00  204.50  95.00
EFECTIVO VALOR % DE CART.
TOTAL EN EFECTIVO  110.50  5.00
Todos los importes y c�lculos est�n expresados en Moneda Nacional
"""


def test_parses_positions_cash_and_value() -> None:
    result = parse_gbm_statement.parse_statement(STATEMENT)

    assert result["statement_date"] == "2026-09-30"
    assert result["currency"] == "MXN"
    assert result["cash"] == 110.50
    assert result["portfolio_value"] == 2215.50
    assert result["positions"] == [
        {
            "symbol": "AAA",
            "series": "*",
            "quantity": 2,
            "average_cost": 900.0,
            "total_cost": 1800.0,
            "market_price": 1000.0,
            "market_value": 2000.0,
        },
        {
            "symbol": "BBB",
            "series": "*",
            "quantity": 1,
            "average_cost": 100.5,
            "total_cost": 100.5,
            "market_price": 105.0,
            "market_value": 105.0,
        },
    ]


def test_reconciles_when_positions_and_cash_match_the_total() -> None:
    result = parse_gbm_statement.parse_statement(STATEMENT)

    assert result["reconciles"] is True
    assert result["warnings"] == []


def test_does_not_reconcile_when_a_position_is_missing() -> None:
    missing = STATEMENT.replace(" BBB *  1  1  0  100.500000  100.50  105.000000  101.000000  105.00  4.50  5.00\n", "")

    result = parse_gbm_statement.parse_statement(missing)

    assert result["reconciles"] is False


def test_warns_about_a_section_it_does_not_parse() -> None:
    with_debt = STATEMENT.replace("DEUDA  0.00  0.00  0.00", "DEUDA  0.00  300.00  10.00")

    result = parse_gbm_statement.parse_statement(with_debt)

    assert any("DEUDA" in warning for warning in result["warnings"])


def test_warns_about_a_row_it_cannot_parse() -> None:
    broken = STATEMENT.replace(" BBB *  1  1  0  100.500000", " BBB *  1  one  0  100.500000")

    result = parse_gbm_statement.parse_statement(broken)

    assert any(warning.startswith("row not parsed") for warning in result["warnings"])


def test_reads_a_row_whose_issuer_and_series_are_on_the_lines_above() -> None:
    split = STATEMENT.replace(
        " BBB *  1  1  0  100.500000  100.50  105.000000  101.000000  105.00  4.50  5.00\n",
        " BBB\nSER\n 0  13  0  68.420769  889.47  69.350000  63.850000  105.00  4.50  5.00\n",
    )

    result = parse_gbm_statement.parse_statement(split)

    row = result["positions"][1]
    assert (row["symbol"], row["series"], row["quantity"], row["average_cost"]) == ("BBB", "SER", 13, 68.420769)
    assert row["total_cost"] == 889.47
    assert result["warnings"] == []


def test_a_numbers_only_row_with_no_name_above_it_is_not_guessed() -> None:
    nameless = STATEMENT.replace(
        " BBB *  1  1  0  100.500000  100.50  105.000000  101.000000  105.00  4.50  5.00\n",
        "ANTERIOR\n 0  13  0  68.420769  889.47  69.350000  63.850000  105.00  4.50  5.00\n",
    )

    result = parse_gbm_statement.parse_statement(nameless)

    assert [position["symbol"] for position in result["positions"]] == ["AAA"]
    assert any(warning.startswith("row not parsed") for warning in result["warnings"])


def test_a_warning_never_prints_text_that_could_be_a_name() -> None:
    cash_line = "EFECTIVO  0.00  110.50  5.00"
    named = STATEMENT.replace(cash_line, cash_line + "\nJANE DOE  0.00  1.52  0.07")

    result = parse_gbm_statement.parse_statement(named)

    assert any("1.52" in warning for warning in result["warnings"])
    assert "JANE" not in str(result["warnings"])


def test_cash_only_statement_has_no_positions() -> None:
    cash_only = (
        "RESUMEN DEL PORTAFOLIO\n AL 30-JUN-26\n"
        "EFECTIVO  0.00  50.00  100.00\nVALOR DEL PORTAFOLIO ¹  0.00  50.00  100.00\n"
        "DESGLOSE DEL PORTAFOLIO\nTOTAL: RENTA VARIABLE  0.00\nMoneda Nacional\n"
    )

    result = parse_gbm_statement.parse_statement(cash_only)

    assert result["positions"] == []
    assert result["cash"] == 50.0
    assert result["reconciles"] is True


@pytest.mark.parametrize(
    ("text", "expected"),
    [("1,234.50", 1234.5), ("-21.48", -21.48), ("(21.48)", -21.48), ("7", 7.0)],
)
def test_number_reads_statement_formats(text: str, expected: float) -> None:
    assert parse_gbm_statement.number(text) == expected


def test_closing_date_takes_the_last_date() -> None:
    assert parse_gbm_statement.closing_date("AL 31-AGO-26 AL 30-SEP-26") == "2026-09-30"


@pytest.mark.parametrize("text", ["nothing here", "RESUMEN DEL PORTAFOLIO only"])
def test_rejects_a_text_that_is_not_a_statement(text: str) -> None:
    with pytest.raises(parse_gbm_statement.StatementError):
        parse_gbm_statement.parse_statement(text)


def test_output_holds_no_identifier() -> None:
    text = STATEMENT + "\n JANE DOE Contrato:  ABC12345  RFC: ZZZZ000000AA0\n"

    rendered = str(parse_gbm_statement.parse_statement(text))

    assert "JANE" not in rendered
    assert "ABC12345" not in rendered
    assert "ZZZZ" not in rendered


def test_main_refuses_an_xml_invoice(tmp_path: Path, capsys) -> None:
    invoice = tmp_path / "invoice.xml"
    invoice.write_text("<x/>", encoding="utf-8")

    code = parse_gbm_statement.main([str(invoice)])

    assert code == 2
    assert "invoice" in capsys.readouterr().err


def test_main_exits_two_for_a_missing_file(tmp_path: Path) -> None:
    assert parse_gbm_statement.main([str(tmp_path / "missing.pdf")]) == 2


SAMPLE_PDF = Path(__file__).resolve().parent / "fixtures" / "sample_gbm_statement.pdf"


def test_sample_pdf_holds_the_invented_identifiers_the_next_tests_rely_on() -> None:
    text = parse_gbm_statement.extract_text(SAMPLE_PDF)

    assert "JANE DOE" in text
    assert "ABC12345" in text
    assert "012345678901234567" in text


def test_pdf_text_parses_to_positions_cash_and_total() -> None:
    result = parse_gbm_statement.parse_statement(parse_gbm_statement.extract_text(SAMPLE_PDF))

    assert result["statement_date"] == "2026-08-31"
    assert result["currency"] == "MXN"
    assert [(p["symbol"], p["series"], p["quantity"]) for p in result["positions"]] == [
        ("VOO", "*", 3),
        ("AAPL", "*", 2),
    ]
    assert result["positions"][0]["average_cost"] == 400.0
    assert result["positions"][0]["market_value"] == 1320.0
    assert result["cash"] == 105.5
    assert result["portfolio_value"] == 2645.5
    assert result["reconciles"] is True
    assert result["warnings"] == []


def test_main_prints_json_for_the_sample_pdf_without_any_identifier(capsys) -> None:
    code = parse_gbm_statement.main([str(SAMPLE_PDF)])

    printed = capsys.readouterr().out
    assert code == 0
    assert json.loads(printed)["portfolio_value"] == 2645.5
    for identifier in ("JANE", "DOE", "ABC12345", "XAXX010101000", "012345678901234567", "Alex Sample"):
        assert identifier not in printed


def test_main_exits_two_for_a_pdf_that_is_not_a_statement(tmp_path: Path, capsys) -> None:
    other = tmp_path / "other.pdf"
    other.write_bytes(build_sample_pdf.build_pdf([["Just an invoice", "Nothing about a portfolio"]]))

    code = parse_gbm_statement.main([str(other)])

    assert code == 2
    assert "not a GBM monthly statement" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("statement_date", "today", "expected"),
    [
        ("2026-09-30", "2026-09-30", 0),
        ("2026-09-30", "2026-10-02", 2),
        ("2026-09-30", "2026-11-26", 57),
    ],
)
def test_age_in_days_counts_from_the_statement_date(statement_date: str, today: str, expected: int) -> None:
    assert parse_gbm_statement.age_in_days(statement_date, date.fromisoformat(today)) == expected


def test_main_reports_the_age_of_the_statement(capsys) -> None:
    code = parse_gbm_statement.main([str(SAMPLE_PDF)], today=date(2026, 9, 3))

    assert code == 0
    assert json.loads(capsys.readouterr().out)["age_days"] == 3


def test_committed_sample_pdf_matches_its_generator() -> None:
    expected = build_sample_pdf.build_pdf([build_sample_pdf.PAGE_ONE, build_sample_pdf.PAGE_TWO])

    assert SAMPLE_PDF.read_bytes() == expected
