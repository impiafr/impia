"""Extraction contract: what any extractor (baseline or Mistral) must return per document.

Everything downstream (rules.py) only sees these objects, so the LLM can be swapped without
touching the tax logic. Amounts are floats in EUR (an invoice says its currency), dates are ISO strings 'YYYY-MM-DD'.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field, asdict
from typing import Optional
from .dates import FR_MONTHS, fold, parse_date
from .fr import eur, plural

CATEGORIES = ("BIC_VENTES", "BIC_SERVICES", "BNC", "UNKNOWN")
DOC_TYPES = ("invoice", "credit_note", "bank_statement", "receipts_ledger", "urssaf_recap", "expense", "other")      # receipts_ledger: a livre des recettes, compared with the receipts and never added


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
    currency: str = "EUR"          # as printed: amounts are never converted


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

    def doubt(self, note: str) -> None:
        """What the user has to compare with the original before anything else: said first, and nothing stays « verified »."""
        self.notes.insert(0, note)
        self.confidence = min(self.confidence, 0.5)          # below DOUBTFUL
        self.verified = []


MAX_INVOICE_LINES, MAX_BANK_LINES, MAX_QUARTERS, MAX_TEXT = 2000, 10000, 48, 300   # a real dossier is far below; above is a bug or an attack
MAX_EUROS = 1e9
_WRITTEN = re.compile(r"([-+]?)(\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,](\d{1,2}))?[ \u00a0\u202f]?(?:€|EUR)?")


def _num(x, default: float = 0.0) -> float:
    """A number, or one written as text (« 1 200,00 € »). Refused: what has two readings (1.250), and NaN, infinity or an amount
    out of all proportion, which JSON lets through and whose sum could not be sent back."""
    if isinstance(x, str) and x.strip():
        m = _WRITTEN.fullmatch(x.strip())
        if not m:
            raise ValueError("montant illisible")
        x = f"{m[1]}{re.sub(r'[^0-9]', '', m[2])}.{m[3] or 0}"
    v = float(default if x is None or x == "" else x)
    if not abs(v) <= MAX_EUROS:
        raise ValueError("montant hors limites")
    return v


def _rate(x) -> float:
    """A VAT rate in %. A small model may write 20 % as 0.2; 0.9 stays 0.9, which is a real rate in Corsica."""
    v = _num(x.replace("%", "").strip() if isinstance(x, str) else x)
    return round(v * 100, 4) if 0 < v < 0.3 else v


def _bool(x) -> Optional[bool]:
    """True or False, also written as a word (« false » is not true); None when it says neither."""
    word = str(x).strip().lower()
    return True if word in ("true", "oui", "yes", "1") else False if word in ("false", "non", "no", "0") else None


def _confidence(x) -> float:
    try:
        return _num(x, 0.8)
    except (TypeError, ValueError):
        return 0.5                 # « haute » is not the number asked for: below DOUBTFUL


def _category(x) -> str:
    name = _txt(x, 40).upper()
    return name if name in CATEGORIES else "UNKNOWN"


def _year(x) -> int:
    """The one year written in x, else 0 (the rules say « année non lue »)."""
    found = set(re.findall(r"20\d\d", _txt(x)))
    return int(found.pop()) if len(found) == 1 else 0


def _txt(x, n: int = MAX_TEXT) -> str:
    return str(x if x is not None else "").encode("utf-8", "replace").decode("utf-8")[:n]       # half an emoji cannot be sent back


def currency_code(sign: str) -> str:
    """« $ », « US $ », « usd » -> "USD". Without a sign a French invoice is in euros."""
    sign = sign.replace(" ", "").upper()
    return {"$": "USD", "US$": "USD", "£": "GBP"}.get(sign) or (sign if re.fullmatch("[A-Z]{3}", sign) else "EUR")


def _date_txt(x) -> str:
    """'15/03/2026', '15 mars 2026', '2026-03-15T10:00' all become '2026-03-15'; what cannot be read stays as
    written, and the rules call it « date non reconnue » rather than « hors année »."""
    raw = _txt(x, 40).strip()
    return parse_date(raw) or raw


def _period(printed: str, year: int) -> str | None:
    """'T3', '3ème trimestre 2026', 'décembre 2026', '03/2026', 'Année 2026' -> 'T3', 'T3', 'M12', 'M3', 'AN'. None when it cannot
    be placed, or when it names another year than the document's: that turnover belongs to another return."""
    words = fold(printed)
    years = set(re.findall(r"20\d\d", words))
    if year and years - {str(year)}:
        return None
    rest = " ".join(re.findall(r"[a-z]+|\d+", re.sub(r"20\d\d", " ", words)))
    if m := re.match(r"(?:(?:t|q|trim|trimestre) ([1-4])|([1-4]) (?:(?:er|e|eme|nd|rd|th) )?(?:t|trim|trimestre))\b", rest):
        return "T" + (m[1] or m[2])
    if m := re.fullmatch(r"m 0?([1-9]|1[0-2])", rest) or years and re.fullmatch(r"(?=\d\d)0?([1-9]|1[0-2])", rest):
        return "M" + m[1]
    if rest in ("an", "annee", "annuel", "annuelle", "total annuel", "year") or years and not rest:
        return "AN"
    return next((f"M{n}" for start, n in FR_MONTHS if rest.isalpha() and rest.startswith(start)), None)


