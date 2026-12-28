"""Seam: extract_csv.extract_from_bytes(data, name) -> Document (bank_statement).
Run from impia/: python -m unittest discover -s pipeline -t .

Fixtures are shaped like the exports first testers will bring (Qonto, Revolut Business, N26, Boursorama, a
Crédit-Agricole-style file, a headerless LCL-style file, a Société-Générale-style file). Column names come from
public help pages and third-party importers checked on 2026-12-09, not from real customer files; the point is the
behaviour each one exercises: encoding fallback, preamble lines, column choice, status filtering, sign columns."""
import time, unittest
from unittest.mock import patch
from pipeline import extract_csv
from pipeline.extract_csv import _num
from pipeline.schema import DOUBTFUL


def read(text: str, name="export.csv", encoding="utf-8"):
    return extract_csv.extract_from_bytes(text.encode(encoding), name)


def pairs(doc):
    return [(l.date, l.amount) for l in doc.bank.lines]


class Amounts(unittest.TestCase):
    def test_french_and_english_separators(self):
        self.assertEqual(_num("1 234,56 €"), 1234.56)
        self.assertEqual(_num("1.234,56"), 1234.56)
        self.assertEqual(_num("1,234.56"), 1234.56)
        self.assertEqual(_num("1,234,567"), 1234567.0)
        self.assertEqual(_num("12,50"), 12.5)
        self.assertEqual(_num("-49.99"), -49.99)

    def test_signs_and_currency_tokens(self):
        self.assertEqual(_num("−12,50"), -12.5)        # unicode minus
        self.assertEqual(_num("(12,50)"), -12.5)
        self.assertEqual(_num("12,50-"), -12.5)
        self.assertEqual(_num("+1 200,00"), 1200.0)
        self.assertEqual(_num("12.00 EUR"), 12.0)
        self.assertEqual(_num("1 200,00 €"), 1200.0)
        self.assertIsNone(_num(""))
        self.assertIsNone(_num("n/a"))

    def test_thousands_are_groups_of_three_under_one_mark(self):
        for text in ("1'640,00", "1’640,00", "1?640,00", "1.640,00", "1,640.00", "1 640", "1640,", "EUR 1 640,00", "1 640,00 euros"):       # « ? »: a narrow space lost by Windows-1252
            self.assertEqual(_num(text), 1640.0, text)
        for text in ("1.640.00", "1640.00.", "1,640,00", "16 40,00", "12€50", "1640,-", "1640.-", "€", "-", "9" * 12):       # an amount a hundred times too high is worse than none
            self.assertIsNone(_num(text), text)


class Layouts(unittest.TestCase):
    def test_existing_debit_credit_layout_unchanged(self):
        doc = read("Date;Libellé;Débit;Crédit\n28/03/2026;VIR BOUTIQUE C26-01;;702,00\n31/03/2026;VIR SORTANT AV26-01;72,00;\n")
        self.assertEqual(pairs(doc), [("2026-03-28", 702.0), ("2026-03-31", -72.0)])
        self.assertEqual(doc.bank.year, 2026)

    def test_qonto_simple_export(self):
        doc = read("Settlement date (UTC),Counterparty name,Total amount (incl. VAT)\n"
                   "04-03-2026 10:22:11,ACME SARL,1200.00\n10-03-2026 09:00:00,URSSAF,-310.50\n")
        self.assertEqual(pairs(doc), [("2026-03-04", 1200.0), ("2026-03-10", -310.5)])
        self.assertEqual(doc.bank.lines[0].label, "ACME SARL")

    def test_qonto_full_export_french(self):
        doc = read("Statut;Date de règlement (UTC);Date d'émission (UTC);Nom de la contrepartie;Type d'opération;Sens;"
                   "Montant total (TTC);Devise;Montant TVA;Référence\n"
                   "Réglé;04-03-2026 10:22:11;03-03-2026 18:00:00;ACME SARL;Virement;Crédit;1 200,00;EUR;0,00;Facture F-2026-07\n"
                   "Rejeté;05-03-2026 10:00:00;05-03-2026 09:00:00;CLIENT X;Virement;Crédit;500,00;EUR;0,00;F-2026-08\n"
                   "Réglé;10-03-2026 09:00:00;10-03-2026 09:00:00;URSSAF;Prélèvement;Débit;310,50;EUR;0,00;\n")
        self.assertEqual(pairs(doc), [("2026-03-04", 1200.0), ("2026-03-10", -310.5)])     # rejected row dropped
        self.assertEqual(doc.bank.lines[0].label, "ACME SARL Facture F-2026-07")            # reference appended
        self.assertTrue(any("1 ligne" in n and "statut" in n for n in doc.notes), doc.notes)

    def test_revolut_business_state_and_amount_columns(self):
        doc = read("Date started (UTC),Date completed (UTC),ID,Type,State,Description,Reference,Payer,Orig currency,"
                   "Orig amount,Payment currency,Amount,Total amount,Fee,Balance\n"
                   "2026-02-01 08:00:00,2026-02-02 09:00:00,abc,TRANSFER,COMPLETED,Payment from ACME,F-2026-03,ACME,EUR,"
                   "1200.00,EUR,1200.00,1200.00,0.00,5200.00\n"
                   "2026-02-03 08:00:00,2026-02-03 09:00:00,def,CARD_PAYMENT,REVERTED,Amazon,,,USD,-54.50,EUR,-50.00,-50.00,0.00,5200.00\n"
                   "2026-02-05 08:00:00,2026-02-05 08:00:00,ghi,TRANSFER,COMPLETED,To URSSAF,,,EUR,-310.50,EUR,-310.50,"
                   "-310.50,0.00,4889.50\n")
        self.assertEqual(pairs(doc), [("2026-02-02", 1200.0), ("2026-02-05", -310.5)])     # completed date, reverted dropped
        self.assertEqual(doc.bank.lines[0].label, "Payment from ACME F-2026-03")

    def test_n26_amount_eur_not_original_amount(self):
        doc = read('"Booking Date","Value Date","Partner Name","Partner Iban","Type","Payment Reference","Account Name",'
                   '"Amount (EUR)","Original Amount","Original Currency","Exchange Rate"\n'
                   '"2026-05-02","2026-05-03","ACME SARL","FR7612345","Credit Transfer","Facture F-2026-12","Main Account",'
                   '"1200.0","","",""\n'
                   '"2026-05-03","2026-05-04","Amazon","","MasterCard Payment","","Main Account","-49.99","-54.5","USD","1.09"\n')
        self.assertEqual(pairs(doc), [("2026-05-02", 1200.0), ("2026-05-03", -49.99)])     # booking date, not value date
        self.assertEqual(doc.bank.lines[0].label, "ACME SARL Facture F-2026-12")

    def test_boursorama_amount_not_balance(self):
        doc = read("dateOp;dateVal;label;category;categoryParent;supplierFound;amount;accountNum;accountLabel;accountBalance\n"
                   '2026-06-01;2026-06-02;VIR SEPA ACME SARL F-2026-15;Virements reçus;Revenus;;"1 200,00";00040123456;COMPTE PRO;"5 432,10"\n'
                   '2026-06-02;2026-06-03;CARTE 01/06 AMAZON;Achats;Dépenses;AMAZON;"-49,99";00040123456;COMPTE PRO;"5 382,11"\n')
        self.assertEqual(pairs(doc), [("2026-06-01", 1200.0), ("2026-06-02", -49.99)])

    def test_credit_agricole_style_cp1252_with_preamble(self):
        text = ("Téléchargement du 09/12/2026;;;\nCompte Courant Pro n° 12345678901;;;\nSolde au 09/12/2026 : 5 432,10 €;;;\n;;;\n"
                "Date;Libellé;Débit euros;Crédit euros\n"
                '02/07/2026;VIR SEPA ACME SARL /F-2026-18;;"1 200,00"\n03/07/2026;PRLV SEPA URSSAF;"310,50";\n')
        doc = read(text, encoding="cp1252")
        self.assertEqual(pairs(doc), [("2026-07-02", 1200.0), ("2026-07-03", -310.5)])
        self.assertEqual(doc.bank.lines[0].label, "VIR SEPA ACME SARL /F-2026-18")
        self.assertTrue(any("4 lignes" in n and "en-tête" in n for n in doc.notes), doc.notes)

    def test_societe_generale_style_detail_column(self):
        text = ("Compte : 00012345678 ;\nDate de début : 01/01/2026 ;\nDate de fin : 31/12/2026 ;\n\n"
                "Date de l'opération;Libellé;Détail de l'écriture;Montant de l'opération;Devise\n"
                "04/09/2026;VIR RECU ACME SARL;REF F-2026-24;1 200,00;EUR\n07/09/2026;PRELEVEMENT URSSAF;ECHEANCE T3;-310,50;EUR\n")
        doc = read(text, encoding="cp1252")
        self.assertEqual(pairs(doc), [("2026-09-04", 1200.0), ("2026-09-07", -310.5)])
        self.assertEqual(doc.bank.lines[0].label, "VIR RECU ACME SARL REF F-2026-24")

    def test_lcl_style_without_header(self):
        doc = read("02/08/2026;-49,99;Carte;CB AMAZON 01/08;;\n05/08/2026;1200,00;Virement;VIR ACME SARL F-2026-21;;\n")
        self.assertEqual(pairs(doc), [("2026-08-02", -49.99), ("2026-08-05", 1200.0)])
        self.assertEqual(doc.bank.lines[1].label, "VIR ACME SARL F-2026-21")
        self.assertTrue(any("sans en-tête" in n for n in doc.notes), doc.notes)

    def test_sign_column_with_d_c_values(self):
        doc = read("Date;Libellé;Montant;Sens\n01/10/2026;VIR ACME;1200,00;C\n02/10/2026;PRLV URSSAF;310,50;D\n")
        self.assertEqual(pairs(doc), [("2026-10-01", 1200.0), ("2026-10-02", -310.5)])

    def test_tab_separated_with_bom(self):
        doc = read("﻿Date\tLibellé\tMontant\n01/11/2026\tVIR ACME\t1 200,00\n")
        self.assertEqual(pairs(doc), [("2026-11-01", 1200.0)])

    def test_utf16_export_is_decoded(self):
        doc = read("Date\tLibellé\tMontant\n01/11/2026\tVIR ACME\t1 200,00\n", encoding="utf-16")
        self.assertEqual(pairs(doc), [("2026-11-01", 1200.0)])

    def test_unrecognised_columns_leave_no_bank(self):
        doc = read("Nom;Prénom;Ville\nDupont;Jean;Antony\n")
        self.assertIsNone(doc.bank)
        self.assertTrue(any("colonnes non reconnues" in n for n in doc.notes), doc.notes)

    def test_totals_and_repeated_header_lines_are_skipped(self):
        doc = read("Date;Libellé;Montant\n01/11/2026;VIR ACME;1 200,00\nDate;Libellé;Montant\n02/11/2026;CB AMAZON;-49,99\n"
                   "Total;;1 150,01\n")
        self.assertEqual(pairs(doc), [("2026-11-01", 1200.0), ("2026-11-02", -49.99)])


