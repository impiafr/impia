"""Seam: extract_csv.extract_from_bytes(data, name) -> Document (bank_statement).
Run from impia/: python -m unittest discover -s pipeline -t .

Fixtures are shaped like the exports first testers will bring (Qonto, Revolut Business, N26, Boursorama, a
Crédit-Agricole-style file, a headerless LCL-style file, a Société-Générale-style file). Column names come from
public help pages and third-party importers checked on 2026-12-09, not from real customer files; the point is the
behaviour each one exercises: encoding fallback, preamble lines, column choice, status filtering, sign columns."""
import unittest
from pipeline import extract_csv
from pipeline.extract_csv import _num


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
                   "2026-02-03 08:00:00,,def,CARD_PAYMENT,REVERTED,Amazon,,,USD,-54.50,EUR,-50.00,-50.00,0.00,5200.00\n"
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


if __name__ == "__main__":
    unittest.main()
