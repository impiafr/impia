"""URSSAF declarations as they are really filed: by quarter, by month, or known only as a yearly total. And the printed payment date."""
import unittest
from pipeline import rules
from pipeline.schema import BankLine, BankStatement, Document, document_from_dict


def urssaf(*periods, year=2026):
    return document_from_dict({"doc_type": "urssaf_recap", "urssaf": {"year": year, "versement_liberatoire": False,
                               "quarters": [{"quarter": p, "category": "BNC", "amount": a} for p, a in periods]}}, "urssaf.pdf")


def statement(*lines):
    return Document("releve.pdf", "bank_statement", bank=BankStatement(2026, [BankLine(d, f"VIR SEPA CLIENT {i}", a) for i, (d, a) in enumerate(lines)]))


def flags(*docs):
    return [f for f in rules.compute(list(docs), 2026, activity="Activité libérale (BNC)", vl=False).flags if f.startswith("URSSAF")]


YEAR = (("2026-01-10", 100.0), ("2026-02-10", 200.0), ("2026-03-10", 300.0), ("2026-05-10", 400.0))


class Periods(unittest.TestCase):
    def test_months_add_up_to_their_quarter(self):
        self.assertEqual(flags(statement(*YEAR), urssaf(("M1", 100), ("M2", 200), ("M3", 300), ("M5", 400))), [])

    def test_one_document_per_month(self):
        docs = [urssaf((m, a)) for m, a in (("M1", 100), ("M2", 200), ("M3", 300), ("M5", 400))]
        self.assertEqual(flags(statement(*YEAR), *docs), [])

    def test_a_wrong_month_shows_as_a_gap_on_its_quarter(self):
        found = flags(statement(*YEAR), urssaf(("M1", 100), ("M2", 200), ("M3", 250), ("M5", 400)))
        self.assertEqual(len(found), 1)
        self.assertIn("URSSAF T1 : 550,00 € déclarés vs 600,00 € encaissés", found[0])

    def test_the_same_month_twice_with_two_amounts(self):
        found = flags(statement(*YEAR), urssaf(("M1", 100), ("M2", 200), ("M3", 300), ("M5", 400)), urssaf(("M2", 250)))
        self.assertIn("URSSAF février (BNC) : deux montants différents", found[0])

    def test_a_yearly_total_alone_is_compared_with_the_year(self):
        self.assertEqual(flags(statement(*YEAR), urssaf(("AN", 1000))), [])
        found = flags(statement(*YEAR), urssaf(("AN", 1200)))
        self.assertEqual(len(found), 1)
        self.assertIn("1 200,00 € déclarés", found[0])
        self.assertIn("Écart -200,00 €", found[0])

    def test_a_yearly_total_that_confirms_the_quarters_says_nothing(self):
        self.assertEqual(flags(statement(*YEAR), urssaf(("T1", 600), ("T2", 400)), urssaf(("AN", 1000))), [])

    def test_a_yearly_total_that_contradicts_the_quarters(self):
        found = flags(statement(*YEAR), urssaf(("T1", 600)), urssaf(("AN", 1000)))
        self.assertEqual(len(found), 1)
        self.assertIn("1 000,00 € pour l'année sur votre attestation, 600,00 € en additionnant", found[0])

    def test_the_reader_may_name_the_periods_in_several_ways(self):
        for name, period in (("2026-03", "M3"), ("MARS", "M3"), ("M03", "M3"), ("t2", "T2"), ("annuel", "AN"), ("2026", "AN")):
            self.assertEqual([q.quarter for q in urssaf((name, 1)).urssaf.quarters], [period], name)
        self.assertEqual(urssaf(("S1", 1)).urssaf.quarters, [])


class PaidDate(unittest.TestCase):
    def invoice(self, **over):
        inv = {"number": "F-61", "date": "2026-12-18", "client": "Studio Pavot", "total_ht": 1800, "lines": [], **over}
        return document_from_dict({"doc_type": "invoice", "invoice": inv}, "f.pdf")

    def test_an_invoice_paid_in_january_is_not_turnover_of_the_year_before(self):
        res = rules.compute([self.invoice(paid_date="2027-01-08")], 2026, activity="Activité libérale (BNC)", vl=False)
        self.assertEqual(res.boxes, {})
        self.assertIn("encaissée le 08/01/2027, hors 2026", res.excluded[0])

    def test_a_printed_payment_date_is_not_an_assumption(self):
        res = rules.compute([self.invoice(paid_date="2026-12-20")], 2026, activity="Activité libérale (BNC)", vl=False)
        self.assertEqual(res.boxes, {"5HQ": 1800.0})
        self.assertEqual((res.receipts[0].date, res.receipts[0].inferred_date), ("2026-12-20", False))
        self.assertFalse([f for f in res.flags if "supposé à la date de facture" in f])

    def test_without_it_the_invoice_date_is_assumed_and_said(self):
        res = rules.compute([self.invoice()], 2026, activity="Activité libérale (BNC)", vl=False)
        self.assertTrue([f for f in res.flags if "supposé à la date de facture" in f])


if __name__ == "__main__":
    unittest.main()