# The words that say which way the money went, folded: above a column of a statement (statement_columns.py) and in the answer of the model.
MONEY_OUT = r"debits?|argent sortant|sortant|sorties?|retraits?|depenses?|outgoing|money out|paid out|withdrawals?"
MONEY_IN = r"credits?|argent entrant|entrant|entrees?|versements?|depots?|encaissements?|recettes?|incoming|money in|paid in|deposits?"
_OUT, _IN = re.compile(rf"(?:deb\w*|out|{MONEY_OUT})\b|-"), re.compile(rf"(?:cred\w*|in|{MONEY_IN})\b|\+")


def document_from_dict(d: dict, file: str = "") -> Document:
    """Build a Document from the JSON an LLM returns (tolerant to missing keys and to a type for another, never to a doubtful amount)."""
    inv = d.get("invoice") or None
    bank = d.get("bank") or None
    ur = d.get("urssaf") or None
    issuer = d.get("issuer") or {}
    issuer = issuer if isinstance(issuer, dict) else {"name": issuer}
    doc = Document(
        file=file or d.get("file", ""),
        doc_type=_txt(d.get("doc_type", "other"), 40) or "other",
        issuer=Issuer(**{k: _txt(issuer.get(k, "")) for k in ("name", "activity", "siret")}),
        confidence=_confidence(d.get("confidence")),
        notes=[_txt(n) for n in (d.get("notes") or [])][:20],
        verified=[_txt(n) for n in (d.get("verified") or [])][:5],
    )
    if inv:
        if len(inv.get("lines") or []) > MAX_INVOICE_LINES:
            raise ValueError(f"facture de plus de {MAX_INVOICE_LINES} lignes")
        lines = [InvoiceLine(_txt(l.get("label")), _num(l.get("amount_ht", 0)), _category(l.get("category")))
                 for l in inv.get("lines") or []]
        total = _num(inv.get("total_ht", sum(l.amount_ht for l in lines)))
        doc.invoice = Invoice(
            number=_txt(inv.get("number")), date=_date_txt(inv.get("date")), client=_txt(inv.get("client")),
            lines=lines, total_ht=total, currency=currency_code(_txt(inv.get("currency"), 10)),
            vat_rate=_rate(inv.get("vat_rate", 0) or 0), total_ttc=None if inv.get("total_ttc") is None else _num(inv.get("total_ttc")),
            is_credit_note=_bool(inv.get("is_credit_note")) or doc.doc_type == "credit_note" or total < 0, paid_date=_date_txt(inv.get("paid_date")),
        )
    if bank:
        if len(bank.get("lines") or []) > MAX_BANK_LINES:
            raise ValueError(f"relevé de plus de {MAX_BANK_LINES} lignes")
        lines, unknown = [], []
        for l in bank.get("lines") or []:
            amt, direction = _num(l.get("amount", 0) or 0), fold(_txt(l.get("direction"), 20)).strip()
            if _OUT.match(direction):
                amt = -abs(amt)
            elif _IN.match(direction):
                amt = abs(amt)
            lines.append(BankLine(_date_txt(l.get("date")), _txt(l.get("label")), amt))
            if direction and amt and not (_OUT.match(direction) or _IN.match(direction)):
                unknown.append(lines[-1])
        if unknown:
            doc.doubt(f"Entrée ou sortie d'argent non reconnue pour {plural(len(unknown), 'mouvement')} (« {unknown[0].label[:40]} » {eur(abs(unknown[0].amount))}"
                      f"{'…' if len(unknown) > 1 else ''}) : à vérifier sur l'original.")
        doc.bank = BankStatement(_year(bank.get("year")), lines)
    if ur:
        if len(ur.get("quarters") or []) > MAX_QUARTERS:
            raise ValueError(f"récapitulatif de plus de {MAX_QUARTERS} périodes")
        year, qs, lost = _year(ur.get("year")), [], []
        for q in ur.get("quarters") or []:
            printed, amount = _txt(q.get("quarter") or q.get("period"), 40).strip(), _num(q.get("amount", 0) or 0)
            period = _period(printed, year)
            if period:
                qs.append(UrssafQuarter(period, _category(q.get("category")), amount))
            elif amount and not fold(printed).startswith("total"):          # a total repeats the periods above it
                lost.append((printed or "sans nom", amount))
        if lost:
            doc.doubt(f"{plural(len(lost), 'période')} non reconnue{'s' if len(lost) > 1 else ''} ({', '.join(p for p, _ in lost[:3])}{'…' if len(lost) > 3 else ''}) : "
                      f"{eur(sum(a for _, a in lost))} non repris, à vérifier sur l'original.")
        doc.urssaf = UrssafRecap(year, _bool(ur.get("versement_liberatoire")), qs)
    return doc


DOUBTFUL = 0.6                     # a confidence below this is said to the user as « lecture à vérifier »
