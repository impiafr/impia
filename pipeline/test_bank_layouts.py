"""Every way a bank may lay out its statement (testset/bank_layouts.py) is read exactly, or not at all.

The short texts are the traps those layouts revealed: each was once read as a wrong day, amount, sign or label, silently.
"""
import sys, time, unittest
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from pipeline import statement_reader
from pipeline.checks import check
from pipeline.extract_mistral import normalise_amounts, pdf_text
from pipeline.schema import BankLine, BankStatement, Document
from pipeline.statement_columns import StatementReader, sides, without_side_tables

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "testset"))
import bank_layouts  # noqa: E402

NEEDS_A_MODEL = {
    "date_under_movement": "read from the top, each date would go to the movement printed under it",
}
STAMP = "DOCUMENT SYNTHÉTIQUE - DONNÉES FICTIVES"
ONE_END = "Solde de départ ou d'arrivée introuvable sur ce relevé : vérifiez qu'il ne manque pas une page."


def moves(text):
    """[(day, amount, label)] as the app reads this text, None when it goes to the model."""
    doc = statement_reader.read(without_side_tables(normalise_amounts(text))[0], "releve.pdf")
    return doc and [(l.date, l.amount, l.label) for l in doc.bank.lines]


def rewritten(*pages):
    """Several pages in layout mode, through one reader."""
    reader = StatementReader()
    return "\n".join(reader.rewrite(page) for page in pages)


class Layouts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.printed = {}
        for name in bank_layouts.LAYOUTS:
            pdf, truth = bank_layouts.draw(name)
            cls.printed[name] = pdf, pdf_text(pdf), [(day, amount, normalise_amounts(label)) for day, label, amount in truth]

    def test_read_exactly_or_not_at_all(self):
        for name, (_, text, truth) in self.printed.items():
            with self.subTest(name):
                text, left_out = without_side_tables(text)
                doc = statement_reader.read(text, name)
                self.assertEqual(bool(left_out), not all(s.counted for s in bank_layouts.LAYOUTS[name].sections))
                if name in NEEDS_A_MODEL:
                    self.assertIsNone(doc, "no longer needs a model: take it off the list")
                    continue
                self.assertIsNotNone(doc)
                self.assertEqual([(l.date, l.amount, l.label) for l in doc.bank.lines], truth)
                self.assertEqual(check(doc, text).notes, [ONE_END] if name == "signs_inside_columns" else [])

    def test_every_page_says_it_is_fictitious(self):
        for name, (pdf, text, _) in self.printed.items():
            self.assertEqual(text.count(STAMP), len(PdfReader(pdf).pages), name)

    def test_cut_anywhere_nothing_wrong_is_read(self):
        for name in ("value_date_after_label", "overdrawn_by_column", "carried_forward", "trailing_minus", "newest_first"):
            _, text, truth = self.printed[name]
            for end in range(200, len(text), 37):
                doc = statement_reader.read(text[:end], name)
                found = [(l.date, l.amount) for l in doc.bank.lines] if doc else []
                self.assertEqual(found, [t[:2] for t in truth[:len(found)]], (name, text[:end][-60:]))
                if doc and len(found) < len(truth) and name != "newest_first":        # which prints no balance but the running one
                    self.assertEqual(doc.notes, [ONE_END], (name, text[:end][-60:]))

    def test_a_missing_page(self):
        for name in ("value_date_after_label", "two_date_columns", "carried_forward"):
            pdf, _, truth = self.printed[name]
            pages = PdfReader(pdf).pages
            for kept in (pages[:1], pages[1:]):
                doc = statement_reader.read(pdf_text(_pdf(kept)), name)
                found = [(l.date, l.amount, l.label) for l in doc.bank.lines]
                self.assertEqual(found, truth[:len(found)] if kept[0] is pages[0] else truth[-len(found):])
                self.assertEqual(doc.notes, [ONE_END])

    def test_a_page_turned_sideways(self):
        for name in ("value_date_after_label", "cr_db_after_amount"):
            pdf, _, truth = self.printed[name]
            for turn in (90, 180):
                flagged = statement_reader.read(pdf_text(_pdf(PdfReader(pdf).pages, turn)), name)             # shown sideways, written upright
                self.assertEqual([(l.date, l.amount, l.label) for l in flagged.bank.lines], truth, (name, turn))
                drawn = statement_reader.read(pdf_text(_pdf(PdfReader(pdf).pages, turn, drawn=True)), name)    # written sideways
                self.assertIn(drawn and [(l.date, l.amount, l.label) for l in drawn.bank.lines], (None, truth), (name, turn))