class ReviewFindings(unittest.TestCase):
    """Defects found by the spec review of 2026-12-10, each with the input that triggered it."""

    def test_sign_column_words_and_unknown_values(self):
        doc = read("Date;Libellé;Montant;Sens\n01/10/2026;VIR ACME;1200,00;Dépôt\n02/10/2026;PRLV URSSAF;310,50;Sortie\n"
                   "03/10/2026;CB AMAZON;-49,99;-\n04/10/2026;VIR CLIENT;800,00;?\n")
        self.assertEqual(pairs(doc), [("2026-10-01", 1200.0), ("2026-10-02", -310.5), ("2026-10-03", -49.99), ("2026-10-04", 800.0)])

    def test_type_de_mouvement_is_not_a_sign_column(self):
        doc = read("Date;Libellé;Type de mouvement;Montant\n02/10/2026;PRLV URSSAF;Prélèvement;-310,50\n03/10/2026;CB AMAZON;Carte;-49,99\n")
        self.assertEqual(pairs(doc), [("2026-10-02", -310.5), ("2026-10-03", -49.99)])

    def test_date_column_is_not_numero_d_operation(self):
        doc = read("Date comptable;Numéro d'opération;Libellé;Débit;Crédit\n03/11/2026;00012345;VIR ACME;;1 200,00\n")
        self.assertEqual(pairs(doc), [("2026-11-03", 1200.0)])
        doc = read("Date de transaction;Mode de règlement;Libellé;Montant\n03/11/2026;Virement;VIR ACME;1 200,00\n")
        self.assertEqual(pairs(doc), [("2026-11-03", 1200.0)])

    def test_revolut_french_headers_use_the_end_date(self):
        doc = read("Date de début (UTC),Date de fin (UTC),Description,Montant,État\n2026-02-01 08:00:00,2026-02-02 09:00:00,Paiement de ACME,1200.00,TERMINÉ\n")
        self.assertEqual(pairs(doc), [("2026-02-02", 1200.0)])

    def test_french_month_names_iso_millis_and_us_dates(self):
        doc = read("Date;Libellé;Montant\n12 janv. 2026;VIR ACME;100,00\n3 février 2026;VIR ACME;200,00\n2026-10-01 08:00:00.000;VIR ACME;300,00\n")
        self.assertEqual(pairs(doc), [("2026-01-12", 100.0), ("2026-02-03", 200.0), ("2026-10-01", 300.0)])
        doc = read("Date,Description,Amount\n10/25/2026,Payment,100.00\n01/05/2026,Payment,200.00\n")   # a 25 as the second number: month first
        self.assertEqual(pairs(doc), [("2026-10-25", 100.0), ("2026-01-05", 200.0)])

    def test_recognised_header_without_dated_rows_gives_no_bank(self):
        doc = read("Date;Libellé;Montant\nsemaine 1;VIR ACME;100,00\nsemaine 2;VIR ACME;200,00\n")
        self.assertIsNone(doc.bank)
        self.assertTrue(any("aucune ligne datée" in n for n in doc.notes), doc.notes)

    def test_title_line_mentioning_operations_and_credit_is_not_the_header(self):
        doc = read("Relevé des opérations - Crédit Agricole;;;\nDate;Libellé;Débit euros;Crédit euros\n02/07/2026;VIR ACME;;850,00\n")
        self.assertEqual(pairs(doc), [("2026-07-02", 850.0)])

    def test_headerless_row_with_reglement_and_credit_words_stays_data(self):
        doc = read("02/08/2026;-49,99;Carte;PRLV REGLEMENT ECHEANCE CREDIT AUTO;;\n05/08/2026;1200,00;Virement;VIR ACME F-2026-21;;\n")
        self.assertEqual(pairs(doc), [("2026-08-02", -49.99), ("2026-08-05", 1200.0)])

    def test_headerless_debit_credit_pair(self):
        doc = read("02/08/2026;CB AMAZON;49,99;\n05/08/2026;VIR ACME;;1200,00\n")
        self.assertEqual(pairs(doc), [("2026-08-02", -49.99), ("2026-08-05", 1200.0)])

    def test_label_nom_du_partenaire(self):
        doc = read("Date;Nom du partenaire;Montant (EUR)\n02/08/2026;ACME SARL;1200,00\n")
        self.assertEqual(doc.bank.lines[0].label, "ACME SARL")

    def test_total_line_with_a_date_is_skipped(self):
        doc = read("Date;Libellé;Montant\n01/11/2026;VIR ACME;1 200,00\n30/11/2026;Solde au 30/11/2026;1 150,01\n")
        self.assertEqual(pairs(doc), [("2026-11-01", 1200.0)])

    def test_feminine_status_values_are_dropped(self):
        doc = read("Statut;Date;Libellé;Montant\nRejetée;01/11/2026;VIR X;500,00\nRefusée;02/11/2026;VIR Y;600,00\nRéglée;03/11/2026;VIR ACME;700,00\n")
        self.assertEqual(pairs(doc), [("2026-11-03", 700.0)])

    def test_utf16_without_bom(self):
        data = "Date\tLibellé\tMontant\n01/11/2026\tVIR ACME\t1 200,00\n".encode("utf-16-le")
        doc = extract_csv.extract_from_bytes(data, "x.csv")
        self.assertEqual(pairs(doc), [("2026-11-01", 1200.0)])


class Bounds(unittest.TestCase):
    def test_a_header_of_any_size_is_read_at_once(self):
        start = time.perf_counter()
        doc = read("date;client;montant;" + ";".join(f"c{i}" for i in range(20_000)) + "\n05/01/2026;ACME;10,00\n")
        self.assertIsNone(doc.bank)
        self.assertIn("20003 colonnes", doc.notes[0])
        self.assertEqual(len(read("date;client;montant" + ";" * 5000 + "\n05/01/2026;ACME;10,00\n").bank.lines), 1)        # a sheet formatted to the end
        self.assertEqual(len(read("date;client;montant;" + "restant payé " * 80_000 + "\n05/01/2026;ACME;10,00\n").bank.lines), 1)
        self.assertLess(time.perf_counter() - start, 1)

    def test_headerless_file_with_hundreds_of_columns_is_not_scanned(self):
        doc = read(";" * 4000 + "\n" + "\n".join("a;b" for _ in range(50)), "wide.csv")
        self.assertIsNone(doc.bank)
        self.assertTrue(any("colonnes non reconnues" in n for n in doc.notes))

    def test_more_movements_than_the_server_accepts_is_refused_here_not_at_the_end_of_the_dossier(self):
        doc = read("Date;Libellé;Montant\n" + "05/01/2026;VENTE EN LIGNE;10,00\n" * 10_001)
        self.assertIsNone(doc.bank)
        self.assertIn("10 000", doc.notes[0])

    def test_a_table_longer_than_any_export_is_refused_before_it_is_read(self):
        with patch.object(extract_csv, "MAX_ROWS", 3), patch.object(extract_csv, "_read_rows", side_effect=AssertionError("read")):
            for text in ("Date;Libellé;Montant\n" + "x;y;\n" * 4, "05/01/2026;ACME;1200,00\n" * 4):
                self.assertIn("exportez une période plus courte", read(text).notes[0])

    def test_a_label_continued_on_thousands_of_lines_stays_short(self):
        doc = read("Date;Libellé;Montant\n05/01/2026;VIR ACME;10,00\n" + (";" + "X" * 200 + ";\n") * 5_000)
        self.assertLess(len(doc.bank.lines[0].label), 1_000)


