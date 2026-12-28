"""pipeline/checks.py: what the reader returned must be printed in the document. No model: the answers are written here."""
import glob, os, unittest
from pipeline import extract_baseline
from pipeline.extract_mistral import pdf_text
from pipeline.checks import LOW_CONFIDENCE, check, printed_amounts, printed_balances, printed_dates, printed_rows
from pipeline.schema import document_from_dict

INVOICE = """FACTURE F-2026-012
Atelier Fictif - Graphiste (BNC)
Date : 12 mars 2026   Échéance : 11/04/2026
Client : Coop Soleil
Charte graphique   2   450.00 EUR   900.00 EUR
Affiche   1   300.00 EUR   300.00 EUR
Total HT 1200.00 EUR
TVA 20 % 240.00 EUR
Total TTC 1440.00 EUR
"""

STATEMENT = """RELEVÉ DE COMPTE du 01/03/2026 au 31/03/2026
SOLDE CREDITEUR AU 01.03.2026 | 1000.00 EUR
2026-03-04 | 2026-03-04 | VIR SEPA COOP SOLEIL F-2026-012 | 1440.00 EUR [crédit]
2026-03-09 | 2026-03-09 | PRLV ASSURANCE FICTIVE | 40.00 EUR [débit]
2026-03-20 | 2026-03-20 | VIR SEPA MARIE EXEMPLE | 1440.00 EUR [crédit]
TOTAL DES OPERATIONS | 40.00 EUR | 2880.00 EUR
SOLDE CREDITEUR AU 31.03.2026 | 3840.00 EUR
"""


def invoice(**over):
    inv = {"number": "F-2026-012", "date": "2026-03-12", "client": "Coop Soleil", "vat_rate": 20, "total_ht": 1200, "total_ttc": 1440,
           "lines": [{"label": "Charte graphique", "amount_ht": 900, "category": "BNC"}, {"label": "Affiche", "amount_ht": 300, "category": "BNC"}]}
    inv.update(over)
    return document_from_dict({"doc_type": "invoice", "confidence": 0.95, "invoice": inv})


def statement(*lines):
    lines = lines or ((("2026-03-04", 1440)), ("2026-03-09", -40), ("2026-03-20", 1440))
    return document_from_dict({"doc_type": "bank_statement", "confidence": 0.95,
                               "bank": {"year": 2026, "lines": [{"date": d, "label": "VIR X", "amount": a} for d, a in lines]}})


class PrintedFigures(unittest.TestCase):
    def test_an_amount_counts_under_each_plausible_reading(self):
        for text, cents in (("1 250,00", 125000), ("1.250,00 €", 125000), ("1\u202f250,00", 125000), ("1250.00 EUR", 125000),
                            ("1,250.00", 125000), ("1'250.00", 125000), ("1.250", 125000), ("12 345 678,90", 1234567890), ("45", 4500)):
            with self.subTest(text):
                self.assertIn(cents, printed_amounts(text))

    def test_a_quantity_before_the_amount_does_not_hide_it(self):
        self.assertIn(15000, printed_amounts("2 150,00"))
        self.assertIn(215000, printed_amounts("2 150,00"))

    def test_dates(self):
        full, short = printed_dates("le 12 mars 2026, puis 05/04/26, 2026-05-06, March 15, 2026 ; valeur 07.08 et 9 janv.")
        self.assertTrue({"2026-03-12", "2026-04-05", "2026-05-06", "2026-03-15"} <= full)
        self.assertTrue({(8, 7), (1, 9)} <= short)

    def test_rows_leave_balances_and_totals_out(self):
        self.assertEqual([r.day for r in printed_rows(STATEMENT)], ["2026-03-04", "2026-03-09", "2026-03-20"])

    def test_a_label_with_the_word_solde_is_still_a_row(self):
        self.assertEqual(len(printed_rows("14/01/2026 VIR M FICTIF SOLDE F-12 3 000,00\n14/01/2026 SOLDE INTERMEDIAIRE 9 000,00")), 1)

    def test_balances(self):
        self.assertEqual(printed_balances(STATEMENT), (1000.0, 3840.0))
        self.assertEqual(printed_balances("Ancien solde 120,50\nNouveau solde -30,00"), (120.5, -30.0))
        self.assertEqual(printed_balances("SOLDE DEBITEUR AU 01/01/2026 50,00\nSOLDE CREDITEUR AU 31/01/2026 10,00"), (-50.0, 10.0))
        self.assertIsNone(printed_balances("Solde au 31/12 | 11300.10 EUR"))             # one balance proves nothing


