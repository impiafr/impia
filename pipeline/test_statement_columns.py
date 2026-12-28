"""Débit / Crédit columns of a statement PDF: from the page to the signed movement."""
import json, sys, unittest
from datetime import date
from pathlib import Path
from unittest import mock

from pipeline import extract_mistral, rules, statement_reader
from pipeline.checks import check
from pipeline.schema import BankLine, BankStatement, Document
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

    def test_the_words_of_an_english_header(self):
        for debit, credit in (("Outgoing", "Incoming"), ("Paid out", "Paid in")):
            self.assertEqual(rows(f"Date        Description             {credit:14}{debit:14}Balance\n"
                                  "05/01/2026  SENT TO PAUL EXEMPLE                  350,00        650,00\n"
                                  "06/01/2026  RECEIVED FROM COOP SUD  900,00                      1 550,00\n"),
                             [("2026-01-05", 350.0, "débit"), ("2026-01-06", 900.0, "crédit")], debit)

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

    def test_a_minus_printed_apart_from_its_amount_is_not_a_mark(self):
        for row in ("06/12/2025  VIR REPRIS                    300,00   -\n", "06/12/2025  VIR REPRIS                 -   300,00\n"):
            text = read("Date        Libellé       Débit         Crédit\n05/12/2025  COOP SUD                      900,00\n" + row)
            self.assertEqual(sides(text), [("2025-12-05", 900.0, "crédit")], row)
            self.assertIn("300,00", text)

    def test_a_line_of_dates_alone_does_not_crash(self):
        self.assertIn("2026-01-05 | 2026-01-06", read("Date        Valeur      Libellé       Débit       Crédit\n05/01/2026  06/01/2026\n"))

    def test_page_without_the_table_is_untouched(self):
        self.assertIsNone(read("Facture F-12\nPaiement par carte de crédit ou de débit\nTotal  1 200,00 €\n"))
        self.assertIsNone(read("Libellé    Débit    Montant\nA    12,00\n"))


class AnotherTable(unittest.TestCase):
    CARDS = "Vos paiements par carte\nDate        Commerce           Montant devise   Montant EUR\n07/01/2026  HOTEL INVENTE           80,00           74,10\n08/01/2026  PAPETERIE FICTIVE                       12,00\n"

    def test_a_table_printed_under_the_statement_has_no_side(self):
        page = "Date        Libellé                  Débit          Crédit\n05/01/2026  VIR SEPA PAUL EXEMPLE    350,00\n06/01/2026  VIR SEPA COOP SUD                       900,00\n"
        self.assertEqual(rows(page + self.CARDS), [("2026-01-05", 350.0, "débit"), ("2026-01-06", 900.0, "crédit")])
        self.assertIn("2026-01-08 | PAPETERIE FICTIVE | 12,00", read(page + self.CARDS))
        self.assertEqual(rows(self.CARDS + page), rows(page))

    def test_a_header_on_two_lines(self):
        for head in ("                                     Débit          Crédit\nDate        Libellé\n", "Date        Libellé\n                                     Débit          Crédit\n"):
            self.assertEqual(rows(head + "05/01/2026  VIR SEPA PAUL EXEMPLE    350,00\n06/01/2026  VIR SEPA COOP SUD                       900,00\n"),
                             [("2026-01-05", 350.0, "débit"), ("2026-01-06", 900.0, "crédit")], head)


class ThousandsDrawnApart(unittest.TestCase):
    """Some fonts draw the space of « 1 640,00 » as wide as the one between two columns."""
    HEAD = "Date         Libellé                       Débit          Crédit           Solde\n"
    ROWS = ("05/03/2026   VIR SEPA AGENCE LUMEN F-1                    1     640,00     2     652,30\n"
            "09/03/2026   PRLV SEPA ASSURANCE           361,00                          2     291,30\n"
            "17/03/2026   VIR SEPA COOP SUD F-2                        2     250,00     4     541,30\n")
    OPENING = "             SOLDE AU 01/03/2026                          1     012,30\n"
    CLOSING = "             SOLDE AU 31/03/2026                          4     541,30\n"

    def test_the_balances_give_the_thousands_back(self):
        d = statement_reader.read("Relevé de compte\n" + read(self.HEAD + self.OPENING + self.ROWS + self.CLOSING), "r.pdf")
        self.assertEqual([l.amount for l in d.bank.lines], [1640.0, -361.0, 2250.0])

    def test_on_such_a_page_a_label_may_hold_the_thousands_too(self):
        head, label = "Date         Libellé                            Crédit       Débit\n", "05/03/2026   VIR SEPA AGENCE LUMEN FACTURE 1     640,00\n"
        self.assertEqual(rows(head + label + "17/03/2026   VIR SEPA COOP SUD F-2         2     250,00\n"), [])
        self.assertEqual(rows(head + label + "17/03/2026   PRLV SEPA ASSURANCE                          361,00\n"),
                         [("2026-03-05", 640.0, "crédit"), ("2026-03-17", 361.0, "débit")], "invoice 1, like on any other page")

    def test_without_balances_an_amount_is_never_read_without_its_thousands(self):
        rows = "".join(l[:73].rstrip() + "\n" for l in self.ROWS.splitlines())
        plain = "\n".join(" ".join(l.split()) for l in rows.splitlines())
        one_column = mock.Mock(extract_text=lambda extraction_mode=None: rows if extraction_mode else plain)
        for text in (read(self.HEAD.replace("Solde", "") + rows), StatementReader().page_text(one_column)):
            self.assertNotRegex(text, r"\| (?:640|250),00")
            self.assertIsNone(statement_reader.read("Relevé de compte\n" + text, "r.pdf"))
            for amounts in ((640, -361, 250), (1640, -361, 2250)):
                lines = [BankLine(d, "VIR", a) for d, a in zip(("2026-03-05", "2026-03-09", "2026-03-17"), amounts)]
                self.assertTrue(check(Document("r.pdf", "bank_statement", bank=BankStatement(2026, lines)), text).notes, (amounts, text))


