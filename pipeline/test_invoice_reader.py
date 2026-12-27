"""pipeline/invoice_reader.py: an invoice is read by code only when what it prints proves every figure returned."""
import glob, os, time, unittest
from unittest import mock
from pipeline import extract_mistral, invoice_reader
from pipeline.checks import check
from pipeline.extract_mistral import extract_from_text, pdf_text

ISSUER = "Camille EXEMPLE EI\nCoach en organisation\n8 rue des Essais, 92160 Antony\nSIRET : 000 000 000 00000\n"
EXEMPT = "TVA non applicable, art. 293 B du CGI. Indemnité forfaitaire pour frais de recouvrement : 40.00 EUR.\n"
PLACED = ("Facture\nN° FA-2026-0031\nDate : 12/03/2026\nÉchéance : 11/04/2026\n" + ISSUER +
          "Atelier Fictif SARL\n4 place du Test\n75011 Paris\nDésignation Qté Unité P.U. HT Montant HT\n"
          "Séance de coaching individuel 2 séance 150.00 EUR 300.00 EUR\n"
          "Atelier collectif demi-journée 1 forfait 450.00 EUR 450.00 EUR\n"
          "Total HT 750.00 EUR\nNet à payer 750.00 EUR\n" + EXEMPT)
LABELLED = ("Camille EXEMPLE EI\nSiret 00000000000000\nFacture n°F-2026-07\nÉmise le 3 mars 2026\nÀ régler avant le 2 avril 2026\n"
            "Facturé à\nStudio Imaginaire SAS\n12 quai Fictif, 69002 Lyon\nDescription Quantité Prix unitaire Total\n"
            "Développement front-end (jours) 5350.00 EUR 1750.00 EUR\nCréation du logo 1150.00 EUR 150.00 EUR\n"
            "Total 1900.00 EUR\nTVA non applicable, article 293 B du CGI\n")
VAT = ("FACTURE\nNuméro de facture : 2026-0042\nDate d'émission : 18/05/2026\nDate de livraison : 15/05/2026\nDate d'échéance : 17/06/2026\n"
       "Émetteur\nCamille EXEMPLE EI\n8 rue des Essais\n92160 Antony\nN° SIRET 000 000 000 00000\nN° TVA FR00000000000\n"
       "Destinataire\nStudio Imaginaire SAS\n12 quai Fictif\n69002 Lyon\nN° TVA FR11111111111\n"
       "Produits Qté Prix u. HT TVA (%) Total HT Total TTC\n"
       "Refonte du site vitrine 1 1200.00 EUR 20 % 1200.00 EUR 1440.00 EUR\nMaintenance mensuelle 3 80.00 EUR 20 % 240.00 EUR 288.00 EUR\n"
       "Total HT 1440.00 EUR\nTVA (20 %) 288.00 EUR\nTotal TTC 1728.00 EUR\n")
RATES = ("CAMILLE EXEMPLE EI\nTravaux de peinture\nSIRET 000 000 000 00000\nTVA FR00000000000\nFacture F2026-0118\n"
         "Date de facturation : 02/06/2026\nDate de paiement : 02/07/2026\nM. Paul Fictif\n3 allée du Test, 92330 Sceaux\n"
         "Libellé Quantité Unité Prix HT TVA Montant HT\nPeinture séjour, main-d'œuvre 40,00 m² 25.00 EUR 10,0 % 1000.00 EUR\n"
         "Luminaires fournis 4,00 u 125.00 EUR 20,0 % 500.00 EUR\nTaux Base HT Montant TVA\n10,0 % 1000.00 EUR 100.00 EUR\n"
         "20,0 % 500.00 EUR 100.00 EUR\nTotal HT 1500.00 EUR\nTotal TVA 200.00 EUR\nTotal TTC 1700.00 EUR\n")
STACKED = ("Facture\nNuméro de facture\nDate d'émission\nDate d'échéance\nF-2026-11\n07/07/2026\n06/08/2026\nCamille Exemple\n8 rue des Essais\n"
           "92160, Antony, FR\n00000000000000\nAtelier Fictif SARL\n4 place du Test\n75011, Paris, FR\nDescription Qté Prix unitaire TVA (%) Total HT\n"
           "Illustration de couverture\nCession de droits 5 ans, France\n1 1300.00 EUR 0 % 1300.00 EUR\nTotal HT\nMontant total de la TVA\nTotal TTC\n"
           "1300.00 EUR\n0.00 EUR\n1300.00 EUR\nExonération de TVA, article 293 B du CGI\n")
CELLS = ("Mila EXEMPLE\nRédactrice web (BNC)\nSIRET 000 000 000 00000 · 69001 Lyon\nFACTURE\nN°\nF-2026-0012\nDate d'émission\n2026-05-15\n"
         "Date d'échéance\n2026-06-14\nConditions\nVirement, 30 jours\nCLIENT\nStudio Fictif\n2 allée Fictive, 33000 Bordeaux\n"
         "Désignation\nQté\nPrix unit. HT\nTVA\nTotal HT\nRefonte éditoriale\n1\n1850.00 EUR\n0 %\n1850.00 EUR\nRelecture\n2\n60.00 EUR\n0 %\n120.00 EUR\n"
         "Total HT\n1970.00 EUR\nTVA (0 %)\n0.00 EUR\nTotal TTC\n1970.00 EUR\n" + EXEMPT)
