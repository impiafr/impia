"""Seam: rules.compute(docs, year) -> Result. Run from impia/: python -m unittest discover -s pipeline -t ."""
import re
import unittest
from pipeline.schema import Document, Issuer, Invoice, InvoiceLine, BankStatement, BankLine, UrssafRecap, UrssafQuarter
from pipeline import rules

ISS = Issuer("Noé EXEMPLAIRE", "Vente de céramiques (BIC ventes)", "")


def invoice(number, date, client, amount, credit=False, category="BIC_VENTES", issuer=ISS):
    return Document(number, "credit_note" if credit else "invoice", issuer,
                    invoice=Invoice(number, date, client, [InvoiceLine("x", abs(amount), category)], abs(amount), 0, abs(amount), credit))


class NegativeYearTotal(unittest.TestCase):
    def test_refunds_bigger_than_sales_give_no_box_and_a_flag(self):
        docs = [
            invoice("C26-01", "2026-03-02", "Boutique", 100.0),
            invoice("AV26-01", "2026-03-20", "Boutique", 172.0, credit=True),
            Document("b", "bank_statement", ISS, bank=BankStatement(2026, [
                BankLine("2026-03-28", "VIR BOUTIQUE C26-01", 100.0),
                BankLine("2026-03-31", "VIR SORTANT REMBOURSEMENT AV26-01", -172.0)])),
            Document("u", "urssaf_recap", ISS, urssaf=UrssafRecap(2026, False, [UrssafQuarter("T1", "BIC_VENTES", 0.0)])),
        ]
        res = rules.compute(docs, 2026)
        self.assertEqual(res.boxes, {}, "a negative year total must not become a box the user types in")
        self.assertTrue(any("avoirs" in f and "5KO" in f for f in res.flags), res.flags)


class ManyQuarterGaps(unittest.TestCase):
    def test_three_or_more_quarter_gaps_become_one_grouped_flag(self):
        iss = Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "")
        inv = lambda n, d, a: invoice(n, d, "PME", a, category="BNC", issuer=iss)
        docs = [
            inv("K-1", "2026-01-20", 2000.0), inv("K-2", "2026-04-22", 1500.0), inv("K-3", "2026-08-10", 3000.0), inv("K-4", "2026-11-03", 1000.0),
            Document("b", "bank_statement", iss, bank=BankStatement(2026, [
                BankLine("2026-02-05", "VIR PME K-1", 2000.0), BankLine("2026-05-02", "VIR PME K-2", 1500.0),
                BankLine("2026-08-30", "VIR PME K-3", 3000.0), BankLine("2026-11-20", "VIR PME K-4", 1000.0)])),
            # URSSAF declared 1 000 € less in three quarters: three gaps, annual mismatch
            Document("u", "urssaf_recap", iss, urssaf=UrssafRecap(2026, False, [
                UrssafQuarter("T1", "BNC", 1000.0), UrssafQuarter("T2", "BNC", 500.0), UrssafQuarter("T3", "BNC", 2000.0), UrssafQuarter("T4", "BNC", 1000.0)])),
        ]
        res = rules.compute(docs, 2026)
        urssaf = [f for f in res.flags if f.startswith("URSSAF")]
        self.assertEqual(len(urssaf), 1, urssaf)
        self.assertIn("3 trimestres", urssaf[0])
        self.assertIn("T1, T2, T3", urssaf[0])
        self.assertIn("+3 000,00 €", urssaf[0])
        self.assertIn("écart", urssaf[0].lower())


class MixedActivityGaps(unittest.TestCase):
    def test_grouping_is_per_category_and_keeps_the_category_name(self):
        iss = Issuer("Tom MODELE", "Réparateur vélos: vente pièces + main-d'œuvre", "")
        inv = lambda n, d, a, c: invoice(n, d, "Client", a, category=c, issuer=iss)
        docs = [
            inv("V-1", "2026-01-10", 100.0, "BIC_VENTES"), inv("V-2", "2026-04-10", 100.0, "BIC_VENTES"), inv("V-3", "2026-07-10", 100.0, "BIC_VENTES"),
            inv("S-1", "2026-02-10", 50.0, "BIC_SERVICES"),
            Document("b", "bank_statement", iss, bank=BankStatement(2026, [
                BankLine("2026-01-15", "VIR CLIENT V-1", 100.0), BankLine("2026-04-15", "VIR CLIENT V-2", 100.0),
                BankLine("2026-07-15", "VIR CLIENT V-3", 100.0), BankLine("2026-02-15", "VIR CLIENT S-1", 50.0)])),
            # sales under-declared in T1, T2, T3 (three gaps, one category); services declared correctly
            Document("u", "urssaf_recap", iss, urssaf=UrssafRecap(2026, False, [
                UrssafQuarter("T1", "BIC_VENTES", 0.0), UrssafQuarter("T2", "BIC_VENTES", 0.0), UrssafQuarter("T3", "BIC_VENTES", 0.0),
                UrssafQuarter("T1", "BIC_SERVICES", 50.0)])),
        ]
        res = rules.compute(docs, 2026)
        urssaf = [f for f in res.flags if f.startswith("URSSAF")]
        self.assertEqual(len(urssaf), 1, urssaf)
        self.assertIn("3 trimestres", urssaf[0])
        self.assertIn("ventes", urssaf[0].lower())
        self.assertNotIn("T1, T1", urssaf[0])
        self.assertIn("+300,00 €", urssaf[0])


