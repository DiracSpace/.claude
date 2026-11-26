import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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
