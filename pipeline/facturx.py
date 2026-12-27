"""Factur-X invoices: a PDF that carries its own figures as XML (CrossIndustryInvoice, one of the formats of the French
e-invoicing reform). The figures are taken as the invoicing software wrote them: no model call, nothing to misread.

Only what every profile shares is used (MINIMUM to EXTENDED): number, date, type, seller, buyer, totals, VAT; the lines
when the profile has them. An attachment that is not a readable CrossIndustryInvoice, lacks one of them or contradicts
itself is ignored and the PDF is read like any other. Tests: pipeline/test_facturx.py (synthetic files only).
"""
from __future__ import annotations
import re
from defusedxml.ElementTree import fromstring
from .dates import parse_date
from .fr import eur
from .invoice_reader import _COMPANY, _SOLE
from .schema import Document, Invoice, InvoiceLine, Issuer

MAX_XML = 1_000_000                            # a 200-line invoice is under 300 KB
# UNTDID 1001 type codes of the French reform. Any other (325 is a pro forma) is no invoice to count.
INVOICES = {"380", "386", "389", "393", "500", "501"}
CORRECTED = {"384", "471", "472", "473"}
CREDIT_NOTES = {"261", "262", "381", "396", "502", "503", "532"}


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


def _is_company(seller, head) -> bool:
    """Whether the seller is a company, and so not the micro-entrepreneur. « SA Design » may be somebody's initials."""
    about = [_text(seller, "Description")] + [_text(note, "Content") for note in _children(head, "IncludedNote")]
    return (any(m.start() or len(m[0]) > 2 for m in _COMPANY.finditer(_text(seller, "Name")))
            or any(re.search(r"\bcapital (?:social )?de\b", text, re.I) for text in about))


def parse(xml: bytes, name: str) -> Document | None:
    """A CrossIndustryInvoice -> Document, or None when it is something else or lacks a number, a date, a party or a total."""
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
    seller, client = _child(agreement, "SellerTradeParty"), _text(agreement, "BuyerTradeParty", "Name")[:200]
    issuer = Issuer(name=_text(seller, "Name")[:200], siret=re.sub(r"\D", "", _text(seller, "SpecifiedLegalOrganization", "ID")))
    paid, due = _amount(totals, "TotalPrepaidAmount") or 0, _amount(totals, "DuePayableAmount")
    kind, currency = _text(head, "TypeCode"), _text(settlement, "InvoiceCurrencyCode").upper()
    taxes = [_amount(t) for t in _children(totals, "TaxTotalAmount")]
    if (not number or not date or not issuer.name or not client or ht is None or ttc is None or not currency
            or kind not in INVOICES | CORRECTED | CREDIT_NOTES or any(tax is not None and abs(ht + tax - ttc) >= 0.02 for tax in taxes)
            or due is not None and abs(ttc - paid - due) >= 1):     # the amount due may be rounded
        return None
    if len(issuer.siret) not in (9, 14):
        issuer.siret = ""
    if _is_company(seller, head):
        return Document(file=name, doc_type="expense", issuer=issuer, notes=[f"Facture {number[:100]} de {issuer.name} : un achat, pas une de vos ventes."])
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
    if rate is None or abs(ht * (1 + rate / 100) - ttc) >= 0.10:
        rate = round((ttc / ht - 1) * 100, 4) if ht else 0.0                  # several rates: the one the totals imply
    credit = kind in CREDIT_NOTES or ht < 0
    earlier = ", ".join(filter(None, (_text(d, "IssuerAssignedID")[:100] for d in _children(settlement, "InvoiceReferencedDocument")[:5])))
    balance = not credit and 0 < paid < ttc
    if balance:                                # the deposit has its own invoice: this one bills the rest
        deposit = round(ht * paid / ttc, 2)
        ht, ttc = round(ht - deposit, 2), round(ttc - paid, 2)
        lines += [InvoiceLine("Acompte déjà facturé", -deposit, "UNKNOWN")] if lines else []
    doc = Document(file=name, doc_type="credit_note" if credit else "invoice", confidence=1.0, issuer=issuer,
                   invoice=Invoice(number[:100], date, client, lines, abs(ht), rate, abs(ttc), credit),
                   verified=["Facture électronique Factur-X : montants repris du fichier, sans lecture par IA."])
    if balance:
        doc.doubt(f"Acompte de {eur(paid)} déduit : la facture d'acompte{f' ({earlier})' if earlier else ''} doit aussi être dans votre dossier, "
                  "sinon il manque : à vérifier.")
    elif earlier and kind in INVOICES and not credit:
        doc.doubt(f"Facture liée à {earlier} : si les deux sont dans votre dossier, la même somme peut être comptée deux fois : à vérifier.")
    if kind in CORRECTED:
        doc.doubt(f"Facture rectificative : elle rectifie {earlier or 'une facture antérieure'}, une seule des deux compte. Retirez l'autre de votre dossier : à vérifier.")
    if _SOLE.search(client) and not _SOLE.search(issuer.name):
        doc.doubt(f"Facture de {issuer.name} à {client} : si {client}, c'est vous, c'est un achat et elle ne compte pas : à vérifier.")
    if currency != "EUR":
        doc.doubt(f"Facture en {currency[:3]} : le montant à déclarer est celui reçu en euros, à vérifier sur votre relevé.")
    return doc


def read(reader, name: str) -> Document | None:
    """The invoice embedded in a PDF (a pypdf PdfReader), or None: also when two different ones are, the first would hide the other."""
    try:
        files = [xml for file_name, versions in reader.attachments.items() if file_name.lower().endswith(".xml") for xml in versions]
        found = [doc for xml in files if len(xml) <= MAX_XML and (doc := parse(xml, name))]
    except Exception:                          # a damaged attachment tree must not cost the user the PDF itself
        return None
    return found[0] if found and all(doc == found[0] for doc in found) else None
