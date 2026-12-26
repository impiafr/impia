"""Traps of real dossiers: grouped transfers, several URSSAF documents, unreadable dates, outgoing « VIR » lines,
discount lines. Seam: rules.compute, schema.document_from_dict, extract_mistral._fix_bank_signs."""
import unittest
from pipeline.schema import Document, Issuer, Invoice, InvoiceLine, BankStatement, BankLine, UrssafRecap, UrssafQuarter, document_from_dict
from pipeline import rules, extract_mistral
from pipeline.dates import is_iso_day, parse_date

ISS = Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "")


def inv(number, date, client, amount, lines=None, ttc=None, credit=False):
    lines = lines or [InvoiceLine("x", amount, "BNC")]
    return Document(number, "credit_note" if credit else "invoice", ISS,
                    invoice=Invoice(number, date, client, lines, sum(l.amount_ht for l in lines), 0, ttc, credit))


def bank(*lines, file="releve.pdf"):
    return Document(file, "bank_statement", ISS, bank=BankStatement(2026, [BankLine(*l) for l in lines]))


def urssaf(quarters, year=2026, vl=False, file="urssaf.pdf"):
    return Document(file, "urssaf_recap", ISS, urssaf=UrssafRecap(year, vl, [UrssafQuarter(q, "BNC", a) for q, a in quarters]))


class GroupedTransfer(unittest.TestCase):
    def test_one_transfer_naming_two_invoices_pays_each_its_own_amount(self):
        docs = [inv("F-1", "2026-03-01", "Agence Lumen", 100.0), inv("F-2", "2026-03-10", "Agence Lumen", 200.0),
                bank(("2026-03-20", "VIR AGENCE LUMEN F-1 F-2", 300.0))]
        res = rules.compute(docs, 2026, vl=False)
        self.assertEqual(res.boxes, {"5HQ": 300.0})
        self.assertEqual(sorted(round(r.amount_ht, 2) for r in res.receipts), [100.0, 200.0])
        told = [f for f in res.info if "règle 2 factures" in f]
        self.assertEqual(len(told), 1, res.info)
        self.assertIn("réparti par facture", told[0])
        self.assertFalse(any("Montant encaissé retenu" in f for f in res.flags), res.flags)

    def test_a_fee_shaved_grouped_transfer_is_split_pro_rata_and_said(self):
        docs = [inv("F-1", "2026-03-01", "Agence Lumen", 100.0), inv("F-2", "2026-03-10", "Agence Lumen", 200.0),
                bank(("2026-03-20", "VIR AGENCE LUMEN F-1 F-2", 270.0))]
        res = rules.compute(docs, 2026, vl=False)
        self.assertEqual(res.boxes, {"5HQ": 270.0}, "never more than the bank received")
        self.assertTrue(any("au prorata" in f for f in res.flags), res.flags)

    def test_two_identical_invoices_are_not_both_paid_by_one_transfer_found_by_amount(self):
        docs = [inv("1", "2026-03-01", "Agence Lumen", 100.0), inv("2", "2026-03-10", "Agence Lumen", 100.0),
                bank(("2026-03-20", "VIR SEPA AGENCE LUMEN", 100.0))]
        res = rules.compute(docs, 2026, vl=False)
        self.assertEqual(res.boxes, {"5HQ": 100.0})
        self.assertTrue(any(e.startswith("2 (") and "aucun encaissement trouvé" in e for e in res.excluded), res.excluded)