def _pdf(pages, turn=0, drawn=False):
    out = PdfWriter()
    for page in pages:
        page = out.add_page(page).rotate(turn)
        if drawn:
            page.transfer_rotation_to_content()
    file = BytesIO()
    out.write(file)
    return file


class Days(unittest.TestCase):
    HEAD = "\n\nDate        Libellé                Débit       Crédit\n"

    def page(self, head, day):
        return f"RELEVE DE COMPTE\n{head}{self.HEAD}{day}       VIR SEPA X                         900,00\n{day}       CB Y                     20,00\n"

    def test_the_second_month_of_a_pdf_gets_its_own_year(self):
        text = rewritten(self.page("Arrêté au 31 décembre 2025", "13.12"), self.page("Arrêté au 31 janvier 2026", "13.01"))
        self.assertEqual([day for day, *_ in sides(text)], ["2025-12-13"] * 2 + ["2026-01-13"] * 2)

    def test_the_period_of_a_price_list_is_not_the_one_of_the_statement(self):
        text = rewritten(self.page("Tarifs du 01/01/2026 au 31/12/2026\ndu 12/12/2025 au 12/01/2026", "18.12"))
        self.assertEqual([day for day, *_ in sides(text)], ["2025-12-18"] * 2)

    def test_a_date_of_issue_above_the_first_movement(self):
        self.assertIsNone(moves("Relevé de compte\n31/12/2025\nDate\nLibellé\nMontant\n05/12/2025\nVIR A\n+100,00\n06/12/2025\nVIR B\n-50,00\n"))

    def test_a_date_of_issue_on_top_of_a_page_without_header(self):
        text = "Relevé\nAncien solde | +100.00 EUR\n2025-12-05 | VIR A | 50.00 EUR [crédit]\n31/12/2025\n{}06/12/2025\nVIR B\n20,00\nNouveau solde 130,00\n"
        self.assertEqual(moves(text.format("REPORT\n150,00\n")), [("2025-12-05", 50.0, "VIR A"), ("2025-12-06", -20.0, "VIR B")])
        self.assertIsNone(moves(text.format("")))

    def test_a_label_line_that_starts_with_a_date(self):
        text = "Relevé\nAncien solde 100,00\n05/12/2025\nVIR A\n31/12/2024 REF X\n+50,00\n06/12/2025\nVIR B\n-20,00\nNouveau solde 130,00\n"
        self.assertIsNone(moves(text), "the balances say nothing about the days")
        text = "Relevé\nAncien solde 0,00\n05/12/2025{0}VIR A{0}100,00+\n04/12/2025 FACTURE 1\nCB B{0}20,00-\n06/12/2025{0}VIR C{0}10,00+\nNouveau solde 90,00\n"
        for gap in " \n":                                           # CB B is the second movement of the 5th
            self.assertIsNone(moves(text.format(gap)))
        text = rewritten(Amounts.HEAD + "            ANCIEN SOLDE                      100,00\n05/12/2025  VIR A                             50,00\n"
                         "            31/12/2024 REF X                  20,00\n            NOUVEAU SOLDE                     170,00\n")
        self.assertEqual(moves(text), [("2025-12-05", 50.0, "VIR A"), ("2025-12-05", 20.0, "REF X")])

    def test_a_value_date_printed_last_would_date_the_next_movement(self):
        self.assertIsNone(moves("Relevé\nDate\nLibellé\nMontant\nValeur\n05/12/2025\nVIR A\n+100,00\n04/12/2025\n06/12/2025\nVIR B\n-50,00\n07/12/2025\n"))

    def test_a_page_number_is_not_a_day(self):
        text = "Relevé de compte\n1/2\n05/12/2025\nVIR A\n+100,00\n2/2\n06/12/2025\nVIR B\n-50,00\n"
        self.assertEqual(moves(text), [("2025-12-05", 100.0, "VIR A"), ("2025-12-06", -50.0, "VIR B")])
        self.assertIsNone(moves("Relevé de 2025\nVIR Z\n1/2\nVIR A\n+100,00\n3/2\nVIR B\n-50,00\n"))           # here days are written that way

    def test_a_year_that_the_balances_contradict(self):
        self.assertIsNone(moves("Relevé\nSOLDE AU 30/11/2025 | 0.00 EUR\n2026-12-05 | VIR A | 100.00 EUR [crédit]\nSOLDE AU 31/12/2025 | 100.00 EUR\n"))