ENGLISH = ("Invoice\nCamille Exemple\nInvoice number 5C2E91AF-0007\nDate of issue March 4, 2026\nDate due April 3, 2026\nCamille Exemple\n8 rue des Essais\n"
           "92160 Antony\nFrance\ncamille@example.org\nBill to\nSample Works Ltd\n1 Sample Street\nDublin 2\nIreland\n1250.00 EUR due April 3, 2026\nPay online\n"
           "Description Qty Unit price Amount\nUX research sprint\nFeb 2 – Feb 27, 2026\n5.00 EUR250.00 EUR1250.00\nSubtotal 1250.00 EUR\nTotal 1250.00 EUR\n"
           "Amount due 1250.00 EUR\n5C2E91AF-0007 · 1250.00 EUR due April 3, 2026 — Page 1 of 1. VAT reverse charged: customer to account for VAT.\n")
CREDIT = ("Avoir n° AV-2026-002\nDate : 28/03/2026\nFacture d'origine : FA-2026-0031 du 12/03/2026\nCamille EXEMPLE EI\nSIRET 000 000 000 00000\n"
          "Atelier Fictif SARL, 4 place du Test, 75011 Paris\nDésignation Qté P.U. HT Montant HT\nAnnulation d'une séance 1 -150.00 EUR -150.00 EUR\n"
          "Total avoir -150.00 EUR\nTVA non applicable, art. 293 B du CGI\n")
DEPOSIT = ("Facture d'acompte\nN° 2026-014\nDate d'émission : 5 octobre 2026\nCamille EXEMPLE EI\nConsultante (BIC prestations)\nSIREN 000 000 000\nClient\n"
           "Société Fictive SAS\n1 avenue du Test, 75002 Paris\nSIREN 111 111 111\nAcompte de 30 % sur le devis n° D-2026-021 du 1er octobre 2026\n"
           "Désignation Montant HT\nMission de conseil, acompte à la commande 900.00 EUR\nMontant HT 900.00 EUR\nTotal à payer 900.00 EUR\n"
           "Reste dû sur le devis 2100.00 EUR\nTVA non applicable, art. 293 B du CGI. Règlement par virement le 5 octobre 2026.\n")
PAID = ("Facture 2026-061\nDate d'émission : 18/12/2026\nÉchéance : 17/01/2027\nPAYÉE\nle 08/01/2027 par virement\nCamille EXEMPLE EI — SIRET 000 000 000 00000\n"
        "Client : Studio Imaginaire SAS, 69002 Lyon\nDésignation Montant HT\nMission de décembre 1800.00 EUR\nTotal HT 1800.00 EUR\n"
        "Montant réglé 1800.00 EUR\nReste à payer 0.00 EUR\nTVA non applicable, art. 293 B du CGI\n")
SHOP = ("Facture\nCommande n° B-2214\nFacture n° WEB-2214\nDate : 02/12/2026\nCamille EXEMPLE EI\nVente de bougies artisanales\nTVA FR00000000000\nLina Fictive\n"
        "7 rue du Test, 59000 Lille\nArticle\nQté\nPrix TTC\nTotal TTC\nBougie 180 g\n4\n24.00 EUR\n96.00 EUR\nCoffret\n1\n144.00 EUR\n144.00 EUR\n"
        "Total TTC\n240.00 EUR\ndont TVA 20 %\n40.00 EUR\nTotal HT\n200.00 EUR\nMerci pour votre commande.\n")
FEES = ("NOTE D'HONORAIRES\nN° NH-07 · 28/01/2026\nKarim EXEMPLE · Ostéopathe (BNC)\nSIRET 000 000 000 00000\nClient : Patientèle janvier\nPrestation\nHonoraires\n"
        "Consultations janvier\n2150.00 EUR\nTotal à régler\n2150.00 EUR\nTVA non applicable, art. 293 B du CGI.\n")


def read(text):
    return invoice_reader.read(text, "f.pdf")


def facts(text):
    """(number, date, client, HT, VAT rate, TTC) of the reading, or None."""
    d = read(text)
    return d and (d.invoice.number, d.invoice.date, d.invoice.client, d.invoice.total_ht, d.invoice.vat_rate, d.invoice.total_ttc)


def rows(text):
    return [(l.label, l.amount_ht) for l in read(text).invoice.lines]