class SeveralUrssafDocuments(unittest.TestCase):
    RECEIPTS = [inv("K-1", "2026-01-20", "PME", 1000.0), inv("K-2", "2026-04-22", "PME", 2000.0),
                bank(("2026-02-05", "VIR PME K-1", 1000.0), ("2026-05-02", "VIR PME K-2", 2000.0))]

    def test_four_quarterly_documents_equal_one_annual_one(self):
        quarterly = [urssaf([("T1", 1000.0)], file="T1.pdf"), urssaf([("T2", 2000.0)], file="T2.pdf"),
                     urssaf([("T3", 0.0)], file="T3.pdf"), urssaf([("T4", 0.0)], file="T4.pdf")]
        annual = [urssaf([("T1", 1000.0), ("T2", 2000.0), ("T3", 0.0), ("T4", 0.0)])]
        gaps = lambda docs: [f for f in rules.compute(docs, 2026).flags if f.startswith("URSSAF") and "écart" in f.lower()]
        self.assertEqual(gaps(self.RECEIPTS + quarterly), [])
        self.assertEqual(gaps(self.RECEIPTS + annual), [])

    def test_attestation_next_to_the_historique_does_not_double_and_a_conflict_is_named(self):
        docs = self.RECEIPTS + [urssaf([("T1", 1000.0), ("T2", 2000.0)], file="historique.pdf"),
                                urssaf([("T1", 1000.0), ("T2", 1500.0)], file="attestation.pdf")]
        res = rules.compute(docs, 2026)
        conflict = [f for f in res.flags if "deux montants différents" in f]
        self.assertEqual(len(conflict), 1, res.flags)
        self.assertIn("T2", conflict[0]); self.assertIn("2 000,00 €", conflict[0]); self.assertIn("1 500,00 €", conflict[0])
        self.assertFalse(any("Écart" in f for f in res.flags), "the first amount (2 000) is kept and matches the receipts")

    def test_a_recap_whose_year_was_not_read_is_still_compared_and_said(self):
        res = rules.compute(self.RECEIPTS + [urssaf([("T1", 1000.0), ("T2", 500.0)], year=0, vl=True)], 2026)
        self.assertTrue(any("supposée 2026" in f for f in res.flags), res.flags)
        self.assertTrue(any(f.startswith("URSSAF T2") and "+1 500,00 €" in f for f in res.flags), res.flags)
        self.assertTrue(res.versement_liberatoire, "VL read on the document is kept")


class Dates(unittest.TestCase):
    def test_the_schema_normalises_every_common_format(self):
        d = document_from_dict({"doc_type": "invoice", "issuer": {}, "invoice": {"number": "A", "date": "15/03/2026", "client": "C", "lines": [], "total_ht": 1},
                                "bank": {"year": 2026, "lines": [{"date": "15 mars 2026", "label": "x", "amount": 1}, {"date": "2026-03-15T10:00:00", "label": "y", "amount": 1},
                                                                  {"date": "2026-3-5", "label": "z", "amount": 1}, {"date": "mi-mars", "label": "w", "amount": 1}]}})
        self.assertEqual(d.invoice.date, "2026-03-15")
        self.assertEqual([l.date for l in d.bank.lines], ["2026-03-15", "2026-03-15", "2026-03-05", "mi-mars"])
        self.assertIsNone(parse_date("31/02/2026"))

    def test_an_unreadable_invoice_date_without_statement_is_counted_and_flagged_not_dropped(self):
        res = rules.compute([inv("F-7", "mi-mars", "PME", 500.0)], 2026)
        self.assertEqual(res.boxes, {"5HQ": 500.0})
        self.assertTrue(any(f.startswith("F-7 : date « mi-mars » non reconnue") for f in res.flags), res.flags)
        self.assertTrue(res.receipts[0].inferred_date)

    def test_an_unreadable_bank_date_is_dropped_with_one_sentence_and_no_crash(self):
        docs = [inv("F-1", "2026-03-01", "PME", 100.0), bank(("2026-03-20", "VIR PME F-1", 100.0), ("date ?", "VIR PME AUTRE", 50.0)),
                urssaf([("T1", 100.0)])]
        res = rules.compute(docs, 2026)
        self.assertEqual(res.boxes, {"5HQ": 100.0})
        self.assertTrue(any(f.startswith("1 mouvement bancaire à date illisible") for f in res.flags), res.flags)

    def test_a_day_that_no_calendar_has_is_unreadable_like_any_other(self):
        """« 13/01 » read as the 1st of month 13: the line is not dated, whatever else is in the pile."""
        self.assertEqual([is_iso_day(d) for d in ("2026-01-13", "2028-02-29", "2026-13-01", "2026-02-30", "2026-00-10", "0000-00-00", "2026-01-13\n", "", None)], [True, True] + [False] * 7)
        for day in ("2026-13-01", "2026-02-30", "2026-00-10"):
            with self.subTest(day):
                res = rules.compute([inv("F-1", "2026-03-01", "PME", 100.0), bank(("2026-03-20", "VIR PME F-1", 100.0), (day, "VIR PME AUTRE", 50.0)),
                                     urssaf([("M3", 100.0), ("T2", 0.0)], vl=True)], 2026)
                self.assertEqual(sum(res.boxes.values()), 100.0)
                self.assertTrue(any(f.startswith("1 mouvement bancaire à date illisible") for f in res.flags), res.flags)
        res = rules.compute([inv("F-7", "2026-13-01", "PME", 500.0)], 2026)
        self.assertEqual(res.boxes, {"5HQ": 500.0})
        self.assertTrue(any(f.startswith("F-7 : date « 2026-13-01 » non reconnue") for f in res.flags), res.flags)

    def test_quarter_is_tolerant(self):
        self.assertEqual(rules.quarter("2026-08-30"), "T3")
        self.assertIsNone(rules.quarter("mi-mars"))
        self.assertIsNone(rules.quarter(""))