BNC = Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "")


def bnc_dossier():
    inv = lambda n, d, a: invoice(n, d, "PME", a, category="BNC", issuer=BNC)
    return [inv("K-1", "2026-01-20", 2000.0), inv("K-2", "2026-04-22", 1500.0),
            Document("b", "bank_statement", BNC, bank=BankStatement(2026, [
                BankLine("2026-02-05", "VIR PME K-1", 2000.0), BankLine("2026-05-02", "VIR PME K-2", 1500.0)]))]


class ActivityFromDocuments(unittest.TestCase):
    def test_no_answer_means_the_documents_decide_and_the_result_says_so(self):
        res = rules.compute(bnc_dossier(), 2026)
        self.assertEqual(res.boxes, {"5HQ": 3500.0})
        self.assertEqual((res.activity, res.activity_source), ("Consultante (BNC)", "documents"))
        self.assertFalse(any(f.startswith("Activité non précisée") for f in res.flags), res.flags)

    def test_an_answer_that_contradicts_the_documents_is_applied_and_flagged(self):
        res = rules.compute(bnc_dossier(), 2026, activity="Prestations de services (BIC prestations)")
        self.assertEqual(res.boxes, {"5KP": 3500.0}, "the user's answer wins")
        self.assertEqual(res.activity_source, "user")
        warn = [f for f in res.flags if f.startswith("Vous avez indiqué")]
        self.assertEqual(len(warn), 1, res.flags)
        self.assertIn("Consultante (BNC)", warn[0])

    def test_an_answer_that_agrees_with_the_documents_raises_no_flag(self):
        res = rules.compute(bnc_dossier(), 2026, activity="Activité libérale (BNC)")
        self.assertFalse(any(f.startswith("Vous avez indiqué") for f in res.flags), res.flags)

    def test_unknown_everywhere_gives_5kp_and_one_sentence_not_one_per_invoice(self):
        blank = Issuer("Sam EXEMPLE", "", "")
        docs = [invoice("A-1", "2026-02-01", "Client", 100.0, category="UNKNOWN", issuer=blank),
                invoice("A-2", "2026-03-01", "Client", 200.0, category="UNKNOWN", issuer=blank)]
        res = rules.compute(docs, 2026)
        self.assertEqual(res.boxes, {"5KP": 300.0})
        self.assertEqual(res.activity_source, "unknown")
        self.assertEqual(sum(1 for f in res.flags if f.startswith("Activité non précisée")), 1, res.flags)
        self.assertFalse(any("catégorie inconnue" in f for f in res.flags), res.flags)


class DocumentAccounting(unittest.TestCase):
    def test_every_file_is_listed_and_unrecognised_ones_are_flagged(self):
        docs = bnc_dossier() + [Document("devis_2026.pdf", "other", BNC), Document("ticket_fnac.pdf", "expense", BNC),
                                Document("C:/Users/x/urssaf.pdf", "urssaf_recap", BNC, urssaf=UrssafRecap(2026, False, [UrssafQuarter("T1", "BNC", 2000.0), UrssafQuarter("T2", "BNC", 1500.0)]))]
        res = rules.compute(docs, 2026)
        self.assertEqual([d["file"] for d in res.documents], ["K-1", "K-2", "b", "devis_2026.pdf", "ticket_fnac.pdf", "urssaf.pdf"])
        self.assertEqual([d["used"] for d in res.documents], [True, True, True, False, False, True])
        self.assertEqual(res.documents[0]["kind"], "Facture"); self.assertIn("2 000,00 € HT", res.documents[0]["detail"])
        self.assertEqual(res.documents[2]["detail"], "2 mouvements")
        flag = [f for f in res.flags if "non pris en compte" in f]
        self.assertEqual(len(flag), 1, res.flags)
        self.assertIn("devis_2026.pdf (non reconnu)", flag[0]); self.assertIn("ticket_fnac.pdf (achat ou dépense)", flag[0])
        self.assertEqual(res.boxes, {"5HQ": 3500.0}, "unrecognised files change nothing in the boxes")

    def test_document_notes_and_confidence_travel_to_the_result(self):
        docs = bnc_dossier()
        docs[0].notes.append("Document lu par OCR (scan ou photo) : vérifiez chaque montant avec l'original.")
        docs[0].confidence = 0.4
        res = rules.compute(docs, 2026)
        self.assertEqual(res.documents[0]["confidence"], 0.4)
        self.assertIn("OCR", res.documents[0]["notes"][0])


