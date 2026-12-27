"""pipeline/facturx.py on synthetic Factur-X files: the XML is written here, attached to a one-page PDF by pypdf."""
import io, unittest
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from pipeline import facturx
from pipeline.checks import check
from pipeline.schema import DOUBTFUL

LINES = (("Charte graphique", 900), ("Affiche", 300))
TEXT = "FACTURE F-2026-012 du 12/03/2026, Coop Soleil, total HT 1200,00 EUR, TVA 20 % 240,00 EUR, total TTC 1440,00 EUR"


def cii(number="F-2026-012", kind="380", day="20260312", ht="1200.00", ttc="1440.00", rates=("20.00",), lines=LINES, currency="EUR", root="CrossIndustryInvoice",
        seller="Atelier Fictif", buyer="Coop Soleil", about_seller="", legal_note="", vat="", prepaid="", due="", of=""):
    items = "".join(f"""<ram:IncludedSupplyChainTradeLineItem>
      <ram:SpecifiedTradeProduct><ram:Name>{label}</ram:Name></ram:SpecifiedTradeProduct>
      <ram:SpecifiedLineTradeSettlement><ram:SpecifiedTradeSettlementLineMonetarySummation>
        <ram:LineTotalAmount>{amount:.2f}</ram:LineTotalAmount>
      </ram:SpecifiedTradeSettlementLineMonetarySummation></ram:SpecifiedLineTradeSettlement>
    </ram:IncludedSupplyChainTradeLineItem>""" for label, amount in lines)
    taxes = "".join(f"<ram:ApplicableTradeTax><ram:RateApplicablePercent>{r}</ram:RateApplicablePercent></ram:ApplicableTradeTax>" for r in rates)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:{root} xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
  xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
  xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
  <rsm:ExchangedDocument><ram:ID>{number}</ram:ID><ram:TypeCode>{kind}</ram:TypeCode>
    <ram:IssueDateTime><udt:DateTimeString format="102">{day}</udt:DateTimeString></ram:IssueDateTime>
    {legal_note and f"<ram:IncludedNote><ram:Content>{legal_note}</ram:Content></ram:IncludedNote>"}</rsm:ExchangedDocument>
  <rsm:SupplyChainTradeTransaction>{items}
    <ram:ApplicableHeaderTradeAgreement>
      <ram:SellerTradeParty><ram:Name>{seller}</ram:Name>{about_seller and f"<ram:Description>{about_seller}</ram:Description>"}
        <ram:SpecifiedLegalOrganization><ram:ID schemeID="0002">00000000000000</ram:ID></ram:SpecifiedLegalOrganization></ram:SellerTradeParty>
      <ram:BuyerTradeParty><ram:Name>{buyer}</ram:Name></ram:BuyerTradeParty>
    </ram:ApplicableHeaderTradeAgreement>
    <ram:ApplicableHeaderTradeSettlement><ram:InvoiceCurrencyCode>{currency}</ram:InvoiceCurrencyCode>{taxes}
      <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
        <ram:TaxBasisTotalAmount>{ht}</ram:TaxBasisTotalAmount>{vat and f'<ram:TaxTotalAmount currencyID="{currency}">{vat}</ram:TaxTotalAmount>'}
        <ram:GrandTotalAmount>{ttc}</ram:GrandTotalAmount>{prepaid and f"<ram:TotalPrepaidAmount>{prepaid}</ram:TotalPrepaidAmount>"}{due and f"<ram:DuePayableAmount>{due}</ram:DuePayableAmount>"}
      </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
      {of and f"<ram:InvoiceReferencedDocument><ram:IssuerAssignedID>{of}</ram:IssuerAssignedID></ram:InvoiceReferencedDocument>"}</ram:ApplicableHeaderTradeSettlement>
  </rsm:SupplyChainTradeTransaction>