class Layouts(unittest.TestCase):
    def test_a_client_printed_after_the_issuers_block(self):
        self.assertEqual(facts(PLACED), ("FA-2026-0031", "2026-03-12", "Atelier Fictif SARL", 750.0, 0.0, 750.0))
        self.assertEqual(rows(PLACED), [("Séance de coaching individuel", 300.0), ("Atelier collectif demi-journée", 450.0)])
        d = check(read(PLACED), PLACED)
        self.assertEqual((d.doc_type, d.confidence, d.issuer.name, d.issuer.siret, d.notes), ("invoice", 1.0, "Camille EXEMPLE", "00000000000000", []))
        self.assertEqual(d.verified[0], "Facture lue sans IA : les totaux concordent et les lignes additionnées donnent le total.")

    def test_one_total_and_quantities_glued_to_the_prices(self):
        self.assertEqual(facts(LABELLED), ("F-2026-07", "2026-03-03", "Studio Imaginaire SAS", 1900.0, 0.0, 1900.0))
        self.assertEqual(rows(LABELLED), [("Développement front-end (jours)", 1750.0), ("Création du logo", 150.0)])

    def test_vat_and_a_column_with_vat_next_to_the_one_without(self):
        self.assertEqual(facts(VAT), ("2026-0042", "2026-05-18", "Studio Imaginaire SAS", 1440.0, 20.0, 1728.0))
        self.assertEqual(rows(VAT), [("Refonte du site vitrine", 1200.0), ("Maintenance mensuelle", 240.0)])
        self.assertIn("HT + TVA = total TTC", read(VAT).verified[0])

    def test_several_vat_rates_give_the_effective_rate(self):
        self.assertEqual(facts(RATES), ("F2026-0118", "2026-06-02", "M. Paul Fictif", 1500.0, 13.3333, 1700.0))
        self.assertEqual([a for _, a in rows(RATES)], [1000.0, 500.0])
        self.assertEqual(read(RATES).invoice.paid_date, "")                         # « Date de paiement » is when it is due

    def test_labels_in_one_column_and_values_in_the_next(self):
        self.assertEqual(facts(STACKED), ("F-2026-11", "2026-07-07", "Atelier Fictif SARL", 1300.0, 0.0, 1300.0))
        self.assertEqual(rows(STACKED), [("Illustration de couverture Cession de droits 5 ans, France", 1300.0)])

    def test_one_cell_per_line(self):
        self.assertEqual(facts(CELLS), ("F-2026-0012", "2026-05-15", "Studio Fictif", 1970.0, 0.0, 1970.0))
        self.assertEqual(rows(CELLS), [("Refonte éditoriale", 1850.0), ("Relecture", 120.0)])
        self.assertEqual((read(CELLS).issuer.name, read(CELLS).issuer.activity), ("Mila EXEMPLE", "Rédactrice web (BNC)"))

    def test_an_english_invoice_with_reverse_charge(self):
        self.assertEqual(facts(ENGLISH), ("5C2E91AF-0007", "2026-03-04", "Sample Works Ltd", 1250.0, 0.0, 1250.0))
        self.assertEqual([a for _, a in rows(ENGLISH)], [1250.0])

    def test_a_credit_note_has_positive_amounts_and_its_own_number(self):
        self.assertEqual(facts(CREDIT), ("AV-2026-002", "2026-03-28", "Atelier Fictif SARL", 150.0, 0.0, 150.0))
        self.assertEqual((read(CREDIT).doc_type, read(CREDIT).invoice.is_credit_note, rows(CREDIT)), ("credit_note", True, [("Annulation d'une séance", 150.0)]))
        self.assertTrue(read(CREDIT).verified[0].startswith("Avoir lu sans IA"))

    def test_a_deposit_invoice_is_an_invoice_for_the_deposit(self):
        self.assertEqual(facts(DEPOSIT), ("2026-014", "2026-10-05", "Société Fictive SAS", 900.0, 0.0, 900.0))
        self.assertEqual((read(DEPOSIT).issuer.siret, read(DEPOSIT).invoice.paid_date), ("000000000", ""))

    def test_the_invoice_says_when_it_was_paid(self):
        self.assertEqual(facts(PAID), ("2026-061", "2026-12-18", "Studio Imaginaire SAS", 1800.0, 0.0, 1800.0))
        self.assertEqual(read(PAID).invoice.paid_date, "2027-01-08")
        self.assertEqual(read(PAID.replace("PAYÉE\nle 08/01/2027 par virement", "Acquittée par chèque le 8 janvier 2027")).invoice.paid_date, "2027-01-08")
        self.assertEqual(read(PAID.replace("PAYÉE\nle 08/01/2027 par virement", "Non payée le 17/01/2027 : pénalités")).invoice.paid_date, "")

    def test_prices_with_vat_are_never_the_lines_of_a_total_without(self):
        self.assertEqual(facts(SHOP), ("WEB-2214", "2026-12-02", "Lina Fictive", 200.0, 20.0, 240.0))
        self.assertEqual(rows(SHOP), [])

    def test_a_discount_is_a_negative_line(self):
        text = PLACED.replace("Total HT 750.00 EUR\nNet à payer 750.00", "Sous-total HT 750.00 EUR\nRemise globale (10 %) -75.00 EUR\nTotal HT 675.00 EUR\nNet à payer 675.00")
        self.assertEqual((read(text).invoice.total_ht, rows(text)[-1]), (675.0, ("Remise globale (10 %)", -75.0)))
        self.assertEqual(rows(text.replace("-75.00", "75.00")), rows(text))         # « Remise 75,00 » is taken off too

    def test_labels_without_de(self):
        for issued in ("Date facturation", "Émission", "Facturation"):
            text = PLACED.replace("Date : 12/03/2026\nÉchéance :", f"Réf. client : CDE-77\n{issued} : 12/03/2026\nDate échéance :")
            self.assertEqual(facts(text)[:2], ("FA-2026-0031", "2026-03-12"), issued)

    def test_number_and_date_on_one_line(self):
        self.assertEqual(facts(FEES), ("NH-07", "2026-01-28", "Patientèle janvier", 2150.0, 0.0, 2150.0))
        self.assertEqual(facts(LABELLED.replace("Facture n°F-2026-07\nÉmise le 3 mars 2026", "FACTURE N° 7 du 3 mars 2026"))[:2], ("7", "2026-03-03"))
        self.assertEqual(facts(LABELLED.replace("Émise le 3 mars 2026", "Le 3 mars 2026"))[1], "2026-03-03")

    def test_the_subtotal_is_the_total_without_vat_when_no_other_is_printed(self):
        self.assertEqual(facts(VAT.replace("Total HT 1440.00", "Sous-total HT 1440.00").replace("Total TTC 1728.00", "Net à payer TTC 1728.00"))[3:], (1440.0, 20.0, 1728.0))

    def test_no_table_needed_when_the_totals_agree(self):
        text = LABELLED[:LABELLED.index("Description")] + "Refonte du site vitrine\nTotal HT 1900.00 EUR\nNet à payer 1900.00 EUR\nTVA non applicable, article 293 B du CGI\n"
        self.assertEqual((facts(text)[3], rows(text)), (1900.0, []))

    def test_the_synthetic_invoices(self):
        root = os.path.join(os.path.dirname(__file__), "..", "testset")
        paths = [p for p in glob.glob(os.path.join(root, "cases*", "*", "*.pdf")) if not os.path.basename(p).startswith(("releve", "urssaf", "attestation", "achat"))]
        found = [d for p in paths if (d := invoice_reader.read(pdf_text(p), p))]
        self.assertGreaterEqual(len(found), 50)
        for d in found:
            self.assertTrue(d.invoice.number in os.path.basename(d.file) and check(d, pdf_text(d.file)).notes == [], d.file)