def credits(doc):
    return [(l.label, l.amount) for l in doc.bank.lines if l.amount > 0]


class Confidence(unittest.TestCase):
    """A doubt reaches the user in amber through a confidence below DOUBTFUL, with its sentence first in the notes."""

    def assertSure(self, doc):
        self.assertIsNotNone(doc.bank, doc.notes)
        self.assertGreaterEqual(doc.confidence, DOUBTFUL, doc.notes)

    def assertDoubt(self, doc, *words):
        self.assertIsNotNone(doc.bank, doc.notes)
        self.assertLess(doc.confidence, DOUBTFUL, doc.notes)
        for w in words:
            self.assertIn(w, doc.notes[0])

    def assertRefused(self, doc, *words):
        self.assertIsNone(doc.bank, doc.bank and doc.bank.lines[:5])
        for w in words:
            self.assertIn(w, doc.notes[0])


class Lcl(Confidence):
    """LCL gives no titles; the first and the last line are the balances (four cells), the movements have eight cells: money out
    is described in the fifth, money in in the sixth (layout read in github.com/Laclaverie/expense-tracker, pull 3)."""
    FILE = ("01/01/2026;4210,55;;01234 012345A\n"
            "05/01/2026;-12,3;Carte;;CB  PAPETERIE FICT   03/01/26;;9;Divers\n"
            "12/01/2026;1200;Virement;;;VIR SEPA ACME CONSEIL F-2026-01;;\n"
            "20/01/2026;-300;Virement;;VIR SEPA CAMILLE FICTIVE;;;\n"
            "15/03/2026;800;Virement;;;VIR SEPA BETA STUDIO F-2026-02;;\n"
            "18/03/2026;-60,00;Retrait DAB;;;CB RETRAIT DU 17/03/26 PARIS;;Liquide\n"
            "31/03/2026;5838,25;;01234 012345A\n")
    PAID = [("VIR SEPA ACME CONSEIL F-2026-01", 1200.0), ("VIR SEPA BETA STUDIO F-2026-02", 800.0)]

    def test_the_two_balance_lines_are_not_income_and_prove_the_reading(self):
        doc = read(self.FILE)
        self.assertSure(doc)
        self.assertEqual(credits(doc), self.PAID)
        self.assertEqual(len(doc.bank.lines), 5)
        self.assertTrue(any("Solde recalculé" in v for v in doc.verified), doc.verified)

    def test_card_payments_do_not_hide_the_text_of_the_transfers(self):
        cards = "".join(f"{d:02d}/02/2026;-10,50;Carte;;CB  COMMERCE FICTIF NUMERO {d} A PARIS  {d:02d}/02/26;;9;Divers\n" for d in range(1, 29))
        lines = self.FILE.splitlines(keepends=True)
        doc = read("".join(lines[:4]) + cards + "".join(lines[4:6]) + "31/03/2026;5544,25;;01234 012345A\n")
        self.assertSure(doc)
        self.assertEqual(credits(doc), self.PAID)

    def test_balance_lines_padded_by_a_spreadsheet_or_only_one_of_them(self):
        self.assertEqual(credits(read(self.FILE.replace("012345A", "012345A;;;;"))), self.PAID)
        self.assertEqual(credits(read(self.FILE.split("\n", 1)[1])), self.PAID)

    def test_the_label_is_not_the_kind_of_movement(self):
        doc = read("12/01/2026;1200,00;Virement;;ACME\n13/01/2026;800,00;Virement;;BETA\n14/01/2026;-20,00;Virement;;GAMMA\n")
        self.assertEqual([l for l, _ in credits(doc)], ["ACME", "BETA"])

    def test_balances_that_do_not_add_up_are_said_with_the_gap(self):
        doc = read(self.FILE.replace("15/03/2026;800;", "15/03/2026;500;"))
        self.assertDoubt(doc, "solde", "300,00 €")


class Titles(Confidence):
    def test_unknown_titles_are_refused_and_quoted_never_guessed(self):
        doc = read("Date;Libellé;Solde;Mouvement\n05/01/2026;Client A;5300,00;300,00\n06/01/2026;Client B;5610,00;310,00\n")
        self.assertRefused(doc, "colonnes non reconnues", "« Mouvement »")
        doc = read("Jour;Qui;N°;Combien\n05/01/2026;ACME;2026001;1200\n06/01/2026;BETA;2026002;800\n")
        self.assertRefused(doc, "colonnes non reconnues", "« Combien »")

    def test_the_words_of_a_livre_des_recettes_are_known(self):
        for text, expected in (
                ("Date;N° facture;Client;Prestation;HT;TVA;TTC\n05/01/2026;2026001;ACME;Conseil;1000,00;200,00;1200,00\n", 1000.0),
                ("Date;Libellé;Montant HT;Montant TVA;Montant TTC\n05/01/2026;ACME;1000,00;200,00;1200,00\n", 1000.0),
                ("Date;Client;Prestation;Quantité;Prix unitaire;Total\n05/01/2026;ACME;Conseil;3;50,00;150,00\n", 150.0),
                ("N°;Date;Client;Prestation;Total\n1;05/01/2026;ACME;Conseil;1200,00\n", 1200.0),
                ("Date;Client;Montant\n05/01/2026;ACME;1200,00\n", 1200.0),
                ("Date;Désignation;Recettes\n05/01/2026;ACME;1200,00\n", 1200.0),
                ("Date d'encaissement;Client;Montant facturé;Montant encaissé\n05/01/2026;ACME;1500,00;1200,00\n", 1200.0)):
            with self.subTest(text.split("\n")[0]):
                doc = read(text)
                self.assertSure(doc)
                self.assertEqual(pairs(doc), [("2026-01-05", expected)])

    def test_receipts_and_expenses_columns_in_any_order(self):
        for out, into in (("Dépenses", "Recettes"), ("Sorties", "Entrées"), ("Décaissements", "Encaissements"), ("Montant dépenses", "Montant recettes"),
                          ("Montant débit", "Montant crédit")):
            for first, second, rows in ((out, into, "05/01/2026;ACME;;1200,00\n12/01/2026;Papier;80,00;\n"), (into, out, "05/01/2026;ACME;1200,00;\n12/01/2026;Papier;;80,00\n")):
                with self.subTest(first=first, second=second):
                    self.assertEqual(pairs(read(f"Date;Libellé;{first};{second}\n{rows}")), [("2026-01-05", 1200.0), ("2026-01-12", -80.0)])

    def test_the_payment_date_wins_over_the_invoice_date(self):
        doc = read("N° facture;Date facture;Client;Libellé;Montant;Date d'encaissement\nF-1;20/12/2025;ACME;Conseil;1200,00;12/01/2026\n"
                   "F-3;18/12/2026;GAMMA;Conseil;900,00;10/01/2027\n")
        self.assertSure(doc)
        self.assertEqual(pairs(doc), [("2026-01-12", 1200.0), ("2027-01-10", 900.0)])

    def test_invoice_dates_alone_are_a_doubt(self):
        self.assertDoubt(read("N° facture;Date facture;Client;Montant\nF-1;20/12/2025;ACME;1200,00\n"), "« Date facture »", "encaissement")

    def test_two_amount_columns_that_nothing_separates_are_refused(self):
        self.assertRefused(read("Date;Client;Recettes CB;Recettes espèces\n05/01/2026;ACME;1200,00;\n06/01/2026;BETA;;80,00\n"), "« Recettes CB »")
        self.assertRefused(read("Date;Libellé;Montant;Devise;Montant;Devise\n05/01/2026;ACME;1300,00;USD;1200,00;EUR\n"), "« Montant »")

    def test_receipts_next_to_expenses_on_one_sheet(self):
        rows = [["RECETTES", "", "", "", "DÉPENSES", "", ""], ["Date", "Libellé", "Montant", "", "Date", "Libellé", "Montant"],
                ["12/01/2026", "ACME", "1200,00", "", "05/01/2026", "Papier", "12,30"], ["", "", "", "", "09/02/2026", "Train", "90,00"]]
        for table in (rows, [r[4:] + [""] + r[:3] for r in rows]):
            self.assertEqual(pairs(read("\n".join(map(";".join, table)))), [("2026-01-12", 1200.0)])
        self.assertRefused(read("\n".join(map(";".join, rows[1:]))), "deux tableaux")

    def test_a_journal_or_the_sales_of_a_payment_platform_are_not_a_statement(self):
        journal = read("Code journal;Date comptable;Numéro de compte général;Libellé de l'écriture;Montant débit en EUR;Montant crédit en EUR\n"
                       "BQ;12/01/2026;512000;ACME;1200,00;\nBQ;12/01/2026;411000;ACME;;1200,00\n")
        self.assertRefused(journal, "journal comptable", "relevé")
        for text in ("Date,Name,Type,Status,Currency,Gross,Fee,Net,Shipping and Handling Amount\n12/01/2026,ACME,Payment,Completed,EUR,1200.00,-35.15,1164.85,0.00\n",
                     '"Date","Nom","Type","État","Devise","Avant commission","Commission","Net","Montant de l\'assurance"\n"12/01/2026","ACME","Paiement","Terminé","EUR","1.200,00","-35,15","1.164,85","0,00"\n',
                     "id,Created date (UTC),Amount,Amount Refunded,Currency,Description,Fee,Status\nch_1,2026-01-12 09:00:00,1200.00,0.00,eur,F-1,18.25,Paid\n",
                     "Date,Type du mouvement,Status,Description,Montant total,Prix net,Montant du pourboire,Frais\n12/01/2026 09:00,Vente,Réussie,Séance,60.00,60.00,0.00,1.05\n"):
            with self.subTest(text[:40]):
                self.assertRefused(read(text), "plateforme", "relevé de votre banque")

    def test_a_list_of_purchases_is_not_income(self):
        self.assertRefused(read("Date;Fournisseur;N° facture;Montant HT;TVA;Montant TTC\n05/01/2026;Papeterie;A-1;100,00;20,00;120,00\n"), "achats")
        self.assertRefused(read("Date;Libellé;Montant\n05/01/2026;Papier;100,00\n", "depenses-2026.csv"), "achats")
        self.assertRefused(read("Date;Libellé;Montant\n05/01/2026;Train;100,00\n", "Notes de frais.csv"), "achats")
        self.assertEqual(pairs(read("Date;Libellé;Montant;Cotisations;Frais\n05/01/2026;ACME;100,00;21,20;0,00\n")), [("2026-01-05", 100.0)])
        self.assertEqual(pairs(read("Date;Libellé;Montant\n05/01/2026;Papier;-100,00\n06/01/2026;ACME;900,00\n", "depenses-2026.csv")), [("2026-01-05", -100.0), ("2026-01-06", 900.0)])