</rsm:{root}>""".encode()


def facturx_pdf(xml: bytes | None = None, attachment="factur-x.xml", text=TEXT, more: bytes | None = None) -> bytes:
    page = io.BytesIO()
    c = canvas.Canvas(page)
    c.setFont("Helvetica", 7)
    c.drawString(40, 700, text)
    c.save()
    writer, out = PdfWriter(clone_from=io.BytesIO(page.getvalue())), io.BytesIO()
    writer.add_attachment(attachment, cii() if xml is None else xml)
    if more:
        writer.add_attachment("other.xml", more)
    writer.write(out)
    return out.getvalue()


def read(xml=None, **kw):
    return facturx.read(PdfReader(io.BytesIO(facturx_pdf(xml, **kw))), "f.pdf")


class FacturX(unittest.TestCase):
    def test_the_embedded_figures_are_the_invoice(self):
        d = read()
        inv = d.invoice
        self.assertEqual((d.doc_type, inv.number, inv.date, inv.client), ("invoice", "F-2026-012", "2026-03-12", "Coop Soleil"))
        self.assertEqual((inv.total_ht, inv.vat_rate, inv.total_ttc), (1200.0, 20.0, 1440.0))
        self.assertEqual([(l.label, l.amount_ht) for l in inv.lines], [("Charte graphique", 900.0), ("Affiche", 300.0)])
        self.assertEqual((d.issuer.name, d.issuer.siret), ("Atelier Fictif", "0" * 14))

    def test_it_agrees_with_the_printed_page(self):
        d = check(read(), TEXT)
        self.assertEqual(d.notes, [])
        self.assertEqual(len(d.verified), 2)

    def test_a_printed_page_that_says_something_else_is_flagged(self):
        d = check(read(cii(ht="1300.00", ttc="1560.00", lines=())), TEXT)
        self.assertIn("introuvable", d.notes[0])

    def test_a_credit_note_by_type_or_by_sign(self):
        for xml in (cii(kind="381"), cii(ht="-1200.00", ttc="-1440.00", lines=())):
            d = read(xml)
            self.assertEqual((d.doc_type, d.invoice.is_credit_note, d.invoice.total_ht), ("credit_note", True, 1200.0))

    def test_a_discount_on_the_whole_invoice_becomes_a_line(self):
        d = read(cii(ht="1100.00", ttc="1320.00"))
        self.assertEqual([(l.label, l.amount_ht) for l in d.invoice.lines][-1], ("Remise", -100.0))
        self.assertAlmostEqual(sum(l.amount_ht for l in d.invoice.lines), 1100.0)

    def test_two_vat_rates_give_the_rate_the_totals_imply(self):
        self.assertAlmostEqual(read(cii(ttc="1380.00", rates=("20.00", "10.00"))).invoice.vat_rate, 15.0)

    def test_no_vat(self):
        self.assertEqual(read(cii(ttc="1200.00", rates=("0.00",))).invoice.vat_rate, 0.0)

    def test_the_minimum_profile_has_no_lines(self):
        self.assertEqual(read(cii(lines=())).invoice.lines, [])

    def test_a_foreign_currency_is_said(self):
        self.assertIn("Facture en USD", read(cii(currency="USD")).notes[0])
        self.assertEqual((read(cii(currency="USD")).verified, read(cii(currency=""))), ([], None))

    def test_every_type_of_invoice_and_of_credit_note(self):
        for kind in ("380", "386", "389", "393", "500", "501"):
            self.assertEqual((read(cii(kind=kind)).doc_type, read(cii(kind=kind)).notes), ("invoice", []), kind)
        for kind in ("261", "262", "381", "396", "502", "503", "532"):
            self.assertEqual(read(cii(kind=kind)).doc_type, "credit_note", kind)
        self.assertEqual(read(cii(kind="381", prepaid="360.00")).invoice.total_ht, 1200.0)

    def test_what_is_no_invoice_is_left_to_the_page(self):
        for kind in ("325", "310", "71", ""):                       # a pro forma, an offer, a request for payment, nothing
            self.assertIsNone(read(cii(kind=kind)), kind)

    def test_a_corrected_invoice_may_count_twice_with_the_first(self):
        for kind in ("384", "471", "472", "473"):
            d = read(cii(kind=kind, of="F-2026-010"))
            self.assertIn("rectifie F-2026-010", d.notes[0])
            self.assertEqual((len(d.notes), d.confidence < DOUBTFUL), (1, True))
        self.assertIn("rectifie une facture antérieure", read(cii(kind="384")).notes[0])

    def test_a_deposit_already_invoiced_is_taken_off_and_said(self):
        d = read(cii(prepaid="360.00", of="F-2026-008"))
        self.assertEqual((d.invoice.total_ht, d.invoice.vat_rate, d.invoice.total_ttc), (900.0, 20.0, 1080.0))
        self.assertEqual((d.invoice.lines[-1].label, d.invoice.lines[-1].amount_ht), ("Acompte déjà facturé", -300.0))
        self.assertEqual(read(cii(prepaid="360.00", lines=())).invoice.lines, [])
        self.assertIn("Acompte de 360,00 €", d.notes[0])
        self.assertLess(d.confidence, DOUBTFUL)
        self.assertEqual(len(check(d, TEXT + ", acompte 360,00 EUR, reste à payer 1080,00 EUR").notes), 1)

    def test_an_invoice_paid_in_full_before_it_was_issued(self):
        self.assertEqual((read(cii(prepaid="1440.00")).notes, read(cii(prepaid="1440.00")).invoice.total_ht), ([], 1200.0))       # an online shop
        for paid in ("1440.00", ""):                                # deposits of 100 %, or a deposit that the total still holds
            self.assertIn("liée à F-2026-008", read(cii(prepaid=paid, of="F-2026-008")).notes[0])
        for credit in ({"kind": "381"}, {"ht": "-1200.00", "ttc": "-1440.00"}):
            self.assertEqual(read(cii(of="F-2026-008", **credit)).notes, [])

    def test_a_company_that_sells_is_a_purchase(self):
        for party in ({"seller": "Fournitures Fictives SAS"}, {"about_seller": "Société au capital de 10 000 €"}, {"legal_note": "Capital social de 10 000 €"}):
            self.assertEqual(read(cii(**party)).doc_type, "expense")
        self.assertEqual(read(cii(seller="SA Photo", legal_note="TVA non applicable, art. 293 B du CGI")).doc_type, "invoice")       # initials
        self.assertEqual(read(cii(buyer="Studio Fictif SAS")).doc_type, "invoice")

    def test_a_sole_trader_who_buys_may_be_the_user(self):
        self.assertIn("un achat", read(cii(seller="Télécom Fictif", buyer="Camille EXEMPLE EI")).notes[0])
        self.assertEqual(read(cii(seller="Camille EXEMPLE EI", buyer="Lina FICTIVE EI")).notes, [])

    def test_totals_that_break_the_norm_are_left_to_the_page(self):
        self.assertIsNone(read(cii(ht="1440.00", vat="240.00")))
        self.assertIsNone(read(cii(prepaid="360.00", ttc="")))
        self.assertIsNone(read(cii(due="1080.00")))                 # something was paid before, and only the page may say what
        for whole in ({"vat": "240.00"}, {"due": "1440.00"}, {"due": "1080.00", "prepaid": "360.00"}, {"due": "0.00", "prepaid": "1440.00"}, {"due": "1440.35"}):
            self.assertIsNotNone(read(cii(**whole)), whole)

    def test_a_party_without_a_name_is_left_to_the_page(self):
        self.assertIsNone(read(cii(seller="")))
        self.assertIsNone(read(cii(buyer="")))

    def test_two_invoices_in_one_file_are_left_to_the_page(self):
        self.assertIsNone(read(more=cii(number="F-2026-013")))
        self.assertEqual(read(more=cii()).invoice.number, "F-2026-012")

    def test_anything_else_is_ignored_and_the_pdf_is_read_normally(self):
        bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'
        for xml in (b"not xml", bomb, cii(root="CrossIndustryDocument"), cii(number=""), cii(day="2026"), cii(ht="n/a")):
            self.assertIsNone(read(xml))
        self.assertIsNone(read(cii(), attachment="conditions.txt"))
        self.assertIsNone(read(b"<a>" + b" " * facturx.MAX_XML + b"</a>"))


if __name__ == "__main__":
    unittest.main()