class Invoices(unittest.TestCase):
    def test_a_correct_reading_is_said_to_be_verified(self):
        d = check(invoice(), INVOICE)
        self.assertEqual(d.notes, [])
        self.assertEqual(d.verified, ["Montants, numéro et date retrouvés dans le document."])
        self.assertEqual(d.confidence, 0.95)

    def test_a_misread_total(self):
        d = check(invoice(total_ht=1260, total_ttc=None, lines=[]), INVOICE)
        self.assertEqual(d.notes, ["Total HT lu 1 260,00 €, introuvable dans le document : à vérifier sur l'original."])
        self.assertEqual((d.verified, d.confidence), ([], LOW_CONFIDENCE))

    def test_a_total_ht_that_follows_from_the_printed_ttc_is_fine(self):
        d = check(invoice(lines=[]), "FACTURE F-2026-012\n12/03/2026\nTotal TTC 1440.00 EUR dont TVA 20 %")
        self.assertEqual(d.notes, [])

    def test_unit_prices_returned_as_line_totals(self):
        lines = [{"label": "Charte graphique", "amount_ht": 450, "category": "BNC"}, {"label": "Affiche", "amount_ht": 300, "category": "BNC"}]
        d = check(invoice(lines=lines), INVOICE)
        self.assertEqual(d.notes, ["Lignes lues : 750,00 € ; total HT : 1 200,00 €. À vérifier sur l'original."])

    def test_vat_that_does_not_add_up(self):
        d = check(invoice(vat_rate=10), INVOICE)
        self.assertEqual(d.notes, ["1 200,00 € HT et 1 440,00 € TTC ne correspondent pas à une TVA de 10 % : à vérifier."])

    def test_number_and_date_must_be_printed(self):
        d = check(invoice(number="F-2026-013", date="2026-05-12"), INVOICE)
        self.assertEqual(len(d.notes), 2)
        self.assertIn("F-2026-013", d.notes[0])
        self.assertIn("12/05/2026", d.notes[1])

    def test_the_number_may_be_spaced_differently(self):
        self.assertEqual(check(invoice(number="F2026 012"), INVOICE).notes, [])

    def test_no_number_is_said(self):
        self.assertIn("Numéro de facture non lu", check(invoice(number=""), INVOICE).notes[0])

    def test_a_credit_note_with_negative_amounts(self):
        d = check(invoice(total_ht=-1200, total_ttc=-1440, lines=[], is_credit_note=True), INVOICE)
        self.assertEqual(d.notes, [])


