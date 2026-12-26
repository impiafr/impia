"""What the code does around the reader model: the text it sends, and what it corrects or doubts in the answer. No network.
What happens when the model fails is in test_reader_limits. Run from the root: python -m unittest pipeline.test_extract_mistral"""
import json, unittest
from unittest import mock

from pipeline import extract_mistral as reader, rules
from pipeline.extract_mistral import PAGE_BREAK, extract_from_text, normalise_amounts
from pipeline.schema import DOUBTFUL, document_from_dict
from pipeline.test_reader_limits import model, reply



class DirectionOfAMovement(unittest.TestCase):
    """The model says which way the money went in its own words: none of them may turn an expense into income without a word."""

    def read(self, direction, amount=750.0):
        return document_from_dict({"doc_type": "bank_statement", "confidence": 0.9, "bank": {"year": 2026, "lines": [
            {"date": "2026-03-04", "label": "LOYER BUREAU", "amount": amount, "direction": direction}]}})

    def test_every_word_for_money_out_is_a_debit(self):
        for word in ("debit", "Débit", "débiteur", "sortie", "Sortant", "outgoing", "paid out", "out", "retrait", "dépense", "-"):
            self.assertEqual(self.read(word).bank.lines[0].amount, -750.0, word)
            self.assertEqual(self.read(word).notes, [], word)

    def test_every_word_for_money_in_is_a_credit(self):
        for word in ("credit", "Crédit", "créditeur", "entrée", "Entrant", "incoming", "paid in", "in", "encaissement", "+"):
            self.assertEqual(self.read(word, -750.0).bank.lines[0].amount, 750.0, word)
            self.assertEqual(self.read(word).notes, [], word)

    def test_a_word_that_does_not_say_which_way_is_said(self):
        doc = self.read("virement")
        self.assertIn("LOYER BUREAU", doc.notes[0])
        self.assertLess(doc.confidence, 0.6)

    def test_signed_amounts_sent_back_by_the_page_need_no_direction(self):
        for amount in (750.0, -750.0):
            doc = self.read(None, amount)
            self.assertEqual((doc.bank.lines[0].amount, doc.notes), (amount, []))


class QuantityBesideItsPrice(unittest.TestCase):
    """pypdf puts one space between two cells, and one space is also the French thousands separator."""

    def test_a_quantity_is_not_the_thousands_of_the_price(self):
        for row, read in (("Atelier 5 350,00 € 1 750,00 €", "Atelier 5 x 350.00 EUR 1750.00 EUR"), ("Journee 8 120,00 € 960,00 €", "Journee 8 x 120.00 EUR 960.00 EUR"),
                          ("Maquette 4 500.00 EUR 20 % 2 000.00 EUR", "Maquette 4 x 500.00 EUR 20 % 2000.00 EUR"), ("Seance 1 200,00 € 200,00 €", "Seance 1 x 200.00 EUR 200.00 EUR"),
                          ("Lot 12 150,50 € 20 1 806,00 €", "Lot 12 x 150.50 EUR 20 1806.00 EUR")):
            self.assertEqual(normalise_amounts(row), read)
            self.assertEqual(normalise_amounts(read), read)

    def test_an_amount_in_thousands_keeps_them(self):
        for row, read in (("Total 2 250,00 €", "Total 2250.00 EUR"), ("Prestation 3 200,00 € 3 200,00 €", "Prestation 3200.00 EUR 3200.00 EUR"),
                          ("Total TTC 10 350,00 € dont 3 500,00 € d'acompte", "Total TTC 10350.00 EUR dont 3500.00 EUR d'acompte"),
                          ("Conseil 1 200,00 €\n200,00 €", "Conseil 1200.00 EUR\n200.00 EUR"), ("Solde 5 350,00 € 11 750,00 €", "Solde 5350.00 EUR 11750.00 EUR")):
            self.assertEqual(normalise_amounts(row), read)


TITLES = "| Date | Libellé | Débit | Crédit |\n| --- | --- | ---: | ---: |\n"
SCAN = ("# BANQUE FICTIVE\n\nRelevé de compte du 01/03/2026 au 31/03/2026\n\n" + TITLES + "|  | Solde précédent au 28/02/2026 |  | 1 000,00 |\n"
        "| 02/03 | **VIR SEPA ATELIER NORD**<br>F-2026-1 |  | 1 640,00 |\n| 05/03 | VIR SEPA PAUL EXEMPLE LOYER | 350,00 |  |\n",
        "| 09/03 | VIR SEPA STUDIO PAVOT |  | 860,00 |\n|---|---|---|---|\n| 12/03 | VIR SEPA MARIE FICTIVE | 90,00 |  |\n|  | Nouveau solde au 31/03/2026 |  | 3 060,00 |\n\nPage 2/2")


