"""pipeline/facturx.py on synthetic Factur-X files: the XML is written here, attached to a one-page PDF by pypdf."""
import io, unittest
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from pipeline import facturx
from pipeline.checks import check

LINES = (("Charte graphique", 900), ("Affiche", 300))
TEXT = "FACTURE F-2026-012 du 12/03/2026, Coop Soleil, total HT 1200,00 EUR, TVA 20 % 240,00 EUR, total TTC 1440,00 EUR"


def cii(number="F-2026-012", kind="380", day="20260312", ht="1200.00", ttc="1440.00", rates=("20.00",), lines=LINES, currency="EUR", root="CrossIndustryInvoice"):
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
    <ram:IssueDateTime><udt:DateTimeString format="102">{day}</udt:DateTimeString></ram:IssueDateTime></rsm:ExchangedDocument>
  <rsm:SupplyChainTradeTransaction>{items}
    <ram:ApplicableHeaderTradeAgreement>
      <ram:SellerTradeParty><ram:Name>Atelier Fictif</ram:Name>
        <ram:SpecifiedLegalOrganization><ram:ID schemeID="0002">00000000000000</ram:ID></ram:SpecifiedLegalOrganization></ram:SellerTradeParty>
      <ram:BuyerTradeParty><ram:Name>Coop Soleil</ram:Name></ram:BuyerTradeParty>
    </ram:ApplicableHeaderTradeAgreement>
    <ram:ApplicableHeaderTradeSettlement><ram:InvoiceCurrencyCode>{currency}</ram:InvoiceCurrencyCode>{taxes}
      <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
        <ram:TaxBasisTotalAmount>{ht}</ram:TaxBasisTotalAmount><ram:GrandTotalAmount>{ttc}</ram:GrandTotalAmount>
      </ram:SpecifiedTradeSettlementHeaderMonetarySummation></ram:ApplicableHeaderTradeSettlement>
  </rsm:SupplyChainTradeTransaction>
</rsm:{root}>""".encode()


def facturx_pdf(xml: bytes | None = None, attachment="factur-x.xml", text=TEXT) -> bytes:
    page = io.BytesIO()
    c = canvas.Canvas(page)
    c.setFont("Helvetica", 7)
    c.drawString(40, 700, text)
    c.save()
    writer, out = PdfWriter(clone_from=io.BytesIO(page.getvalue())), io.BytesIO()
    writer.add_attachment(attachment, cii() if xml is None else xml)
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

    def test_anything_else_is_ignored_and_the_pdf_is_read_normally(self):
        bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'
        for xml in (b"not xml", bomb, cii(root="CrossIndustryDocument"), cii(number=""), cii(day="2026"), cii(ht="n/a")):
            self.assertIsNone(read(xml))
        self.assertIsNone(read(cii(), attachment="conditions.txt"))
        self.assertIsNone(read(b"<a>" + b" " * facturx.MAX_XML + b"</a>"))


if __name__ == "__main__":
    unittest.main()
