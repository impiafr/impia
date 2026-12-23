"""pipeline/statement_reader.py: a statement is read by code only when its columns or its running balance prove it."""
import glob, os, unittest
from pipeline import statement_reader
from pipeline.checks import check
from pipeline.extract_mistral import pdf_text

COLUMNS = """BANQUE FICTIVE
MME INES FICTIVE
Période du 01/03/2026 au 31/03/2026
SOLDE CREDITEUR AU 01.03.2026 | 1000.00 EUR
2026-03-04 | 2026-03-04 | VIR SEPA COOP SOLEIL F-2026-012 | 1440.00 EUR [crédit]
2026-03-09 | 2026-03-09 | PRLV ASSURANCE FICTIVE | 40.00 EUR [débit]
SOLDE CREDITEUR AU 31.03.2026 | 2400.00 EUR
"""
RUNNING = """Mila FICTIVE · Compte principal
27/02/2026
AGENCE LUMEN REF 4471-A
Revenus
+540.00 EUR
2950.55 EUR
05/04/2026
URSSAF
Charges
-612.40 EUR
2338.15 EUR
10/06/2026
STUDIO KARO F-2026-0012
Revenus
+1970.00 EUR
4308.15 EUR
Solde final
4308.15 EUR
"""


def moves(text):
    d = statement_reader.read(text, "r.pdf")
    return d and [(l.date, l.amount) for l in d.bank.lines]


class Proof(unittest.TestCase):
    def test_columns(self):
        d = statement_reader.read(COLUMNS, "r.pdf")
        self.assertEqual([(l.date, l.label, l.amount) for l in d.bank.lines],
                         [("2026-03-04", "VIR SEPA COOP SOLEIL F-2026-012", 1440.0), ("2026-03-09", "PRLV ASSURANCE FICTIVE", -40.0)])
        self.assertEqual((d.issuer.name, d.bank.year, d.confidence), ("MME INES FICTIVE", 2026, 1.0))
        self.assertEqual(check(d, COLUMNS).notes, [])

    def test_one_movement_without_its_side_goes_to_the_model(self):
        self.assertIsNone(moves(COLUMNS.replace("40.00 EUR [débit]", "40.00 EUR")))

    def test_one_day_that_could_not_be_dated_goes_to_the_model(self):
        self.assertIsNone(moves(COLUMNS.replace("2026-03-09 | 2026-03-09", "09.03 | 09.03")))

    def test_balances_that_do_not_agree_go_to_the_model(self):
        self.assertIsNone(moves(COLUMNS.replace("2400.00", "2500.00")))

    def test_running_balance(self):
        self.assertEqual(moves(RUNNING), [("2026-02-27", 540.0), ("2026-04-05", -612.4), ("2026-06-10", 1970.0)])
        self.assertEqual(statement_reader.read(RUNNING, "r.pdf").bank.lines[2].label, "STUDIO KARO F-2026-0012 Revenus")

    def test_running_balance_newest_first(self):
        text = "05/01/2026 VIR B +200,00 1 300,00\n04/01/2026 CB LIBRAIRIE -50,00 1 100,00\n03/01/2026 VIR A +150,00 1 150,00\n"
        self.assertEqual(moves(text), [("2026-01-05", 200.0), ("2026-01-04", -50.0), ("2026-01-03", 150.0)])

    def test_the_balance_gives_the_side_when_no_sign_is_printed(self):
        text = "Ancien solde 1 000,00\n03/01/2026 VIR A 150,00 1 150,00\n04/01/2026 PAUL EXEMPLE 50,00 1 100,00\nNouveau solde 1 100,00\n"
        self.assertEqual(moves(text), [("2026-01-03", 150.0), ("2026-01-04", -50.0)])

    def test_a_broken_chain_goes_to_the_model(self):
        self.assertIsNone(moves(RUNNING.replace("2338.15", "2338.16")))
        self.assertIsNone(moves(RUNNING.replace("-612.40", "+612.40")))

    def test_a_single_row_proves_nothing(self):
        self.assertIsNone(moves("03/01/2026 VIR A +150,00 1 150,00\n"))

    def test_a_reference_printed_under_the_amount_joins_the_label(self):
        text = "03/01/2026 VIR A 150,00 1 150,00\nREF F-2026-007\n04/01/2026 VIR B +50,00 1 200,00\nSiège social, capital, page suivante\n"
        d = statement_reader.read("Ancien solde 1 000,00\n" + text + "Nouveau solde 1 200,00\n", "r.pdf")
        self.assertEqual([l.label for l in d.bank.lines], ["VIR A REF F-2026-007", "VIR B"])

    def test_an_invoice_is_not_a_statement(self):
        self.assertIsNone(moves("FACTURE F-1\n12/03/2026\nTotal HT 100,00\n"))

    def test_the_synthetic_statements(self):
        root = os.path.join(os.path.dirname(__file__), "..", "testset")
        read = [p for p in glob.glob(os.path.join(root, "cases*", "*", "releve*.pdf")) if statement_reader.read(pdf_text(p), p)]
        self.assertGreaterEqual(len(read), 20)


if __name__ == "__main__":
    unittest.main()