class Statements(unittest.TestCase):
    def test_complete_and_balanced(self):
        d = check(statement(), STATEMENT)
        self.assertEqual(d.notes, [])
        self.assertEqual(d.verified, ["3 mouvements retrouvés sur le relevé, aucune ligne oubliée.",
                                      "Solde recalculé : 1 000,00 € au départ, 3 840,00 € à l'arrivée, comme sur le relevé."])

    def test_a_skipped_line_is_named_and_the_balance_says_so_too(self):
        d = check(statement(("2026-03-04", 1440), ("2026-03-09", -40)), STATEMENT)
        self.assertIn("1 ligne du relevé non lue (20/03/2026 1 440,00 €)", d.notes[0])
        self.assertIn("écart de 1 440,00 €", d.notes[1])

    def test_a_line_returned_twice(self):
        d = check(statement(("2026-03-04", 1440), ("2026-03-09", -40), ("2026-03-20", 1440), ("2026-03-20", 1440)), STATEMENT)
        self.assertIn("1 mouvement introuvable dans le relevé (20/03/2026 1 440,00 €)", d.notes[0])

    def test_right_amount_on_the_wrong_day(self):
        d = check(statement(("2026-03-04", 1440), ("2026-03-09", -40), ("2026-03-04", 1440)), STATEMENT)
        self.assertEqual(d.notes, ["Mouvement de 1 440,00 € lu au 04/03/2026, imprimé au 20/03/2026 : date à vérifier."])

    def test_a_misread_amount(self):
        d = check(statement(("2026-03-04", 1410), ("2026-03-09", -40), ("2026-03-20", 1440)), STATEMENT)
        self.assertIn("introuvable", d.notes[0])

    def test_the_printed_sign(self):
        text = "05/01/2026\nCLIENT FICTIF\n+540.00 EUR\n1540.00 EUR\n07/01/2026\nABONNEMENT\n-9.60 EUR\n1530.40 EUR\n"
        self.assertEqual(check(statement(("2026-01-05", 540), ("2026-01-07", -9.6)), text).notes, [])
        self.assertIn("Sens contraire", check(statement(("2026-01-05", 540), ("2026-01-07", 9.6)), text).notes[0])

    def test_several_movements_under_one_date(self):
        text = "05/01/2026 VIR A 100,00\nVIR B 200,00\n06/01/2026 VIR C 300,00\n"
        self.assertEqual(check(statement(("2026-01-05", 100), ("2026-01-05", 200), ("2026-01-06", 300)), text).notes, [])

    def test_a_statement_without_recognisable_rows_is_checked_figure_by_figure(self):
        text = "Virement reçu de A, 100,00 le 05/01/2026. Virement reçu de B, 200,00 le 06/01/2026."
        self.assertEqual(check(statement(("2026-01-05", 100), ("2026-01-06", 200)), text).notes, [])
        self.assertIn("introuvable", check(statement(("2026-01-05", 100), ("2026-01-06", 250)), text).notes[0])

    def test_the_year_that_the_statement_does_not_print_next_to_the_day(self):
        text = "{}\n13.12 VIR A +100,00\n05.01 VIR B +50,00\n"
        right, wrong = statement(("2025-12-13", 100), ("2026-01-05", 50)), statement(("2026-12-13", 100), ("2026-01-05", 50))
        self.assertEqual(check(right, text.format("Relevé du 12/12/2025 au 12/01/2026")).notes, [])
        self.assertEqual(check(wrong, text.format("Relevé du 12/12/2025 au 12/01/2026")).notes,
                         ["Mouvement de 100,00 € lu au 13/12/2026, imprimé au 13/12/2025 : date à vérifier."])
        doubt = check(statement(("2025-12-13", 100), ("2026-01-05", 50)), text.format("Relevé de compte"))
        self.assertEqual(doubt.notes, ["Année non imprimée sur ce relevé pour 2 mouvements, lus en 2025 et 2026 : à vérifier, elle décide de la déclaration."])
        self.assertEqual((doubt.verified, doubt.confidence), ([], LOW_CONFIDENCE))

    def test_debits_and_credits_printed_alike_without_any_balance(self):
        rows = "05/01/2026 VIR A 100,00\n06/01/2026 VIR B 50,00{}\n"
        answer = lambda: statement(("2026-01-05", 100), ("2026-01-06", -50))
        self.assertEqual(check(answer(), "Relevé\nDate Libellé Débit Crédit\n" + rows.format("")).notes,
                         ["Sens non confirmé pour 2 mouvements, dont 100,00 € d'encaissements : ni signe, ni colonne Débit ou Crédit reconnue, ni solde sur ce relevé. À vérifier sur l'original."])
        for text in (rows.format("-"), "Ancien solde 10,00\n" + rows.format("") + "Nouveau solde 60,00\n", "2026-01-05 | VIR A | 100.00 EUR [crédit]\n2026-01-06 | VIR B | 50.00 EUR [débit]\n"):
            self.assertEqual(check(answer(), "Relevé\nDate Libellé Débit Crédit\n" + text).notes, [], text)

    def test_a_period_is_not_the_date_of_the_first_movement(self):
        text = "Relevé EUR\n1 décembre 2025 [GMT+01:00] - 31 décembre 2025 [GMT+01:00]\nArgent reçu de A 25 décembre 2025 | 300.00 | 100.00 EUR [crédit]\n"
        self.assertEqual(check(statement(("2025-12-25", 100)), text).notes, [])

    def test_an_amount_that_touches_the_last_number_of_its_label(self):
        text, answer = "Relevé\n{}05/12/2025 VIR A FACTURE 12 350,00 +\n06/12/2025 CB C 20,00 -\n{}", lambda: statement(("2025-12-05", 12350), ("2025-12-06", -20))
        self.assertEqual(check(answer(), text.format("", "")).notes, ["Montant incertain pour 1 mouvement (05/12/2025 12 350,00 €) : il touche le dernier nombre de son libellé. À vérifier sur l'original."])
        self.assertEqual(check(answer(), text.format("Ancien solde 10,00\n", "Nouveau solde 12 340,00\n")).notes, [])

    def test_the_lines_nobody_read_when_the_day_is_inside_the_label(self):
        text = "Relevé EUR\nEnvoyé à A 26 décembre 2025 | 300.00 | 20.00 EUR [débit]\nReçu de B 25 décembre 2025 | 320.00 | 100.00 EUR [crédit]\n"
        self.assertEqual(check(statement(("2025-12-26", -20), ("2025-12-25", 100)), text).notes, [])
        self.assertEqual(check(statement(("2025-12-25", 100)), text).notes, ["Montants de ce relevé absents des mouvements lus (20,00 €) : soldes ou lignes oubliées, à vérifier sur l'original."])
        plain = "Relevé EUR\n" + "".join(f"Reçu de CLIENT {n} +{n}00,00\nTransaction du {n} décembre 2025\n" for n in range(1, 10))
        answer = [(f"2025-12-0{n}", 100 * n) for n in range(1, 10)]
        self.assertEqual(check(statement(*answer), plain).notes, [])
        self.assertEqual(check(statement(*answer[:4]), plain).notes, ["Montants de ce relevé absents des mouvements lus (500,00 € ; 600,00 € ; 700,00 € et 2 de plus) : soldes ou lignes oubliées, à vérifier sur l'original."])
        self.assertEqual(check(statement(*answer[:4]), "Ancien solde 0,00\n" + plain + "Nouveau solde 1 000,00\n").notes, [], "the balances confirm that nothing is missing")

    def test_a_second_movement_under_one_date_that_nobody_read(self):
        text, unread = "05/01/2026 VIR A +100,00\nVIR B +200,00\n06/01/2026 VIR C +300,00\n", "1 ligne du relevé non lue (05/01/2026 200,00 €) : à vérifier sur l'original."
        self.assertEqual(check(statement(("2026-01-05", 100), ("2026-01-06", 300)), text).notes, [unread])
        self.assertEqual(check(statement(("2026-01-05", 100), ("2026-01-06", 300), ("2026-01-07", 10)), text + "VIR D +50,00\n07/01/2026 VIR E +10,00\n").notes,
                         ["2 lignes du relevé non lues (05/01/2026 200,00 € ; 06/01/2026 50,00 €) : à vérifier sur l'original."], "on every row: not a running balance")

    def test_a_running_balance_follows_the_movements(self):
        rows = ["05/01/2026 VIR A 100,00 1 100,00\n", "06/01/2026 VIR C 300,00 1 400,00\n", "07/01/2026 VIR D 50,00 1 350,00\n"]
        for text in ("".join(rows), "".join(reversed(rows))):
            self.assertEqual(check(statement(("2026-01-05", 100), ("2026-01-06", 300), ("2026-01-07", -50)), text).notes, [])
            self.assertEqual(check(statement(("2026-01-05", 100), ("2026-01-06", 300), ("2026-01-07", 50)), text).notes,
                             ["Le solde imprimé après chaque mouvement ne suit pas les mouvements lus (07/01/2026) : ligne oubliée ou sens inversé, à vérifier sur l'original."])
        other = "Nouveau solde 1 350,00\nCOMPTE N° 2\n05/01/2026 VIR E 20,00 60,00\n06/01/2026 VIR F 10,00 70,00\nNouveau solde 70,00\n"
        answer = statement(("2026-01-05", 100), ("2026-01-06", 300), ("2026-01-07", -50), ("2026-01-05", 20), ("2026-01-06", 10))
        self.assertEqual(check(answer, "".join(rows) + other).notes, [], "another account starts from another balance")

    def test_only_the_debits_carry_a_sign(self):
        text = "05/01/2026 VIR A 100,00\n06/01/2026 CB B -20,00\n07/01/2026 VIR C 30,00\n"
        self.assertEqual(check(statement(("2026-01-05", 100), ("2026-01-06", -20), ("2026-01-07", 30)), text).notes, [])
        self.assertEqual(check(statement(("2026-01-05", -100), ("2026-01-06", -20), ("2026-01-07", -30)), text).notes,
                         ["Sens contraire au signe imprimé (05/01/2026 100,00 € ; 07/01/2026 30,00 €) : à vérifier sur l'original."])

    def test_a_transfer_taken_back_says_nothing_of_the_other_amounts_when_the_balances_agree(self):
        text = "Relevé\nAncien solde 100,00\n05/01/2026 CB A 20,00\n06/01/2026 VIR B 100,00\n07/01/2026 VIR B ANNULE -50,00\nNouveau solde 130,00\n"
        self.assertEqual(check(statement(("2026-01-05", -20), ("2026-01-06", 100), ("2026-01-07", -50)), text).notes, [])

    def test_the_same_amount_in_and_out_under_one_date(self):
        text = "05/01/2026 VIR A +100,00\nCB B -100,00\n06/01/2026 VIR C +300,00\n"
        self.assertEqual(check(statement(("2026-01-05", -100), ("2026-01-05", 100), ("2026-01-06", 300)), text).notes, [])

    def test_two_accounts_whose_rows_are_not_recognised(self):
        account = "Ancien solde {},00\nReçu de A le 5 décembre 2025 | 100,00\nEnvoyé à B le 6 décembre 2025 | 30,00\nNouveau solde {},00\n"
        text, answer = account.format(10, 80) + account.format(500, 570), [("2025-12-05", 100), ("2025-12-06", -30)] * 2
        self.assertEqual(check(statement(*answer), text).notes, [])
        self.assertIn("écart de 60,00 €", check(statement(*answer[:3], ("2025-12-06", 30)), text).notes[0])

    def test_an_empty_answer(self):
        d = document_from_dict({"doc_type": "bank_statement", "bank": {"year": 2026, "lines": []}})
        self.assertIn("Aucun mouvement lu", check(d, STATEMENT).notes[0])