class ScannedStatement(unittest.TestCase):
    """The OCR gives markdown tables (https://docs.mistral.ai, « Process documents »): the titles say what came in and what went out."""

    def pages(self, *markdown):
        with model(lambda *_: json.dumps({"pages": [{"index": n, "markdown": m} for n, m in enumerate(markdown)]}).encode()):
            return reader.ocr_pages(b"%PDF", len(markdown))

    def test_the_columns_decide_the_side_without_any_model(self):
        """« VIR SEPA PAUL EXEMPLE LOYER » reads like a transfer received. The titles are printed on the first page only."""
        with mock.patch.object(reader, "_ask_model", side_effect=AssertionError("no model")):
            doc = extract_from_text(PAGE_BREAK.join(self.pages(*SCAN)), "scan.pdf")
        self.assertEqual([(l.date, l.label, l.amount) for l in doc.bank.lines], [("2026-03-02", "VIR SEPA ATELIER NORD F-2026-1", 1640), ("2026-03-05", "VIR SEPA PAUL EXEMPLE LOYER", -350),
                                                                                ("2026-03-09", "VIR SEPA STUDIO PAVOT", 860), ("2026-03-12", "VIR SEPA MARIE FICTIVE", -90)])

    def test_a_hundred_movements_are_read(self):
        rows = [f"| {1 + n // 4:02d}/03 | VIR SEPA CLIENT {n:03d} |  | {100 + n},00 |\n" for n in range(100)]
        with mock.patch.object(reader, "_ask_model", side_effect=AssertionError("no model")):
            doc = extract_from_text(PAGE_BREAK.join(self.pages(SCAN[0].split(TITLES)[0] + TITLES + "".join(rows[:50]), TITLES + "".join(rows[50:]))), "scan.pdf")
        self.assertEqual([l.amount for l in doc.bank.lines], [100 + n for n in range(100)])

    def test_another_table_is_left_as_it_is(self):
        """The rows of an invoice, or the prices at the back of a statement: nothing says that they are movements."""
        invoice = "FACTURE F-1\n\n| Désignation | Quantité | Prix | Total |\n|---|---|---|---|\n| Atelier | 2 | 600.00 EUR | 1200.00 EUR |"
        fees = "| Carte | Virement | Tenue | Chéquier |\n|---|---|---|---|\n| 45,00 | 1,00 | 2,00 | 0,00 |"
        self.assertEqual(self.pages(invoice), [invoice])
        self.assertNotIn("[", self.pages(SCAN[0], fees)[1])


def read(text, doc_type="invoice", **invoice):
    """The document made from this text and from a model that answers so, without the readers that need no model."""
    said = {"number": "F-1", "date": "2026-12-03", "client": "Atelier Fictif", "total_ht": 1200, "lines": [], **invoice}
    with mock.patch("pipeline.invoice_reader.read", return_value=None), model(lambda *_: reply({"doc_type": doc_type, "invoice": said, "confidence": 0.95})):
        return extract_from_text(text, "facture.pdf")


