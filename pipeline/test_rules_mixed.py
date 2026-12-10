"""Seam: rules.compute(docs, year) -> Result, mixed activity (ventes + prestations).
Run from impia/: python -m unittest discover -s pipeline -t .

Case 16 of cases_v3 on the local 7B: every invoice line of a menuisier came back as BIC_VENTES, while the URSSAF
attestation said 1 200 € ventes / 3 500 € prestations for the same total. The quarterly declarations are the
user's own split of the same turnover; when a consistent re-labelling exists the boxes follow it, and say so."""
import unittest
from pipeline.schema import Document, Issuer, Invoice, InvoiceLine, BankStatement, BankLine, UrssafRecap, UrssafQuarter
from pipeline import rules

ISS = Issuer("Karim EXEMPLAIRE", "Menuisier (BIC ventes + prestations)", "")


def invoice(number, date, amount, category="BIC_VENTES"):
    return Document(number, "invoice", ISS,
                    invoice=Invoice(number, date, "Client", [InvoiceLine("x", amount, category)], amount, 0, amount, False))


def dossier(recap_quarters):
    return [
        invoice("F-101", "2026-01-20", 1200.0), invoice("F-102", "2026-04-11", 2000.0), invoice("F-103", "2026-11-02", 1500.0),
        Document("b", "bank_statement", ISS, bank=BankStatement(2026, [
            BankLine("2026-02-03", "VIR CLIENT F-101", 1200.0), BankLine("2026-05-20", "VIR CLIENT F-102", 2000.0),
            BankLine("2026-11-06", "VIR CLIENT F-103", 1500.0)])),
        Document("u", "urssaf_recap", ISS, urssaf=UrssafRecap(2026, False, recap_quarters)),
    ]


class MixedActivityUrssafSplit(unittest.TestCase):
    def test_boxes_follow_the_declared_split_when_the_total_matches_and_a_relabelling_exists(self):
        docs = dossier([UrssafQuarter("T1", "BIC_VENTES", 1200.0), UrssafQuarter("T2", "BIC_SERVICES", 2000.0), UrssafQuarter("T4", "BIC_SERVICES", 1500.0)])
        res = rules.compute(docs, 2026)
        self.assertEqual(res.boxes, {"5KO": 1200.0, "5KP": 3500.0})
        self.assertEqual(sorted(r.category for r in res.receipts), ["BIC_SERVICES", "BIC_SERVICES", "BIC_VENTES"], "the audit trail is re-labelled too")
        flag = next((f for f in res.flags if "répartition URSSAF" in f), None)
        self.assertIsNotNone(flag, res.flags)
        self.assertIn("F-102", flag)
        self.assertIn("F-103", flag)

    def test_no_consistent_relabelling_keeps_the_boxes_and_asks_to_check(self):
        # same total, but no subset of {1200, 2000, 1500} adds up to 1 000 €
        docs = dossier([UrssafQuarter("T1", "BIC_VENTES", 1000.0), UrssafQuarter("T2", "BIC_SERVICES", 3700.0)])
        res = rules.compute(docs, 2026)
        self.assertEqual(res.boxes, {"5KO": 4700.0})
        self.assertTrue(any("Activité mixte" in f and "Vérifiez la catégorie" in f for f in res.flags), res.flags)

    def test_single_activity_never_uses_this_path(self):
        # declared activity = ventes only: the recap categories are overridden, boxes stay in 5KO, no split flag
        docs = dossier([UrssafQuarter("T1", "BIC_VENTES", 1200.0), UrssafQuarter("T2", "BIC_SERVICES", 3500.0)])
        res = rules.compute(docs, 2026, activity="Vente de marchandises (BIC ventes)")
        self.assertEqual(res.boxes, {"5KO": 4700.0})
        self.assertFalse(any("Activité mixte" in f for f in res.flags), res.flags)


if __name__ == "__main__":
    unittest.main()


class SubsetBounds(unittest.TestCase):
    def test_subset_search_gives_up_fast_on_absurd_inputs(self):
        """2026-12-10 security review: the search is O(n × target) in time and memory; above the caps it returns None at once."""
        import time
        from pipeline.rules import _subset_with_sum, MAX_SUBSET_RECEIPTS
        many = [InvoiceLine("l", 1.0, "BNC") for _ in range(MAX_SUBSET_RECEIPTS + 1)]
        t0 = time.time()
        self.assertIsNone(_subset_with_sum(many, 100.0))
        self.assertIsNone(_subset_with_sum(many[:3], 1e9))
        self.assertLess(time.time() - t0, 0.5)
        self.assertLessEqual(abs(sum(x.amount_ht for x in _subset_with_sum(many[:5], 3.0)) - 3.0), 1)   # the normal path still works