class Urssaf(unittest.TestCase):
    def recap(self, amount):
        return document_from_dict({"doc_type": "urssaf_recap", "urssaf": {"year": 2026, "versement_liberatoire": False,
                                   "quarters": [{"quarter": "T1", "category": "BNC", "amount": amount}, {"quarter": "T2", "category": "BNC", "amount": 0}]}})

    def test_amounts_must_be_printed(self):
        text = "T1 2026 - Prestations de services (BNC) 3000.00 EUR\nT2 2026 0.00 EUR"
        self.assertEqual(check(self.recap(3000), text).verified, ["Montants retrouvés dans le document."])
        self.assertIn("T1 3 600,00 €", check(self.recap(3600), text).notes[0])


class Neutral(unittest.TestCase):
    def test_other_documents_and_empty_text_are_left_alone(self):
        d = document_from_dict({"doc_type": "expense", "invoice": None})
        self.assertEqual((check(d, "Ticket 12,00").notes, d.verified), ([], []))
        self.assertEqual(check(invoice(total_ht=1), "").notes, [])

    def test_verified_survives_the_round_trip_through_the_page(self):
        d = check(invoice(), INVOICE)
        self.assertEqual(document_from_dict(d.to_dict()).verified, d.verified)

    def test_no_false_alarm_on_the_synthetic_dossiers(self):
        root = os.path.join(os.path.dirname(__file__), "..", "testset", "cases")
        for path in sorted(glob.glob(os.path.join(root, "*", "*.pdf"))):
            with self.subTest(os.path.relpath(path, root)):
                text = extract_baseline.text_of(path)                     # its columns are lost: the answer is compared with what the site gives the model
                self.assertEqual(check(extract_baseline._parse(text, path), pdf_text(path)).notes, [])


if __name__ == "__main__":
    unittest.main()