class Amounts(unittest.TestCase):
    HEAD = "Date        Libellé                Débit       Crédit\n"

    def test_a_small_amount_with_a_dot_is_not_a_day(self):
        text = rewritten(self.HEAD + "05/12/2025  CB A                     71.76\n06/12/2025  VIR B                             1 640.00\n")
        self.assertEqual(sides(text), [("2025-12-05", 71.76, "débit"), ("2025-12-06", 1640.0, "crédit")])

    def test_dots_everywhere_nothing_is_erased(self):
        self.assertIsNone(StatementReader().rewrite(self.HEAD + "05.12  CB A                         12.10\n06.12  VIR B                             1 640.00\n"))

    def test_a_minus_in_the_debit_column(self):
        rows = "05/12/2025  CB A                    -71,76\n07/12/2025  VIR B                             1 640,00\n"
        for more in ("", "            TOTAL                    71,76    1 640,00\n"):                       # every debit carries it: the total does not count
            self.assertEqual([amount for _, amount, _ in moves(rewritten(self.HEAD + rows + more))], [-71.76, 1640.0])
        for more in ("06/12/2025  CB A                     71,76\n", "            dont frais               12,00\n"):       # only some do: money given back, or a line nobody knows
            self.assertIsNone(moves(rewritten(self.HEAD + rows + more)))
            self.assertIn("CB A | -71,76", rewritten(self.HEAD + rows + more))

    def test_an_unknown_character_may_hide_the_thousands(self):
        for unknown in "\u25a0\x14":
            self.assertIsNone(moves(f"Relevé de compte\n05/12/2025\nVIR A\n+12{unknown}636,50\n06/12/2025\nVIR B\n-50,00\n"))
            self.assertIsNone(moves(f"Relevé\n2025-12-05 | VIR A | 100.00 EUR [crédit]\n2025-12-06 | VIR B | 1{unknown}250,00\n2025-12-07 | VIR C | 50.00 EUR [débit]\n"))
            self.assertIsNone(moves(f"Relevé\n05/12/2025\nVIR A\n+12{unknown}636,50\n-950,00\n06/12/2025\nVIR B\n+50,00\n-1{unknown}900,00\n"))      # the running balance is no movement

    def test_a_thin_space_is_a_space(self):
        class Page:
            def extract_text(self, **_):
                return "Relevé de compte\n05/12/2025\nVIR A\n+12\u2009636,50\n06/12/2025\nVIR B\n-50,00\n"
        self.assertEqual([amount for _, amount, _ in moves(StatementReader().page_text(Page()))], [12636.5, -50.0])

    def test_the_last_number_of_a_label_is_not_the_thousands_of_the_amount(self):
        """« FACTURE 12     350,00 » on paper, « FACTURE 12 350,00 » in the text: only the layout mode of pypdf shows the gap."""
        class Page:
            def extract_text(self, extraction_mode=None):
                rows = "Relevé\n05/12/2025  VIR A FACTURE 12       350,00 +\n06/12/2025  VIR B       12 350,00 +\n07/12/2025  CB C        20,00 -\n"
                return rows if extraction_mode else "\n".join(" ".join(row.split()) for row in rows.splitlines())
        self.assertEqual(moves(StatementReader().page_text(Page())), [("2025-12-05", 350.0, "VIR A FACTURE 12"), ("2025-12-06", 12350.0, "VIR B"), ("2025-12-07", -20.0, "CB C")])
        glued = "05/12/2025 VIR A FACTURE 12 350,00 +\n06/12/2025 CB C 20,00 -\n"
        self.assertIsNone(moves("Relevé\n" + glued), "nothing says where the label ends")
        self.assertEqual([amount for _, amount, _ in moves("Relevé\nAncien solde +0,00\n" + glued + "Nouveau solde +12 330,00\n")], [12350.0, -20.0])
        self.assertEqual([amount for _, amount, _ in moves("Relevé\n" + glued.replace("12 350", "F-12 +350"))], [350.0, -20.0])
        self.assertEqual([amount for _, amount, _ in moves("Relevé\n" + glued.replace("12 350", "F-12 950"))], [950.0, -20.0])
        self.assertEqual([amount for _, amount, _ in moves("Relevé\n" + glued.replace("12 350", "003 350"))], [350.0, -20.0], "no amount starts with a zero")
        self.assertIsNone(moves(normalise_amounts("Relevé\n" + glued.replace(",00 +", ",00 € CR").replace(",00 -", ",00 € DB"))))
        self.assertIsNone(moves("Relevé\n05/12/2025 VIR A F-1 639,69\n06/12/2025 CB C -20,00\n07/12/2025 VIR B +5,00\n"), "the hyphen may be the minus")

    def test_a_label_printed_up_to_the_amount(self):
        self.assertEqual(moves("Relevé\n05/12/2025 VIR BONNE ANNEE39,69 +\n06/12/2025 CB CAFE20,00 -\n"), [("2025-12-05", 39.69, "VIR BONNE ANNEE"), ("2025-12-06", -20.0, "CB CAFE")])
        self.assertEqual(moves("Relevé\n05/12/2025 VIR BONNE ANNEE+39,69\n06/12/2025 CB CAFE-1.020,00\n"), [("2025-12-05", 39.69, "VIR BONNE ANNEE"), ("2025-12-06", -1020.0, "CB CAFE")])

    def test_c_and_d_after_the_amount(self):
        self.assertEqual([amount for _, amount, _ in moves("Relevé\n05/12/2025 VIR A | 1 100,00 C\n06/12/2025 VIR B 50,00 D\n")], [1100.0, -50.0])