class Duplicates(unittest.TestCase):
    def test_the_same_invoice_twice_counts_once(self):
        docs = bnc_dossier()
        docs.append(invoice("K-1", "2026-01-20", "PME", 2000.0, category="BNC", issuer=BNC))     # the PDF and its scan
        res = rules.compute(docs, 2026)
        self.assertEqual(res.boxes, {"5HQ": 3500.0})
        self.assertTrue(any(f == "K-1 : déposée 2 fois, comptée une fois." for f in res.flags), res.flags)

    def test_two_invoices_with_the_same_number_but_different_amounts_both_count(self):
        docs = bnc_dossier()
        docs.append(invoice("K-1", "2026-01-20", "PME", 999.0, category="BNC", issuer=BNC))
        res = rules.compute(docs, 2026)
        self.assertFalse(any("déposée" in f for f in res.flags), res.flags)

    def test_overlapping_statements_count_each_movement_once(self):
        docs = bnc_dossier()
        docs.append(Document("janvier.pdf", "bank_statement", BNC, bank=BankStatement(2026, [BankLine("2026-02-05", "VIR PME K-1", 2000.0)])))
        res = rules.compute(docs, 2026)
        self.assertEqual(res.boxes, {"5HQ": 3500.0})
        self.assertTrue(any(f.startswith("1 mouvement présent dans plusieurs relevés") for f in res.flags), res.flags)

    def test_a_same_day_repeat_inside_one_statement_is_real(self):
        docs = [Document("b", "bank_statement", BNC, bank=BankStatement(2026, [
            BankLine("2026-03-03", "CB SUMUP CLIENT", 40.0), BankLine("2026-03-03", "CB SUMUP CLIENT", 40.0)]))]
        res = rules.compute(docs, 2026)
        self.assertEqual(res.boxes, {"5HQ": 80.0})
        self.assertFalse(any("plusieurs relevés" in f for f in res.flags), res.flags)


class FrenchWording(unittest.TestCase):
    def test_amounts_and_dates_in_flags_read_like_a_french_bank_statement(self):
        docs = bnc_dossier()
        docs[2].bank.lines.append(BankLine("2026-08-30", "VIR SEPA AGENCE LUMEN", 1234.5))
        res = rules.compute(docs, 2026, vl=False)
        self.assertTrue(any("Virement du 30/08/2026 « VIR SEPA AGENCE LUMEN » (1 234,50 €)" in f for f in res.flags), res.flags)
        self.assertFalse(any(re.search(r"\d\.\d{2} €", f) for f in res.flags + res.excluded), res.flags + res.excluded)

    def test_the_report_still_sorts_french_amounts(self):
        from pipeline import report
        self.assertEqual(report.biggest_amount("URSSAF T1 : 2 000,00 € déclarés vs 3 000,00 € encaissés (BNC). Écart +1 000,00 €, à vérifier."), 1000.0)
        self.assertEqual(report.biggest_amount("URSSAF : écart sur 3 trimestres (T1, T2, T3) en BNC, total -12 345,67 €. Détail : T1 -1,00 €."), 12345.67)
        self.assertEqual(report.biggest_amount("Écart +5000.00 €, à vérifier"), 5000.0)


class DoubtfulReadings(unittest.TestCase):
    """What the reader could not confirm is said where the user looks first, not only in the list of files."""

    def invoice(self, n=1, confidence=0.5, notes=("Total HT lu 120,00 €, introuvable dans le document : à vérifier sur l'original.",)):
        return Document(f"facture_{n}.pdf", "invoice", confidence=confidence, notes=list(notes),
                        invoice=Invoice(f"F-{n}", f"2026-03-{n:02d}", "Atelier Fictif", [], 120.0 + n))

    def flags(self, *docs):
        return [f for f in rules.compute(list(docs), 2026, activity="Activité libérale (BNC)", vl=False).flags if "Lecture à vérifier" in f or "autres documents" in f]

    def test_an_unconfirmed_amount_is_a_point_to_check(self):
        self.assertEqual(self.flags(self.invoice()),
                         ["Lecture à vérifier : « facture_1.pdf ». Total HT lu 120,00 €, introuvable dans le document : à vérifier sur l'original."])

    def test_a_confirmed_reading_says_nothing(self):
        self.assertEqual(self.flags(self.invoice(confidence=1.0, notes=())), [])

    def test_a_file_left_out_is_not_announced_twice(self):
        self.assertEqual(self.flags(Document("photo.pdf", "other", confidence=0.0, notes=["illisible"])), [])

    def test_a_long_list_stays_readable(self):
        found = self.flags(*[self.invoice(n) for n in range(1, 9)])
        self.assertEqual(len(found), 6)
        self.assertEqual(found[-1], "3 autres documents à vérifier : voir les remarques dans « Documents lus ».")

    def test_what_was_confirmed_follows_the_file(self):
        doc = self.invoice(confidence=1.0, notes=())
        doc.verified = ["Facture lue sans IA."]
        self.assertEqual(rules.compute([doc], 2026).documents[0]["verified"], ["Facture lue sans IA."])


if __name__ == "__main__":
    unittest.main()
