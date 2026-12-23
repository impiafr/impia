"""Extraction contract: what any extractor (baseline or Mistral) must return per document.

Everything downstream (rules.py) only sees these objects, so the LLM can be swapped without
touching the tax logic. Amounts are floats in EUR, dates are ISO strings 'YYYY-MM-DD'.
"""
from __future__ import annotations
import math, re
from dataclasses import dataclass, field, asdict
from typing import Optional
from .dates import parse_date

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
    paid_date: str = ""            # « Payée le 08/01/2027 » when the invoice says so (ISO), else ""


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
    quarter: str                   # as declared: T1..T4, M1..M12 (monthly declarations), AN (a yearly total, on the attestation fiscale)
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
    notes: list[str] = field(default_factory=list)       # what the user has to check
    verified: list[str] = field(default_factory=list)    # what pipeline/checks.py could confirm against the document

    def to_dict(self):
        return asdict(self)


MAX_INVOICE_LINES, MAX_BANK_LINES, MAX_QUARTERS, MAX_TEXT = 2000, 10000, 48, 300   # a real dossier is far below; above is a bug or an attack


def _num(x, default: float = 0.0) -> float:
    """float() that refuses NaN / infinity (pydantic lets them through; JSON output would crash later)."""
    v = float(default if x is None or x == "" else x)
    if not math.isfinite(v):
        raise ValueError("montant non fini")
    return v


def _txt(x, n: int = MAX_TEXT) -> str:
    return str(x if x is not None else "")[:n]


def _date_txt(x) -> str:
    """'15/03/2026', '15 mars 2026', '2026-03-15T10:00' all become '2026-03-15'; what cannot be read stays as
    written, and the rules call it « date non reconnue » rather than « hors année »."""
    raw = _txt(x, 40).strip()
    return parse_date(raw) or raw


def document_from_dict(d: dict, file: str = "") -> Document:
    """Build a Document from the JSON an LLM returns (tolerant to missing keys)."""
    inv = d.get("invoice") or None
    bank = d.get("bank") or None
    ur = d.get("urssaf") or None
    doc = Document(
        file=file or d.get("file", ""),
        doc_type=_txt(d.get("doc_type", "other"), 40) or "other",
        issuer=Issuer(**{k: _txt((d.get("issuer") or {}).get(k, "")) for k in ("name", "activity", "siret")}),
        confidence=_num(d.get("confidence", 0.8), 0.8),
        notes=[_txt(n) for n in (d.get("notes") or [])][:20],
        verified=[_txt(n) for n in (d.get("verified") or [])][:5],
    )
    if inv:
        if len(inv.get("lines") or []) > MAX_INVOICE_LINES:
            raise ValueError(f"facture de plus de {MAX_INVOICE_LINES} lignes")
        lines = [InvoiceLine(_txt(l.get("label")), _num(l.get("amount_ht", 0)), _txt(l.get("category"), 40) or "UNKNOWN")
                 for l in inv.get("lines") or []]
        doc.invoice = Invoice(
            number=_txt(inv.get("number")), date=_date_txt(inv.get("date")), client=_txt(inv.get("client")),
            lines=lines, total_ht=_num(inv.get("total_ht", sum(l.amount_ht for l in lines))),
            vat_rate=_num(inv.get("vat_rate", 0) or 0), total_ttc=None if inv.get("total_ttc") is None else _num(inv.get("total_ttc")),
            is_credit_note=bool(inv.get("is_credit_note", False)), paid_date=_date_txt(inv.get("paid_date")),
        )
    if bank:
        if len(bank.get("lines") or []) > MAX_BANK_LINES:
            raise ValueError(f"relevé de plus de {MAX_BANK_LINES} lignes")
        lines = []
        for l in bank.get("lines") or []:
            amt = _num(l.get("amount", 0) or 0)
            direction = (l.get("direction") or "").lower()
            if direction.startswith("deb") or direction.startswith("déb"):
                amt = -abs(amt)
            elif direction.startswith("cred") or direction.startswith("créd"):
                amt = abs(amt)
            lines.append(BankLine(_date_txt(l.get("date")), _txt(l.get("label")), amt))
        doc.bank = BankStatement(int(bank.get("year", 0) or 0), lines)
    if ur:
        if len(ur.get("quarters") or []) > MAX_QUARTERS:
            raise ValueError(f"récapitulatif de plus de {MAX_QUARTERS} périodes")
        qs = []
        for q in ur.get("quarters") or []:
            per = str(q.get("quarter") or q.get("period") or "").strip().upper()
            if per[:4].isdigit() and len(per) >= 7 and per[5:7].isdigit():      # 2026-03
                per = f"M{int(per[5:7])}"
            elif per in MONTHS_FR:
                per = f"M{MONTHS_FR[per]}"
            elif per in ("AN", "ANNEE", "ANNÉE", "ANNUEL", "YEAR") or per == str(ur.get("year")):
                per = "AN"
            elif re.fullmatch(r"M0\d", per):
                per = "M" + per[2:]
            if per not in PERIODS:
                continue
            qs.append(UrssafQuarter(per, q.get("category", "UNKNOWN") or "UNKNOWN", _num(q.get("amount", 0) or 0)))
        doc.urssaf = UrssafRecap(int(ur.get("year", 0) or 0), ur.get("versement_liberatoire"), qs)
    return doc


DOUBTFUL = 0.6                     # a confidence below this is said to the user as « lecture à vérifier »
PERIODS = {f"T{i}" for i in range(1, 5)} | {f"M{i}" for i in range(1, 13)} | {"AN"}
MONTHS_FR = {n: i + 1 for i, n in enumerate(["JANVIER", "FEVRIER", "MARS", "AVRIL", "MAI", "JUIN", "JUILLET", "AOUT", "SEPTEMBRE", "OCTOBRE", "NOVEMBRE", "DECEMBRE"])}
MONTHS_FR.update({"FÉVRIER": 2, "AOÛT": 8, "DÉCEMBRE": 12})
