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


class TwoBoxesOnePrice(unittest.TestCase):
    def boxes(self, *docs):
        res = rules.compute(list(docs), 2026, vl=False)
        return {k: round(v, 2) for k, v in res.boxes.items()}, [f for f in res.flags if not f.startswith(("Case 5HY", "Aucun document URSSAF"))]

    def pile(self, sale, work, *lines, client="Agence Lumen", day="2026-12-10"):
        me = Issuer("Tom MODELE", "Vente de meubles et réparation", "")
        docs = [Document(f"{n}.pdf", "invoice", me, invoice=Invoice(n, day, client, [InvoiceLine(l, 500.0, c)], 500.0, 0.0, 500.0, False)) for n, l, c in ((sale, "Table", "BIC_VENTES"), (work, "Pose", "BIC_SERVICES"))]
        return self.boxes(*docs, Document("r.pdf", "bank_statement", Issuer("Tom MODELE"), bank=BankStatement(2026, [BankLine("2026-01-02", "FRAIS", -3.0), *(BankLine(*l) for l in lines)])))

    def test_one_payment_on_each_side_of_new_year(self):
        paid = ("2026-12-28", "VIR AGENCE LUMEN", 500.0), ("2027-01-08", "VIR AGENCE LUMEN", 500.0)
        for sale, work, box, other in (("F-1", "F-2", "5KO", "5KP"), ("F-2", "F-1", "5KP", "5KO")):
            got, flags = self.pile(sale, work, *paid)
            self.assertEqual(got, {box: 500.0})
            hits = [f for f in flags if "F-1 et F-2" in f and "« VIR AGENCE LUMEN » du 28/12/2026" in f and f"passent en {other}" in f and "à vérifier" in f]
            self.assertEqual(len(hits), 1, flags)
        self.assertEqual(self.pile("F-1", "F-2", ("2026-12-28", "VIR AGENCE LUMEN F-1", 500.0), ("2027-01-08", "VIR AGENCE LUMEN F-2", 500.0)), ({"5KO": 500.0}, []))
        self.assertEqual(self.pile("F-1", "F-2", ("2026-12-28", "VIR AGENCE LUMEN TABLE", 500.0), ("2027-01-08", "VIR AGENCE LUMEN", 500.0)), ({"5KO": 500.0}, []))
        self.assertEqual(self.pile("F-1", "F-2", ("2026-12-20", "VIR AGENCE LUMEN", 500.0), ("2026-12-28", "VIR AGENCE LUMEN", 500.0)), ({"5KO": 500.0, "5KP": 500.0}, []))

    def test_two_invoices_of_last_year_and_one_payment_in_january(self):
        got, flags = self.pile("F-1", "F-2", ("2026-01-06", "VIR AGENCE LUMEN", 500.0), day="2025-12-20")
        self.assertEqual(sum(got.values()), 500.0)
        self.assertEqual(len([f for f in flags if "F-1 et F-2" in f and "du 06/01/2026" in f and "passent en" in f and "à vérifier" in f]), 1, flags)
        self.assertEqual(self.pile("F-1", "F-2", ("2026-01-06", "VIR AGENCE LUMEN F-2", 500.0), ("2026-12-28", "FRAIS", -3.0), day="2025-12-20"), ({"5KP": 500.0}, []))
        self.assertFalse([f for f in self.pile("F-1", "F-2", ("2026-10-06", "VIR AGENCE LUMEN", 500.0), day="2025-12-20")[1] if "passent en" in f])      # nobody pays that late

    def test_a_client_without_a_word_of_two_letters(self):
        me = Issuer("Tom MODELE", "Réparateur vélos : vente pièces + main-d'œuvre", "")
        bill = lambda n, d, c, a, credit=False: Document(f"{n}.pdf", "credit_note" if credit else "invoice", me, invoice=Invoice(n, d, c, [InvoiceLine("Pneus", a, "BIC_VENTES")], a, 0.0, a, credit))
        for client in ("Agence Lumen", "H&M", "O2", "K", "42"):
            paid = lambda a: Document("r.pdf", "bank_statement", Issuer("Tom MODELE"), bank=BankStatement(2026, [BankLine("2026-01-20", f"VIR {client.upper()}", a), BankLine("2026-01-02", "FRAIS", -3.0), BankLine("2026-12-28", "FRAIS", -3.0)]))
            for docs, want in (((bill("F-1", "2026-01-05", client, 1000.0), bill("F-2", "2026-01-09", client, 400.0), paid(1400.0)), 1400.0), ((bill("F-1", "2026-01-05", client, 1000.0), bill("AV-1", "2026-01-09", client, 200.0, True), paid(800.0)), 800.0)):
                with self.subTest(client, want=want):
                    self.assertEqual(self.boxes(*docs), ({"5KO": want}, []))


