"""Seams: rules.compute(...).comparison, the figures of the URSSAF check put in a table, and its section in report.render."""
import re
import unittest
from pipeline import report, rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, document_from_dict
from pipeline.test_report import seen


def urssaf(*periods, year=2026):
    return document_from_dict({"doc_type": "urssaf_recap", "urssaf": {"year": year, "versement_liberatoire": False,
                               "quarters": [{"quarter": p[0], "category": p[2] if len(p) > 2 else "BNC", "amount": p[1]} for p in periods]}}, "urssaf.pdf")


def statement(*lines):
    return Document("releve.pdf", "bank_statement", bank=BankStatement(2026, [BankLine(d, f"VIR SEPA CLIENT {i}", a) for i, (d, a) in enumerate(lines)]))


def invoice(number, day, amount, category="BNC"):
    return Document(f"facture_{number}.pdf", "invoice", invoice=Invoice(number=number, date=day, client="Studio Pavot", total_ht=amount, lines=[InvoiceLine("Mission", amount, category)]))


def compute(*docs, activity="Activité libérale (BNC)"):
    return rules.compute(list(docs), 2026, activity=activity, vl=False)


def rows(res):
    return {r["period"]: (r["declared"], r["cashed"], r["gap"], r["flagged"]) for r in res.comparison["rows"]}


def section(res):
    html = report.render(res.to_dict(), generated="14/01/2027").split("<h2>Déclaré à l'URSSAF et encaissé</h2>")[1].split("<h2>")[0]
    return seen("</head>" + html)


FOUR = (("2026-01-10", 2000.0), ("2026-05-10", 1500.0), ("2026-08-30", 3000.0), ("2026-11-10", 1000.0))


