"""Extraction contract: what any extractor (baseline or Mistral) must return per document.

Everything downstream (rules.py) only sees these objects, so the LLM can be swapped without
touching the tax logic. Amounts are floats in EUR, dates are ISO strings 'YYYY-MM-DD'.
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import Optional

CATEGORIES = ("BIC_VENTES", "BIC_SERVICES", "BNC", "UNKNOWN")
DOC_TYPES = ("invoice", "credit_note", "bank_statement", "urssaf_recap", "expense", "other")


@dataclass
class InvoiceLine:
    label: str
    amount_ht: float
    category: str = "UNKNOWN"


@dataclass
class Invoice:
    number: str
    date: str
    client: str
    lines: list[InvoiceLine]
    total_ht: float
    vat_rate: float = 0.0          # 0 => "TVA non applicable, art. 293 B"
    total_ttc: Optional[float] = None
    is_credit_note: bool = False   # avoir: amounts are negative


@dataclass
class BankLine:
    date: str
    label: str
    amount: float                  # signed: credit > 0, debit < 0


@dataclass
class BankStatement:
    year: int
    lines: list[BankLine]


@dataclass
class UrssafQuarter:
    quarter: str                   # T1..T4
    category: str                  # one of CATEGORIES
    amount: float


@dataclass
class UrssafRecap:
    year: int
    versement_liberatoire: Optional[bool]
    quarters: list[UrssafQuarter]


@dataclass
class Issuer:
    name: str = ""
    activity: str = ""             # free text, e.g. "Graphiste libérale (BNC)"
    siret: str = ""


@dataclass
class Document:
    file: str
    doc_type: str
    issuer: Issuer = field(default_factory=Issuer)
    invoice: Optional[Invoice] = None
    bank: Optional[BankStatement] = None
    urssaf: Optional[UrssafRecap] = None
    confidence: float = 1.0
    notes: list[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def document_from_dict(d: dict, file: str = "") -> Document:
    """Build a Document from the JSON an LLM returns (tolerant to missing keys)."""
    inv = d.get("invoice") or None
    bank = d.get("bank") or None
    ur = d.get("urssaf") or None
    doc = Document(
        file=file or d.get("file", ""),
        doc_type=d.get("doc_type", "other"),
        issuer=Issuer(**{k: (d.get("issuer") or {}).get(k, "") for k in ("name", "activity", "siret")}),
        confidence=float(d.get("confidence", 0.8)),
        notes=list(d.get("notes") or []),
    )
    if inv:
        lines = [InvoiceLine(l.get("label", ""), float(l.get("amount_ht", 0)), l.get("category", "UNKNOWN") or "UNKNOWN")
                 for l in inv.get("lines") or []]
        doc.invoice = Invoice(
            number=str(inv.get("number", "")), date=inv.get("date", ""), client=inv.get("client", ""),
            lines=lines, total_ht=float(inv.get("total_ht", sum(l.amount_ht for l in lines))),
            vat_rate=float(inv.get("vat_rate", 0) or 0), total_ttc=inv.get("total_ttc"),
            is_credit_note=bool(inv.get("is_credit_note", False)),
        )
    if bank:
        lines = []
        for l in bank.get("lines") or []:
            amt = float(l.get("amount", 0) or 0)
            direction = (l.get("direction") or "").lower()
            if direction.startswith("deb") or direction.startswith("déb"):
                amt = -abs(amt)
            elif direction.startswith("cred") or direction.startswith("créd"):
                amt = abs(amt)
            lines.append(BankLine(l.get("date", ""), l.get("label", ""), amt))
        doc.bank = BankStatement(int(bank.get("year", 0) or 0), lines)
    if ur:
        qs = []
        for q in ur.get("quarters") or []:
            per = str(q.get("quarter") or q.get("period") or "").strip().upper()
            m = None
            if per.startswith("M") and per[1:].isdigit():
                m = int(per[1:])
            elif per[:4].isdigit() and len(per) >= 7 and per[5:7].isdigit():   # 2026-03
                m = int(per[5:7])
            elif per in MONTHS_FR:
                m = MONTHS_FR[per]
            if m:
                per = "T" + str((m - 1) // 3 + 1)
            if per not in ("T1", "T2", "T3", "T4"):
                continue
            qs.append(UrssafQuarter(per, q.get("category", "UNKNOWN") or "UNKNOWN", float(q.get("amount", 0) or 0)))
        doc.urssaf = UrssafRecap(int(ur.get("year", 0) or 0), ur.get("versement_liberatoire"), qs)
    return doc


MONTHS_FR = {n: i + 1 for i, n in enumerate(["JANVIER", "FEVRIER", "MARS", "AVRIL", "MAI", "JUIN", "JUILLET", "AOUT", "SEPTEMBRE", "OCTOBRE", "NOVEMBRE", "DECEMBRE"])}
MONTHS_FR.update({"FÉVRIER": 2, "AOÛT": 8, "DÉCEMBRE": 12})