if __name__ == "__main__":
    unittest.main()


class SuppliedAndFitted(unittest.TestCase):
    """« Fourniture et pose » names goods and labour: each line of the invoices keeps its own box."""
    def boxes(self, activity, answer=None):
        me, lines = Issuer("Karim EXEMPLAIRE", activity, ""), [InvoiceLine("Fourniture chaudière", 2000.0, "BIC_VENTES"), InvoiceLine("Pose", 500.0, "BIC_SERVICES")]
        docs = [Document("F-1.pdf", "invoice", me, invoice=Invoice("F-1", "2026-03-02", "M. Paul Garnier", lines, 2500.0, 0, 2500.0, False)),
                Document("b", "bank_statement", me, bank=BankStatement(2026, [BankLine("2026-03-12", "VIR M PAUL GARNIER F-1", 2500.0)]))]
        return rules.compute(docs, 2026, activity=answer, vl=False).boxes

    def test_an_activity_that_names_both(self):
        for activity in ("Artisan plombier : fourniture et pose", "Fourniture et pose de cuisines", "Fourniture-pose de parquet", "Pose et fourniture de menuiseries", "Fournitures, installation et entretien", "Vente et pose de cuisines"):
            with self.subTest(activity):
                self.assertEqual(self.boxes(activity), {"5KO": 2000.0, "5KP": 500.0})
        self.assertEqual(self.boxes("Plomberie", "Artisan plombier : fourniture et pose"), {"5KO": 2000.0, "5KP": 500.0})

    def test_an_activity_with_one_nature_and_lines_of_two(self):
        """The lines decide (BOI-BIC-DECLA-10-10-20, § 70 and 90), and the header is a point to check: test_rules_credits."""
        for activity in ("Artisan plombier : pose et entretien", "Artisan : pose sans fourniture", "Artisan plombier : pose hors fournitures", "Vente de fournitures de bureau"):
            with self.subTest(activity):
                self.assertEqual(self.boxes(activity), {"5KO": 2000.0, "5KP": 500.0})
        self.assertEqual(self.boxes("Artisan plombier : fourniture et pose", "Prestations de services (BIC)"), {"5KP": 2500.0}, "the answer of the user wins")


class SubsetBounds(unittest.TestCase):
    def test_subset_search_gives_up_fast_on_absurd_inputs(self):
        """2026-12-10 security review: the search is O(n × target) in time and memory; above the caps it returns None at once."""
        import time
        from pipeline.rules import _subset_with_sum, MAX_SUBSET_RECEIPTS
        many = [InvoiceLine("l", 1.0, "BNC") for _ in range(MAX_SUBSET_RECEIPTS + 1)]
        t0 = time.process_time()
        self.assertIsNone(_subset_with_sum(many, 100.0))
        self.assertIsNone(_subset_with_sum(many[:3], 1e9))
        self.assertLess(time.process_time() - t0, 0.5)
        self.assertLessEqual(abs(sum(x.amount_ht for x in _subset_with_sum(many[:5], 3.0)) - 3.0), 1)   # the normal path still works
