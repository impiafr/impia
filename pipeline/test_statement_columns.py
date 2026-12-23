"""Débit / Crédit columns of a statement PDF: from the page to the signed movement."""
import json, sys, unittest
from datetime import date
from pathlib import Path
from unittest import mock

from pipeline import extract_mistral, rules
from pipeline.schema import BankLine
from pipeline.statement_columns import StatementReader, fix_directions, sides

ROOT = Path(__file__).resolve().parents[1]
V5 = ROOT / "testset" / "cases_v5"


def read(layout: str, period=None) -> str | None:
    r = StatementReader()
    r.period = period or (None, None)
    return r.rewrite(layout)


def rows(layout: str, period=None):
    return sides(read(layout, period))


class Columns(unittest.TestCase):
    def test_side_comes_from_the_column_in_either_order(self):
        self.assertEqual(rows("Date        Libellé                  Débit       Crédit\n"
                              "05/01/2026  VIR SEPA PAUL EXEMPLE    350,00\n"
                              "06/01/2026  VIR SEPA COOP SUD                    900,00\n"),
                         [("2026-01-05", 350.0, "débit"), ("2026-01-06", 900.0, "crédit")])
        self.assertEqual(rows("Date        Libellé                 Crédit        Débit\n"
                              "05/01/2026  VIR SEPA PAUL EXEMPLE                 350,00\n"
                              "06/01/2026  VIR SEPA COOP SUD       900,00\n"),
                         [("2026-01-05", 350.0, "débit"), ("2026-01-06", 900.0, "crédit")])

    def test_amounts_right_aligned_far_from_left_aligned_headers(self):
        # nearest header would be wrong for the debit; the left-to-right order of the two columns is right
        self.assertEqual(rows("Date        Libellé       Débit               Crédit\n"
                              "05/01/2026  LOYER                     350,00\n"
                              "06/01/2026  COOP SUD                                      900,00\n"),
                         [("2026-01-05", 350.0, "débit"), ("2026-01-06", 900.0, "crédit")])

    def test_a_single_column_away_from_both_headers_is_not_guessed(self):
        text = read("Date        Libellé       Débit               Crédit\n"
                    "05/01/2026  LOYER                     350,00\n")
        self.assertEqual(sides(text), [])
        self.assertIn("350,00", text)

    def test_running_balance_is_neither_a_side_nor_text(self):
        text = read("Date        Libellé           Débit      Crédit       Solde\n"
                    "05/01/2026  LOYER            350,00                1 480,42\n"
                    "06/01/2026  COOP SUD                   900,00      2 380,42\n")
        self.assertEqual(sides(text), [("2026-01-05", 350.0, "débit"), ("2026-01-06", 900.0, "crédit")])
        self.assertNotIn("480", text)

    def test_totals_and_balances_are_never_tagged(self):
        text = read("Date   Libellé                         Débit      Crédit\n"
                    "       SOLDE CREDITEUR AU 01/01/2026             1 830,42\n"
                    "       TOTAL DES OPERATIONS           392,90     2 000,00\n")
        self.assertEqual(sides(text), [])
        self.assertIn("1830.42 EUR", text)

    def test_thousands_with_a_plain_space_or_a_dot(self):
        self.assertEqual([k[1] for k in rows("Date        Libellé       Débit       Crédit\n"
                                             "05/01/2026  A                       1 640,00\n"
                                             "06/01/2026  B                      12.250,00 €\n")], [1640.0, 12250.0])

    def test_an_amount_that_may_have_lost_its_thousands_is_left_alone(self):
        self.assertEqual(rows("Date        Libellé       Débit       Crédit\n"
                              "05/01/2026  A                      1  640,00\n"), [])

    def test_a_reversal_in_the_credit_column_is_left_to_the_model(self):
        self.assertEqual(rows("Date        Libellé       Débit       Crédit\n"
                              "05/01/2026  ANNULATION VIR          -640,00\n"), [])

    def test_a_line_of_dates_alone_does_not_crash(self):
        self.assertIn("2026-01-05 | 2026-01-06", read("Date        Valeur      Libellé       Débit       Crédit\n05/01/2026  06/01/2026\n"))

    def test_page_without_the_table_is_untouched(self):
        self.assertIsNone(read("Facture F-12\nPaiement par carte de crédit ou de débit\nTotal  1 200,00 €\n"))
        self.assertIsNone(read("Libellé    Débit    Montant\nA    12,00\n"))


class Labels(unittest.TestCase):
    HEAD = "Date        Libellé                Débit       Crédit\n"

    def test_second_label_line_joins_the_movement(self):
        self.assertIn("VIR SEPA COOP SUD FACT 2025-034 | 900.00 EUR [crédit]",
                      read(self.HEAD + "06/01/2026  VIR SEPA COOP SUD                  900,00\n              FACT 2025-034\n"))

    def test_amount_printed_on_the_second_label_line(self):
        self.assertEqual(rows(self.HEAD + "06/01/2026  VIR SEPA COOP SUD\n              FACT 2025-034                    900,00\n"),
                         [("2026-01-06", 900.0, "crédit")])

    def test_two_movements_under_one_date_stay_apart(self):
        text = read(self.HEAD + "06/01/2026  VIR SEPA COOP SUD                  900,00\n            CB PAPETERIE TEST       12,50\n")
        self.assertEqual(sides(text), [("2026-01-06", 900.0, "crédit"), ("", 12.5, "débit")])

    def test_a_footer_is_not_a_label(self):
        self.assertIn("COOP SUD | 900.00 EUR [crédit]\nBanque Fictive",
                      read(self.HEAD + "06/01/2026  COOP SUD                           900,00\nBanque Fictive, capital de test\n"))


