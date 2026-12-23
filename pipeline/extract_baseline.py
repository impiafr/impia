"""Deterministic extractor for the synthetic test PDFs (impia/testset). It exists to validate rules.py
without an LLM. It is NOT the production extractor: real documents go through extract_mistral.py.
"""
from __future__ import annotations
import re
from pypdf import PdfReader
from .checks import check
from .schema import Document, Issuer, Invoice, InvoiceLine, BankStatement, BankLine, UrssafRecap, UrssafQuarter

NUM = r"(-?\d[\d   ]*,\d{2}) ?€"   # pypdf puts each drawn string on its own line

VENTES_KW = re.compile(r"\b(pi[eè]ces|v[ée]lo d'occasion|pneus|bijoux|lot\b|commande|ventes?|marchandises)", re.I)
SERVICES_KW = re.compile(r"\b(main-d.?œuvre|main d'oeuvre|entretien|maintenance|site|refonte|landing|[ée]volutions|"
                         r"s[ée]ances|cours|formation|acompte|solde|biblioth[eè]que|cuisine|r[ée]vision)", re.I)


def eur(s: str) -> float:
    return float(s.replace(" ", "").replace(" ", "").replace(",", "."))


def text_of(path_or_stream) -> str:
    return "\n".join((p.extract_text() or "") for p in PdfReader(path_or_stream).pages)


def _issuer(t: str) -> Issuer:
    m = re.search(r"^(.+?) - (.+?)\nSIRET ([\d ]+)", t, re.M)
    return Issuer(m.group(1).strip(), m.group(2).strip(), m.group(3).strip()) if m else Issuer()


def _line_category(label: str, activity: str) -> str:
    a = activity.lower()
    if "bnc" in a or "libéral" in a:
        return "BNC"
    mixed = "+" in a or ("vente" in a and ("main" in a or "prestation" in a))
    if mixed:
        if VENTES_KW.search(label) and not SERVICES_KW.search(label):
            return "BIC_VENTES"
        if SERVICES_KW.search(label):
            return "BIC_SERVICES"
        return "UNKNOWN"
    if "vente" in a:
        return "BIC_VENTES"
    if "prestation" in a or "service" in a:
        return "BIC_SERVICES"
    return "UNKNOWN"


def extract(path: str) -> Document:
    return extract_from_text(text_of(path), path)


def extract_from_text(t: str, name: str) -> Document:
    return check(_parse(t, name), t)


def _parse(t: str, name: str) -> Document:
    iss = _issuer(t)
    doc = Document(file=name, doc_type="other", issuer=iss)
    head = t.split("\n", 3)[1] if "\n" in t else t  # line after the SYNTHÉTIQUE stamp

    if head.startswith("FACTURE") or head.startswith("AVOIR"):
        credit = head.startswith("AVOIR")
        number = head.split(" ", 1)[1].strip()
        date = re.search(r"Date : (\d{4}-\d{2}-\d{2})", t).group(1)
        client = re.search(r"Client : (.+)", t).group(1).strip()
        # designation line: "<label> <amount €>" right after the header row
        m = re.search(r"Désignation\nMontant\n(.+?)\n" + NUM, t)
        label, amt = m.group(1).strip(), eur(m.group(2))
        ht = re.search(r"Total HT\n" + NUM, t)
        vat = 20.0 if ht else 0.0
        total_ht = eur(ht.group(1)) if ht else amt
        ttc = re.search(r"Total TTC\n" + NUM, t)
        doc.doc_type = "credit_note" if credit else "invoice"
        doc.invoice = Invoice(number, date, client, [InvoiceLine(label, abs(total_ht), _line_category(label, iss.activity))],
                              abs(total_ht), vat, abs(eur(ttc.group(1))) if ttc else None, credit)
        return doc

    if head.startswith("RELEVÉ DE COMPTE"):
        year = int(re.search(r"année (\d{4})", head).group(1))
        lines = []
        for m in re.finditer(r"^(\d{4}-\d{2}-\d{2})\n(.+?)\n" + NUM + r"\s*$", t, re.M):
            date, label, amt = m.group(1), m.group(2).strip(), eur(m.group(3))
            debit = label.startswith("CB ") or label.startswith("VIR SORTANT") or "PRLV" in label
            lines.append(BankLine(date, label, -amt if debit else amt))
        doc.doc_type, doc.bank = "bank_statement", BankStatement(year, lines)
        return doc

    if head.startswith("URSSAF"):
        year = int(re.search(r"déclarés (\d{4})", head).group(1))
        vl_m = re.search(r"versement libératoire[^:]*: (OUI|NON)", t, re.I)
        vl = None if not vl_m else vl_m.group(1).upper() == "OUI"
        qs = []
        for m in re.finditer(r"^(T[1-4]) \d{4} - (.+?)\n" + NUM, t, re.M):
            cat_txt = m.group(2).lower()
            cat = "BIC_VENTES" if "vente" in cat_txt else ("BNC" if "bnc" in cat_txt else "BIC_SERVICES")
            qs.append(UrssafQuarter(m.group(1), cat, eur(m.group(3))))
        doc.doc_type, doc.urssaf = "urssaf_recap", UrssafRecap(year, vl, qs)
        return doc

    if "TICKET" in head or "ACHAT" in head:
        doc.doc_type = "expense"
        return doc
    doc.notes.append("type de document non reconnu")
    return doc