class Register(Confidence):
    """The livre des recettes tells the same money as the statement: the rules compare it, they never add it."""

    def test_a_register_or_a_list_of_invoices_is_not_a_bank_statement(self):
        for header, name in (("Date d'encaissement;Référence;Client;Nature;Montant;Mode de règlement", "export.csv"),
                             ("Date;Référence;Client;Nature;Montant;Mode de règlement", "export.csv"), ("Date;Référence;Nom du client;Nature;Montant TTC;Mode", "export.csv"),
                             ("Date;Référence;Libellé;Nature;Montant;Mode", "Livre des recettes 2026.csv"), ("Date;Référence;Libellé;Nature;Montant;Mode", "C:\\Compta\\export_factures.csv"),
                             ("Date;Référence;Libellé;Nature;Recettes;Dépenses", "2026.csv"), ("Date;N° facture;Client;Nature;Crédit;Débit", "export.csv"),
                             ("Date;Client;Cotisations;Nature;Montant;Mode", "export.csv"), ("Date;Référence;Libellé;Nature;Montant;Mode", "devis-2026.csv")):
            with self.subTest(header, name=name):
                doc = read(f"{header}\n05/01/2026;F-1;ACME;Conseil;1200,00;\n", name)
                self.assertEqual((doc.doc_type, pairs(doc)), ("receipts_ledger", [("2026-01-05", 1200.0)]))

    def test_a_bank_export_stays_a_bank_statement(self):
        for header, name in (("Date;Libellé;Détail;Crédit;Débit", "recettes.csv"), ("Date;IBAN;Client;Montant;Solde", "export.csv"), ("Date;Libellé;Référence client;Montant;Devise", "export.csv"),
                             ("Date;Date de valeur;Libellé;Montant;Mode", "recettes.csv"), ("Date;Libellé;Détail;Montant;", "livres.csv")):
            with self.subTest(header, name=name):
                row = ["05/01/2026"] + ["1200,00" if h in ("Crédit", "Montant") else "EUR" if h == "Devise" else "" if h in ("Débit", "Solde", "") else "05/01/2026" if "Date" in h else "ACME" for h in header.split(";")[1:]]
                doc = read(header + "\n" + ";".join(row) + "\n", name)
                self.assertEqual((doc.doc_type, pairs(doc)), ("bank_statement", [("2026-01-05", 1200.0)]))

    def test_an_account_with_a_client_column_is_told_by_its_expenses(self):
        for text in ("Date;Client;Libellé;Montant\n05/01/2026;ACME;VIR;1200,00\n06/01/2026;;CB PAPIER;-80,00\n07/01/2026;;PRLV URSSAF;-210,00\n",
                     "Date;Client;Libellé;Débit;Crédit\n05/01/2026;ACME;VIR;;1200,00\n06/01/2026;;CB PAPIER;80,00;\n"):
            self.assertEqual(read(text).doc_type, "bank_statement")

    def test_the_client_and_the_invoice_number_join_the_label(self):
        doc = read("Date d'encaissement;N° de facture;Client;Nature de la prestation;Montant encaissé;Mode de règlement\n12/01/2026;F-2026-01;ACME;Conseil;1200,00;Virement\n")
        self.assertEqual(doc.bank.lines[0].label, "Conseil F-2026-01 ACME")

    def test_invoices_not_paid_yet_are_left_out_and_said(self):
        doc = read("Numéro;Date;Client;Total HT;Total TTC;Statut\nF-1;05/01/2026;ACME;1200,00;1200,00;Payée\nF-2;06/02/2026;BETA;800,00;800,00;Envoyée\nF-3;07/03/2026;GAMMA;500,00;500,00;En retard\n")
        self.assertSure(doc)
        self.assertEqual(pairs(doc), [("2026-01-05", 1200.0)])
        self.assertTrue(any("2 lignes ignorées" in n and "1 300,00 €" in n and "« Envoyée »" in n for n in doc.notes), doc.notes)
        for paid in ("Date de paiement", "Date de règlement", "Encaissé le"):
            doc = read(f"Numéro;Date facture;Client;Montant;{paid}\nF-1;20/12/2025;ACME;1200,00;05/01/2026\nF-2;06/02/2026;BETA;800,00;\n")
            self.assertSure(doc)
            self.assertEqual(pairs(doc), [("2026-01-05", 1200.0)])
            self.assertTrue(any("800,00 €" in n and f"« {paid} »" in n for n in doc.notes), doc.notes)