class Years(unittest.TestCase):
    HEAD = "Relevé du 12.12.2025 au 12.01.2026\nDate   Libellé                Débit       Crédit\n"

    def test_statement_straddling_new_year(self):
        self.assertEqual([k[0] for k in rows(self.HEAD + "18.12  ATELIER                       1 100,00\n06.01  COOP                            900,00\n")],
                         ["2025-12-18", "2026-01-06"])

    def test_period_in_words_and_without_du(self):
        for period in ("du 12 décembre 2025 au 12 janvier 2026", "Période : 12/12/2025 au 12/01/2026", "du 12-12-2025 au 12-01-2026"):
            text = self.HEAD.replace("du 12.12.2025 au 12.01.2026", period) + "06.01  COOP                            900,00\n"
            self.assertEqual(rows(text), [("2026-01-06", 900.0, "crédit")], period)

    def test_a_period_in_a_label_is_not_the_statement_period(self):
        self.assertEqual([k[0] for k in rows(self.HEAD + "05.01  LOYER DU 01/01/2024 AU 31/01/2024  350,00\n\n06.01  COOP                            900,00\n")][-1],
                         "2026-01-06")

    def test_no_period_no_year(self):
        text = read("Date   Libellé                Débit       Crédit\n06.01  COOP                            900,00\n")
        self.assertIn("06.01 | COOP | 900.00 EUR [crédit]", text)

    def test_date_outside_the_period_is_left_as_printed(self):
        self.assertIn("15.06 | COOP", read("Date   Libellé                Débit       Crédit\n15.06  COOP                            900,00\n",
                                          (date(2025, 12, 12), date(2026, 1, 12))))


class Directions(unittest.TestCase):
    TEXT = ("2026-01-05 | PAUL | 350.00 EUR [débit]\n2026-01-06 | COOP | 350.00 EUR [crédit]\n2026-01-07 | X | 80.00 EUR [débit]")

    def signed(self, *lines):
        lines = [BankLine(*l) for l in lines]
        settled = fix_directions(lines, self.TEXT)
        return [l.amount for l in lines], len(settled)

    def test_date_and_amount_then_amount_alone(self):
        self.assertEqual(self.signed(("2026-01-05", "PAUL", 350.0), ("2026-01-06", "COOP", -350.0), ("", "X", 80.0)), ([-350.0, 350.0, -80.0], 3))

    def test_contradiction_or_unknown_amount_settles_nothing(self):
        self.assertEqual(self.signed(("2026-02-01", "?", 350.0), ("2026-01-05", "?", 351.0)), ([350.0, 351.0], 0))

    def test_text_without_columns_changes_nothing(self):
        line = BankLine("2026-01-05", "PAUL", 350.0)
        self.assertEqual((fix_directions([line], "PAUL\n350,00"), line.amount), ([], 350.0))


class PaperStatements(unittest.TestCase):
    """cases_v5 through the real extractor with a stand-in for the model that copies each row but calls every movement
    a credit, the mistake that turns a rent into turnover. Says nothing about how well a real model reads the page."""

    def everything_is_credit(self, messages):
        found = []
        for line in messages[-1]["content"].splitlines():
            cells = line.split(" | ")
            if len(cells) >= 3 and " EUR" in cells[-1] and cells[0][:2] == "20":
                found.append({"date": cells[0], "label": cells[-2], "amount": float(cells[-1].split()[0]), "direction": "credit"})
        return json.dumps({"doc_type": "bank_statement", "issuer": {}, "bank": {"year": 2026, "lines": found}, "confidence": 1})

    def statement(self, path):
        with mock.patch.object(extract_mistral, "_call", self.everything_is_credit):
            return extract_mistral.extract_from_text(extract_mistral.pdf_text(str(path)), path.name)

    def generated(self, case):
        """What generate_v5.py printed: {file name: [(date, amount)]}."""
        sys.path.insert(0, str(ROOT / "testset"))
        import generate_v5
        out = {}
        with mock.patch.object(generate_v5, "paper_statement", lambda p, h, s, e, o, r, **k: out.update({p.name: [(d, a) for d, _, a in r]})), \
             mock.patch.object(generate_v5, "invoicing_tool_invoice"), mock.patch.object(generate_v5, "urssaf_attestation"):
            boxes = case(generate_v5)(Path("."))[0]
        return out, boxes

    def test_every_movement_keeps_its_date_and_sign(self):
        for folder, case in (("21_releve_papier_annee", lambda g: g.case21), ("22_releve_papier_seul", lambda g: g.case22)):
            for name, expected in self.generated(case)[0].items():
                doc = self.statement(V5 / folder / name)
                self.assertEqual([(l.date, l.amount) for l in doc.bank.lines], expected, name)

    def test_statement_alone_gives_the_expected_box(self):
        doc = self.statement(V5 / "22_releve_papier_seul" / "releve_2026-05.pdf")
        res = rules.compute([doc], 2026, activity="prestations (BIC)", vl=False)
        self.assertEqual({k: v for k, v in res.boxes.items() if v}, self.generated(lambda g: g.case22)[1])


if __name__ == "__main__":
    unittest.main()