class Balances(unittest.TestCase):
    def test_a_balance_carried_to_the_next_page_is_not_a_movement(self):
        rows = "05/12/2025 VIR A +100,00\n{}06/12/2025 VIR B -50,00\n"
        for line in ("A REPORTER 1 100,00\nREPORT 1 100,00\n", "Solde à reporter +1 100,00\n", "SOUS TOTAL 100,00\n", "Cumul à reporter 1 100,00\n"):
            self.assertEqual([amount for _, amount, _ in moves("Relevé\n" + rows.format(line))], [100.0, -50.0], line)

    def test_a_client_named_like_a_balance_is_not_lost(self):
        self.assertIsNone(moves("Relevé\n05/12/2025\nVIR A\n+100,00\n06/12/2025\nBALANCE CONSEIL\n+1200,00\n07/12/2025\nVIR B\n-50,00\n"))

    def test_an_overdrawn_balance_with_no_sign_gives_no_side(self):
        self.assertIsNone(moves("Relevé\nANCIEN SOLDE 100,00\n05/12/2025 VIR A 50,00\nNOUVEAU SOLDE 150,00\n"))        # received, or paid from -100 to -150

    def test_a_balance_that_moved_without_a_movement(self):
        rows = "Solde au 01/12/2025 {},00\n02/12/2025 VIR B -50,00\nSolde au 02/12/2025 100,00\n"
        for first in ("Ancien solde", "Report"):
            self.assertEqual([amount for _, amount, _ in moves(f"Relevé\n{first} 150,00\n" + rows.format(150))], [-50.0])
            self.assertIsNone(moves(f"Relevé\n{first} 120,00\n" + rows.format(150)), "the first movement was not read")
        self.assertIsNone(moves("Relevé\nAncien solde 150,00\n" + rows.format(150) + "Nouveau solde au 02/12/2025 80,00\n"), "nor the last one")

    def test_several_months_one_of_them_cut(self):
        for first, last, notes in (("Ancien", "Nouveau", []), ("Nouveau", "Nouveau", [ONE_END]), ("Ancien", "Ancien", [ONE_END])):
            text = f"Relevé\n{first} solde 100,00\n05/12/2025 VIR A +50,00\n{last} solde 150,00\n"
            self.assertEqual(statement_reader.read(text, "r.pdf").notes, notes, text)

    def test_two_accounts_each_with_its_balances(self):
        text = ("Relevé\nCompte 1\nAncien solde 100,00\n05/12/2025 VIR A +50,00\nNouveau solde 150,00\n"
                "Compte 2\nAncien solde 10,00\n04/12/2025 VIR B -{},00\nNouveau solde 5,00\n")
        self.assertEqual([amount for _, amount, _ in moves(text.format(5))], [50.0, -5.0])
        self.assertIsNone(moves(text.format(6)))
        doc = check(statement_reader.read(text.format(5), "r.pdf"), text.format(5))
        self.assertIn("Solde recalculé : 100,00 € au départ, 150,00 € à l'arrivée ; 10,00 € au départ, 5,00 € à l'arrivée, comme sur le relevé.", doc.verified)

    def test_a_month_without_movement(self):
        text = "Relevé du 01/12/2025 au 31/12/2025\nAncien solde 100,00\nNouveau solde 100,00\n"
        doc = check(statement_reader.read(text, "r.pdf"), text)
        self.assertEqual((doc.bank.lines, doc.bank.year, doc.notes), ([], 2025, []))
        self.assertEqual(doc.verified, ["Relevé lu directement, sans IA.", "Aucun mouvement sur ce relevé : le solde n'a pas changé."])
        for more in ("05/12/2025 VIR A\n", "Frais 12,00\n"):
            self.assertIsNone(moves(text + more), more)
        self.assertEqual(moves("Relevé\nSolde au 30/11/2025\n1 100,00\nSolde au 31/12/2025\n1 100,00\n"), [])

    def test_the_savings_end_where_the_account_starts(self):
        savings = "LIVRET A N° 1\nDate Libellé Débit Crédit\nSolde au 30/11/2025 | 20.00 EUR\n2025-12-03 | VERSEMENT | 5.00 EUR [crédit]\n{}Solde au 31/12/2025 | 25.00 EUR\n"
        account = "COMPTE N° 2\nDate Libellé Débit Crédit\nSolde au 30/11/2025 | 100.00 EUR\n2025-12-05 | VIR A | 50.00 EUR [crédit]\nSolde au 31/12/2025 | 150.00 EUR\n"
        newest_first = "LIVRET A N° 1\nDate Libellé Débit Crédit\nNouveau solde 25,00\n2025-12-03 | VERSEMENT | 5.00 EUR [crédit]\nAncien solde 20,00\n"
        for side in (savings.format(""), savings.format("Solde au 03/12/2025 | 25.00 EUR\n"), newest_first):
            self.assertEqual(moves("Relevé\n" + side + account), [("2025-12-05", 50.0, "VIR A")])
            self.assertEqual(moves("Relevé\n" + account + side), [("2025-12-05", 50.0, "VIR A")])