class HeaderOnTheFirstPage(unittest.TestCase):
    FIRST = "Relevé du 01/01/2026 au 31/01/2026\nDate        Libellé                  Débit       Crédit\n05/01/2026  VIR SEPA PAUL EXEMPLE    350,00\n06/01/2026  VIR SEPA COOP SUD                    900,00\n"

    def second(self, page):
        reader = StatementReader()
        reader.rewrite(self.FIRST)
        return reader.rewrite(page)

    def test_the_next_page_has_the_same_columns(self):
        text = self.second("RELEVE DE COMPTE                 page 2\n07.01   VIR SEPA ATELIER NORD                1 640,00\n        FACTURE F-12\n08.01   PRLV SEPA TELECOM         35,99\n")
        self.assertEqual(sides(text), [("2026-01-07", 1640.0, "crédit"), ("2026-01-08", 35.99, "débit")])
        self.assertIn("VIR SEPA ATELIER NORD FACTURE F-12 | 1640.00 EUR [crédit]", text)
        self.assertIn("RELEVE DE COMPTE", text)

    def test_the_next_page_goes_on_with_the_last_date(self):
        text = self.second("RELEVE DE COMPTE                 page 2\n        VIR SEPA ATELIER NORD                1 640,00\n08.01   PRLV SEPA TELECOM         35,99\n")
        self.assertEqual(sides(text), [("", 1640.0, "crédit"), ("2026-01-08", 35.99, "débit")])

    def test_the_period_of_a_rent_is_not_the_one_of_the_statement(self):
        page = mock.Mock(extract_text=lambda extraction_mode=None: "05.01 VIR LOYER DU 01/01/2025 AU 31/01/2025 +50,00\nDU 01/01/2025 AU 31/01/2025\n")
        reader = StatementReader()
        reader.period = (date(2025, 12, 12), date(2026, 1, 12))
        reader.page_text(page)
        self.assertEqual(reader.period, (date(2025, 12, 12), date(2026, 1, 12)))
        self.assertEqual(sides(self.second("07.01   VIR LOYER DU 01/01/2025 AU 31/01/2025        640,00\n08.01   PRLV SEPA TELECOM         35,99\n"))[0][0], "2026-01-07")

    def test_nothing_is_guessed_when_a_column_is_missing_or_the_table_is_another_one(self):
        self.assertIsNone(self.second("07.01   VIR SEPA ATELIER NORD                1 640,00\n08.01   VIR SEPA COOP SUD                      35,99\n"))
        self.assertIsNone(self.second("07.01   Commission                2,00        0,40\n08.01   Commission                3,00        0,60\n"))
        self.assertIsNone(self.second(AnotherTable.CARDS), "the payments would become credits")
        self.assertIsNone(self.second("Capital                                                   1 000,00\nParts                                       12,00\n"))