class Refused(unittest.TestCase):
    def refuse(self, cases):
        for why, text in cases.items():
            with self.subTest(why):
                self.assertIsNone(facts(text))

    def test_what_is_not_one_invoice(self):
        self.refuse({
            "a quote": PLACED.replace("Facture\nN° FA-2026-0031", "Devis n° D-2026-021"),
            "two invoices": PLACED + PLACED.replace("0031", "0032"),
            "two dates": PLACED.replace("Échéance : 11/04/2026", "Émise le 13/03/2026"),
            "a proforma": PLACED.replace("Facture\n", "Facture proforma\n"),
            "a receipt": ENGLISH.replace("Invoice\n", "Receipt\n", 1),
            "a cancelled invoice": PLACED.replace("Facture\n", "Facture\nANNULÉE\n"),
            "a credit note whose title is cut": PLACED.replace("Facture\nN°", "AVOIR SUR\nFACTURE N°"),
            "an empty form": "FACTURE\nNuméro de facture :\nDate de facturation :\nVendeur :\nClient :\nMontant HT :\nTotal à payer (euros) :\n" + EXEMPT,
            "no number": PLACED.replace("N° FA-2026-0031\n", ""),
            "no issue date": PLACED.replace("Date : 12/03/2026\n", ""),
            "a year is not a number": PLACED.replace("N° FA-2026-0031", "N° 2026"),
        })

    def test_values_are_paired_with_labels_only_when_the_columns_match(self):
        self.refuse({
            "a missing value": STACKED.replace("06/08/2026\n", ""),
            "a value too many": STACKED.replace("F-2026-11\n", "C-55\nF-2026-11\n"),
            "an unknown label above": STACKED.replace("Facture\nNuméro", "Facture\nChantier :\nNuméro"),
            "the due date before the issue date": STACKED.replace("07/07/2026\n06/08/2026", "06/08/2026\n07/07/2026"),
        })
        self.assertEqual(facts(STACKED.replace("Facture\nNuméro", "Facture\nN° de commande\nNuméro").replace("F-2026-11\n", "C-55\nF-2026-11\n"))[0], "F-2026-11")

    def test_totals_that_do_not_confirm_each_other(self):
        self.refuse({
            "one cent off": VAT.replace("1728.00", "1728.01"),
            "HT and TVA swapped": VAT.replace("Total HT 1440.00", "Total HT 288.00").replace("TVA (20 %) 288.00", "TVA (20 %) 1440.00"),
            "no exemption and no VAT": PLACED.replace(EXEMPT, ""),
            "exempt, yet with VAT": VAT + EXEMPT,
            "one total and nothing to compare it with": LABELLED[:LABELLED.index("Description")] + "Refonte du site\nMontant total HT : 1900.00 EUR\n" + EXEMPT,
            "one total and lines that give another": LABELLED.replace("150.00 EUR\nTotal", "160.00 EUR\nTotal"),
            "two totals that differ": PLACED.replace("Net à payer 750.00", "Net à payer 740.00"),
            "a negative invoice": PLACED.replace(" 750.00", " -750.00"),
        })

    def test_money_already_received_or_still_due(self):
        self.refuse({
            "a deposit deducted": PLACED.replace("Net à payer 750.00", "Acompte reçu le 02/02/2026 : 250.00 EUR\nReste à régler 500.00"),
            "a deposit deducted in the table": PLACED.replace("Total HT 750.00 EUR\nNet à payer 750.00", "Acompte facture n° 12 -50.00 EUR\nTotal HT 700.00 EUR\nNet à payer 700.00"),
            "partly paid": PAID.replace("réglé 1800.00", "réglé 800.00").replace("payer 0.00", "payer 1000.00"),
            "asked for less at the top": PLACED.replace("Désignation", "500.00 EUR à payer avant le 11/04/2026\nDésignation"),
            "an amount nothing explains": PLACED.replace("TVA non", "Éco-participation 12.00 EUR\nTVA non"),
            "expenses paid for the client": PLACED.replace("Atelier collectif", "Débours atelier"),
            "paid in two parts": PAID.replace("PAYÉE\nle 08/01/2027 par virement", "Payée le 20/12/2026\nPayée le 08/01/2027"),
        })

    def test_another_currency(self):
        self.refuse({
            "dollars": ENGLISH.replace("Total 1250.00 EUR", "Total $1250.00"),
            "a code": PLACED.replace("Net à payer 750.00 EUR", "Net à payer 750.00 CHF"),
            "said once": PLACED.replace("Échéance", "Devise : GBP\nÉchéance"),
            "none at all": PLACED.replace(" EUR", ""),
        })

    def test_a_purchase_is_not_turnover(self):
        self.refuse({
            "a sole trader is the client": LABELLED.replace("Studio Imaginaire SAS", "Noé Fictif EI"),
            "a company is the seller": VAT.replace("Camille EXEMPLE EI", "Fournitures Fictives SA"),
            "VAT and nothing about the seller": VAT.replace("Camille EXEMPLE EI", "Papeterie du Test").replace("Studio Imaginaire SAS", "Camille Exemple"),
            "a capital in the footer": LABELLED + "SARL au capital de 1000.00 EUR\n",
        })

    def test_a_client_that_is_not_certain(self):
        self.refuse({
            "none": LABELLED.replace("Facturé à\nStudio Imaginaire SAS\n12 quai Fictif, 69002 Lyon\n", ""),
            "a name alone, with no label, form or address": PLACED.replace("Atelier Fictif SARL\n4 place du Test\n75011 Paris", "Maison Fictive"),
            "two parties after the issuer": PLACED.replace("Désignation", "Maison Fictive\n3 rue du Test, 69001 Lyon\nDésignation"),
            "the issuer's own address": PLACED.replace("8 rue des Essais, 92160 Antony\n", "").replace("Atelier Fictif SARL\n4 place du Test", "Atelier Exemple\n4 place du Test"),
            "the client printed first": PLACED.replace(ISSUER, "").replace("75011 Paris\n", "75011 Paris\n" + ISSUER),
            "two labels side by side": LABELLED.replace("Facturé à\nStudio Imaginaire SAS", "Émetteur Client\nCamille EXEMPLE Studio Imaginaire SAS"),
            "two labels one above the other": LABELLED.replace("Facturé à\nStudio", "Client\nLivraison\nStudio"),
            "the seller under both labels": LABELLED.replace("Facturé à\nStudio", "Émetteur\nFacturé à\nAtelier Exemple\nStudio"),
            "a customer code": LABELLED.replace("Facturé à\nStudio Imaginaire SAS", "Client : C-0045"),
            "two clients": LABELLED.replace("12 quai Fictif", "Client : Maison Fictive\n12 quai Fictif"),
            "a town that may be part of the name": LABELLED.replace("Facturé à\nStudio Imaginaire SAS", "Client : Studio Imaginaire, Lyon"),
        })

    def test_an_amount_that_may_hide_a_quantity(self):
        """« Coaching | 1 | 150,00 € » and « Total | 2 | 350,00 € » reach the reader as 1150.00 and 2350.00: they add up, and are wrong."""
        table = "Désignation Qté Montant\nCoaching 1150.00 EUR\nAtelier 1200.00 EUR\nTotal 2350.00 EUR\n"
        self.refuse({"glued": LABELLED[:LABELLED.index("Description")] + table + EXEMPT})
        self.assertEqual(facts(LABELLED[:LABELLED.index("Description")] + table.replace(" Qté", "") + EXEMPT)[3], 2350.0)

    def test_a_numeric_date_on_an_english_invoice(self):
        self.refuse({"3 April or 4 March": ENGLISH.replace("March 4, 2026", "03/04/2026")})
        self.assertEqual(facts(ENGLISH.replace("March 4, 2026", "14/03/2026"))[1], "2026-03-14")


