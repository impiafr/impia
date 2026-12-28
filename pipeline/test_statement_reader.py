"""pipeline/statement_reader.py: a statement is read by code only when its columns or its running balance prove it."""
import glob, os, unittest
from pipeline import statement_reader
from pipeline.checks import check
from pipeline.extract_mistral import extract_from_text, pdf_text

COLUMNS = """BANQUE FICTIVE
MME INES FICTIVE
Période du 01/03/2026 au 31/03/2026
SOLDE CREDITEUR AU 01.03.2026 | 1000.00 EUR
2026-03-04 | 2026-03-04 | VIR SEPA COOP SOLEIL F-2026-012 | 1440.00 EUR [crédit]
2026-03-09 | 2026-03-09 | PRLV ASSURANCE FICTIVE | 40.00 EUR [débit]
SOLDE CREDITEUR AU 31.03.2026 | 2400.00 EUR
"""
RUNNING = """Relevé de compte
Mila FICTIVE · Compte principal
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

    def test_the_balances_settle_a_movement_whose_column_is_unknown(self):
        self.assertEqual(moves(COLUMNS.replace("40.00 EUR [débit]", "40.00 EUR")), [("2026-03-04", 1440.0), ("2026-03-09", -40.0)])

    def test_without_balances_an_unknown_column_goes_to_the_model(self):
        self.assertIsNone(moves("\n".join(l for l in COLUMNS.replace("40.00 EUR [débit]", "40.00 EUR").splitlines() if "SOLDE" not in l)))

    def test_two_readings_of_the_balances_go_to_the_model(self):
        text = "Ancien solde 100,00\n03/01/2026 VIR A 50,00\n04/01/2026 VIR B 50,00\nNouveau solde 100,00\n"        # +50 -50 or -50 +50
        self.assertIsNone(moves(text))

    def test_the_year_comes_from_the_dated_balances(self):
        self.assertEqual(moves(COLUMNS.replace("2026-03-09 | 2026-03-09", "09.03 | 09.03"))[1], ("2026-03-09", -40.0))

    def test_no_year_anywhere_goes_to_the_model(self):
        self.assertIsNone(moves("Débit Crédit\n09.03 | PRLV ASSURANCE FICTIVE | 40.00 EUR [débit]\n"))

    def test_balances_that_do_not_agree_go_to_the_model(self):
        self.assertIsNone(moves(COLUMNS.replace("2400.00", "2500.00")))

    def test_running_balance(self):
        self.assertEqual(moves(RUNNING), [("2026-02-27", 540.0), ("2026-04-05", -612.4), ("2026-06-10", 1970.0)])
        self.assertEqual(statement_reader.read(RUNNING, "r.pdf").bank.lines[2].label, "STUDIO KARO F-2026-0012 Revenus")

    def test_running_balance_newest_first(self):
        text = "Relevé\n05/01/2026 VIR B +200,00 1 300,00\n04/01/2026 CB LIBRAIRIE -50,00 1 100,00\n03/01/2026 VIR A +150,00 1 150,00\n"
        self.assertEqual(moves(text), [("2026-01-05", 200.0), ("2026-01-04", -50.0), ("2026-01-03", 150.0)])

    def test_the_balance_gives_the_side_when_no_sign_is_printed(self):
        text = "Ancien solde 1 000,00\n03/01/2026 VIR A 150,00 1 150,00\n04/01/2026 PAUL EXEMPLE 50,00 1 100,00\nNouveau solde 1 100,00\n"
        self.assertEqual(moves(text), [("2026-01-03", 150.0), ("2026-01-04", -50.0)])

    def test_a_broken_chain_goes_to_the_model(self):
        self.assertIsNone(moves(RUNNING.replace("2338.15", "2338.16")))
        self.assertIsNone(moves(RUNNING.replace("-612.40", "+612.40")))

    def test_a_single_row_proves_nothing(self):
        self.assertIsNone(moves("03/01/2026 VIR A +150,00 1 150,00\n"))

    def test_without_an_opening_balance_the_movement_is_the_amount_printed_first(self):
        for text in ("Relevé\n12/09/2026 CHEQUE 45,00 -45,00\n21/09/2026 INTERETS 0,99 -44,01\n",                       # read the other way round: -45,00 then -44,01
                     "Relevé\n24/11/2026 VIR A 1 200,00 0,00\n13/11/2026 RETRAIT 1 200,00 -1 200,00\n"):
            self.assertIsNone(moves(text), text)

    def test_a_date_of_issue_above_the_movement_of_a_page_without_columns(self):
        text = "Relevé du 24/06/2026 au 04/07/2026\nSolde initial 100,00\n{0}VIR A | 50.00 EUR [crédit]\n\f\n{1}VIR B\n20,00\nSolde final 170,00\n"
        for first, second in (("2026-06-25 | ", "26/06/2026\n"), ("2026-06-25 | 2026-06-25 | ", "26/06/2026\n26/06/2026\n")):
            self.assertEqual(moves(text.format(first, second)), [("2026-06-25", 50.0), ("2026-06-26", 20.0)])
            self.assertIsNone(moves(text.format(first, "01/07/2026\n" + second)))

    def test_the_rows_are_read_in_the_order_of_their_days(self):
        rows = "03/01/2026 VIR A 45,00 145,00\n04/01/2026 VIR B 45,00 190,00\n05/01/2026 CB C -45,00 145,00\n"
        self.assertIsNone(moves("Relevé\n" + rows), "from the last one up: -45 then +45")
        self.assertEqual(moves("Relevé\nAncien solde 100,00\n" + rows + "Nouveau solde 145,00\n"), [("2026-01-03", 45.0), ("2026-01-04", 45.0), ("2026-01-05", -45.0)])

    def test_a_reference_printed_under_the_amount_joins_the_label(self):
        text = "03/01/2026 VIR A 150,00 1 150,00\nREF F-2026-007\n04/01/2026 VIR B +50,00 1 200,00\nSiège social, capital, page suivante\n"
        d = statement_reader.read("Ancien solde 1 000,00\n" + text + "Nouveau solde 1 200,00\n", "r.pdf")
        self.assertEqual([l.label for l in d.bank.lines], ["VIR A REF F-2026-007", "VIR B"])

    def test_an_amount_nobody_could_place_blocks_the_reading_unless_the_balances_agree(self):
        text = COLUMNS.replace("SOLDE CREDITEUR AU 31.03.2026", "Découvert autorisé | 500.00 EUR\nSOLDE CREDITEUR AU 31.03.2026")
        self.assertEqual(len(moves(text)), 2)
        self.assertIsNone(moves("\n".join(l for l in text.splitlines() if "SOLDE" not in l)))

    def holder(self, *head, label="VIR DE CAMILLE EXEMPLE"):
        text = COLUMNS.replace("MME INES FICTIVE", "\n".join(head)).replace("VIR SEPA COOP SOLEIL F-2026-012", label)
        return statement_reader.read(text, "r.pdf").issuer.name

    def test_the_holder(self):
        for head, name in ((["Titulaire du compte : Camille EXEMPLE - Compte pro"], "Camille EXEMPLE"), (["M OU MME EXEMPLE CAMILLE"], "M OU MME EXEMPLE CAMILLE"),
                           (["CAMILLE EXEMPLE"], "CAMILLE EXEMPLE"), (["Exemple Camille"], "Exemple Camille"), (["EI CAMILLE EXEMPLE", "12 RUE DES PINS"], "EI CAMILLE EXEMPLE"),
                           (["Votre conseiller", "M. PAUL CONSEIL", "MME CAMILLE EXEMPLE"], "MME CAMILLE EXEMPLE"), (["M. PAUL CONSEIL, votre conseiller"], ""),
                           (["Agence de Testville  MME INES FICTIVE"], "MME INES FICTIVE"), (["ATELIER CAMILLE EXEMPLE"], ""),
                           (["MME INES FICTIVE", "M. PAUL AUTRE"], ""), (["Titulaire du compte :", "Camille EXEMPLE"], "Camille EXEMPLE")):
            self.assertEqual(self.holder(*head), name, head)

    def test_what_a_transfer_quotes_is_not_always_the_holder(self):
        self.assertEqual(self.holder("AGENCE PARIS OPERA", label="VIR OPERA DE PARIS"), "")
        self.assertEqual(self.holder("RELEVE DE COMPTE COURANT", "COMPTE COURANT", label="VIR COMPTE COURANT"), "")
        text = "Relevé de compte\nMontant\nVIREMENT ATELIER ROUSSEL\n03.12.2025\n+1836.50 EUR\nVIREMENT ATELIER ROUSSEL\n04.12.2025\n+71.76 EUR\nPAPETERIE\n05.12.2025\n-1.00 EUR\n"
        self.assertEqual(statement_reader.read(text, "r.pdf").issuer.name, "", "the first movement is printed above its date")

    def test_savings_and_cancelled_payments_are_left_out_and_said(self):
        savings = "LIVRET A N° 0300\nSOLDE PRECEDENT AU 01/03/2026 | 2000.00 EUR\n2026-03-20 | VERSEMENT | 500.00 EUR [crédit]\nNOUVEAU SOLDE AU 31/03/2026 | 2500.00 EUR\n"
        cancelled = "Paiements renvoyés du 1 mars 2026 au 31 mars 2026\nDate Description Argent sortant Argent entrant\n2026-03-14 | Paiement de A | 777.00 EUR [crédit]\n"
        for extra in (savings, cancelled):
            d = extract_from_text(COLUMNS + extra, "r.pdf")
            self.assertEqual([l.amount for l in d.bank.lines], [1440.0, -40.0])
            self.assertEqual(len(d.notes), 1)
            self.assertIn("Rubrique non comptée : " + extra.splitlines()[0], d.notes[0])

    def test_the_name_of_a_savings_account_inside_a_label_changes_nothing(self):
        text = COLUMNS.replace("PRLV ASSURANCE FICTIVE", "LIVRET A VIREMENT AUTOMATIQUE")
        self.assertEqual(len(extract_from_text(text, "r.pdf").bank.lines), 2)

    def test_a_statement_in_another_currency_is_said(self):
        self.assertIn("Relevé en USD", extract_from_text("Relevé en USD\n" + COLUMNS, "r.pdf").notes[0])

    def test_marks_printed_after_the_amount(self):
        for plus, minus in (("CR", "DB"), ("+", "-")):
            text = f"Relevé\n03/01/2026\n03/01/2026\nVIR A\n1 150,00 {plus}\nF-2026-7\n04/01/2026\n04/01/2026\nCB LIBRAIRIE\n50,00 {minus}\n"
            d = statement_reader.read(text, "r.pdf")
            self.assertEqual([(l.label, l.amount) for l in d.bank.lines], [("VIR A F-2026-7", 1150.0), ("CB LIBRAIRIE", -50.0)])

    def test_the_name_printed_above_the_date(self):
        text = ("Relevé de compte\n01.12.2025 jusqu'au 31.12.2025\nDescription\nMontant\nATELIER ROUSSEL\n03.12.2025\n+1836.50 EUR\nRevenu\nFACTURE F-2025-041\n"
                "Date de valeur 03.12.2025\nPAPETERIE DU PORT\n04.12.2025\n-71.76 EUR\nAchats\nDate de valeur 04.12.2025\n")
        d = statement_reader.read(text, "r.pdf")
        self.assertEqual([(l.date, l.label, l.amount) for l in d.bank.lines],
                         [("2025-12-03", "ATELIER ROUSSEL Revenu FACTURE F-2025-041", 1836.5), ("2025-12-04", "PAPETERIE DU PORT Achats", -71.76)])

    def test_the_date_printed_after_its_movement_goes_to_the_model(self):
        self.assertIsNone(moves("Argent reçu de A | 100.00 EUR [crédit]\n2025-12-26 | Transaction : 1\nArgent reçu de B | 50.00 EUR [crédit]\n2025-12-25 | Transaction : 2\n"))

    def test_an_invoice_is_not_a_statement(self):
        self.assertIsNone(moves("FACTURE F-1\n12/03/2026\nTotal HT 100,00\n"))

    def test_the_synthetic_statements(self):
        root = os.path.join(os.path.dirname(__file__), "..", "testset")
        read = [p for p in glob.glob(os.path.join(root, "cases*", "*", "releve*.pdf")) if statement_reader.read(pdf_text(p), p)]
        self.assertGreaterEqual(len(read), 20)


if __name__ == "__main__":
    unittest.main()