class Figures(unittest.TestCase):
    def test_one_row_per_quarter_with_the_gap_of_the_check(self):
        res = compute(statement(*FOUR), urssaf(("T1", 2000), ("T2", 1500), ("T3", 2000), ("T4", 1000)))
        self.assertEqual(rows(res), {"T1": (2000, 2000, 0, False), "T2": (1500, 1500, 0, False), "T3": (2000, 3000, 1000, True), "T4": (1000, 1000, 0, False)})
        self.assertTrue([f for f in res.flags if "URSSAF T3 : 2 000,00 € déclarés vs 3 000,00 € encaissés" in f])
        text = section(res)
        self.assertRegex(text, r"T3 2 000,00 € 3 000,00 € \+1 000,00 €")
        self.assertRegex(text, r"Total 6 500,00 € 7 500,00 € \+1 000,00 €")

    def test_the_row_with_a_gap_names_the_invoice_and_the_bank_line_and_explains_nothing(self):
        res = compute(invoice("K-3", "2026-08-10", 3000.0), statement(("2026-08-30", 3000.0)), urssaf(("T1", 0), ("T2", 0), ("T3", 2000), ("T4", 0)))
        text = section(res)
        for words in ("facture_K-3.pdf", "Facture n° K-3 · 10/08/2026 · 3 000,00 € HT", "releve.pdf", "30/08/2026 · VIR SEPA CLIENT 0 · 3 000,00 €", "Impia ne sait pas d'où vient l'écart"):
            self.assertIn(words, text)
        quiet = [r for r in res.comparison["rows"] if not r["flagged"]]
        self.assertTrue(quiet and not any(r["proof"] for r in quiet))

    def test_a_period_that_is_not_in_the_dossier_has_no_gap(self):
        res = compute(statement(*FOUR), urssaf(("T1", 2000), ("T2", 1500), ("T3", 2000)))
        self.assertEqual(rows(res)["T4"], (None, 1000, None, False))
        text = section(res)
        self.assertRegex(text, "T4 absent 1 000,00 € non comparé")
        self.assertRegex(text, r"Total comparé 5 500,00 € 6 500,00 € \+1 000,00 €")

    def test_a_missing_period_without_a_receipt_is_said(self):
        res = compute(statement(*FOUR[:3]), urssaf(("T1", 2000), ("T2", 1500), ("T3", 2000)))
        self.assertNotIn("T4", rows(res))
        self.assertIn("Absent de vos documents URSSAF, sans encaissement lu : T4.", section(res))

    def test_the_last_quarter_printed_at_zero_is_not_a_gap(self):
        res = compute(statement(*FOUR), urssaf(("T1", 2000), ("T2", 1500), ("T3", 3000), ("T4", 0)))
        self.assertEqual(rows(res)["T4"], (0, 1000, None, False))
        self.assertIn("31 janvier 2027", section(res))

    def test_months_are_added_up_and_a_missing_month_is_said(self):
        res = compute(statement(("2026-01-10", 100.0), ("2026-02-10", 200.0), ("2026-03-10", 300.0), ("2026-05-10", 400.0)),
                      urssaf(("M1", 100), ("M2", 150), ("M5", 400)))
        self.assertEqual(rows(res)["T1"], (250, 300, 50, True))
        text = section(res)
        self.assertIn("déclarations mensuelles", text)
        self.assertIn("mars : déclaration absente, 300,00 € encaissés non comparés", text)

    def test_a_quarter_whose_months_are_missing_never_reads_as_no_gap(self):
        res = compute(statement(("2026-01-10", 100.0), ("2026-10-10", 900.0)), urssaf(("M1", 100), ("M12", 0)))
        self.assertEqual(rows(res)["T4"], (0, 900, None, False))
        self.assertIn("octobre : déclaration absente, 900,00 € encaissés non comparés", section(res))

    def test_a_month_declared_without_a_receipt_stays_a_gap_when_the_next_one_is_missing(self):
        res = compute(statement(("2026-02-10", 300.0)), urssaf(("M1", 500)))
        self.assertEqual(rows(res)["T1"], (500, 0, -500, True))
        self.assertIn("février : déclaration absente", section(res))

    def test_a_yearly_total_is_one_row(self):
        res = compute(statement(*FOUR), urssaf(("AN", 6500)))
        self.assertEqual(rows(res), {"Année 2026": (6500, 7500, 1000, True)})
        self.assertIn("total annuel", section(res))

    def test_without_a_statement_only_the_year_is_compared(self):
        res = compute(invoice("K-3", "2026-08-10", 3000.0), urssaf(("T1", 0), ("T2", 0), ("T3", 2000), ("T4", 0)))
        self.assertEqual(rows(res), {"Année 2026": (2000, 3000, 1000, True)})
        self.assertIn("date d'encaissement est supposée", section(res))

    def test_several_activities_have_their_own_rows_and_totals(self):
        docs = [invoice("V-1", "2026-02-01", 500.0, "BIC_VENTES"), invoice("S-1", "2026-02-02", 900.0, "BIC_SERVICES"),
                Document("releve.pdf", "bank_statement", bank=BankStatement(2026, [BankLine("2026-02-10", "VIR STUDIO PAVOT V-1", 500.0), BankLine("2026-02-11", "VIR STUDIO PAVOT S-1", 900.0)])),
                urssaf(("T1", 500, "BIC_VENTES"), ("T1", 400, "BIC_SERVICES"), ("T2", 0, "BIC_VENTES"), ("T3", 0, "BIC_VENTES"), ("T4", 0, "BIC_VENTES"))]
        res = compute(*docs, activity="mixte")
        by = {(r["category"], r["period"]): (r["declared"], r["cashed"], r["gap"], r["flagged"]) for r in res.comparison["rows"]}
        self.assertEqual(by[("BIC_VENTES", "T1")], (500, 500, 0, False))
        self.assertEqual(by[("BIC_SERVICES", "T1")], (400, 900, 500, True))
        self.assertRegex(section(res), "Prestations BIC .*Ventes ")

    def test_the_year_adds_up_but_not_the_quarters(self):
        res = compute(statement(*FOUR), urssaf(("T1", 1500), ("T2", 2000), ("T3", 3000), ("T4", 1000)))
        self.assertFalse(any(r["flagged"] for r in res.comparison["rows"]))
        self.assertIn("Le total de l'année correspond", section(res))

    def test_nothing_to_compare_is_said_in_words(self):
        for docs, words in (([statement(*FOUR)], "Aucun document URSSAF de 2026"), ([statement(*FOUR), urssaf()], "aucun montant lisible"),
                            ([urssaf(("T1", 100))], "Aucun relevé ni facture")):
            res = compute(*docs)
            self.assertEqual(res.comparison["rows"], [])
            self.assertIn(words, section(res))
            self.assertNotIn("<table", report.render(res.to_dict()).split("Déclaré à l'URSSAF et encaissé")[1].split("<h2>")[0])

    def test_zero_declared_is_shown_as_zero(self):
        res = compute(statement(("2026-02-10", 700.0)), urssaf(("T1", 0), ("T2", 0), ("T3", 0), ("T4", 0)))
        self.assertEqual(rows(res)["T1"], (0, 700, 700, True))


class Page(unittest.TestCase):
    def test_no_inline_style_which_the_page_policy_blocks(self):
        res = compute(statement(*FOUR), urssaf(("T1", 2000), ("T2", 1500), ("T3", 2000), ("T4", 1000)))
        self.assertNotRegex(report.render(res.to_dict()).split("</head>")[1], r"\sstyle=")

    def test_a_label_is_escaped(self):
        bank = Document("r<b>.pdf", "bank_statement", bank=BankStatement(2026, [BankLine("2026-08-30", "VIR <script>x</script>", 3000.0)]))
        self.assertNotIn("<script>", report.render(compute(bank, urssaf(("T1", 0), ("T2", 0), ("T3", 2000), ("T4", 0))).to_dict()))

    def test_a_long_quarter_sends_to_the_full_list(self):
        res = compute(statement(*[("2026-08-%02d" % d, 100.0 + d) for d in range(1, 21)]), urssaf(("T1", 0), ("T2", 0), ("T3", 100), ("T4", 0)))
        self.assertRegex(section(res), "et 12 autres encaissements, dans « D'où viennent les montants »")


if __name__ == "__main__":
    unittest.main()