class BalanceWords(Confidence):
    DROP = ("Solde", "SOLDE AU 31/01/2026", "Solde au : 31/01/2026", "SOLDE CREDITEUR AU 31.01.2026", "SOLDE DEBITEUR AU 31 JANVIER 2026", "ANCIEN SOLDE", "Nouveau solde au 31/01/2026", "Solde précédent", "SOLDE INITIAL",
            "Solde final", "SOLDE INTERMEDIAIRE", "SOLDE EN EUROS", "Solde 1 234,56 €", "Solde : 1 234,56", "SOLDE DU COMPTE", "SOLDE DISPONIBLE", "Solde comptable", "Solde de fin de période", "Solde d'ouverture", "SOLDE OPERATIONS COURANTES",
            "SOLDE THEORIQUE", "Total", "TOTAUX", "Total :", "TOTAL DES MOUVEMENTS", "Total des opérations", "TOTAL CREDIT", "TOTAL DES CREDITS", "TOTAL DU MOIS", "Total général", "Total janvier", "Total 1er trimestre", "Total T1", "Total recettes",
            "Total encaissé", "Total annuel", "SOUS-TOTAL", "Sous-total mars", "REPORT", "REPORT A NOUVEAU", "Report solde précédent", "A REPORTER", "BALANCE", "Opening balance", "Closing balance", "Cumul", "Cumul annuel",
            "Solde en votre faveur", "Solde en cours", "Solde fin mars", "Solde au 1er janvier 2026", "Solde débiteur au 31/12/2025 : -120,50 €", "Total des encaissements du mois de mars 2026", "Total 2e trimestre 2026", "Total CA")
    KEEP = ("Solde site vitrine", "SOLDE FACTURE F-2026-02", "Solde facture 12", "SOLDE COMMANDE 45", "Solde prestation avril", "SOLDE MARIAGE AUBIN", "Solde à la livraison", "Solde en espèces", "Solde 2e tranche", "Solde 50 % site", "Solde (site vitrine)",
            "Total maintenance", "Total déco", "Solde de tout compte", "Solde cours mars", "Solde du 2e trimestre cours de maths", "Solde 50 %", "TOTAL FACTURE F-2026-02", "TOTAL ENERGIES SE", "TotalEnergies Marketing", "TOTAL FITNESS SARL", "REPORTERS SANS LIMITE", "Report annuel de mise en page", "Balance ton podcast, montage", "VIR SOLDE STAGE")

    def test_balances_and_totals_are_dropped_payments_that_start_with_the_same_word_are_not(self):
        for label in self.DROP + self.KEEP:
            with self.subTest(label):
                doc = read(f'Date;Libellé;Montant\n01/02/2026;VIR X;1,00\n12/03/2026;"{label}";100,00\n')
                self.assertEqual([l.label for l in doc.bank.lines], ["VIR X"] + [label] * (label in self.KEEP))

    def test_the_word_counts_in_the_label_not_in_the_client_or_type_column(self):
        doc = read("Date;Client;Libellé;Type;Montant\n03/02/2026;ACME;Site vitrine;Acompte;900,00\n10/04/2026;TOTAL;Site vitrine;Solde;2100,00\n")
        self.assertEqual([l.amount for l in doc.bank.lines], [900.0, 2100.0])
        doc = read("Date;N° de facture;Client;Nature;Montant\n12/01/2026;F-1;ACME;Conseil;1200,00\n31/03/2026;;Total 1er trimestre;;1200,00\n")
        self.assertEqual(pairs(doc), [("2026-01-12", 1200.0)])

    def test_the_second_half_of_a_job_is_a_payment_when_somebody_paid_it(self):
        doc = read("Date;Client;Prestation;Montant\n03/02/2026;ACME;Acompte;900,00\n10/04/2026;ACME;Solde;2100,00\n;;Total;3000,00\n")
        self.assertSure(doc)
        self.assertEqual([l.amount for l in doc.bank.lines], [900.0, 2100.0])

    def test_a_dated_sum_without_the_word_total_is_not_counted_and_said(self):
        doc = read("Date;Libellé;Montant\n12/01/2026;ACME;1200,00\n31/03/2026;;1200,00\n15/04/2026;BETA;850,50\n30/06/2026;T2;850,50\nTOTAL;;2050,50\n")
        self.assertEqual(pairs(doc), [("2026-01-12", 1200.0), ("2026-04-15", 850.5)])
        self.assertDoubt(doc, "2 montants", "2 050,50 €")
        self.assertDoubt(read("Date;Libellé;Montant\n12 janvier 2026;ACME;1200,00\n31 mars 2026;;1200,00\n"), "1 montant", "1 200,00 €")
        self.assertSure(read("Date;Libellé;Montant\n12/01/2026;ACME;1200,00\n15/04/2026;BETA;850,50\n;;2050,50\n"))
        self.assertEqual(len(read("Date;Libellé;Montant\n12/01/2026;;60,00\n13/01/2026;;60,00\n14/01/2026;;60,00\n").bank.lines), 3)      # nobody writes labels here
        doc = read("Date;Libellé;Montant\n12/01/2026;ACME;1200,00\n15/04/2026;BETA;850,50\n30/06/2026;Total facturé;2050,50\n")
        self.assertEqual([a for _, a in pairs(doc)], [1200.0, 850.5])
        self.assertDoubt(doc, "1 montant", "2 050,50 €")


    def test_a_sum_is_not_a_receipt_whatever_its_name(self):
        month = "Date;Libellé;Montant\n12/01/2026;ACME;1200,00\n20/01/2026;BETA;850,50\n25/01/2026;GAMMA;90,00\n31/01/2026;%s;2140,50\n"
        for name in ("CA janvier", "Mois de janvier 2026", "Trimestre 1", "À déclarer", "Déclaré URSSAF", "Montant du mois", "S/T janvier", "Janvier", "2026"):
            with self.subTest(name):
                doc = read(month % name)
                self.assertSure(doc)
                self.assertEqual(len(doc.bank.lines), 3)
        for name in ("", "Bon travail", "ACME et les autres"):                          # may be a receipt
            with self.subTest(name):
                doc = read(month % name)
                self.assertDoubt(doc, "1 montant", "2 140,50 €")
                self.assertEqual(len(doc.bank.lines), 3)
        quarters = "".join(f"{d:02d}/{m:02d}/2026;Client {m};{100 * m + d},00\n" for m in range(1, 7) for d in (1, 2))
        lines = quarters.splitlines(keepends=True)
        doc = read("Date;Libellé;Montant\n" + "".join("".join(lines[2 * i:2 * i + 2]) + f"28/{i + 1:02d}/2026;Recettes du mois;{200 * (i + 1) + 3},00\n" + (f"30/{i + 1:02d}/2026;T{i // 3 + 1};{600 * (i + 1) - 591},00\n" if i % 3 == 2 else "")
                                                       for i in range(6)))
        self.assertEqual(len(doc.bank.lines), 12, doc.bank.lines)                       # the second quarter follows three months already summed
        self.assertSure(doc)
        head = "Date;N° facture;Client;Montant;Mode\n"
        for where in ("28/%02d/2026;Ensemble;;%s;\n", "28/%02d/2026;;;%s;\n", ";Fin de mois;;%s;\n"):           # outside the label, or nowhere
            doc = read(head + "".join(f"05/{m:02d}/2026;F-{m};ACME;{100 * m},00;CB\n" + (f"06/{m:02d}/2026;G-{m};BETA;33,50;CB\n" if m > 1 else "") + where.replace("%02d", f"{m:02d}") % (f"{100 * m + 33},50" if m > 1 else "100,00")
                                         for m in range(1, 5)))
            self.assertEqual(sorted(a for _, a in pairs(doc)), [33.5, 33.5, 33.5, 100.0, 200.0, 300.0, 400.0], where)

    def test_what_is_not_all_paid_is_not_all_a_receipt(self):
        head = "Date;Client;%s\n05/01/2026;ACME;1000,00;%s\n06/02/2026;BETA;500,00;%s\n"
        for titles, a, b in (("Montant;Montant payé", "400,00", "500,00"), ("Montant TTC;Montant réglé", "400,00", "500,00"), ("Montant dû;Montant encaissé", "400,00", "500,00")):
            with self.subTest(titles):
                doc = read(head % (titles, a, b))
                self.assertSure(doc)
                self.assertEqual([a for _, a in pairs(doc)], [400.0, 500.0])
        for titles, a, b in (("Montant;Reste à payer", "600,00", "0,00"), ("Montant HT;Montant encaissé", "400,00", "600,00"), ("Total;Payé", "400,00", "500,00"), ("Montant;Réglé", "400 €", "oui"), ("Montant;Restant dû", "600,00", ""),
                             ("Montant;Acompte", "400,00", ""), ("Montant;Avoir", "150,00", ""), ("Montant;Payé", "", "oui"), ("Amount;Amount due", "600.00", "0.00")):
            with self.subTest(titles):
                doc = read(head % (titles, a, b))
                self.assertDoubt(doc, "1 ligne", f"« {titles.split(';')[1]} »", "1 000,00 €")
                self.assertEqual([a for _, a in pairs(doc)], [1000.0, 500.0])
        for titles, a, b in (("Montant;Payé", "non", "oui"), ("Montant;Total payé", "0,00", "500,00"), ("Montant;Facture réglée ?", "Non", "Oui"), ("Montant;Payée", "en attente", "x"), ("Montant;Facture payée", "NON", "OUI")):
            with self.subTest(titles):
                doc = read(head % (titles, a, b))
                self.assertSure(doc)
                self.assertEqual([a for _, a in pairs(doc)], [500.0])
                self.assertIn(f"1 ligne sans « {titles.split(';')[1]} », non comptée (1 000,00 €).", doc.notes)
        for titles, a, b in (("Montant;Payé", "oui", "x"), ("Montant;Payé", "", ""), ("Montant;Total payé", "1000,00", "500,00"), ("Montant;Réglé par", "CB", ""), ("Montant;Règlement", "CB", ""), ("Montant;Reste à payer", "", "0"), ("Montant;Payé", "07/01/2026", "08/02/2026")):
            with self.subTest(titles):
                doc = read(head % (titles, a, b))
                self.assertSure(doc)
                self.assertEqual([a for _, a in pairs(doc)], [1000.0, 500.0])

    def test_an_invoice_not_paid_yet_is_not_a_receipt_whatever_the_title_says(self):
        for title, a, b in (("Date règlement", "", "15/02/2026"), ("Payée le", "", "15/02/2026"), ("Paiement reçu le", "", "15/02/2026"), ("Situation", "Non payée", "Payée"), ("Paiement", "En attente", "Réglée"), ("Suivi", "Impayée", ""),
                            ("Paiement reçu", "non", "oui"), ("Réglé (oui/non)", "N", "O"), ("Payé", "FAUX", "VRAI")):
            with self.subTest(title):
                doc = read(f"N°;Date;Client;Montant;{title}\n1;05/01/2026;ACME;1000,00;{a}\n2;06/02/2026;BETA;500,00;{b}\n")
                self.assertSure(doc)
                self.assertEqual([a for _, a in pairs(doc)], [500.0])
                self.assertTrue(any("1 000,00 €" in n for n in doc.notes), doc.notes)
        for title, a, b in (("Situation", "Émise", "Payée"), ("Solde", "1000,00", "0,00"), ("Réglé (oui/non)", "", "x"), ("Règlements", "400,00", "500,00"), ("À recevoir", "600,00", ""), ("Paiement", "", "12/02/2026"), ("Reçu", "non", "oui"), ("Payé", "-", "oui"), ("Payé", "acompte 30 %", "oui")):
            with self.subTest(title):
                self.assertDoubt(read(f"N°;Date;Client;Montant;{title}\n1;05/01/2026;ACME;1000,00;{a}\n2;06/02/2026;BETA;500,00;{b}\n"), "1 ligne", "1 000,00 €")
        for title, a, b in (("Paiement", "Virement", "CB"), ("Solde", "1000,00", "1500,00"), ("Facturé", "non", "oui"), ("Remarque", "Non assujetti", ""), ("Type", "Acompte", "Solde"), ("URSSAF", "non payé", "payé"),
                            ("Paiement récurrent", "non", "non"), ("Payé en espèces", "non", "oui"), ("Cotisations payées", "non", "oui"), ("Statut URSSAF", "à déclarer", "payé"), ("Reçu envoyé", "non", "oui")):
            with self.subTest(title):
                doc = read(f"N°;Date;Client;Montant;{title}\n1;05/01/2026;ACME;1000,00;{a}\n2;06/02/2026;BETA;500,00;{b}\n")
                self.assertSure(doc)
                self.assertEqual(len(doc.bank.lines), 2)
        self.assertDoubt(read("Date;Client;Montant;Reste à encaisser\n05/01/2026;ACME;1000,00;600,00\n06/02/2026;BETA;500,00;0,00\n"), "1 ligne", "1 000,00 €")
        for title in ("Reste à encaisser", "Montant restant dû", "Montant dû", "À encaisser"):
            self.assertRefused(read(f"Date;Client;{title}\n05/01/2026;ACME;600,00\n"), "colonnes non reconnues")
        self.assertEqual(credits(read("Date;Client;Montant du versement\n05/01/2026;ACME;1000,00\n")), [("ACME", 1000.0)])
        doc = read("N°;Date;Nom du client;Montant HT;Montant TTC;Payée le\n1;05/01/2026;ACME;1000,00;1200,00;15/01/2026\n")             # « payee » is the client, in English
        self.assertEqual((doc.doc_type, credits(doc)), ("receipts_ledger", [("ACME", 1000.0)]))

    def test_a_unit_price_is_not_an_amount(self):
        for titles in ("Quantité;Montant unitaire", "Quantité;Prix", "Quantité;Prix unitaire"):
            self.assertRefused(read(f"Date;Client;{titles}\n05/01/2026;ACME;10;45,00\n"), "colonnes non reconnues")

    def test_the_pocket_of_a_neobank_is_not_the_account(self):
        for head, current, saved in (("Type,Product,Completed Date,Description,Amount,Currency,State", "Current", "Savings"), ("Type,Produit,Date de fin,Description,Montant,Devise,État", "Actuel", "Épargne")):
            doc = read(f"{head}\nTRANSFER,{current},2026-01-05,Payment from ACME,1000.00,EUR,COMPLETED\nTRANSFER,{current},2026-01-06,To EUR Vacances,-200.00,EUR,COMPLETED\n"
                       f"TRANSFER,{saved},2026-01-06,To EUR Vacances,200.00,EUR,COMPLETED\nINTEREST,{saved},2026-01-31,Interest,0.42,EUR,COMPLETED\n")
            self.assertSure(doc)
            self.assertEqual([a for _, a in pairs(doc)], [1000.0, -200.0])
            self.assertIn(f"2 lignes hors chiffre d'affaires (« {saved} »), non comptées (200,42 €).", doc.notes)
        for topup in ("Top-Up by *1234", "Recharge par *1234"):                         # from the card of the person
            doc = read(f"Type,Date de fin,Description,Montant,Devise,État\nVIREMENT,2026-01-05,Virement de ACME,1000.00,EUR,TERMINÉ\nRECHARGE,2026-01-20,{topup},300.00,EUR,TERMINÉ\n")
            self.assertSure(doc)
            self.assertEqual([a for _, a in pairs(doc)], [1000.0])
            self.assertIn(f"1 ligne hors chiffre d'affaires (« {topup} »), non comptée (300,00 €).", doc.notes)
        self.assertEqual(len(read("Date;Client;Produit;Montant\n05/01/2026;ACME;Coffret épargne;45,00\n").bank.lines), 1)

    def test_a_sum_that_is_wrong_is_still_not_a_receipt(self):
        rows = "".join(f"05/{m:02d}/2026;ACME;{100 * m},00\n06/{m:02d}/2026;Total Impact;{m},50\n28/{m:02d}/2026;Recettes {name};{101 * m + (m == 3)},50\n" for m, name in enumerate(("janvier", "février", "mars", "avril", "mai"), 1))
        doc = read("Date;Client;Montant\n" + rows)
        self.assertEqual([a for _, a in pairs(doc)], [100.0, 1.5, 200.0, 2.5, 300.0, 3.5, 400.0, 4.5, 500.0, 5.5])
        self.assertDoubt(doc, "« Recettes mars »", "304,50 €")

    def test_the_same_price_every_month_is_not_a_sum(self):
        for names in (("Janvier", "Février", "Mars"), ("Encaissement",) * 3, ("Recette", "Recette", "Recette")):
            doc = read("Date;Libellé;Montant\n" + "".join(f"28/{m:02d}/2026;{name};1200,00\n" for m, name in enumerate(names, 1)))
            self.assertSure(doc)
            self.assertEqual(len(doc.bank.lines), 3, names)
        self.assertDoubt(read("Date;Libellé;Montant\n28/01/2026;Janvier;60,00\n28/02/2026;Février;60,00\n28/03/2026;Mars;60,00\n31/03/2026;T1;180,00\n"), "1 montant", "180,00 €")
        self.assertEqual(len(read("Date;Libellé;Montant\n28/01/2026;Janvier;60,00\n28/02/2026;Février;60,00\n28/03/2026;Mars;120,00\n").bank.lines), 3)
        self.assertEqual(len(read("Date;Client;Montant\n28/01/2026;ACME;60,00\n29/01/2026;Total Impact;60,00\n").bank.lines), 2)
        doc = read("Date;Client;Prestation;Montant\n28/01/2026;ACME;Site;1200,00\n28/02/2026;BETA;Mars;1200,00\n")
        self.assertSure(doc)
        self.assertEqual(len(doc.bank.lines), 2)
        self.assertEqual(len(read("Date;Libellé;Montant\n03/02/2026;Acompte site;1000,00\n10/04/2026;Solde site;1000,00\n").bank.lines), 2)
        doc = read("Date;Libellé;Montant\n05/01/2026;VIR ACME;1200,00\n05/02/2026;VIR ACME 2;1200,00\n06/02/2026;VIR COMPTE PERSO;-1200,00\n05/03/2026;VIR ACME 3;1200,00\n")
        self.assertSure(doc)                                                    # the running balance of an account often equals the next receipt
        self.assertEqual(len(doc.bank.lines), 4)

    def test_a_total_that_adds_up_to_nothing_may_be_a_payment(self):
        self.assertDoubt(read("Date;Libellé;Montant\n12/01/2026;ACME;1200,00\n20/01/2026;TOTAL;1500,00\n"), "« TOTAL »", "1 500,00 €")
        for deposit, rest in ((900, 2100), (1000, 1000)):
            self.assertDoubt(read(f"Date;Libellé;Montant\n03/02/2026;Acompte;{deposit},00\n10/04/2026;Solde;{rest},00\n"), "« Solde »")
        for text in ("01/01/2026;Total 2026;2050,50\n12/01/2026;ACME;1200,00\n15/04/2026;BETA;850,50\n", "12/01/2026;ACME;1200,00\n31/01/2026;Solde;1200,00\n",
                     "12/01/2026;ACME;1200,00\n31/01/2026;Solde au 31/01/2026;5400,00\n", "12/01/2026;ACME;1200,00\n20/01/2026;TOTAL;-60,00\n"):
            with self.subTest(text):
                doc = read("Date;Libellé;Montant\n" + text)
                self.assertSure(doc)
                self.assertTrue(any("de solde ou de total, non comptée : «" in n for n in doc.notes), doc.notes)