class Scans(unittest.TestCase):
    """The OCR gives the table of a page as Markdown: its empty cells tell the debits from the credits."""
    PAGE = ("# RELEVE DE COMPTE\nPériode du 12/12/2025 au 12/01/2026\n\n| Date | Nature des opérations | Valeur | **Débit** | **Crédit** |\n| --- | --- | --- | --- | --- |\n"
            "|  | SOLDE CREDITEUR AU 12.12.2025 |  |  | 3 412,80 |\n| 13.12 | VIR SEPA PAUL EXEMPLE<br>LOYER | 13.12 | 1 426,25 |  |\n"
            "| 05.01 | VIR COOP SUD FACTURE 12 | 05.01 |  | 836,50 |\n|  | SOLDE CREDITEUR AU 12.01.2026 |  |  | 2 823,05 |\n\nPage 1/1\n")

    def test_a_table_read_by_the_ocr(self):
        text = StatementReader().markdown_text(self.PAGE)
        self.assertEqual(sides(text), [("2025-12-13", 1426.25, "débit"), ("2026-01-05", 836.5, "crédit")])
        self.assertIn("VIR SEPA PAUL EXEMPLE LOYER |", text)

    def test_the_period_printed_on_the_first_page_holds_on_the_next(self):
        reader = StatementReader()
        reader.markdown_text("# RELEVE DE COMPTE\nPériode du 12/12/2025 au 12/01/2026\n")
        self.assertEqual(sides(reader.markdown_text(self.PAGE.split("\n", 3)[3]))[0], ("2025-12-13", 1426.25, "débit"))

    def test_a_row_that_lost_a_cell_leaves_the_page_as_it_is(self):
        page = self.PAGE.replace("| 05.01 |  | 836,50 |", "| 05.01 | 836,50 |")
        self.assertNotEqual(page, self.PAGE)
        self.assertEqual(StatementReader().markdown_text(page), page)

    def test_any_other_scan_is_untouched(self):
        page = "# Facture F-12\n\n| Désignation | Montant |\n| --- | --- |\n| Atelier | 640,00 € |\n"
        self.assertEqual(StatementReader().markdown_text(page), page)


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

    TABLE = "\nDate   Libellé                Débit       Crédit\n{0}  COOP                            900,00\n"

    def years(self, *pages):
        reader = StatementReader()
        return [day or "as printed" for page in pages for day, *_ in sides(reader.rewrite(page) or "")]

    def test_the_yearly_summary_of_the_fees_is_not_the_period_of_the_statement(self):
        first, january = "Relevé du 12/12/2025 au 12/01/2026" + self.TABLE.format("20/12"), self.TABLE.format("05/01")
        for fees in ("Récapitulatif annuel de vos frais du 01/01/2025 au 31/12/2025 : 48,00 EUR", "Synthèse du 01/12/2025 au 31/01/2026", "Tarifs du 01/01/2026 au 31/12/2026"):
            self.assertEqual(self.years(first, fees + january), ["2025-12-20", "2026-01-05"], fees)
            self.assertEqual(self.years(first, fees, january), ["2025-12-20", "2026-01-05"], fees)

    def test_two_periods_that_give_two_years_leave_the_day_as_printed(self):
        january = self.TABLE.format("05/01")
        for known, other in (("Relevé du 12/12/2025 au 12/01/2026", "Synthèse du 01/01/2025 au 31/12/2025"), ("Synthèse du 01/01/2025 au 31/12/2025", "Arrêté au 31/01/2026")):
            self.assertEqual(self.years(known, other + january, january), ["as printed"] * 2, known)
        self.assertEqual(self.years("Relevé du 12/12/2025 au 12/01/2026", "Synthèse du 01/01/2025 au 31/12/2025" + self.TABLE.format("20/12")), ["2025-12-20"])

    def test_the_month_of_the_statement_in_words(self):
        self.assertEqual(self.years("Relevé de compte - décembre 2025" + self.TABLE.format("05/12")), ["2025-12-05"])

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

    def test_an_amount_alone_settles_nothing_when_it_is_printed_or_read_twice(self):
        text = "2025-12-03 | COOP | 480.00 EUR [crédit]\n17.12 | LOYER | 480,00\n2025-12-20 | X | 80.00 EUR [crédit]"
        lines = [BankLine("2025-12-03", "COOP", 480.0), BankLine("2025-12-17", "LOYER", -480.0), BankLine("2025-12-21", "X", -80.0), BankLine("2025-12-22", "Y", -80.0)]
        self.assertEqual([id(l) for l in fix_directions(lines, text)], [id(lines[0])])
        self.assertEqual([l.amount for l in lines], [480.0, -480.0, -80.0, -80.0])

    def test_the_sign_printed_with_the_amount_settles_the_direction(self):
        text = "Relevé du 01/12/2025 au 31/12/2025\n10/12 VERSEMENT ASSURANCE VIE -200,00\n11/12 COMMISSION MANDAT +1 850,00\n12/12 CARTER 700,00\n13/12 VIR A 50,00 DB\n"
        lines = [BankLine("2025-12-10", "A", 200.0), BankLine("2025-12-11", "B", -1850.0), BankLine("2025-12-12", "C", 700.0), BankLine("2025-12-13", "D", 50.0)]
        self.assertEqual(len(fix_directions(lines, text)), 3)
        self.assertEqual([l.amount for l in lines], [-200.0, 1850.0, 700.0, -50.0])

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