class Misreadings(unittest.TestCase):
    """Fictitious pages written to be misread: each one used to be accepted with the wrong number, day, party, amount or kind."""
    refuse = Refused.refuse

    def test_the_number_of_something_else(self):
        self.refuse({
            "an order number above the title": PLACED.replace("Facture\nN° FA-2026-0031", "Commande\nN° 4512\nFacture\nFA-2026-0031"),
            "a customer number two lines below": PLACED.replace("Facture\nN° FA-2026-0031", "Facture\nFA-2026-0031\nN° 778"),
            "a contract": PLACED.replace("N° FA-2026-0031", "Contrat\nN° CT-55\nIdentifiant : FA-2026-0031"),
            "the deposit invoice cited by the balance": PLACED.replace("Facture\nN° FA-2026-0031", "Facture de solde\nRéférence : FA-2026-0031").replace("Désignation", "Facture d'acompte n° FA-2026-0014\nDésignation"),
            "the deposit invoice cited, the number unreadable": PLACED.replace("N° FA-2026-0031\n", "").replace("Désignation", "Facture n° FA-2026-0014\nDésignation"),
            "an invoice cited in the subject": PLACED.replace("N° FA-2026-0031", "Réf. : FA-2026-0040").replace("Désignation", "Complément à la\nFacture n° FA-2026-0031\nDésignation"),
            "a number in two parts": PLACED.replace("N° FA-2026-0031", "N° FA26 - 0031"),
            "a number in two parts and its date": PLACED.replace("Facture\nN° FA-2026-0031", "Facture n° 26 - 0031 du 12/03/2026"),
            "a second invoice whose number has no label": PLACED + "Facture\nFA-2026-0032\n" + PLACED.partition("Échéance")[2],
        })
        self.assertEqual(facts(PLACED.replace("Date :", "Référence client : C-45\nDate :"))[0], "FA-2026-0031")
        self.assertEqual(facts(PLACED.replace("N° FA-2026-0031\n", "").replace("Désignation", "Numéro de facture : FA-2026-0031\nDésignation"))[0], "FA-2026-0031")

    def test_the_day_of_something_else(self):
        self.refuse({
            "an order, the issue date under another word": PLACED.replace("Date : 12/03/2026", "Facturation : 12/03/2026\nCommande n° 445 - Date : 10/01/2026"),
            "a quote, the issue date after the town": PLACED.replace("Date : 12/03/2026", "Antony, 12/03/2026\nDevis n° D-12\nDate : 10/01/2026"),
            "a signature, the issue date alone": PLACED.replace("Date : 12/03/2026", "12 mars 2026") + "Bon pour accord\nDate : 20/02/2026\n",
            "a wedding, the issue date under Créée le": PLACED.replace("Date : 12/03/2026", "Le 14/03/2026\nMariage de Lina et Paul\nCréée le 12/03/2026"),
            "an order, the issue date with dashes": PLACED.replace("Date : 12/03/2026", "12-mars-2026\nCommande n° 445\nDate : 10/01/2026"),
            "an order, the issue date year first": PLACED.replace("Date : 12/03/2026", "2026/03/12\nCommande n° 445\nDate : 10/01/2026"),
            "an order, the issue date in a sentence": PLACED.replace("Date : 12/03/2026", "Prestation facturée le 12/03/2026\nCommande n° 445\nDate : 10/01/2026"),
            "an order, the issue date without its century": PLACED.replace("Date : 12/03/2026", "12 mars 26\nCommande n° 445\nDate : 10/01/2026"),
            "a cheque cashed the year after": PLACED + "Réglée le 28/12/2026\nChèque encaissé le 04/01/2027\n",
        })
        for harmless in ("Décret n° 2012-1115 du 2 octobre 2012\n", "Tél. 06.12.34.56.78\n", "Siège : 3 rue du 8 mai 1945\n", "Prestation réalisée du 01/03/2026 au 11/03/2026\n",
                         "Période : 01/03/2026 - 11/03/2026\n", "Période de facturation : du 01/03/2026 au 11/03/2026\n", "Devis accepté le 02/02/2026\n", "Règlement attendu pour le 11/04/2026\n"):
            self.assertEqual(facts(PLACED + harmless)[1], "2026-03-12", harmless)

    def test_a_credit_note_or_a_cancelled_invoice_is_not_a_sale(self):
        self.refuse({
            "a type under the title": PLACED.replace("Facture\nN°", "Type de document : avoir\nN° AV-12\nFacture n°"),
            "a voucher": "BON D'AVOIR\n" + PLACED,
            "two words in the title": PLACED.replace("Facture\nN° FA-2026-0031", "FACTURE AVOIR N° AV-12\nFacture n° FA-2026-0031"),
            "a sentence": PLACED + "Cet avoir vient en déduction de la facture FA-2026-0030.\n",
            "in English": ENGLISH.replace("Invoice\n", "Credit memo\nInvoice\n", 1),
            "in an English sentence": ENGLISH + "Credit issued for invoice 2026-0001\n",
            "a refund": "REMBOURSEMENT\n" + PLACED,
            "money to give back": PLACED.replace("Net à payer", "Net à rembourser"),
            "cancelled on a day": PLACED + "ANNULÉE LE 12/03/2026\n",
            "cancelled, as a status": PLACED + "Statut : annulée\n",
            "cancelled, in a sentence": PLACED + "Cette facture a été annulée.\n",
            "a cancellation": PLACED.replace("Échéance", "Annule la facture FA-2026-0030\nÉchéance"),
            "a cancellation, as a subject": PLACED.replace("Désignation", "Annulation de la facture FA-2026-0030\nDésignation"),
            "a replacement": PLACED + "Remplace la facture FA-2026-0030.\n",
        })
        self.assertIsNotNone(read(PLACED + "Merci d'avoir choisi l'atelier et de nous avoir fait confiance.\nToute séance annulée moins de 48 h avant est due.\n"))

    def test_a_page_that_is_not_the_invoice(self):
        self.refuse({
            "a receipt": "REÇU DE PAIEMENT\n" + PLACED,
            "an English receipt": ENGLISH.replace("Invoice number", "Receipt number 2201-7781\nInvoice number"),
            "a statement of account": "RELEVÉ DE COMPTE CLIENT\n" + PLACED,
            "a draft": "PROJET DE FACTURE\n" + PLACED,
            "a specimen": "SPÉCIMEN\n" + PLACED,
            "a provisional invoice": "FACTURE PROVISOIRE\n" + PLACED,
            "a page for information": PLACED + "Document sans valeur comptable\n",
        })
        self.assertIsNotNone(read(PLACED + "Relevé d'identité bancaire\n"))

    def test_an_amount_the_totals_do_not_explain(self):
        no_due = PLACED.replace("Net à payer 750.00 EUR\n", "")
        self.refuse({
            "a deposit after a rate": no_due.replace("TVA non", "Acompte demandé\n30 % 225.00 EUR\nTVA non"),
            "two halves": no_due.replace("TVA non", "50 % 375.00 EUR\n50 % 375.00 EUR\nTVA non"),
            "half already paid": PLACED + "50 % réglés à la commande\n",
            "a deposit without its currency": PLACED + "Versement du 05/03/2026 : 250\n",
            "a balance without its currency": PLACED + "Solde : 500\n", "the same without a colon": PLACED + "Reste dû 500\n",
            "a deposit taken off among the items": PLACED.replace("Total HT 750.00 EUR\nNet à payer 750.00", "Acompte sur atelier -100.00 EUR\nTotal HT 650.00 EUR\nNet à payer 650.00"),
            "a retention": PLACED + "Retenue de garantie 5 % : 37\n",
            "a guarantee that is given back": PLACED.replace("Atelier collectif demi-journée", "Dépôt de garantie"),
            "the same under its other name": PLACED.replace("Atelier collectif demi-journée", "Caution"),
            "a voucher without its currency": PLACED + "Chèque cadeau utilisé : 100\n",
            "a deposit taken off elsewhere": PLACED + "Déduction de l'acompte : voir facture FA-2026-0030\n",
            "rows that do not add up": PLACED.replace("450.00 EUR 450.00", "500.00 EUR 500.00"),
            "a deduction that is no discount": PLACED.replace("Total HT 750.00 EUR\nNet à payer 750.00", "Bon d'achat -100.00 EUR\nTotal HT 650.00 EUR\nNet à payer 650.00"),
            "the VAT of another base": VAT + "10 % 300.00 EUR 30.00 EUR\n",
            "VAT included, on exempt words": LABELLED.replace("Total 1900", "Total TTC 1900") + "dont TVA à 20 %\n",
        })
        for harmless in (PLACED + "Page : 1\nCode banque : 12345\nCode guichet : 00012\nClé RIB : 76\n", PLACED.replace("Atelier collectif", "Remise en état du jardin")):
            self.assertEqual(facts(harmless)[3], 750.0)

    def test_amounts_above_their_labels_are_not_shifted(self):
        rows = PLACED[PLACED.index("Désignation"):PLACED.index("Total HT")]
        self.assertEqual(read(PLACED.replace(rows, "Désignation\nTarif\n300.00 EUR\nSéance de coaching\n450.00 EUR\nAtelier collectif\n")).invoice.lines, [])

    def test_a_currency_named_apart_from_the_amounts(self):
        bare = PLACED.replace(" EUR", "") + "Indemnité forfaitaire : 40 €\n"
        self.refuse({
            "a code": bare.replace("Échéance", "Devise : XAF\nÉchéance"), "a header": bare.replace("Montant HT", "Montant FCFA"),
            "a sentence": bare + "Montants en DH\n", "a symbol": PLACED + "₹\n", "none but the 40 € of the law": bare,
        })
        self.assertEqual(facts(bare + "Montants en euros\nDevise : EUR\n")[3], 750.0)

    def test_a_name_that_is_not_the_client(self):
        placed = lambda client: PLACED.replace("Atelier Fictif SARL\n4 place du Test\n75011 Paris", client)
        self.refuse({
            "somebody else after the issuer, the client first": placed("Imprimerie Fictive SARL\n75009 Paris").replace("Camille EXEMPLE EI", "Maison Fictive\n12 quai Fictif\n69002 Lyon\nCamille EXEMPLE EI"),
            "the seller of a training, who signs the footer": PLACED + "Atelier Fictif SARL - SIRET 111 111 111 00011\n",
            "a legal form alone": LABELLED.replace("Studio Imaginaire SAS", "SARL\nStudio Imaginaire"),
            "an insurer": placed("Assurance Fictive SA\n75009 Paris"),
            "a subject that ends like a company": placed("Captation vidéo AG\n4 place du Test\n75011 Paris"),
            "the account holder in the footer": placed("Maison Fictive\n4 place du Test\n75011 Paris") + "Destinataire : Camille Exemple\n",
            "a company in the footer": placed("Maison Fictive\n4 place du Test\n75011 Paris") + "Destinataire : Atelier Fictif SARL\n",
            "a town": LABELLED.replace("Studio Imaginaire SAS\n12 quai Fictif, 69002 Lyon", "Lyon\n12 quai Fictif, 69002 Lyon"),
            "a town in the footer": placed("Maison Fictive\n4 place du Test\n75011 Paris") + "Facturé à : Antony\n",
        })

    def test_the_seller_is_not_the_user(self):
        shop = VAT.replace("Émetteur\nCamille EXEMPLE EI\n8 rue des Essais", "Papeterie Fictive\n3 rue du Papier").replace("Destinataire\nStudio Imaginaire SAS", "Client\nCamille Exemple")
        self.refuse({
            "a tagline": shop.replace("Papeterie Fictive", "Compta Fictive\nLa gestion des micro-entrepreneurs"),
            "a number": shop.replace("2026-0042", "EI-2026-42"),
            "a footer": shop + "Offre réservée aux auto-entrepreneurs\n",
            "a form under the client's address": shop.replace("69002 Lyon", "69002 Lyon\nFrance\nMicro-entrepreneur"),
            "a form in full": shop.replace("69002 Lyon", "69002 Lyon\nEntreprise individuelle"),
            "two sole traders": LABELLED.replace("Facturé à", "Noé FICTIF EI\nFacturé à"),
            "nobody named, a person as the client": LABELLED.replace("Camille EXEMPLE EI", "Atelier Exemple").replace("Studio Imaginaire SAS", "Lina Fictive"),
        })

    def test_the_issuer_is_a_name(self):
        for status in ("Entrepreneur individuel à responsabilité limitée", "Auto-entrepreneur depuis 2019", "Micro-entrepreneur", "Entreprise individuelle"):
            self.assertEqual(read(LABELLED.replace("Camille EXEMPLE EI", "Camille Exemple\n" + status)).issuer.name, "Camille Exemple", status)
        self.assertEqual(read(VAT.replace("Émetteur\n", "Émetteur\nAtelier du Test\n")).issuer.name, "Camille EXEMPLE")

    def test_two_registration_numbers_are_none(self):
        self.assertEqual(read(PLACED.replace("SIRET :", "SIREN 111 111 111\nSIRET :")).issuer.siret, "")

    def test_details_under_an_item_say_nothing_about_the_next_one(self):
        text = LABELLED.replace("Siret", "Menuiserie : ventes et prestations de services\nSiret").replace(
            "Développement front-end (jours) 5350.00 EUR 1750.00 EUR\nCréation du logo 1150.00 EUR 150.00 EUR",
            "Chaises en chêne 5350.00 EUR 1750.00 EUR\nmeuble : vente\nPose 1150.00 EUR 150.00 EUR\nmain-d'œuvre")
        self.assertEqual([(l.amount_ht, l.category) for l in read(text).invoice.lines], [(1750.0, "UNKNOWN"), (150.0, "UNKNOWN")])