class Direction(Confidence):
    def test_the_column_that_says_in_or_out_is_found_by_its_words(self):
        for title, out, into in (("Type", "Débit", "Crédit"), ("Type d'opération", "Débit", "Crédit"), ("Débit / Crédit", "D", "C"), ("Crédit/Débit", "D", "C"), ("Sens opération", "DB", "CR"), ("Sens du mouvement", "Débiteur", "Créditeur"),
                                 ("Direction", "OUT", "IN"), ("Transaction type", "DEBIT", "CREDIT"), ("Nature", "Dépense", "Recette"), ("Sens", "DB", "CR"), ("Sens", "Achat", "Vente"), ("Montant débit/crédit", "D", "C"),
                                 ("Sens", "Virement émis", "Virement reçu"), ("Mouvement", "Décaissement", "Encaissement"), ("Direction", "Sent", "Received")):
            with self.subTest(title, out=out):
                doc = read(f"Date;Libellé;Montant;{title}\n12/01/2026;VIR ACME;1200,00;{into}\n13/01/2026;LOYER;750,00;{out}\n")
                self.assertSure(doc)
                self.assertEqual(pairs(doc), [("2026-01-12", 1200.0), ("2026-01-13", -750.0)])

    def test_a_card_type_or_a_dash_is_not_a_direction(self):
        for title, word in (("Type de carte", "Debit"), ("Remarque", "-")):
            self.assertEqual([a for _, a in pairs(read(f"Date;Libellé;Montant;{title}\n03/02/2026;ACME;900,00;{word}\n10/04/2026;BETA;2100,00;{word}\n"))], [900.0, 2100.0])

    def test_unsigned_card_payments_are_not_income(self):
        doc = read("Date;Libellé;Montant\n12/01/2026;VIR ACME;1200,00\n13/01/2026;CB PAPETERIE;45,00\n14/01/2026;PRLV SEPA URSSAF;300,00\n")
        self.assertRefused(doc, "débit", "crédit")
        self.assertEqual([a for _, a in pairs(read("Date;Client;Libellé;Montant\n12/01/2026;ACME;Carte de visite;90,00\n"))], [90.0])
        self.assertEqual([a for _, a in pairs(read("Date;Libellé;Montant\n12/01/2026;VIR ACME;1200,00\n13/01/2026;PRLV SEPA REJETE EDF;45,00\n"))], [1200.0, 45.0])

    def test_a_direction_column_that_says_credit_everywhere_is_enough(self):
        for text in ("Date;Libellé;Montant;Sens\n12/01/2026;CB REMISE 0001;1200,00;Crédit\n", "settled_at,label,amount_cents,side\n2026-01-12,CB REMISE 0001,120000,credit\n"):
            doc = read(text)
            self.assertSure(doc)
            self.assertEqual([a for _, a in pairs(doc)], [1200.0])
        self.assertRefused(read("settled_at,label,amount_cents\n2026-01-12,CB PAPETERIE,120000\n"), "sans signe")

    def test_an_unknown_direction_word_is_a_doubt(self):
        self.assertDoubt(read("Date;Libellé;Montant;Sens\n12/01/2026;VIR ACME;1200,00;C\n13/01/2026;VIR BETA;800,00;?\n"), "« ? »", "800,00 €")

    def test_headerless_amounts_need_a_proof_too(self):
        self.assertRefused(read("12/01/2026;VIR ACME;1200,00;5200,00\n13/01/2026;VIR BETA;800,00;6000,00\n"), "sans ligne de titres")
        self.assertRefused(read("12/01/2026;VIR ACME;1200,00;\n13/01/2026;CB PAPIER;;80,00\n"), "sans ligne de titres")
        self.assertRefused(read("12/01/2026;2026001;ACME;1200\n13/01/2026;2026002;BETA;800\n"), "sans ligne de titres")
        neutral = "02/03/2026;MARTIN PAUL;900,00;\n09/03/2026;PAPETERIE CENTRALE;120,50;\n"           # a month of expenses whose crédit column is empty
        self.assertDoubt(read(neutral), "sans titres ni signe moins")
        self.assertSure(read(neutral, "livre des recettes.csv"))