class WhatTheInvoicePrints(unittest.TestCase):
    """One field left out of the answer must not change what is counted."""
    PAPER = "FACTURE F-1\n03/12/2026\nClient : Atelier Fictif\nPrestation de conseil 1200.00 EUR\nTotal 1200.00 EUR\n"

    def test_the_day_it_was_paid(self):
        """Issued in December, paid in January: the turnover of another year."""
        for printed in ("PAYÉE le 08/01/2027", "Facture acquittée le 8 janvier 2027", "Payée par carte bancaire le 08/01/2027", "Paid on 2027-01-08", "Règlement reçu le : 08/01/2027", "Réglée en totalité le 08.01.2027"):
            self.assertEqual(read(self.PAPER + printed).invoice.paid_date, "2027-01-08", printed)
        for printed in ("À payer avant le 08/01/2027", "Payable le 08/01/2027", "La facture doit être payée le 08/01/2027", "Non payée le 08/01/2027", "Acompte payé le 08/11/2026", "Acompte de 300.00 EUR\nréglé le 08/11/2026",
                        "Payée le 08/01/2027\nPayée le 09/02/2027"):
            self.assertEqual(read(self.PAPER + printed).invoice.paid_date, "", printed)
        self.assertEqual(read(self.PAPER + "Payée le 08/01/2027", paid_date="2027-01-09").invoice.paid_date, "2027-01-09")
        self.assertEqual(read(self.PAPER + "Payée le 08/01/2027\nSolde dû 0.00 EUR").invoice.paid_date, "2027-01-08")

    def test_the_day_of_a_part_payment_is_not_the_day_it_was_paid(self):
        for printed in ("Déjà réglé le 12/12/2026 : 300.00 EUR", "300.00 EUR payé le 12/12/2026\nReste à payer : 900.00 EUR", "Paiement reçu le 12/12/2026 300.00 EUR\nSolde dû 900.00 EUR",
                        "Arrhes 300.00 EUR\nPayé le 12/12/2026", "Règlement partiel\nreçu, payé le 12/12/2026"):
            self.assertEqual(read(self.PAPER + printed).invoice.paid_date, "", printed)

    def test_a_credit_note_called_an_invoice_is_deducted_and_said(self):
        for title in ("AVOIR AV-1", "Avoir n° 2026-4", "AVOIR\nN° AV-1", "# NOTE DE CRÉDIT N° 7", "Facture d'avoir n° 7", "Credit note CN-1"):
            doc = read(self.PAPER.replace("FACTURE F-1", title))
            self.assertIs(doc.invoice.is_credit_note, True, title)
            self.assertLess(doc.confidence, DOUBTFUL)
            self.assertIn("porte le titre « avoir »", doc.notes[0])
        for title in ("FACTURE F-1\nAvoir n° AV-3 a deduire", "FACTURE F-1\nAvoir une question ? Ecrivez-nous", "Avoir une question ? Ecrivez-nous\nFACTURE F-1"):
            doc = read(self.PAPER.replace("FACTURE F-1", title))
            self.assertEqual((doc.invoice.is_credit_note, doc.confidence), (False, 0.95), title)

    def test_a_negative_total_is_a_credit_note(self):
        self.assertIs(document_from_dict({"doc_type": "invoice", "invoice": {"number": "A-1", "date": "2026-03-03", "total_ht": -100}}).invoice.is_credit_note, True)

    def test_dollars_are_not_counted_as_euros_without_a_word(self):
        paper = "INVOICE F-1\n03/12/2026\nClient : Atelier Fictif\nConsulting {0}\nTotal due {0}"
        for printed, code in (("1200.00 USD", "USD"), ("$1,200.00", "USD"), ("US$ 1 200,00", "USD"), ("£1,200.00", "GBP"), ("CHF 1'200.00", "CHF"), ("1 200 $", "USD")):
            doc = read(paper.format(printed))
            self.assertEqual(doc.invoice.currency, code, printed)
            self.assertTrue(doc.notes[0].startswith(f"Facture en {code} : Impia ne convertit pas."), doc.notes)
            self.assertEqual((doc.verified, doc.confidence), ([], 0.5))
        flags = rules.compute([doc], 2026, activity="Activité libérale (BNC)", vl=False).flags
        self.assertTrue([f for f in flags if "Facture en USD" in f], flags)

    def assertSaid(self, doc, *words):
        self.assertLess(doc.confidence, DOUBTFUL, doc.notes)
        for word in words:
            self.assertIn(word, doc.notes[0])

    def test_the_date_it_is_due_is_neither_its_date_nor_the_day_it_was_paid(self):
        """Printed, so found again in the document: but it moves an invoice of December to the next year."""
        for printed in ("Échéance : 08/01/2027", "À régler avant le 8 janvier 2027", "Emise le 03/12/2026, payable le 08/01/2027", "Date limite de paiement 08/01/2027",
                        "Échéance à 30 jours : 08/01/2027", "Paiement dû le 08/01/2027", "Due date: 2027-01-08", "Échéance\n08/01/2027", "Date d'échéance :\n8 janvier 2027"):
            self.assertSaid(read(self.PAPER + printed, date="2027-01-08"), "Date lue 08/01/2027", "échéance")
            self.assertSaid(read(self.PAPER + printed + "\nPayée", paid_date="2027-01-08"), "Date de paiement lue 08/01/2027", "échéance")
        self.assertEqual(read(self.PAPER + "Échéance : 03/12/2026").notes, [])
        for line in ("Payable à réception. Date : 03/12/2026", "Facture à régler sous 30 jours, émise le 03/12/2026", "Échéance à réception - Paris, le 3 décembre 2026",
                     "Date\nÉchéance\n03/12/2026\n08/01/2027", "Date de facture\nÉchéance\n03/12/2026\nÀ réception", "Numéro\nDate\nÉchéance\nF-1\n03/12/2026\n08/01/2027", "Date\n03/12/2026\nÉchéance\n08/01/2027"):
            self.assertEqual(read(self.PAPER.replace("03/12/2026", line)).notes, [], line)
        self.assertEqual(read(self.PAPER + "Échéance : 08/01/2027\nPayée le 08/01/2027", paid_date="2027-01-08").notes, [])

    def test_a_payment_the_paper_does_not_speak_of_is_not_a_payment(self):
        """Without a day of payment the récapitulatif says that it supposes one."""
        self.assertEqual(read(self.PAPER + "Règlement par virement sous 30 jours", paid_date="2026-12-03").invoice.paid_date, "")
        self.assertEqual(read(self.PAPER + "Date de règlement\n08/01/2027", paid_date="2027-01-08").invoice.paid_date, "2027-01-08")

    def test_an_invoice_called_a_credit_note_is_said(self):
        self.assertSaid(read(self.PAPER, is_credit_note=True), "Lu comme un avoir")
        self.assertEqual(read(self.PAPER.replace("FACTURE F-1", "Avoir n° F-1"), is_credit_note=True).notes, [])
        self.assertEqual(read(self.PAPER.replace("FACTURE F-1", "FACTURE F-1\nRemboursement de la commande 12"), is_credit_note=True).notes, [])

    def test_a_deposit_or_the_amount_with_vat_is_not_the_total(self):
        for paper, total in (("FACTURE D'ACOMPTE F-1\nAcompte de 30 % sur le devis D-12 (3000.00 EUR)\nTotal 900.00 EUR", 900), ("FACTURE F-1\nMontant : 450.00 EUR\nTVA non applicable", 450),
                             ("FACTURE F-1\nTotal HT 3000.00 EUR\nAcompte versé -900.00 EUR\nNet à payer 2100.00 EUR", 2100), ("NOTE D'HONORAIRES F-1\nHonoraires 800.00 EUR\nNet à régler 800.00 EUR", 800),
                             ("FACTURE F-1\nTotal jours 12.50\nTJM 400.00 EUR\nMontant HT 5000.00 EUR", 5000), ("FACTURE F-1\nTotal TVA 0.00 EUR\nA payer 70.00 EUR", 70)):
            self.assertEqual(read("03/12/2026\n" + paper, total_ht=total).notes, [], paper)
        deposit = self.PAPER + "Acompte 360.00 EUR\nReste à payer 840.00 EUR"
        self.assertSaid(read(deposit, total_ht=360), "Total lu 360,00 €", "1 200,00 €")
        self.assertEqual(read(deposit, total_ht=1200).notes, [])
        vat = self.PAPER.replace("Total 1200.00 EUR", "Total HT 1200.00 EUR\nTVA 20 % 240.00 EUR\nTotal TTC 1440.00 EUR")
        for paper in (vat, vat + "TVA non applicable, art. 293 B du CGI"):
            self.assertSaid(read(paper, total_ht=1440), "Total HT lu 1 440,00 €", "TTC")
        self.assertEqual(read(vat, total_ht=1200, vat_rate=20, total_ttc=1440).notes, [])
        self.assertEqual(read(vat.replace("Total HT 1200.00 EUR\n", ""), total_ht=1200, vat_rate=20, total_ttc=1440).notes, [])
        shipping = self.PAPER.replace("Total 1200.00 EUR", "Sous-total HT 1200.00 EUR\nFrais de port 50.00 EUR\nTotal TTC 1250.00 EUR\nTVA non applicable, art. 293 B du CGI")
        self.assertEqual(read(shipping, total_ht=1250).notes, [])

    def test_a_purchase_in_dollars_is_nothing_to_check(self):
        """A subscription paid abroad is no turnover, whatever its currency."""
        doc = read("INVOICE F-1\n03/12/2026\nMonthly subscription 12.00 USD\nTotal 12.00 USD\nPaid on 2026-12-03", doc_type="expense", total_ht=12)
        self.assertEqual((doc.doc_type, doc.notes, doc.confidence), ("expense", [], 0.95))

    def test_the_currency_is_the_one_of_the_total(self):
        both = "INVOICE F-1\n03/12/2026\nClient : Atelier Fictif\nTotal 1200.00 USD\nSoit 1100.00 EUR au taux du jour"
        self.assertEqual(read(both, total_ht=1200).invoice.currency, "USD")
        self.assertEqual(read(both, total_ht=1100).invoice.currency, "EUR")
        for paper in (self.PAPER, self.PAPER.replace(" EUR", ""), self.PAPER + "Licence comprise (valeur 90.00 USD)", self.PAPER + "Reglement par virement, c.a.d. 1200.00 EUR"):
            doc = read(paper)
            self.assertEqual((doc.invoice.currency, doc.confidence), ("EUR", 0.95), paper)

    def test_two_invoices_printed_on_one_page(self):
        doc = read("FACTURE F-1\nPrestation 100.00 EUR\nTotal 100.00 EUR\nFACTURE F-2\nPrestation 200.00 EUR\nTotal 200.00 EUR", total_ht=100)
        self.assertIn("il manque peut-être une autre facture du même PDF", doc.notes[0])
        for rest in ("Facture F-0 d'acompte\n300.00 EUR", "Facture client n° 7788", "Rappel de la facture F-1\nTotal 1200.00 EUR"):
            self.assertEqual(read(self.PAPER + rest).notes, [], rest)


if __name__ == "__main__":
    unittest.main()