class BankSigns(unittest.TestCase):
    def fixed(self, label, amount):
        d = Document("r", "bank_statement", ISS, bank=BankStatement(2026, [BankLine("2026-03-03", label, amount)]))
        extract_mistral._fix_bank_signs(d)
        return d.bank.lines[0].amount

    def test_a_bare_vir_is_never_forced_to_credit(self):
        self.assertEqual(self.fixed("VIR SEPA URSSAF", -612.40), -612.40)
        self.assertEqual(self.fixed("VIREMENT LOYER JANVIER", -800.0), -800.0)
        self.assertEqual(self.fixed("VIR SEPA FOURNISSEUR DUPONT", -120.0), -120.0)

    def test_unambiguous_credit_words_still_win(self):
        self.assertEqual(self.fixed("VIR SEPA RECU /DE AGENCE LUMEN", -100.0), 100.0)
        self.assertEqual(self.fixed("VIR INST RECU CLIENT", -100.0), 100.0)
        self.assertEqual(self.fixed("VIREMENT EN VOTRE FAVEUR DE PME", -100.0), 100.0)
        self.assertEqual(self.fixed("REMISE CHEQUE", -100.0), 100.0)
        self.assertEqual(self.fixed("PRLV SEPA URSSAF", 300.0), -300.0)

    def test_an_urssaf_credit_is_a_refund_not_turnover(self):
        res = rules.compute([inv("F-1", "2026-03-01", "PME", 100.0), bank(("2026-03-20", "VIR PME F-1", 100.0), ("2026-04-02", "VIR SEPA URSSAF REMBOURSEMENT", 212.0))], 2026)
        self.assertEqual(res.boxes, {"5HQ": 100.0})
        self.assertTrue(any("URSSAF REMBOURSEMENT" in e and "organisme" in e for e in res.excluded), res.excluded)


