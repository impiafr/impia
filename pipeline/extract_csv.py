"""Bank CSV exports (Qonto, Shine, most French banks) -> schema.Document with a BankStatement.

Real users rarely have a yearly PDF statement; they have a CSV export. No LLM needed here.
Column names are matched loosely: date / libellé|label|description / montant|amount, or
separate débit|credit columns. Decimal comma and thousands spaces are handled.
"""
from __future__ import annotations
import csv, io, re
from datetime import datetime
from .schema import Document, BankStatement, BankLine

DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d/%m/%y")


def _num(s: str) -> float | None:
    s = (s or "").strip().replace(" ", "").replace(" ", "").replace(" ", "").replace("€", "")
    if not s:
        return None
    if "," in s and "." in s:       # 1.234,56
        s = s.replace(".", "")
    s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _date(s: str) -> str | None:
    s = (s or "").strip()
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s[:19] if "T" in s else s, f).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _find(cols: list[str], *names: str) -> str | None:
    low = {c.lower().strip(): c for c in cols}
    for n in names:
        for k, orig in low.items():
            if n in k:
                return orig
    return None


def extract(path: str) -> Document:
    return extract_from_text(open(path, encoding="utf-8-sig", errors="replace").read(), path)


def extract_from_text(raw: str, name: str) -> Document:
    dialect = csv.Sniffer().sniff(raw[:4000], delimiters=";,\t") if raw.strip() else csv.excel
    rows = list(csv.DictReader(io.StringIO(raw), dialect=dialect))
    doc = Document(file=name, doc_type="bank_statement")
    if not rows:
        doc.notes.append("CSV vide"); return doc
    cols = list(rows[0].keys())
    c_date = _find(cols, "date d'opération", "date de valeur", "operation_date", "settled_at", "date")
    c_label = _find(cols, "libellé", "libelle", "label", "description", "contrepartie", "counterparty", "name", "reference")
    c_amt = _find(cols, "montant", "amount", "amount_cents")
    c_deb, c_cred = _find(cols, "débit", "debit"), _find(cols, "crédit", "credit")
    if not c_date or not c_label or not (c_amt or (c_deb and c_cred)):
        doc.notes.append(f"colonnes non reconnues : {cols}"); return doc
    lines, years = [], {}
    for r in rows:
        d = _date(r.get(c_date, ""))
        if not d:
            continue
        if c_amt:
            amt = _num(r.get(c_amt, ""))
            if amt is None:
                continue
            if "cents" in c_amt.lower():
                amt /= 100
            side = (r.get("side") or r.get("Sens") or "").lower()
            if side in ("debit", "débit") and amt > 0:
                amt = -amt
        else:
            deb, cred = _num(r.get(c_deb, "")), _num(r.get(c_cred, ""))
            amt = (cred or 0) - abs(deb or 0)
        lines.append(BankLine(d, (r.get(c_label) or "").strip(), amt))
        years[d[:4]] = years.get(d[:4], 0) + 1
    year = int(max(years, key=years.get)) if years else 0
    doc.bank = BankStatement(year, lines)
    doc.notes.append(f"{len(lines)} lignes, colonnes {c_date} / {c_label} / {c_amt or (c_deb + '+' + c_cred)}")
    return doc
