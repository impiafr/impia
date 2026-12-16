"""Bank exports saved as Excel workbooks (.xlsx) -> the same reader as CSV.

Qonto, Revolut Business and most traditional banks offer « Excel » next to CSV, and a tester who clicked it
should not be sent back to the bank's site. The workbook is opened read-only with openpyxl, the sheet with the
most filled rows is kept, every cell becomes the string the CSV reader expects (dates as AAAA-MM-JJ, numbers
with a dot), and pipeline.extract_csv does the rest: header search, column roles, statuses, reference columns,
files without a header line.

The file is untrusted, so: it must be a zip whose declared uncompressed size stays under MAX_UNZIPPED (an .xlsx
is XML and compresses 10 to 100 times; a 4 MB file that announces gigabytes is a bomb, not a statement);
defusedxml is installed so openpyxl parses with entity expansion disabled; at most MAX_SHEETS sheets are looked
at and MAX_SCANNED rows walked per sheet, of which MAX_ROWS filled rows are kept. Formulas are read through their
cached values (data_only): a workbook saved by a tool that never computed them has empty cells there, and the
reader then refuses the file like any export without readable amounts.
"""
from __future__ import annotations
import io, zipfile
from datetime import date, datetime, time
from .schema import Document
from . import extract_csv

MAX_UNZIPPED = 60 * 1024 * 1024      # declared size of the XML inside the zip; real exports are a few MB at most
MAX_SHEETS = 10
MAX_SCANNED = 60_000                 # rows walked per sheet, empty ones included
MAX_ROWS = 20_000                    # filled rows kept per sheet (a year of a busy account is a few thousand)
MAX_COLUMNS = extract_csv.MAX_HEADERLESS_COLUMNS
UNREADABLE = "fichier Excel illisible"


def _text(v) -> str:
    """One cell -> the string the CSV reader parses. Dates keep only the day; numbers use a dot and no grouping."""
    if v is None or isinstance(v, bool) or isinstance(v, time):
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        return repr(v)                                   # shortest round-trip form: 1234.56 stays 1234.56
    if isinstance(v, int):
        return str(v)
    return str(v)


def _declared_size(data: bytes) -> int | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return sum(i.file_size for i in z.infolist())
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError):
        return None


def _sheet_rows(ws) -> list[list[str]]:
    rows: list[list[str]] = []
    for n, row in enumerate(ws.iter_rows(values_only=True)):
        if n >= MAX_SCANNED or len(rows) >= MAX_ROWS:
            break
        cells = [_text(c) for c in row[:MAX_COLUMNS]]
        if any(c.strip() for c in cells):
            rows.append(cells)
    width = max((len(r) for r in rows), default=0)
    return [r + [""] * (width - len(r)) for r in rows]


def extract(path: str) -> Document:
    with open(path, "rb") as f:
        return extract_from_bytes(f.read(), path)


def extract_from_bytes(data: bytes, name: str) -> Document:
    doc = Document(file=name, doc_type="bank_statement")
    size = _declared_size(data)
    if size is None:
        doc.notes.append(f"{UNREADABLE} (fichier corrompu, ancien format .xls ou protégé par mot de passe)")
        return doc
    if size > MAX_UNZIPPED:
        doc.notes.append(f"{UNREADABLE} (contenu décompressé de {size // (1024 * 1024)} Mo)")
        return doc
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:                                     # openpyxl raises a dozen different types on a bad file
        doc.notes.append(f"{UNREADABLE} (fichier corrompu ou protégé par mot de passe)")
        return doc
    try:
        sheets = wb.worksheets[:MAX_SHEETS]
        best, best_rows = None, []
        for ws in sheets:
            rows = _sheet_rows(ws)
            if len(rows) > len(best_rows):
                best, best_rows = ws, rows
    except Exception:
        doc.notes.append(f"{UNREADABLE} (feuille illisible)")
        return doc
    finally:
        wb.close()
    out = extract_csv.extract_from_rows(best_rows, name, source="Fichier Excel")
    if best is not None and len(sheets) > 1:
        out.notes.append(f"Classeur de {len(sheets)} feuilles : feuille « {best.title} » lue.")
    return out