class Unread(Confidence):
    """A row that looks like a movement and cannot be read is counted and said."""

    def test_rows_without_a_readable_date_or_amount(self):
        doc = read("Date;Libellé;Montant\n12/01/2026;VIR ACME;1200,00\n20/01/2026;GAMMA;~400\nmi-mars;EPSILON;100,00\n15/03/2026;VIR BETA;850,50\n")
        self.assertEqual([a for _, a in pairs(doc)], [1200.0, 850.5])
        self.assertDoubt(doc, "2 lignes", "« GAMMA »", "« EPSILON »", "100,00 €")
        self.assertDoubt(read("Date;Libellé;Montant\n12/01/2026;VIR ACME;1200,00\n;GAMMA;~400\n"), "1 ligne", "« GAMMA »")
        self.assertDoubt(read("Date;Libellé;Montant\n12/01/2026;VIR ACME;1200,00\n;;12€50\n"), "1 ligne sans date ou sans montant lisible")          # nothing else on the row
        self.assertDoubt(read("Date;Libellé;Montant\n05/01/2026;A;850,50\n06/01/2026;B;850.50\n07/01/2026;C;1.200\n"), "« C »")        # both marks are used for cents

    def test_a_separator_inside_a_label(self):
        self.assertDoubt(read("Date;Libellé;Montant\n12/01/2026;VIR ACME;1200,00\n20/01/2026;VIR GAMMA; FACTURE 3;400,00\n15/03/2026;VIR BETA;850,50\n"), "1 ligne", "« VIR GAMMA »")
        doc = read("Date;Libellé;Montant\n12/01/2026;VIR ACME;1200,00\n20/01/2026;VIR GAMMA;12;400,00\n15/03/2026;VIR BETA;850,50\n")
        self.assertEqual([a for _, a in pairs(doc)], [1200.0, 850.5])       # never 12
        self.assertDoubt(doc, "« VIR GAMMA »")

    def test_a_quote_never_closed_does_not_swallow_the_rows_below(self):
        doc = read('Date;Libellé;Montant\n12/01/2026;VIR ACME;1200,00\n20/01/2026;"VIR GAMMA;400,00\n15/03/2026;VIR BETA;850,50\n16/03/2026;VIR DELTA;500,00\n')
        self.assertSure(doc)
        self.assertEqual(credits(doc), [("VIR ACME", 1200.0), ("VIR GAMMA", 400.0), ("VIR BETA", 850.5), ("VIR DELTA", 500.0)])

    def test_what_is_not_a_movement_raises_no_doubt(self):
        doc = read("Date;Libellé;Débit;Crédit\n12/01/2026;VIR ACME;;1200,00\n13/01/2026;CB PAPIER;80,00;\n;Total;80,00;1200,00\n;;80,00;1200,00\n14/01/2026;;;\nÉdité le 23/12/2026;;;\n")
        self.assertSure(doc)
        self.assertEqual(len(doc.bank.lines), 2)
        for last in ("Montant total", "Somme", "Chiffre d'affaires total", "À déclarer"):
            doc = read(f"Date;Libellé;Montant\n12/01/2026;ACME;1200,00\n13/01/2026;BETA;800,00\n;{last};2000,00\n")
            self.assertSure(doc)
            self.assertEqual(len(doc.bank.lines), 2)
        self.assertDoubt(read("Date;Libellé;Montant\n12/01/2026;ACME;1200,00\n;ACME solde;1200,00\n"), "« ACME solde »")       # not the sum of several movements
        doc = read("Date;Libellé;Recettes;Dépenses fournitures;Dépenses transport\n12/01/2026;ACME;1200,00;;\n14/01/2026;Train;;;45,00\n")
        self.assertSure(doc)
        self.assertEqual(credits(doc), [("ACME", 1200.0)])
        self.assertTrue(any("sans montant dans les colonnes lues" in n and "« Train »" in n for n in doc.notes), doc.notes)

    def test_words_that_python_takes_for_numbers_are_not_amounts(self):
        doc = read("Date;Libellé;Montant\n12/01/2026;ACME;1200,00\n13/01/2026;BETA;nan\n14/01/2026;GAMMA;inf\n15/01/2026;DELTA;1e5\n")
        self.assertEqual([a for _, a in pairs(doc)], [1200.0])
        self.assertDoubt(doc, "3 lignes")

    def test_unreadable_amounts_are_not_blamed_on_the_dates(self):
        self.assertRefused(read("Date;Libellé;Montant\n12/01/2026;VIR ACME;douze cents\n"), "aucun montant lisible")