class DiscountLines(unittest.TestCase):
    def test_a_negative_remise_line_subtracts(self):
        lines = [InvoiceLine("Prestation", 1000.0, "BNC"), InvoiceLine("Remise", -100.0, "BNC")]
        res = rules.compute([inv("F-1", "2026-03-01", "PME", 900.0, lines=lines)], 2026)
        self.assertEqual(res.boxes, {"5HQ": 900.0})
        self.assertEqual(len(res.receipts), 1, "one receipt per invoice and category, not one per line")

    def test_a_credit_note_counts_negative_whatever_sign_the_reader_gave(self):
        docs = [inv("F-1", "2026-03-01", "PME", 1000.0), inv("AV-1", "2026-03-15", "PME", 200.0, credit=True)]
        self.assertEqual(rules.compute(docs, 2026).boxes, {"5HQ": 800.0})
        docs = [inv("F-1", "2026-03-01", "PME", 1000.0), inv("AV-1", "2026-03-15", "PME", -200.0, lines=[InvoiceLine("avoir", -200.0, "BNC")], credit=True)]
        self.assertEqual(rules.compute(docs, 2026).boxes, {"5HQ": 800.0})

    def test_a_discounted_invoice_matched_by_number_keeps_the_cashed_amount(self):
        lines = [InvoiceLine("Prestation", 1000.0, "BNC"), InvoiceLine("Remise", -100.0, "BNC")]
        res = rules.compute([inv("F-1", "2026-03-01", "PME", 900.0, lines=lines), bank(("2026-03-20", "VIR PME F-1", 900.0))], 2026)
        self.assertEqual(res.boxes, {"5HQ": 900.0})
        self.assertFalse(any("Montant encaissé retenu" in f for f in res.flags), res.flags)


if __name__ == "__main__":
    unittest.main()


class PlatformPayouts(unittest.TestCase):
    """Stripe, PayPal, Malt… pay out net of their commission; the turnover to declare is the gross amount
    (URSSAF, « Déterminer mon chiffre d'affaires » : la commission de plateforme n'est pas déductible)."""

    def test_a_payout_naming_the_invoice_keeps_the_invoiced_amount_and_says_why(self):
        docs = [inv("F-7", "2026-03-01", "Studio Nord", 1000.0),
                bank(("2026-03-08", "VIR STRIPE PAYOUT F-7", 984.75))]
        res = rules.compute(docs, 2026, vl=False)
        self.assertEqual(res.boxes, {"5HQ": 1000.0})
        told = [f for f in res.info if "F-7" in f and "commission" in f]
        self.assertEqual(len(told), 1, res.info)
        self.assertIn("15,25 €", told[0])
        self.assertFalse(any("Montant encaissé retenu" in f for f in res.flags), res.flags)

    def test_a_malt_payout_at_ten_percent_is_still_a_commission(self):
        docs = [inv("M-3", "2026-05-02", "Client via Malt", 2000.0), bank(("2026-06-01", "VIR SEPA MALT M-3", 1800.0))]
        self.assertEqual(rules.compute(docs, 2026, vl=False).boxes, {"5HQ": 2000.0})

    def test_a_platform_payout_far_below_the_invoice_is_a_partial_payment_not_a_commission(self):
        docs = [inv("F-8", "2026-03-01", "Studio Nord", 1000.0), bank(("2026-03-08", "STRIPE F-8", 500.0))]
        res = rules.compute(docs, 2026, vl=False)
        self.assertEqual(res.boxes, {"5HQ": 500.0})
        self.assertTrue(any("Montant encaissé retenu" in f for f in res.flags), res.flags)

    def test_an_ordinary_transfer_short_of_the_invoice_is_not_treated_as_a_commission(self):
        docs = [inv("F-9", "2026-03-01", "Studio Nord", 1000.0), bank(("2026-03-08", "VIR STUDIO NORD F-9", 985.0))]
        self.assertEqual(rules.compute(docs, 2026, vl=False).boxes, {"5HQ": 985.0})

    def test_vat_is_removed_before_the_commission_is_measured(self):
        d = inv("F-10", "2026-03-01", "Studio Nord", 1000.0, ttc=1200.0)
        d.invoice.vat_rate = 20.0
        res = rules.compute([d, bank(("2026-03-08", "PAYPAL F-10", 1164.85))], 2026, vl=False)
        self.assertEqual(res.boxes, {"5HQ": 1000.0})

    def test_a_payout_without_a_number_is_paired_only_when_one_invoice_and_one_payout_fit(self):
        docs = [inv("F-11", "2026-03-01", "Studio Nord", 1000.0), bank(("2026-03-08", "STRIPE PAYMENTS UK", 985.0))]
        res = rules.compute(docs, 2026, vl=False)
        self.assertEqual(res.boxes, {"5HQ": 1000.0})
        self.assertTrue(any("F-11" in f and "à confirmer" in f.lower() for f in res.flags), res.flags)
        self.assertFalse(res.excluded, res.excluded)

    def test_two_invoices_that_could_fit_one_payout_are_not_guessed(self):
        docs = [inv("F-12", "2026-03-01", "Studio Nord", 1000.0), inv("F-13", "2026-03-02", "Atelier Sud", 1010.0),
                bank(("2026-03-08", "STRIPE PAYMENTS UK", 985.0))]
        res = rules.compute(docs, 2026, vl=False)
        self.assertEqual(res.boxes, {"5HQ": 985.0}, "the payout counts as cashed, no invoice is attached to it")
        self.assertEqual(len([f for f in res.flags if "net de commission" in f]), 1, res.flags)

    def test_payouts_without_invoices_are_counted_and_told_once_that_they_are_net(self):
        docs = [bank(("2026-02-03", "STRIPE", 480.0), ("2026-03-03", "PAYPAL EUROPE", 290.0), ("2026-03-09", "VIR DUPONT SARL", 100.0))]
        res = rules.compute(docs, 2026, activity="Consultante (BNC)", vl=False)
        self.assertEqual(res.boxes, {"5HQ": 870.0})
        told = [f for f in res.flags if "net de commission" in f]
        self.assertEqual(len(told), 1, res.flags)
        self.assertIn("2 versements", told[0])
        self.assertIn("770,00 €", told[0])

    def test_a_platform_refund_stays_out(self):
        docs = [bank(("2026-02-03", "PAYPAL REMBOURSEMENT ACHAT", 40.0))]
        self.assertEqual(rules.compute(docs, 2026, activity="Consultante (BNC)", vl=False).boxes, {})


