import json
import sys
import types
from datetime import date
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import register_source  # noqa: E402

TODAY = date(2026, 11, 26)
SITE = "https://investors.coca-colafemsa.com/"
STATEMENT_PDF = (
    Path(__file__).resolve().parents[2] / "finance-import-holdings" / "tests" / "fixtures" / "sample_gbm_statement.pdf"
)


def run(store: Path, *argv: str) -> int:
    return register_source.main(["--store", str(store), *argv], today=TODAY)


def output(capsys: pytest.CaptureFixture[str]) -> dict:
    return json.loads(capsys.readouterr().out)


@pytest.fixture
def report(tmp_path: Path) -> Path:
    path = tmp_path / "results-3q26.txt"
    path.write_text("Third quarter 2026 results\nRevenue grew 10.9%.\n", encoding="utf-8")
    return path


def test_registers_a_site(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = tmp_path / "store"

    code = run(store, "add", "--ticker", "kofubl", "--site", SITE, "--site-label", "Investor relations")

    assert code == 0
    assert output(capsys) == {"ticker": "KOFUBL", "site": {"url": SITE, "status": "added"}}
    registry = json.loads((store / "sources.json").read_text(encoding="utf-8"))
    assert registry["sources"]["KOFUBL"]["site"]["label"] == "Investor relations"


def test_registers_a_document_and_keeps_its_text_not_the_file(
    tmp_path: Path, report: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = tmp_path / "store"

    code = run(store, "add", "--ticker", "KOFUBL", "--file", str(report), "--kind", "results", "--as-of", "2026-10-26")

    document = output(capsys)["document"]
    assert code == 0
    assert document["status"] == "added"
    assert document["kind"] == "results"
    assert document["as_of"] == "2026-10-26"
    text = (store / document["text_file"]).read_text(encoding="utf-8")
    assert "Revenue grew 10.9%" in text
    stored = json.loads((store / "sources.json").read_text(encoding="utf-8"))
    record = stored["sources"]["KOFUBL"]["documents"][0]
    assert record["file_name"] == "results-3q26.txt"
    assert str(tmp_path) not in json.dumps(stored)
    assert [path.suffix for path in store.rglob("*") if path.is_file()] == [".json", ".txt"]


def test_a_site_and_a_document_register_in_one_call(
    tmp_path: Path, report: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = run(tmp_path, "add", "--ticker", "KOFUBL", "--site", SITE, "--file", str(report))

    result = output(capsys)
    assert code == 0
    assert result["site"]["status"] == "added"
    assert result["document"]["status"] == "added"
    assert result["document"]["kind"] == "other"


def test_registering_the_same_document_again_changes_nothing(
    tmp_path: Path, report: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(tmp_path, "add", "--ticker", "KOFUBL", "--site", SITE, "--file", str(report))
    capsys.readouterr()

    run(tmp_path, "add", "--ticker", "KOFUBL", "--site", SITE, "--file", str(report))

    result = output(capsys)
    assert result["site"]["status"] == "unchanged"
    assert result["document"]["status"] == "unchanged"
    registry = json.loads((tmp_path / "sources.json").read_text(encoding="utf-8"))
    assert len(registry["sources"]["KOFUBL"]["documents"]) == 1


def test_registering_a_document_with_new_details_updates_it(
    tmp_path: Path, report: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(tmp_path, "add", "--ticker", "KOFUBL", "--file", str(report))
    capsys.readouterr()

    run(tmp_path, "add", "--ticker", "KOFUBL", "--file", str(report), "--kind", "results", "--as-of", "2026-10-26")

    result = output(capsys)["document"]
    assert result["status"] == "updated"
    registry = json.loads((tmp_path / "sources.json").read_text(encoding="utf-8"))
    assert len(registry["sources"]["KOFUBL"]["documents"]) == 1
    assert registry["sources"]["KOFUBL"]["documents"][0]["as_of"] == "2026-10-26"


def test_a_new_site_replaces_the_old_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(tmp_path, "add", "--ticker", "KOFUBL", "--site", SITE)
    capsys.readouterr()

    run(tmp_path, "add", "--ticker", "KOFUBL", "--site", "https://www.coca-colafemsa.com/")

    assert output(capsys)["site"]["status"] == "updated"
    registry = json.loads((tmp_path / "sources.json").read_text(encoding="utf-8"))
    assert registry["sources"]["KOFUBL"]["site"]["url"] == "https://www.coca-colafemsa.com/"


def test_list_reports_the_age_of_each_document(
    tmp_path: Path, report: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(tmp_path, "add", "--ticker", "KOFUBL", "--site", SITE, "--file", str(report), "--as-of", "2026-10-26")
    run(tmp_path, "add", "--ticker", "NAFTRAC", "--site", "https://www.ishares.com/")
    capsys.readouterr()

    code = run(tmp_path, "list", "--ticker", "kofubl")

    listing = output(capsys)["sources"]
    assert code == 0
    assert list(listing) == ["KOFUBL"]
    assert listing["KOFUBL"]["site"]["url"] == SITE
    assert listing["KOFUBL"]["documents"][0]["age_days"] == 31


def test_list_without_a_registry_is_empty(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(tmp_path, "list") == 0
    assert output(capsys) == {"sources": {}}


def test_a_document_without_a_date_has_no_age(tmp_path: Path, report: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(tmp_path, "add", "--ticker", "KOFUBL", "--file", str(report))
    capsys.readouterr()

    run(tmp_path, "list")

    assert output(capsys)["sources"]["KOFUBL"]["documents"][0]["age_days"] is None


@pytest.mark.parametrize(
    "site",
    [
        "http://investors.coca-colafemsa.com/",
        "ftp://example.com/",
        "https://user:secret@example.com/",
        "https://",
        "investors.coca-colafemsa.com",
        "https://example.com/a b",
        "https://example.com/" + "a" * 300,
    ],
)
def test_refuses_a_site_that_is_not_a_plain_https_address(
    tmp_path: Path, site: str, capsys: pytest.CaptureFixture[str]
) -> None:
    code = run(tmp_path, "add", "--ticker", "KOFUBL", "--site", site)

    assert code == 2
    assert not (tmp_path / "sources.json").exists()
    assert "error:" in capsys.readouterr().err


@pytest.mark.parametrize("ticker", ["", "../x", "A/B", "-A", "WAYTOOLONGSYMBOL1", "A B"])
def test_refuses_a_ticker_that_is_not_a_symbol(tmp_path: Path, ticker: str) -> None:
    assert run(tmp_path, "add", f"--ticker={ticker}", "--site", SITE) == 2
    assert not (tmp_path / "sources.json").exists()


@pytest.mark.parametrize("as_of", ["2026-13-01", "26 October 2026", "2026-12-01"])
def test_refuses_a_date_that_is_wrong_or_in_the_future(tmp_path: Path, report: Path, as_of: str) -> None:
    assert run(tmp_path, "add", "--ticker", "KOFUBL", "--file", str(report), "--as-of", as_of) == 2
    assert not (tmp_path / "sources.json").exists()


def test_refuses_a_call_with_nothing_to_register(tmp_path: Path) -> None:
    assert run(tmp_path, "add", "--ticker", "KOFUBL") == 2


def test_refuses_document_details_without_a_document(tmp_path: Path) -> None:
    assert run(tmp_path, "add", "--ticker", "KOFUBL", "--site", SITE, "--kind", "results") == 2


def test_refuses_a_missing_file(tmp_path: Path) -> None:
    assert run(tmp_path, "add", "--ticker", "KOFUBL", "--file", str(tmp_path / "none.pdf")) == 2


def test_refuses_a_file_type_it_cannot_read(tmp_path: Path) -> None:
    sheet = tmp_path / "numbers.xlsx"
    sheet.write_bytes(b"PK")

    assert run(tmp_path, "add", "--ticker", "KOFUBL", "--file", str(sheet)) == 2


def test_refuses_a_file_with_no_text(tmp_path: Path) -> None:
    empty = tmp_path / "blank.txt"
    empty.write_text("   \n", encoding="utf-8")

    assert run(tmp_path, "add", "--ticker", "KOFUBL", "--file", str(empty)) == 2


def test_refuses_a_pdf_that_is_not_one(tmp_path: Path) -> None:
    fake = tmp_path / "fake.pdf"
    fake.write_bytes(b"not a pdf")

    assert run(tmp_path, "add", "--ticker", "KOFUBL", "--file", str(fake)) == 2


def test_refuses_a_broker_statement(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = tmp_path / "store"

    code = run(store, "add", "--ticker", "IAU", "--file", str(STATEMENT_PDF))

    assert code == 2
    assert "finance-import-holdings" in capsys.readouterr().err
    assert not (store / "sources.json").exists()


def test_refuses_text_that_carries_account_details(tmp_path: Path) -> None:
    note = tmp_path / "note.txt"
    note.write_text("Transfer to CLABE 000000000000000000", encoding="utf-8")

    assert run(tmp_path / "store", "add", "--ticker", "KOFUBL", "--file", str(note)) == 2


def test_a_damaged_registry_is_never_overwritten(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "sources.json").write_text("{not json", encoding="utf-8")

    code = run(tmp_path, "add", "--ticker", "KOFUBL", "--site", SITE)

    assert code == 2
    assert (tmp_path / "sources.json").read_text(encoding="utf-8") == "{not json"
    assert "nothing was changed" in capsys.readouterr().err


def test_a_failed_document_leaves_the_registry_as_it_was(tmp_path: Path, report: Path) -> None:
    run(tmp_path, "add", "--ticker", "KOFUBL", "--site", SITE)
    before = (tmp_path / "sources.json").read_text(encoding="utf-8")

    code = run(tmp_path, "add", "--ticker", "KOFUBL", "--site", "https://other.example/", "--file", "missing.pdf")

    assert code == 2
    assert (tmp_path / "sources.json").read_text(encoding="utf-8") == before


def test_registers_a_pdf_and_counts_its_pages(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    builder = SourceFileLoader("build_sample_pdf", str(STATEMENT_PDF.parent.parent / "build_sample_pdf.py"))
    build_sample_pdf = types.ModuleType(builder.name)
    builder.exec_module(build_sample_pdf)

    pdf = tmp_path / "factsheet.pdf"
    pdf.write_bytes(build_sample_pdf.build_pdf([["Fund factsheet", "Expense ratio 0.35%"], ["Top holdings"]]))
    store = tmp_path / "store"

    code = run(store, "add", "--ticker", "NAFTRAC", "--file", str(pdf), "--kind", "factsheet")

    document = output(capsys)["document"]
    assert code == 0
    assert document["pages"] == 2
    assert "Expense ratio 0.35%" in (store / document["text_file"]).read_text(encoding="utf-8")


def test_a_title_is_trimmed_and_limited(tmp_path: Path, report: Path) -> None:
    assert run(tmp_path, "add", "--ticker", "KOFUBL", "--file", str(report), "--title", "  3Q26   results ") == 0
    registry = json.loads((tmp_path / "sources.json").read_text(encoding="utf-8"))
    assert registry["sources"]["KOFUBL"]["documents"][0]["title"] == "3Q26 results"

    assert run(tmp_path, "add", "--ticker", "KOFUBL", "--file", str(report), "--title", "x" * 121) == 2


SPREADSHEET = (
    '\ufeff<?xml version="1.0"?>\n'
    '<ss:Workbook xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">\n'
    '<ss:Worksheet ss:Name="Positions &amp; weights"><ss:Table>\n'
    '<ss:Row><ss:Cell><ss:Data ss:Type="String">Ticker</ss:Data></ss:Cell>'
    '<ss:Cell><ss:Data ss:Type="String">Weight (%)</ss:Data></ss:Cell></ss:Row>\n'
    '<ss:Row><ss:Cell><ss:Data ss:Type="String">GMEXICOB</ss:Data></ss:Cell>'
    '<ss:Cell><ss:Data ss:Type="Number">11.58</ss:Data></ss:Cell></ss:Row>\n'
    "<ss:Row><ss:Cell/></ss:Row>\n"
    "</ss:Table></ss:Worksheet>\n"
    '<ss:Worksheet ss:Name="History"><ss:Table>\n'
    '<ss:Row><ss:Cell><ss:Data ss:Type="String">25-nov-2026</ss:Data></ss:Cell>'
    '<ss:Cell><ss:Data ss:Type="Number">71.41</ss:Data></ss:Cell></ss:Row>\n'
    "</ss:Table></ss:Worksheet></ss:Workbook>\n"
)


def test_registers_a_csv_without_its_byte_order_mark(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    holdings = tmp_path / "holdings.csv"
    holdings.write_text("\ufeffTicker,Weight (%)\nGMEXICOB,11.58\n", encoding="utf-8")
    store = tmp_path / "store"

    code = run(store, "add", "--ticker", "NAFTRAC", "--file", str(holdings), "--kind", "factsheet")

    document = output(capsys)["document"]
    assert code == 0
    assert (store / document["text_file"]).read_text(encoding="utf-8") == "Ticker,Weight (%)\nGMEXICOB,11.58\n"


def test_registers_an_xml_spreadsheet_as_tab_separated_sheets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fund = tmp_path / "fund.xls"
    fund.write_text(SPREADSHEET, encoding="utf-8")
    store = tmp_path / "store"

    code = run(store, "add", "--ticker", "NAFTRAC", "--file", str(fund), "--kind", "factsheet")

    document = output(capsys)["document"]
    assert code == 0
    assert (store / document["text_file"]).read_text(encoding="utf-8") == (
        "## Positions & weights\nTicker\tWeight (%)\nGMEXICOB\t11.58\n\n## History\n25-nov-2026\t71.41"
    )


def test_refuses_a_binary_excel_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fund = tmp_path / "fund.xls"
    fund.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)

    code = run(tmp_path / "store", "add", "--ticker", "NAFTRAC", "--file", str(fund))

    assert code == 2
    assert "export it as CSV" in capsys.readouterr().err


def test_a_spreadsheet_never_expands_an_entity(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bomb = SPREADSHEET.replace(
        '<?xml version="1.0"?>',
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "AAAAAAAAAA"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>',
    ).replace("GMEXICOB", "&b;")
    fund = tmp_path / "fund.xls"
    fund.write_text(bomb, encoding="utf-8")
    store = tmp_path / "store"

    code = run(store, "add", "--ticker", "NAFTRAC", "--file", str(fund))

    document = output(capsys)["document"]
    assert code == 0
    assert "&b;" in (store / document["text_file"]).read_text(encoding="utf-8")