class Details(unittest.TestCase):
    def test_the_category_comes_from_explicit_words(self):
        kinds = lambda text: (read(text).issuer.activity, {l.category for l in read(text).invoice.lines})
        self.assertEqual(kinds(DEPOSIT), ("Consultante (BIC prestations)", {"BIC_SERVICES"}))
        self.assertEqual(kinds(FEES), ("Ostéopathe (BNC)", {"BNC"}))
        self.assertEqual(kinds(PLACED), ("", {"UNKNOWN"}))
        self.assertEqual(kinds(DEPOSIT.replace("Consultante (BIC prestations)", "Coach\nBIC : FICTFRPP")), ("", {"UNKNOWN"}))
        self.assertEqual(read(SHOP).issuer.activity, "Vente de bougies artisanales")

    def test_an_activity_printed_on_two_lines(self):
        """« Vente de pièces » under « Plombier » would put the plumber's work in the box of the sales."""
        shop = lambda activity: read(LABELLED.replace("Siret", activity + "\nSiret"))
        for activity in ("Vente de bougies", "Vente de bougies\n8 rue des Essais\n92160 Antony\nFrance\ncontact@atelier.example"):
            self.assertEqual({l.category for l in shop(activity).invoice.lines}, {"BIC_VENTES"}, activity)
        self.assertEqual(read(PLACED.replace("Camille EXEMPLE EI\nCoach en organisation", "Atelier du Test\nVente de bougies")).issuer.activity, "Vente de bougies")
        for activity in ("Plombier chauffagiste\nVente de pièces détachées", "Vente de pièces détachées\nPlombier chauffagiste",
                         "Plombier chauffagiste\nVente de pièces détachées\n8 rue des Essais\n92160 Antony"):
            self.assertEqual((shop(activity).issuer.activity, {l.category for l in shop(activity).invoice.lines}), ("", {"UNKNOWN"}), activity)
        self.assertEqual(shop("Coach (BNC)\nVente de livres").issuer.activity, "Coach (BNC) · Vente de livres")
        self.assertEqual({l.category for l in shop("Coach (BNC)\nVente de livres").invoice.lines}, {"UNKNOWN"})
        self.assertEqual({l.category for l in shop("Fleuriste\nVente de fleurs (BIC)").invoice.lines}, {"BIC_VENTES"})

    def test_a_mixed_activity_is_settled_line_by_line_or_left_unknown(self):
        text = CELLS.replace("Rédactrice web (BNC)", "Menuisière (BIC ventes + prestations)").replace("Refonte éditoriale", "Table en chêne (vente)")
        self.assertEqual([l.category for l in read(text).invoice.lines], ["BIC_VENTES", "UNKNOWN"])
        self.assertEqual({l.category for l in read(text.replace("Table en chêne (vente)", "Atelier : vente en ligne")).invoice.lines}, {"UNKNOWN"})

    def test_the_name_on_one_line_with_the_activity(self):
        self.assertEqual(read(FEES).issuer.name, "Karim EXEMPLE")
        self.assertEqual(read(FEES.replace(" · Ostéopathe (BNC)\nSIRET 000 000 000 00000", " - Ostéopathe\nSIRET 000 000 000 00000 - EI")).issuer.name, "Karim EXEMPLE")

    def test_the_client_name_stops_before_the_address(self):
        for printed in ("Client : Studio Imaginaire SAS, 69002 Lyon", "Client : Studio Imaginaire SAS — SIRET 111 111 111 00000", "Bill to: Studio Imaginaire SAS",
                        "Adressée à : Studio Imaginaire SAS · 12 quai Fictif"):
            self.assertEqual(facts(LABELLED.replace("Facturé à\nStudio Imaginaire SAS\n12 quai Fictif, 69002 Lyon", printed))[2], "Studio Imaginaire SAS")