class Euros(Confidence):
    def test_movements_in_another_currency_are_not_euros(self):
        doc = read("Date,Description,Amount,Currency\n2026-01-12,From ACME,1200.00,EUR\n2026-02-12,From US CLIENT,1000.00,USD\n")
        self.assertEqual(pairs(doc), [("2026-01-12", 1200.0)])
        self.assertDoubt(doc, "USD", "1 000,00")
        self.assertRefused(read("Date,Description,Amount,Currency\n2026-02-12,From US CLIENT,1000.00,USD\n"), "USD", "euros")
        self.assertRefused(read("Date;Libellé;Montant (USD)\n12/02/2026;US CLIENT;1000,00\n"), "« Montant (USD) »")

    def test_euro_is_written_in_many_ways(self):
        for word in ("EUR", "€", "Euro", "euros", ""):
            self.assertSure(read(f"Date;Libellé;Montant;Devise\n12/01/2026;VIR ACME;1200,00;{word}\n"))
        self.assertEqual(pairs(read("Date;Libellé;Montant\n12/01/2026;VIR ACME;1200,00EUR\n")), [("2026-01-12", 1200.0)])

    def test_only_what_was_really_received_counts(self):
        for word in ("processing", "In progress", "en cours de traitement", "requires_payment_method", "Incomplete", "Uncaptured", "Blocked", "Denied", "Voided", "Held", "Refunded", "Remboursée", "Suspendu", "Bloqué", "Non réglé",
                     "Non payé", "À confirmer", "Impayé", "Chargeback", "Disputed", "Pending", "Refusé", "Annulé", "Rejeté", "Failed", "En attente", "Brouillon", "En retard", "À payer", "Unpaid"):
            with self.subTest(word):
                doc = read(f"Date;Libellé;Montant;Statut\n12/01/2026;VIR ACME;100,00;Exécuté\n13/01/2026;VIR BETA;1000,00;{word}\n")
                self.assertSure(doc)
                self.assertEqual([a for _, a in pairs(doc)], [100.0])
                self.assertTrue(any("1 ligne ignorée (statut" in n and "1 000,00 €" in n for n in doc.notes), doc.notes)

    def test_a_pending_movement_has_no_settlement_date_yet_and_that_is_not_a_doubt(self):
        for text in ("Status,Settlement date (UTC),Counterparty name,Total amount (incl. VAT),Currency\nsettled,12-01-2026 09:00:00,ACME,1200.00,EUR\nprocessing,,GAMMA,500.00,EUR\n",
                     "Type,Started Date,Completed Date,Description,Amount,Fee,Currency,State\nTRANSFER,2026-01-12 09:00:00,2026-01-12 09:00:01,From ACME,1200.00,0.00,EUR,COMPLETED\n"
                     "TRANSFER,2026-03-30 09:00:00,,From GAMMA,500.00,0.00,EUR,PENDING\n"):
            doc = read(text)
            self.assertSure(doc)
            self.assertEqual(pairs(doc), [("2026-01-12", 1200.0)])
            self.assertTrue(any("1 ligne ignorée (statut" in n and "500,00 €" in n for n in doc.notes), doc.notes)

    def test_paid_words_raise_no_doubt_and_an_unknown_one_does(self):
        for word in ("Processed", "Reversé", "Réglé", "Exécuté", "Settled", "COMPLETED", "Succeeded", "Paid", "Payé", "Terminé", "Confirmé", "Comptabilisé", "Booked", "Réussie", "Effectué", "Validé", "Traité", "Acquittée", "Soldée", "Reçu", "Créditée", "OK", ""):
            with self.subTest(word):
                doc = read(f"Date;Libellé;Montant;Statut\n13/01/2026;VIR BETA;1000,00;{word}\n")
                self.assertSure(doc)
                self.assertEqual([a for _, a in pairs(doc)], [1000.0])
        for title, word in (("Statut de rapprochement", "Non rapproché"), ("Statut du justificatif", "Non requis")):
            self.assertSure(read(f"Date;Libellé;Montant;{title}\n13/01/2026;VIR BETA;1000,00;{word}\n"))
        for word in ("Contestée", "Partiellement payée"):
            self.assertDoubt(read(f"Date;Libellé;Montant;Statut\n13/01/2026;VIR BETA;1000,00;{word}\n"), f"« {word} »", "1 000,00 €")

    def test_a_dot_or_a_comma_before_three_digits_is_a_thousands_mark(self):
        self.assertEqual([a for _, a in pairs(read("Date;Libellé;Montant\n05/01/2026;A;1.200\n06/01/2026;B;1 500\n07/01/2026;C;850,50\n"))], [1200.0, 1500.0, 850.5])
        self.assertEqual([a for _, a in pairs(read('Date,Description,Amount\n2026-01-05,A,"1,200"\n2026-01-06,B,850.50\n'))], [1200.0, 850.5])
        self.assertDoubt(read("Date;Libellé;Montant\n05/01/2026;A;1.200\n06/01/2026;B;850.50\n"), "1 ligne", "« A »")      # the dot marks the cents just below


class Accounts(Confidence):
    SG = ("SG STE FICTIVE;;;;;;\nSolde au;04/12/2026;;;;;\nSolde;5234;EUR;;;;\n;;;;;;\nDate;Nature de l'opération;Débit;Crédit;Devise;Date de valeur;Libellé interbancaire\n"
          "27/01/2026;VIR RECU    486453436;;1200,00;EUR;27/01/2026;AUTRES VIREMENTS RECUS\n;DE: ACME CONSEIL;;;;;\n;MOTIF: FACTURE F-2026-01;;;;;\n"
          "03/02/2026;VIR RECU    486453999;;900,00;EUR;03/02/2026;AUTRES VIREMENTS RECUS\n;DE: MAMAN;;;;;\n10/02/2026;CARTE x1234;-12,96;;EUR;10/02/2026;FACTURES CARTES PAYEES\n")

    def test_societe_generale_pro_puts_the_payer_on_the_next_lines(self):
        doc = read(self.SG)
        self.assertSure(doc)
        self.assertEqual(credits(doc), [("VIR RECU    486453436 DE: ACME CONSEIL MOTIF: FACTURE F-2026-01", 1200.0), ("VIR RECU    486453999 DE: MAMAN", 900.0)])

    CA = ("Téléchargement du 23/12/2026;\n\nMme CAMILLE FICTIVE\nCompte courant n° 00000000001;\nSolde au 23/12/2026 2 345,67 €\n\nListe des opérations du compte entre le 01/01/2026 et le 31/03/2026;\n\n"
          'Date;Libellé;Débit euros;Crédit euros;\n12/01/2026;"VIREMENT EN VOTRE FAVEUR\nACME CONSEIL F-2026-01\n";;1 200,00;\n20/03/2026;"VIREMENT EMIS\nLIVRET\n";900,00;;\n\n'
          "%s n° 00000000002;\nSolde au 23/12/2026 5 000,00 €\n\nListe des opérations du compte entre le 01/01/2026 et le 31/03/2026;\n\n"
          'Date;Libellé;Débit euros;Crédit euros;\n20/03/2026;"VIREMENT EN VOTRE FAVEUR\nWEB CAMILLE FICTIVE\n";;900,00;\n31/12/2026;"INTERETS CREDITEURS\n";;61,20;\n')

    def test_a_savings_account_in_the_same_file_is_not_income(self):
        doc = read(self.CA % "Livret A")
        self.assertSure(doc)
        self.assertEqual([a for _, a in pairs(doc)], [1200.0, -900.0])
        self.assertTrue(any("« Livret A »" in n and "2 mouvements" in n for n in doc.notes), doc.notes)
        alone = "Livret A n° 00000000002;\n\nDate;Libellé;Débit euros;Crédit euros;\n20/03/2026;VIREMENT EN VOTRE FAVEUR;;900,00;\n"
        self.assertRefused(read(alone), "« Livret A »", "épargne")
        self.assertRefused(read("Date;Libellé;Montant\n20/03/2026;VIREMENT CAMILLE FICTIVE;900,00\n", "Livret A 2026.csv"), "épargne")
        for register in ("livret des recettes.csv", "livret-recettes-2026.csv"):
            self.assertEqual(read("Date;Libellé;Montant\n20/03/2026;ACME;900,00\n", register).doc_type, "receipts_ledger")

    def test_a_second_current_account_is_counted_and_said(self):
        doc = read(self.CA % "Compte courant joint")
        self.assertEqual(len(doc.bank.lines), 4)
        self.assertDoubt(doc, "2 comptes")

    def test_a_caisse_d_epargne_account_is_not_a_savings_account(self):
        self.assertEqual(len(read("CAISSE D'EPARGNE ILE DE FRANCE;\nCompte courant n° 00000000001;\nDate;Libellé;Montant;\n05/01/2026;VIR ACME;100,00;\n").bank.lines), 1)


class MacRoman(unittest.TestCase):
    def test_csv_macintosh_saved_by_excel(self):
        text = "Date;Date de valeur;Débit;Crédit;Libellé;Solde\n03/02/2026;03/02/2026;20,00;;CARTE ACHAT 1;980,00\n12/02/2026;12/02/2026;;1200,00;VIR SEPA CRÉATION D'ÉTÉ;2180,00\n"
        doc = read(text, encoding="mac_roman")
        self.assertEqual(pairs(doc), [("2026-02-03", -20.0), ("2026-02-12", 1200.0)])
        self.assertEqual(doc.bank.lines[1].label, "VIR SEPA CRÉATION D'ÉTÉ")


if __name__ == "__main__":
    unittest.main()