class ShortNumericInvoiceNumbers(unittest.TestCase):
    """An invoice numbered « 12 » must not be paid by any label that happens to contain 12."""

    def test_a_day_or_a_street_number_in_the_label_is_not_the_invoice(self):
        docs = [inv("12", "2026-03-01", "Agence Lumen", 300.0),
                bank(("2026-03-12", "CB 12/03 BOULANGERIE", 8.0), ("2026-04-02", "VIR M MARTIN 12 RUE DES LILAS", 450.0))]
        res = rules.compute(docs, 2026, vl=False)
        self.assertTrue(any(e.startswith("12 (") and "aucun encaissement trouvé" in e for e in res.excluded), res.excluded)
        self.assertFalse(any(r.source.startswith("facture 12") for r in res.receipts), [r.source for r in res.receipts])

    def test_the_number_after_an_invoice_word_matches(self):
        for label in ("VIR LUMEN FACTURE 12", "VIR LUMEN FACT. 12", "VIR LUMEN FAC N°12", "VIR LUMEN REF 12", "VIR LUMEN F12"):
            docs = [inv("12", "2026-03-01", "Agence Lumen", 300.0), bank(("2026-03-20", label, 280.0))]
            res = rules.compute(docs, 2026, vl=False)
            self.assertEqual(res.boxes, {"5HQ": 280.0}, label)
            self.assertTrue(any(r.source.startswith("facture 12") for r in res.receipts), label)

    def test_the_bare_number_matches_when_the_amount_is_the_invoice_amount(self):
        docs = [inv("12", "2026-03-01", "Agence Lumen", 300.0), bank(("2026-03-20", "VIR SEPA 12", 300.0))]
        res = rules.compute(docs, 2026, vl=False)
        self.assertTrue(any(r.source.startswith("facture 12") for r in res.receipts))

    def test_long_numeric_numbers_keep_matching_bare(self):
        docs = [inv("2026014", "2026-03-01", "Agence Lumen", 300.0), bank(("2026-03-20", "VIR LUMEN 2026014", 250.0))]
        self.assertEqual(rules.compute(docs, 2026, vl=False).boxes, {"5HQ": 250.0})