class Labels(unittest.TestCase):
    PAGE = "BANQUE FICTIVE\nRelevé de compte n° {n}\nDate\nLibellé\nMontant\n{rows}Banque Fictive, 1 rue de Test\nFeuillet {n}/2\n"

    def test_neither_the_foot_of_a_page_nor_the_top_of_the_next(self):
        text = (self.PAGE.format(n=1, rows="05/12/2025\nVIR A\n+100,00\n12 MOIS\n06/12/2025\nVIR B\n-50,00\nRéf. F-2\n")
                + self.PAGE.format(n=2, rows="07/12/2025\nVIR C\n+30,00\nRéf. F-3\n"))
        self.assertEqual([label for *_, label in moves(text)], ["VIR A 12 MOIS", "VIR B Réf. F-2", "VIR C Réf. F-3"])

    def test_lines_printed_under_an_amount_that_no_column_holds(self):
        text = rewritten("Date        Libellé       Débit               Crédit\n05/01/2026  LOYER                     350,00\n            QUITTANCE 12\n")
        self.assertIn("2026-01-05 | LOYER QUITTANCE 12 | 350,00", text)


class Hostile(unittest.TestCase):
    """Nothing in the text of a PDF may take long: what doubles with its length is fine, what quadruples is an open door."""
    LINES = ("solde ", "relev ", "arrete ", "111 ", "1", "| ", "12,34 ", "du 01/01/2026 au ", "capital d ", "titulaire : ")
    ROWS = ("01/01/2026 VIR A 12,34\n", "VIR A | 12.34 EUR [débit]\n", "Solde au 01/01/2026 12,34\n", "LIVRET A\nDate Libellé\n", "LIVRET A\n")

    def test_300_kb(self):
        def fill(units, size):
            return "\n".join((unit * (size // len(unit) + 1))[:size] for unit in units)
        text = fill(self.LINES, 20_000) + "\n2026-01-01 | VIR A | 12.34 EUR [débit]\n" + fill(self.ROWS, 20_000)
        start = time.process_time()
        moves("Relevé\n" + text)
        check(Document("r.pdf", "bank_statement", bank=BankStatement(2026, [BankLine("2026-01-01", "VIR A", -12.34)])), text)
        StatementReader().rewrite("Date   Libellé          Débit      Crédit\n" + text)
        self.assertLess(time.process_time() - start, 5)


if __name__ == "__main__":
    unittest.main()
