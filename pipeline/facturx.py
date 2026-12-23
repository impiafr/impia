"""Factur-X invoices: a PDF that carries its own figures as XML (CrossIndustryInvoice, one of the formats of the French
e-invoicing reform). The figures are taken as the invoicing software wrote them: no model call, nothing to misread.

Only what every profile shares is used (MINIMUM to EXTENDED): number, date, type, seller, buyer, totals, VAT; the lines
when the profile has them. An attachment that is not a readable CrossIndustryInvoice is ignored and the PDF is read
like any other. Tests: pipeline/test_facturx.py (synthetic files only).
"""
from __future__ import annotations
import re
from defusedxml.ElementTree import fromstring
from .dates import parse_date
from .schema import Document, Invoice, InvoiceLine, Issuer

MAX_XML = 1_000_000                            # a 200-line invoice is under 300 KB
CREDIT_NOTES = {"381", "261", "396", "532"}    # UNTDID 1001 type codes; 380, 384, 386, 389 are invoices


def _child(node, *path):
    for step in path:
        node = next((c for c in node if c.tag.rsplit("}", 1)[-1] == step), None) if node is not None else None
    return node


def _children(node, name: str) -> list:
    return [c for c in node if c.tag.rsplit("}", 1)[-1] == name] if node is not None else []


def _text(node, *path) -> str:
    found = _child(node, *path)
    return " ".join((found.text or "").split()) if found is not None else ""


def _amount(node, *path) -> float | None:
    raw = _text(node, *path)
    return round(float(raw), 2) if re.fullmatch(r"-?\d{1,12}(?:\.\d+)?", raw) else None


def parse(xml: bytes, name: str) -> Document | None:
    """A CrossIndustryInvoice -> Document, or None when it is something else or lacks a number, a date or a total."""
    try:
        root = fromstring(xml, forbid_dtd=True)
    except Exception:                          # not XML, or an entity trick: the PDF text is read instead
        return None
    if root.tag.rsplit("}", 1)[-1] != "CrossIndustryInvoice":
        return None
    head = _child(root, "ExchangedDocument")
    deal = _child(root, "SupplyChainTradeTransaction")
    agreement, settlement = _child(deal, "ApplicableHeaderTradeAgreement"), _child(deal, "ApplicableHeaderTradeSettlement")
    totals = _child(settlement, "SpecifiedTradeSettlementHeaderMonetarySummation")
    number, day = _text(head, "ID"), _text(head, "IssueDateTime", "DateTimeString")
    date = parse_date(f"{day[:4]}-{day[4:6]}-{day[6:8]}") if re.fullmatch(r"\d{8}", day) else None
    ht, ttc = _amount(totals, "TaxBasisTotalAmount"), _amount(totals, "GrandTotalAmount")
    if not number or not date or ht is None:
        return None
    lines = []
    for item in _children(deal, "IncludedSupplyChainTradeLineItem"):
        amount = _amount(item, "SpecifiedLineTradeSettlement", "SpecifiedTradeSettlementLineMonetarySummation", "LineTotalAmount")
        if amount is None:
            lines = []
            break
        lines.append(InvoiceLine(_text(item, "SpecifiedTradeProduct", "Name")[:200], amount, "UNKNOWN"))
    rest = round(ht - sum(l.amount_ht for l in lines), 2)
    if lines and abs(rest) >= 0.01:            # a discount or a fee on the whole invoice
        lines.append(InvoiceLine("Remise" if rest < 0 else "Frais", rest, "UNKNOWN"))
    rates = {_text(t, "RateApplicablePercent") for t in _children(settlement, "ApplicableTradeTax")} - {""}
    rate = float(next(iter(rates))) if len(rates) == 1 and re.fullmatch(r"\d+(?:\.\d+)?", next(iter(rates))) else None
    if rate is None or (ttc is not None and abs(ht * (1 + rate / 100) - ttc) >= 0.10):
        rate = round((ttc / ht - 1) * 100, 4) if ttc and ht else 0.0          # several rates: the one the totals imply
    credit = _text(head, "TypeCode") in CREDIT_NOTES or ht < 0
    seller = _child(agreement, "SellerTradeParty")
    siret = re.sub(r"\D", "", _text(seller, "SpecifiedLegalOrganization", "ID"))
    doc = Document(file=name, doc_type="credit_note" if credit else "invoice", confidence=1.0,
                   issuer=Issuer(name=_text(seller, "Name")[:200], siret=siret if len(siret) in (9, 14) else ""),
                   invoice=Invoice(number[:100], date, _text(agreement, "BuyerTradeParty", "Name")[:200], lines,
                                   abs(ht), rate, abs(ttc) if ttc is not None else None, credit))
    currency = _text(settlement, "InvoiceCurrencyCode").upper()
    if currency not in ("", "EUR"):
        doc.notes.append(f"Facture en {currency[:3]} : le montant à déclarer est celui reçu en euros, à vérifier sur votre relevé.")
        doc.confidence = 0.5
    doc.verified.append("Facture électronique Factur-X : montants repris du fichier, sans lecture par IA.")
    return doc


def read(reader, name: str) -> Document | None:
    """The invoice embedded in a PDF (a pypdf PdfReader), or None."""
    try:
        for file_name, versions in reader.attachments.items():
            if file_name.lower().endswith(".xml"):
                for xml in versions:
                    doc = parse(xml, name) if len(xml) <= MAX_XML else None
                    if doc:
                        return doc
    except Exception:                          # a damaged attachment tree must not cost the user the PDF itself
        return None
    return None
