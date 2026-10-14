"""Seam: rules.compute(docs, year) -> Result. Run from impia/: python -m unittest discover -s pipeline -t ."""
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
        self.assertIn("+3000.00", urssaf[0])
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
        self.assertIn("+300.00", urssaf[0])


if __name__ == "__main__":
    unittest.main()
