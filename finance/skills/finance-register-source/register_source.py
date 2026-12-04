# /// script
# requires-python = ">=3.14"
# dependencies = ["pypdf>=5"]
# ///
"""Register a ticker's official website and the documents the user downloaded from it.

The registry is `sources.json` in the finance store, and the text of each document is
kept beside it, so that the research reads the issuer's own figures before any data
provider's. The script copies text, never the file, and keeps only the file's name.

Run it with `uv run --script register_source.py <command>`; uv installs pypdf.

    add  --ticker KOFUBL --site https://investors.coca-colafemsa.com/
    add  --ticker KOFUBL --file results-3q26.pdf --kind results --as-of 2026-10-26
    add  --ticker KOFUBL --site https://... --file results-3q26.pdf
    list [--ticker KOFUBL]

`add` takes a site, a document or both. One call registers one document. A document is a PDF,
`.txt`, `.md` or `.csv` file with text in it, or an `.xls` file in the XML spreadsheet format that
fund sponsors export (a binary Excel file is refused: export it as CSV). A spreadsheet is kept as
tab-separated rows, one block for each sheet. A broker statement is refused: it holds account details,
and `finance-import-holdings` reads it.

Output JSON of `add`:

    {
      "ticker": "KOFUBL",
      "site": {"url": "https://investors.coca-colafemsa.com/", "status": "added"},
      "document": {"id": "3f2a9c1d7b40", "status": "added", "kind": "results",
                   "as_of": "2026-10-26", "pages": 17, "characters": 48650,
                   "text_file": "sources/KOFUBL/3f2a9c1d7b40.txt"}
    }

`status` is `added`, `updated` (the same document or site, registered again) or `unchanged`.
`list` prints every registered ticker, with each document's `age_days` since its `as_of`.

Exit codes: 0 done, 2 an argument, a file or the registry is wrong.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

TICKER = re.compile(r"^[A-Za-z0-9^][A-Za-z0-9.^-]{0,11}$")
KINDS = ("results", "annual-report", "filing", "presentation", "factsheet", "prospectus", "other")
TEXT_SUFFIXES = (".txt", ".md", ".csv")
SPREADSHEET_MARKER = "urn:schemas-microsoft-com:office:spreadsheet"
MAX_BYTES = 60 * 1024 * 1024
MAX_URL = 300
MAX_TITLE = 120
BROKER_MARKERS = re.compile(r"CLABE|RESUMEN DEL PORTAFOLIO|N[ÚU]MERO DE CONTRATO|NO\. DE CONTRATO", re.IGNORECASE)
REGISTRY_VERSION = 1


class SourceError(Exception):
    """An argument, a file or the registry is wrong."""


def validate_ticker(value: str) -> str:
    if not TICKER.fullmatch(value):
        raise SourceError(f"{value!r} is not a symbol: use 1 to 12 letters, digits, '.', '^' or '-'")
    return value.upper()


def validate_site(value: str) -> str:
    if len(value) > MAX_URL or re.search(r"[\s\x00-\x1f]", value):
        raise SourceError("the site address is too long or holds spaces or control characters")
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname:
        raise SourceError("the site must be an https:// address")
    if parts.username or parts.password:
        raise SourceError("the site address must not carry a user name or password")
    return parts._replace(netloc=parts.netloc.lower(), fragment="").geturl()


def clean_title(value: str) -> str:
    title = " ".join(value.split())
    if not title or len(title) > MAX_TITLE:
        raise SourceError(f"the title must be 1 to {MAX_TITLE} characters")
    return title


def parse_as_of(value: str, today: date) -> str:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise SourceError(f"{value!r} is not a date: use YYYY-MM-DD") from error
    if parsed > today:
        raise SourceError(f"{value} is in the future")
    return parsed.isoformat()


def spreadsheet_text(raw: str, name: str) -> str:
    """Tab-separated rows of an XML spreadsheet, found with patterns so that no entity is ever expanded."""
    if SPREADSHEET_MARKER not in raw[:4000]:
        raise SourceError(f"{name} is not an XML spreadsheet; export it as CSV")
    blocks = []
    for sheet in re.finditer(r'<ss:Worksheet ss:Name="([^"]*)">(.*?)</ss:Worksheet>', raw, re.DOTALL):
        lines = [f"## {html.unescape(sheet.group(1))}"]
        for row in re.findall(r"<ss:Row[^>]*>(.*?)</ss:Row>", sheet.group(2), re.DOTALL):
            cells = [
                html.unescape(re.sub(r"<[^>]+>", "", cell)).strip()
                for cell in re.findall(r"<ss:Cell[^>]*>(.*?)</ss:Cell>", row, re.DOTALL)
            ]
            if any(cells):
                lines.append("\t".join(cells))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def extract_text(path: Path) -> tuple[str, int | None]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError

        try:
            reader = PdfReader(path)
            return "\n".join(page.extract_text() or "" for page in reader.pages), len(reader.pages)
        except PyPdfError as error:
            raise SourceError(f"{path.name} is not a readable PDF: {error}") from error
    if suffix in TEXT_SUFFIXES:
        return path.read_text(encoding="utf-8-sig", errors="replace"), None
    if suffix == ".xls":
        return spreadsheet_text(path.read_text(encoding="utf-8-sig", errors="replace"), path.name), None
    raise SourceError(f"{path.name}: only .pdf, .txt, .md, .csv and .xls files can be registered")


def read_document(path: Path) -> tuple[str, int | None, str]:
    if not path.is_file():
        raise SourceError(f"{path.name} does not exist or is not a file")
    if path.stat().st_size > MAX_BYTES:
        raise SourceError(f"{path.name} is larger than {MAX_BYTES // (1024 * 1024)} MB")
    text, pages = extract_text(path)
    if not text.strip():
        raise SourceError(f"{path.name} holds no text; a scanned file cannot be read")
    if BROKER_MARKERS.search(text):
        raise SourceError(
            f"{path.name} looks like a broker statement, which holds account details. "
            "Use finance-import-holdings for it."
        )
    return text, pages, hashlib.sha256(path.read_bytes()).hexdigest()


def load_registry(store: Path) -> dict[str, Any]:
    path = store / "sources.json"
    if not path.exists():
        return {"version": REGISTRY_VERSION, "sources": {}}
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SourceError(f"{path} cannot be read ({error}); fix or remove it, nothing was changed") from error
    if not isinstance(registry, dict) or not isinstance(registry.get("sources"), dict):
        raise SourceError(f"{path} is not a source registry; fix or remove it, nothing was changed")
    return registry


def write_atomically(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(content)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def register_site(entry: dict[str, Any], url: str, label: str | None, now: str) -> str:
    current = entry.get("site")
    if isinstance(current, dict) and current.get("url") == url and (label is None or current.get("label") == label):
        return "unchanged"
    status = "updated" if current else "added"
    entry["site"] = {"url": url, "label": label or (current or {}).get("label"), "registered_at": now}
    return status


def register_document(
    store: Path,
    ticker: str,
    entry: dict[str, Any],
    path: Path,
    kind: str,
    title: str | None,
    as_of: str | None,
    now: str,
) -> dict[str, Any]:
    text, pages, digest = read_document(path)
    document_id = digest[:12]
    text_file = f"sources/{ticker}/{document_id}.txt"
    documents: list[dict[str, Any]] = entry.setdefault("documents", [])
    existing = next((item for item in documents if item.get("id") == document_id), None)
    record = {
        "id": document_id,
        "file_name": path.name,
        "kind": kind,
        "title": title,
        "as_of": as_of,
        "pages": pages,
        "characters": len(text),
        "sha256": digest,
        "text_file": text_file,
        "registered_at": now,
    }
    if existing is None:
        documents.append(record)
        status = "added"
    elif {key: existing.get(key) for key in ("kind", "title", "as_of")} == {
        "kind": kind,
        "title": title,
        "as_of": as_of,
    }:
        status = "unchanged"
    else:
        existing.update(record)
        status = "updated"
    write_atomically(store / text_file, text)
    return {
        "id": document_id,
        "status": status,
        "kind": kind,
        "as_of": as_of,
        "pages": pages,
        "characters": len(text),
        "text_file": text_file,
    }


def command_add(args: argparse.Namespace, store: Path, today: date, now: str) -> dict[str, Any]:
    ticker = validate_ticker(args.ticker)
    if args.site is None and args.file is None:
        raise SourceError("give a --site, a --file or both")
    if args.file is None and (args.kind or args.title or args.as_of):
        raise SourceError("--kind, --title and --as-of describe a document: give a --file")
    url = validate_site(args.site) if args.site else None
    title = clean_title(args.title) if args.title else None
    as_of = parse_as_of(args.as_of, today) if args.as_of else None
    registry = load_registry(store)
    entry: dict[str, Any] = registry["sources"].setdefault(ticker, {"documents": []})
    result: dict[str, Any] = {"ticker": ticker}
    if url:
        result["site"] = {"url": url, "status": register_site(entry, url, args.site_label, now)}
    if args.file:
        result["document"] = register_document(
            store, ticker, entry, args.file.expanduser(), args.kind or "other", title, as_of, now
        )
    registry["version"] = REGISTRY_VERSION
    write_atomically(store / "sources.json", json.dumps(registry, indent=2, ensure_ascii=False) + "\n")
    return result


def command_list(args: argparse.Namespace, store: Path, today: date) -> dict[str, Any]:
    registry = load_registry(store)
    tickers = {validate_ticker(args.ticker): None} if args.ticker else dict.fromkeys(registry["sources"])
    listing: dict[str, Any] = {}
    for ticker in tickers:
        entry = registry["sources"].get(ticker)
        if entry is None:
            continue
        documents = []
        for item in entry.get("documents", []):
            as_of = item.get("as_of")
            age = (today - date.fromisoformat(as_of)).days if as_of else None
            documents.append({**item, "age_days": age})
        listing[ticker] = {"site": entry.get("site"), "documents": documents}
    return {"sources": listing}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--store", type=Path, default=Path.home() / ".finance", help="the finance store")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="register a site, a document or both")
    add.add_argument("--ticker", required=True)
    add.add_argument("--site", help="the official website, an https:// address")
    add.add_argument("--site-label", help="what the site is, such as 'Investor relations'")
    add.add_argument("--file", type=Path, help="a PDF, .txt, .md, .csv or XML .xls file downloaded from the issuer")
    add.add_argument("--kind", choices=KINDS)
    add.add_argument("--title")
    add.add_argument("--as-of", help="the date the document covers or was issued, YYYY-MM-DD")
    show = commands.add_parser("list", help="show what is registered")
    show.add_argument("--ticker")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, today: date | None = None) -> int:
    args = parse_args(argv)
    moment = datetime.now(UTC)
    today = today or moment.date()
    store = args.store.expanduser()
    try:
        if args.command == "add":
            result = command_add(args, store, today, moment.strftime("%Y-%m-%dT%H:%M:%SZ"))
        else:
            result = command_list(args, store, today)
    except (OSError, SourceError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
