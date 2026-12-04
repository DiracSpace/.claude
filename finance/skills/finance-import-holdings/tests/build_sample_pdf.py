"""Build `fixtures/sample_gbm_statement.pdf`: a synthetic GBM monthly statement.

Every name, contract number, tax id, CLABE and amount in it is invented. It copies the
layout of a real statement, including the footnote mark after "VALOR DEL PORTAFOLIO", so
the tests cover the path from PDF to text to positions. The holder is `JANE DOE`, so a
test can prove the parser prints no identifier.

Regenerate it with `uv run python tests/build_sample_pdf.py` from the skill directory.
"""

from __future__ import annotations

from pathlib import Path

HOLDER_LINE = " JANE DOE Contrato:  ABC12345  RFC: XAXX010101000"

PAGE_ONE = [
    "CALLE EJEMPLO 100",
    "COL. Centro Ejecutivo: Alex Sample",
    "CIUDAD EJEMPLO, Estado, Mexico",
    "RESUMEN DEL PORTAFOLIO",
    " SALDO SALDO % DE",
    "PORTAFOLIO AL 31-JUL-26 AL 31-AGO-26  PORTAFOLIO MOVIMIENTOS DEL 1 AL 31 DE AGOSTO DE 2026",
    "DEUDA  0.00  0.00  0.00 ENTRADAS DE EFECTIVO  500.00",
    "RENTA VARIABLE  2,000.00  2,540.00  96.01 SALIDAS DE EFECTIVO  0.00",
    "VALORES EN CORTO / PRÉSTAMO DE VALORES  0.00  0.00  0.00 SUBTOTAL EFECTIVO  500.00",
    "FONDO DE FONDOS  0.00  0.00  0.00 DEPOSITO DE VALORES  0.00",
    "EFECTIVO  10.00  105.50  3.99 COMISIONES  1.00",
    "EFECTIVO MARGEN INICIAL Y VARIACION  0.00  0.00  0.00",
    "VALOR DEL PORTAFOLIO ¹  2,010.00  2,645.50  100.00 SALDO NETO DE MOVIMIENTOS  499.00",
    "VALOR TOTAL DE LAS GARANTIAS  0.00  0.00",
    HOLDER_LINE,
    "Periodo:",
    " DEL 1 AL 31 DE AGOSTO DE 2026",
    "Hoja: 1 de 2",
]

PAGE_TWO = [
    "DESGLOSE DEL PORTAFOLIO",
    "RENTA VARIABLE",
    "ACCIONES DEL SIC",
    "EMISORA NO. TÍTULOS MES ANTERIOR NO. TÍTULOS MES ACTUAL COSTO PROMEDIO COSTO TOTAL",
    " VOO *  0  3  0  400.000000  1,200.00  440.000000  430.000000  1,320.00  120.00  49.89",
    " AAPL *  1  2  0  550.000000  1,100.00  610.000000  600.000000  1,220.00  120.00  46.11",
    " Total: ACCIONES DEL SIC  2,540.00  240.00  96.00",
    " TOTAL: RENTA VARIABLE  2,540.00  240.00  96.00",
    "EFECTIVO VALOR % DE CART.",
    "EFECTIVO MISMO DIA  105.50  3.99",
    "TOTAL EN EFECTIVO  105.50  3.99",
    "DESGLOSE DE MOVIMIENTOS",
    " 03/03 ######### DEPOSITO DE EFECTIVO Efec * 0 0.000000 0.00 0.00 0.00 500.00 510.00",
    " 04/04 ######### Compra en Reporto BI 270107 143 9.780484 0.10 1 0.00 0.00 0.00 498.61 11.39",
    " 05/05 ######### Vencimiento de Reporto BI 270107 143 9.780511 0.10 1 0.00 0.00 0.00 498.61 510.00",
    "Detalle de Depósitos Liquidados por SPEI",
    " BANCO EJEMPLO  03-08-2026 10:00:00  012345678901234567  500.00  JANE DOE",
    "Todos los importes y cálculos están expresados en Moneda Nacional",
    HOLDER_LINE,
    "Hoja: 2 de 2",
]


def escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def content_stream(lines: list[str]) -> bytes:
    operations = ["BT", "/F1 8 Tf", "11 TL", "30 760 Td"]
    for line in lines:
        operations.append(f"({escape(line)}) Tj")
        operations.append("T*")
    operations.append("ET")
    return "\n".join(operations).encode("cp1252")


def build_pdf(pages: list[list[str]]) -> bytes:
    page_count = len(pages)
    first_page_object = 4
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(f'{first_page_object + 2 * i} 0 R' for i in range(page_count))}] "
        f"/Count {page_count} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for index, lines in enumerate(pages):
        stream = content_stream(lines)
        content_object = first_page_object + 2 * index + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {content_object} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")

    document = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(document))
        document += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(document)
    document += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        document += f"{offset:010d} 00000 n \n".encode()
    document += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode()
    return bytes(document)


def main() -> None:
    target = Path(__file__).resolve().parent / "fixtures" / "sample_gbm_statement.pdf"
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(build_pdf([PAGE_ONE, PAGE_TWO]))
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