class Chain(unittest.TestCase):
    def test_a_proven_invoice_never_reaches_the_model(self):
        with mock.patch.object(extract_mistral, "_ask_model", side_effect=AssertionError("the model was asked")):
            d = extract_from_text(VAT, "f.pdf")
        self.assertEqual((d.invoice.total_ht, d.notes, d.confidence), (1440.0, [], 1.0))
        self.assertEqual(len(d.verified), 2)

    def test_the_others_do(self):
        with mock.patch.object(extract_mistral, "_ask_model", side_effect=extract_mistral.ModelUnavailable):
            self.assertRaises(extract_mistral.ModelUnavailable, extract_from_text, VAT.replace("1728.00", "1728.01"), "f.pdf")

    def test_hostile_texts_take_no_time(self):
        """Just under the limits of the reader: a longer text is refused unread."""
        for piece in ("Client : Studio A\n", "12 mars 26 ", "N° F26 - ", "20 % 1.00 EUR ",
                      "Facture n° ", "1 ", "123 ", "1", "a", "- ", "Client : ", "Total HT\n", "Désignation\n", "N°\n", "12.03 ", "1.00 EUR ", "Date d'émission ", "PAYÉE le "):
            for around in ("{}", PLACED[:-1] + "{}", PLACED.replace("Désignation", "{}\nDésignation"), PLACED.replace("Séance de", "Séance {} de")):
                start = time.perf_counter()
                read(around.replace("{}", piece * min(40_000 // len(piece), (invoice_reader.MAX_LINES - 50) // max(piece.count("\n"), 1))))
                self.assertLess(time.perf_counter() - start, 2, piece)


if __name__ == "__main__":
    unittest.main()
