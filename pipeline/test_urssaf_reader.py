"""pipeline/urssaf_reader.py: declared turnover is read by code only when the page itself proves each amount."""
import glob, os, time, unittest
from unittest import mock
from pipeline import extract_mistral, rules, urssaf_reader
from pipeline.checks import check
from pipeline.schema import DOUBTFUL, BankLine, BankStatement, Document

ATTESTATION = """ATTESTATION FISCALE 2025
MICRO-ENTREPRENEUR
RÉGIME MICRO SOCIAL SIMPLIFIÉ
A REIMS, le 12 Février 2026
Urssaf
N° Sécurité Sociale 0 00 00 00 000 000
N° SIRET 000 000 000 00000
Page 1/1
CAMILLE EXEMPLE
Afin de vous aider à compléter votre déclaration fiscale, nous vous adressons le détail des recettes
déclarées à notre organisme au titre de l'année 2025.
Régime fiscal
Montant du chiffre d'affaires
Prestations BNC
31308.00 EUR
Ventes
0.00 EUR
Prestations BIC
0.00 EUR
Location de meublé de tourisme classé
0.00 EUR
"""
OPTED = """Vous avez opté pour le versement libératoire de l'impôt sur le revenu.
Nous vous rappelons que pour bénéficier du versement libératoire de l'impôt, vous devez relever du
régime micro fiscal et le revenu global de votre foyer fiscal ne doit pas dépasser, en 2023, 28797.00 EUR par part de quotient familial.
"""
NOT_SAID = """Nous vous précisons que les montants sont à déclarer sous les rubriques du régime micro entreprise
correspondant à votre activité de ventes, de prestations BIC ou de prestations BNC.
En effet, les rubriques micro-entrepreneurs concernent les personnes ayant opté pour le versement
libératoire de l'impôt sur le revenu.
"""
RECAP = """Récapitulatif de votre déclaration en ligne
Régime micro-social simplifié - mars 2026
SIRET 000 000 000 00000
Artisan
Vous n'avez pas opté pour le versement libératoire de l'impôt sur le revenu.
Résumé de la déclaration et du paiement effectué
Origine de la déclaration
Chiffre d'affaires
Cotisations et contributions
Montant du paiement
Date du paiement
Mode
Site internet
3 100 €
540.00 EUR
540.00 EUR
30/04/2026
Télépaiement
Déclaration de chiffre d'affaires
Nature du chiffre d'affaires
Chiffre d'affaires
Total des cotisations
Cotisations
CFP
Taxe CCI/CMA
Versement libératoire
Montant totaux
3 100 €
540.00 EUR
523.00 EUR
7.00 EUR
10.00 EUR
0.00 EUR
Chiffre d'affaires des
activités de prestations
de services
commerciales ou
artisanales (BIC
prestations)
1 200 €
-
295.00 EUR
-
-
0.00 EUR
Chiffre d'affaires des
activités de ventes de
marchandises et
assimilées (BIC ventes)
1 900 €
-
228.00 EUR
-
-
0.00 EUR
Recettes des activités
libérales (BNC)
0.00 EUR
-
0.00 EUR
-
-
0.00 EUR
(1) CFP : Contribution à la Formation Professionnelle. Elle est calculée sur le total du chiffre d'affaires déclaré.
"""
HISTORY = """Historique de mes déclarations
Mes attestations
Cette page tient compte des mouvements jusqu'au : 11 avril 2026.
Pour chacun de vos comptes, vous retrouverez l'historique complet avec le chiffre d'affaires global ainsi que les cotisations
et contributions payées pour chaque période.
N° de compte : 000 000000000000000 actif depuis le 05/07/2021
2026
Période
Montant du chiffre d'affaires
Montant des cotisations et contributions
Reste à payer
Mars 2026
2400.00 EUR
660.00 EUR
0.00 EUR
Février 2026
0.00 EUR
0.00 EUR
0.00 EUR
Janvier 2026
1200.00 EUR
330.00 EUR
0.00 EUR
"""
PAYMENTS = """Mes paiements
Mes versements
2026
Date de versement
Montant
Mode de versement
02/03/2026
330.00 EUR
TELEPAIEMENT
31/03/2026
509.00 EUR
TELEPAIEMENT
Total
839.00 EUR
"""
VIGILANCE = """Attestation de vigilance
ATTESTATION DE FOURNITURE DES DÉCLARATIONS SOCIALES ET DE PAIEMENT DES COTISATIONS ET CONTRIBUTIONS
(article L. 243-15 du code de la sécurité sociale)
L'Urssaf atteste que CAMILLE EXEMPLE, SIRET 000 000 000 00000, est à jour de ses obligations au 31/03/2026.
"""


def read(text):
    return urssaf_reader.read(text, "u.pdf")


def declared(text):
    d = read(text)
    return d and d.urssaf and [(q.quarter, q.category, q.amount) for q in d.urssaf.quarters]


class Attestation(unittest.TestCase):
    def test_the_category_with_turnover_for_the_year(self):
        d = read(ATTESTATION + OPTED)
        self.assertEqual((d.doc_type, d.urssaf.year, d.urssaf.versement_liberatoire), ("urssaf_recap", 2025, True))
        self.assertEqual(declared(ATTESTATION + OPTED), [("AN", "BNC", 31308.0)])
        self.assertEqual((d.issuer.siret, d.confidence, d.notes, len(d.verified)), ("00000000000000", 1.0, [], 1))
        self.assertEqual(check(d, ATTESTATION + OPTED).notes, [])

    def test_one_entry_per_category(self):
        text = ATTESTATION.replace("Ventes\n0.00", "Ventes\n18200.00").replace("Prestations BIC\n0.00", "Prestations BIC\n9450.00")
        self.assertEqual(declared(text), [("AN", "BNC", 31308.0), ("AN", "BIC_VENTES", 18200.0), ("AN", "BIC_SERVICES", 9450.0)])

    def test_label_and_amount_on_the_same_line_or_in_a_table(self):
        text = ATTESTATION.replace("Régime fiscal\nMontant", "Régime fiscal Montant").replace("Prestations BNC\n31308.00 EUR", "Prestations BNC 31 308 €")
        self.assertEqual(declared(text), [("AN", "BNC", 31308.0)])
        text = ATTESTATION.replace("Régime fiscal\nMontant du chiffre d'affaires", "| Régime fiscal | Montant du chiffre d’affaires |").replace("BNC\n31308.00 EUR", "BNC | 31 308 € |")
        self.assertEqual(declared(text), [("AN", "BNC", 31308.0)])

    def test_the_official_wordings_of_the_categories(self):
        for label, category in (("Ventes de marchandises (BIC)", "BIC_VENTES"), ("- Vente de marchandises, objets, fournitures, denrées à emporter ou à consommer sur place", "BIC_VENTES"),
                                ("Prestations de services commerciales ou artisanales (BIC)", "BIC_SERVICES"), ("Prestations de services BIC", "BIC_SERVICES"),
                                ("Autres prestations de services", "BNC"), ("Activités libérales (BNC)", "BNC"), ("Professions libérales réglementées (Cipav)", "BNC"),
                                ("Prestations de services (BNC)", "BNC")):
            text = "\n".join(ATTESTATION.splitlines()[:13]) + f"\n{label}\n2400.00 EUR\n"
            self.assertEqual(declared(text), [("AN", category, 2400.0)], label)

    def test_a_wording_the_code_does_not_know_goes_to_the_model(self):
        for label in ("Prestations de services", "Revenus exceptionnels", "Ventes à déclarer", "Prestations de services (BIC/BNC)", "Cotisations BNC", "Ventes, seuil de TVA"):
            for text in (ATTESTATION + f"{label}\n300.00 EUR\n", ATTESTATION.replace("Ventes\n", f"{label}\n")):
                self.assertIsNone(read(text), label)

    def test_a_label_that_names_two_categories_goes_to_the_model(self):
        for label in ("Ventes et prestations de services", "Ventes et activités artisanales", "Activités libérales et commerciales", "Activités libérales, commerciales ou artisanales",
                      "Prestations de services (BIC/BNC)"):
            self.assertIsNone(read("\n".join(ATTESTATION.splitlines()[:13]) + f"\n{label}\n2400.00 EUR\n"), label)

    def test_a_table_as_the_optical_reading_of_a_scan_writes_it(self):
        text = "\n".join(ATTESTATION.splitlines()[:11]) + """
| Régime fiscal | Montant du chiffre d'affaires |
|---|---|
| Prestations BNC | 0.00 EUR |
| Ventes | 18200.00 EUR |
"""
        self.assertEqual(declared(text), [("AN", "BIC_VENTES", 18200.0)])
        text = "# Historique de mes déclarations\nUrssaf\n| **Période** | **Montant du chiffre d'affaires** | **Montant des cotisations<br>et contributions** |\n| --- | --- | --- |\n| Mars 2026 | 2 400 € | 660 € |\n"
        self.assertEqual(declared(text), [("M3", "UNKNOWN", 2400.0)])

    def test_a_category_impia_has_no_box_for_goes_to_the_model_unless_it_is_zero(self):
        self.assertIsNone(read(ATTESTATION.replace("classé\n0.00", "classé\n5000.00")))

    def test_amounts_that_are_not_next_to_their_category_go_to_the_model(self):
        head, rows = ATTESTATION.splitlines()[:13], ATTESTATION.splitlines()[13:]
        labels, amounts = rows[::2], rows[1::2]
        by_column = head + labels + amounts
        amount_first = head + [x for pair in zip(amounts, labels) for x in pair]
        shifted = head[:11] + amounts[:1] + head[11:] + [x for pair in zip(labels, amounts[1:]) for x in pair]
        for lines in (by_column, amount_first, shifted):
            self.assertIsNone(read("\n".join(lines)))

    def test_a_category_without_a_readable_amount_goes_to_the_model(self):
        for cell in ("", "18200,00\n", "1.250 €\n", "-150.00 EUR\n", "3\n400.00 EUR\n"):
            self.assertIsNone(read(ATTESTATION + "Vente de marchandises\n" + cell), cell)
            self.assertIsNone(read(ATTESTATION.replace("Ventes\n0.00 EUR\n", "Ventes\n" + cell)), cell)

    def test_turnover_is_declared_in_whole_euros(self):
        self.assertIsNone(read(ATTESTATION.replace("31308.00", "31308.50")))

    def test_the_same_category_twice_goes_to_the_model(self):
        self.assertIsNone(read(ATTESTATION + "Prestations BNC\n200.00 EUR\n"))

    def test_a_printed_total_must_be_the_sum(self):
        self.assertEqual(declared(ATTESTATION + "Total\n31308.00 EUR\n"), [("AN", "BNC", 31308.0)])
        self.assertIsNone(read(ATTESTATION + "Total\n31309.00 EUR\n"))
        self.assertIsNone(read(ATTESTATION + "Votre chiffre d'affaires de l'année est de 40000.00 EUR.\n"))

    def test_the_year_of_the_income_must_be_said_once(self):
        self.assertEqual(declared(ATTESTATION.replace("FISCALE 2025", "FISCALE")), [("AN", "BNC", 31308.0)])
        self.assertIsNone(read(ATTESTATION.replace("FISCALE 2025", "FISCALE 2024")))
        self.assertIsNone(read(ATTESTATION.replace("au titre de l'année 2025", "")))                 # the title may be the year it was issued
        self.assertIsNone(read(ATTESTATION + ATTESTATION.replace("2025", "2024")))
        self.assertIsNone(read(ATTESTATION.replace("des recettes\ndéclarées à notre organisme au titre de l'année 2025", "de votre compte pour l'année 2025")))

    def test_ceilings_are_not_turnover(self):
        table = "Activité\nChiffre d'affaires\nVentes de marchandises\n203 100 €\nPrestations de services BIC\n83 600 €\n"
        for title in ("Seuils au titre de l'année 2026", "Chiffre d'affaires maximum pour l'année 2026", "Plafonds : vous avez déclaré au titre de l'année 2026"):
            self.assertIsNone(read(f"Urssaf\nTéléchargez aussi votre attestation fiscale.\n{title}\n{table}"), title)

    def test_the_name_only_when_the_page_says_it_is_one(self):
        self.assertEqual(read(ATTESTATION).issuer.name, "")
        self.assertEqual(read(ATTESTATION.replace("CAMILLE EXEMPLE", "Nom : EXEMPLE Camille")).issuer.name, "EXEMPLE Camille")
        self.assertEqual(read(ATTESTATION.replace("CAMILLE EXEMPLE", "Entreprise : individuelle")).issuer.name, "")

    def test_nothing_declared_is_one_zero(self):
        self.assertEqual(declared(ATTESTATION.replace("31308.00", "0.00")), [("AN", "UNKNOWN", 0.0)])


class Option(unittest.TestCase):
    def option(self, sentence, text=ATTESTATION):
        return read(text + sentence).urssaf.versement_liberatoire

    def test_said(self):
        self.assertIs(self.option("Vous avez opté pour le versement libératoire de l'impôt sur le revenu.\n"), True)
        self.assertIs(self.option("Option pour le versement libératoire de l'impôt sur le revenu : OUI.\n"), True)
        self.assertIs(self.option("Vous n'avez pas opté pour le versement\nlibératoire de l’impôt sur le revenu.\n"), False)
        self.assertIs(self.option("Option versement libératoire : NON\n"), False)

    def test_an_amount_paid_for_it(self):
        for line in ("Montant du versement libératoire de l'impôt sur le revenu : ", "Versement libératoire de l'impôt sur le revenu\n", "Versement libératoire payé : "):
            self.assertIs(self.option(line + "688.00 EUR\n"), True, line)
            self.assertIsNone(self.option(line + "0.00 EUR\n"), line)

    def test_an_amount_paid_for_it_in_its_own_column(self):
        text = ATTESTATION.replace("d'affaires\n", "d'affaires\nVersement libératoire\n").replace(" EUR\n", " EUR\n0.00 EUR\n")
        self.assertIsNone(self.option("", text))
        self.assertIs(self.option("", text.replace("31308.00 EUR\n0.00", "31308.00 EUR\n688.00")), True)

    def test_not_said(self):
        for sentence in ("", NOT_SAID, "Si vous avez opté pour le versement libératoire, utilisez les cases 5TA, 5TB ou 5TE.\n",
                         "Si\nvous n'avez pas opté pour le versement libératoire, utilisez les cases 5KO, 5KP ou 5HQ.\n",
                         "Vous avez opté pour le versement libératoire : cases 5TA, 5TB, 5TE. Vous n'avez pas opté : cases 5KO, 5KP, 5HQ.\n",
                         "Vous avez opté pour le versement libératoire ? Consultez notre site.\n", "Option versement libératoire : oui / non\n",
                         "Vous avez opté pour le versement libératoire à compter du 01/01/2027.\n", "Versement libératoire : non communiqué\n",
                         "Vous avez opté pour le versement libératoire.\nVous n'avez pas opté pour le versement libératoire.\n",
                         "Ces montants vont en 5TE lorsque\nvous avez opté pour le versement libératoire.\n", "Vous avez opté pour le versement libératoire\nCases 5TA, 5TB ou 5TE\n",
                         "Vous avez opté pour le versement libératoire, reportez ces montants en 5TA, 5TB ou 5TE. Sinon en 5KO, 5KP ou 5HQ.\n"):
            self.assertIsNone(self.option(sentence), sentence)

    def test_an_amount_that_cannot_be_the_one_paid_goes_to_the_model(self):
        for amount in ("31308.00", "6887.00", "7.00"):          # the turnover, the contributions, the CFP
            self.assertIsNone(read(ATTESTATION + f"Versement libératoire\n{amount} EUR\n"), amount)

    def test_the_option_said_but_nothing_paid_for_it_is_not_known(self):
        text = ATTESTATION.replace("d'affaires\n", "d'affaires\nVersement libératoire\n").replace(" EUR\n", " EUR\n0.00 EUR\n")
        self.assertIsNone(self.option("Vous avez opté pour le versement libératoire de l'impôt sur le revenu.\n", text))


class Recap(unittest.TestCase):
    def test_one_month_two_categories(self):
        d = read(RECAP)
        self.assertEqual(declared(RECAP), [("M3", "BIC_SERVICES", 1200.0), ("M3", "BIC_VENTES", 1900.0)])
        self.assertEqual((d.urssaf.year, d.urssaf.versement_liberatoire, d.issuer.siret, d.notes, len(d.verified)), (2026, False, "00000000000000", [], 1))
        self.assertEqual(check(d, RECAP).notes, [])

    def test_the_ways_to_name_a_quarter(self):
        for printed, period in (("3ème trimestre 2026", "T3"), ("3e trimestre 2026", "T3"), ("T3 2026", "T3"), ("1er trimestre 2026", "T1"), ("trimestre 4 - 2026", "T4"),
                                ("du 01/07/2026 au 30/09/2026", "T3"), ("du 01/02/2028 au 29/02/2028", "M2"), ("AOÛT 2026", "M8"), ("févr. 2026", "M2")):
            self.assertEqual([p for p, _, _ in declared(RECAP.replace("mars 2026", printed))], [period, period], printed)

    def test_no_period_or_two_periods_go_to_the_model(self):
        self.assertIsNone(read(RECAP.replace(" - mars 2026", "")))
        self.assertIsNone(read(RECAP + "Prochaine déclaration : avril 2026\n"))
        self.assertIsNone(read(RECAP.replace(" - mars 2026", "") + "Prochaine déclaration : avril 2026\n"))
        self.assertIsNone(read(RECAP.replace(" - mars 2026", "") + "Paiement attendu en avril 2026\n"))
        self.assertIsNone(read(RECAP.replace("mars 2026", "du 15/01/2026 au 31/03/2026")))
        self.assertIsNone(read(RECAP + "Période du 01/01/2026 au 31/03/2026\n"))

    def test_an_estimate_a_draft_or_a_cancelled_declaration_goes_to_the_model(self):
        self.assertIsNone(read(RECAP.replace("Récapitulatif de votre déclaration en ligne", "Simulation : récapitulatif de votre déclaration")))
        for sentence in ("Cette déclaration a été annulée.", "Vérifiez votre déclaration avant de la valider.", "Déclaration en attente de validation", "Statut : à valider"):
            self.assertIsNone(read(RECAP + sentence + "\n"), sentence)

    def test_one_category_without_a_total_row_is_proven_by_the_summary(self):
        text = RECAP.split("Montant totaux")[0].replace("3 100 €", "1 200 €") + "Recettes des activités\nlibérales (BNC)\n1 200 €\n-\n540.00 EUR\n-\n-\n0.00 EUR\n"
        self.assertEqual(declared(text), [("M3", "BNC", 1200.0)])
        self.assertIsNone(read(text.replace("Site internet\n1 200 €", "Site internet\n1 300 €")))

    def test_the_totals_must_agree(self):
        self.assertIsNone(read(RECAP.replace("1 900 €", "1 800 €")))
        self.assertIsNone(read(RECAP.replace("Montant totaux\n3 100 €", "Montant totaux\n3 000 €")))
        self.assertIsNone(read(RECAP.replace("Site internet\n3 100 €", "Site internet\n3 000 €")))

    def test_an_extra_cell_goes_to_the_model_even_when_the_sum_seems_right(self):
        self.assertIsNone(read(RECAP.replace("prestations)\n1 200 €", "prestations)\n3 100 €\n1 200 €")))

    def test_an_amount_in_the_option_column_says_the_option_is_on(self):
        lines = RECAP.replace("Vous n'avez pas opté pour le versement libératoire de l'impôt sur le revenu.\n", "")
        self.assertIsNone(read(lines).urssaf.versement_liberatoire)
        self.assertIs(read(lines.replace("10.00 EUR\n0.00 EUR", "10.00 EUR\n48.00 EUR")).urssaf.versement_liberatoire, True)

    def test_an_amount_for_the_option_against_the_sentence_goes_to_the_model(self):
        self.assertIsNone(read(RECAP.replace("10.00 EUR\n0.00 EUR", "10.00 EUR\n48.00 EUR")))

    def test_a_declaration_of_zero_is_a_declared_period(self):
        text = RECAP.replace("3 100 €", "0.00 EUR").replace("1 200 €", "0.00 EUR").replace("1 900 €", "0.00 EUR")
        for amount in ("540.00", "523.00", "295.00", "228.00", "7.00", "10.00"):
            text = text.replace(f"\n{amount} EUR", "\n0.00 EUR")
        self.assertEqual(declared(text), [("M3", "UNKNOWN", 0.0)])

    def test_columns_in_another_order_go_to_the_model(self):
        self.assertIsNone(read(RECAP.replace("Nature du chiffre d'affaires\nChiffre d'affaires\nTotal des cotisations", "Nature du chiffre d'affaires\nTotal des cotisations\nChiffre d'affaires")))

    def test_a_wrapped_label_printed_around_its_amounts_goes_to_the_model(self):
        moved = RECAP.replace("Chiffre d'affaires des\nactivités de prestations\nde services\ncommerciales ou\nartisanales (BIC\nprestations)\n1 200 €\n-\n295.00 EUR\n-\n-\n0.00 EUR",
                              "Chiffre d'affaires des\n1 200 €\n-\n295.00 EUR\n-\n-\n0.00 EUR\nactivités de prestations\nde services\ncommerciales ou\nartisanales (BIC\nprestations)")
        self.assertNotEqual(moved, RECAP)
        self.assertIsNone(read(moved))

    def test_two_declarations_in_one_file_go_to_the_model(self):
        self.assertIsNone(read(RECAP + RECAP.replace("mars 2026", "avril 2026")))
        self.assertIsNone(read(RECAP + RECAP))


class History(unittest.TestCase):
    def test_one_entry_per_declared_period_zero_included(self):
        d = read(HISTORY)
        self.assertEqual(declared(HISTORY), [("M3", "UNKNOWN", 2400.0), ("M2", "UNKNOWN", 0.0), ("M1", "UNKNOWN", 1200.0)])
        self.assertEqual((d.urssaf.year, d.urssaf.versement_liberatoire, d.notes, len(d.verified)), (2026, None, [], 1))
        self.assertEqual(check(d, HISTORY).notes, [])

    def test_quarters_and_rows_on_one_line(self):
        text = HISTORY.split("Mars 2026")[0] + "3ème trimestre 2026 6 400 € 1 591 € 0.00 EUR\n2ème trimestre 2026 900.00 EUR 224.00 EUR 0.00 EUR Télécharger mon justificatif\n"
        self.assertEqual(declared(text), [("T3", "UNKNOWN", 6400.0), ("T2", "UNKNOWN", 900.0)])

    def test_a_period_not_declared_yet_is_said_and_not_counted(self):
        for row in ("Avril 2026\nÀ déclarer\n", "Avril 2026\n-\n-\n-\n", "Avril 2026\n0.00 EUR\n0.00 EUR\n0.00 EUR\nNon déclarée\n", "Avril 2026\n-\nÀ déclarer\n-\n",
                    "Avril 2026\nRevenus non déclarés\n0.00 EUR\n0.00 EUR\n0.00 EUR\n"):
            for text in (HISTORY.replace("Mars 2026", row + "Mars 2026", 1), HISTORY + row):
                self.assertEqual([p for p, _, _ in declared(text)], ["M3", "M2", "M1"], row)
                self.assertEqual(len(read(text).notes), 1)
                self.assertIn("avril 2026", read(text).notes[0])

    def test_nothing_declared_yet_goes_to_the_model(self):
        self.assertIsNone(read(HISTORY.split("Mars 2026")[0] + "Janvier 2026\nÀ déclarer\n"))

    def test_a_period_that_is_not_a_whole_month_or_quarter_goes_to_the_model(self):
        self.assertIsNone(read(HISTORY.replace("Mars 2026", "du 15/03/2026 au 31/03/2026")))
        self.assertIsNone(read(HISTORY + "du 15/04/2026 au 30/04/2026\nÀ déclarer\n"))

    def test_an_amount_with_a_status_that_denies_it_goes_to_the_model(self):
        self.assertIsNone(read(HISTORY.replace("0.00 EUR\nFévrier", "0.00 EUR\nÀ déclarer\nFévrier")))

    def test_an_amount_the_urssaf_estimated_goes_to_the_model(self):
        for status in ("Taxation d'office", "Montant estimé", "En attente"):
            self.assertIsNone(read(HISTORY + status + "\n"), status)

    def test_contributions_cannot_pass_for_turnover(self):
        swapped = HISTORY.replace("Montant du chiffre d'affaires\nMontant des cotisations et contributions", "Montant des cotisations et contributions\nMontant du chiffre d'affaires")
        self.assertIsNone(read(swapped))
        self.assertIsNone(read(HISTORY.replace("1200.00 EUR\n330.00 EUR\n0.00 EUR", "330.00 EUR\n0.00 EUR\n0.00 EUR")))

    def test_a_missing_or_extra_cell_goes_to_the_model(self):
        self.assertIsNone(read(HISTORY.replace("2400.00 EUR\n660.00 EUR", "2400.00 EUR")))
        self.assertIsNone(read(HISTORY.replace("660.00 EUR", "660.00 EUR\n12.00 EUR")))
        self.assertIsNone(read(HISTORY + "Régularisation\n50.00 EUR\n12.00 EUR\n0.00 EUR\n"))
        self.assertIsNone(read(HISTORY.replace("2400.00 EUR", "2\n400.00 EUR")))
        self.assertIsNone(read(HISTORY.split("Février 2026")[0].replace("2400.00 EUR", "Total\n2400.00 EUR")))

    def test_the_same_period_twice_or_two_years_go_to_the_model(self):
        self.assertIsNone(read(HISTORY.replace("Février 2026", "Mars 2026")))
        self.assertIsNone(read(HISTORY.replace("Janvier 2026", "Décembre 2025")))
        self.assertIsNone(read(HISTORY.replace("Janvier 2026", "1er trimestre 2026")))

    def test_periods_out_of_order_go_to_the_model(self):
        swapped = HISTORY.replace("Mars 2026", "M").replace("Février 2026", "Mars 2026").replace("M\n", "Février 2026\n", 1)
        self.assertIsNone(read(swapped))
        rows = HISTORY.split("Reste à payer\n")[1].splitlines(keepends=True)
        self.assertEqual(len(declared(HISTORY.split("Mars 2026")[0] + "".join(rows[8:] + rows[4:8] + rows[:4]))), 3)          # oldest first

    def test_a_header_repeated_on_the_next_page(self):
        header = "Période\nMontant du chiffre d'affaires\nMontant des cotisations et contributions\nReste à payer\n"
        self.assertEqual(len(declared(HISTORY.replace("Février 2026", header + "Février 2026"))), 3)

    def test_a_total_must_be_the_sum(self):
        self.assertEqual(len(declared(HISTORY + "Total\n3 600 €\n990.00 EUR\n0.00 EUR\n")), 3)
        self.assertEqual(len(declared(HISTORY + "Total 2026\n3 600 €\n990.00 EUR\n0.00 EUR\n")), 3)
        self.assertIsNone(read(HISTORY + "Total\n3 700 €\n990.00 EUR\n0.00 EUR\n"))

    def test_a_history_without_the_contributions(self):
        text = HISTORY.replace("Montant des cotisations et contributions\n", "").replace("660.00 EUR\n", "").replace("330.00 EUR\n", "").replace("0.00 EUR\n0.00 EUR\n0.00", "0.00 EUR\n0.00")
        self.assertEqual(declared(text), declared(HISTORY))

    def test_a_history_of_contributions_only(self):
        rows = "".join(f"{month} 2026\n13/0{n}/2026\n30/0{n}/2026\n{amount}.00 EUR\nTélécharger mon justificatif\n" for month, n, amount in (("Mars", 4, 660), ("Février", 3, 0), ("Janvier", 2, 330)))
        text = HISTORY.split("Montant du")[0] + "Enregistrée le\nExigible au\nMontant des cotisations\nJustificatif\n" + rows
        d = read(text)
        self.assertEqual((d.doc_type, d.urssaf, len(d.notes)), ("other", None, 1))
        self.assertIn("cotisations par période", d.notes[0])
        self.assertIsNone(read(text.replace("2026\nPériode", "Chiffre d'affaires 2026 : 3 600 €\nPériode")))

    def test_a_page_whose_turnover_has_an_unknown_title_is_not_called_contributions(self):
        self.assertIsNone(read(HISTORY.replace("Montant du chiffre d'affaires", "Montant déclaré")))
        self.assertIsNone(read(HISTORY.replace("Montant du chiffre d'affaires\n", "")))
        self.assertIsNone(read(HISTORY.replace("Montant du chiffre d'affaires\n", "").replace("Reste à payer", "Reste à payer\nMontant déclaré")))


class NotTurnover(unittest.TestCase):
    def test_payments_and_vigilance_say_which_document_to_add(self):
        for text in (PAYMENTS, VIGILANCE):
            d = read(text)
            self.assertEqual((d.doc_type, d.urssaf, d.confidence, len(d.notes)), ("other", None, 1.0, 1))
            self.assertIn("attestation fiscale", d.notes[0])
        self.assertEqual(read(PAYMENTS.replace("Date de versement", "Date de paiement").replace("Mode de versement", "Mode de paiement")).doc_type, "other")

    def test_a_payment_plan_of_the_urssaf(self):
        text = "Urssaf\nÉchéancier de vos cotisations\nDate\nMontant\n05/02/2026\n112.00 EUR\n"
        self.assertEqual(read(text).doc_type, "other")
        self.assertIsNone(read(text.replace("Urssaf", "Mutuelle Fictive")))
        self.assertIsNone(read(text + "Cotisations calculées sur le chiffre d'affaires ci-dessous\nMars 2026\n2 400 €\n"))

    def test_a_vigilance_that_prints_turnover_goes_to_the_model(self):
        self.assertIsNone(read(VIGILANCE + "Chiffre d'affaires déclaré au titre du 1er trimestre 2026 : 3 600 €\n"))

    def test_a_history_of_contributions_that_prints_turnover_goes_to_the_model(self):
        text = "Historique de mes cotisations Urssaf\nPériode\nMontant des cotisations\nMars 2026\n528.00 EUR\nFévrier 2026\n0.00 EUR\n"
        self.assertEqual(read(text).doc_type, "other")
        for sentence in ("Chiffre d'affaires de mars : 2 400 €", "2 400 € de CA déclaré", "2 400 € déclarés au titre des recettes de mars"):
            self.assertIsNone(read(text + sentence + "\n"), sentence)

    def test_other_documents_are_left_alone(self):
        for text in ("", "FACTURE F-1\nAttestation de vigilance Urssaf sur demande (article L. 243-15)\nPrestations de services BIC\n1200.00 EUR\nTotal HT 1200.00 EUR\n",
                     "Relevé de compte\n05/04/2026\nPRLV URSSAF COTISATIONS\n-612.40 EUR\nMes versements\n",
                     "Mes versements\nDate de versement\nMontant\nMode de versement\n02/03/2026\n330.00 EUR\nVIREMENT\n",
                     "Mes attestations\nAttestation fiscale 2025\nTélécharger\nAttestation de vigilance\nTélécharger\n",
                     "Simulateur de cotisations\nChiffre d'affaires\n40000.00 EUR\nCotisations\n8800.00 EUR\n",
                     "CONTRAT DE PRESTATION\n" + "Clause. " * 200 + "Le prestataire remet son attestation de vigilance Urssaf (article L. 243-15).\n"):
            self.assertIsNone(read(text), text)


class Whole(unittest.TestCase):
    def test_no_model_call(self):
        with mock.patch.object(extract_mistral, "_call") as model:
            for text in (ATTESTATION, RECAP, HISTORY, PAYMENTS, VIGILANCE):
                extract_mistral.extract_from_text(text, "u.pdf")
        self.assertFalse(model.called)

    def test_a_history_agrees_with_the_statement(self):
        bank = Document("r.pdf", "bank_statement", bank=BankStatement(2026, [BankLine("2026-01-10", "VIR A", 1200.0), BankLine("2026-03-10", "VIR B", 2400.0)]))
        res = rules.compute([bank, read(HISTORY)], 2026, activity="Activité libérale (BNC)", vl=False)
        self.assertEqual((res.boxes, [f for f in res.flags if f.startswith("URSSAF")]), ({"5HQ": 3600.0}, []))

    def test_the_synthetic_documents(self):
        root = os.path.join(os.path.dirname(__file__), "..", "testset")
        paths = glob.glob(os.path.join(root, "cases*", "*", "urssaf*.pdf")) + glob.glob(os.path.join(root, "cases*", "*", "attestation*.pdf"))
        self.assertEqual(len(paths), 22)
        for p in paths:
            text = extract_mistral.pdf_text(p)
            d = read(text)
            self.assertTrue(d and d.urssaf.quarters, p)
            self.assertIsNotNone(d.urssaf.versement_liberatoire, p)
            self.assertEqual(check(d, text).notes, [], p)

    def test_a_file_far_too_long_for_a_declaration_is_not_read(self):
        self.assertIsNone(read(ATTESTATION + " " * urssaf_reader.MAX_TEXT))

    def test_hostile_text_is_quick(self):
        for start, unit in (("", "111 "), ("urssaf attestation fiscale ", "Période CA "), (HISTORY, "TVA 1 € "), (ATTESTATION, "seuil 1 € "), (ATTESTATION, "vous avez opté pour le versement libératoire "),
                            (ATTESTATION, "ventes "), (HISTORY, "mars 2026 "), (HISTORY, "Avril 2026 - "), (RECAP, "Récapitulatif déclaration urssaf "), (HISTORY, "\n1"), ("nom : ", "a ")):
            text = (start + unit * urssaf_reader.MAX_TEXT)[:urssaf_reader.MAX_TEXT]
            started = time.time()
            read(text)
            self.assertLess(time.time() - started, 1.0, unit)



# --- the wording of the real documents, copied from public specimens (2022 to 2026); every number and name is invented
LETTER = """Urssaf
Au service de notre protection sociale
ATTESTATION FISCALE 2025
MICRO-ENTREPRENEUR
RÉGIME MICRO SOCIAL SIMPLIFIÉ
Urssaf
TSA 00000
00000 VILLE CEDEX
Nous contacter
Tél. : 3698
Courriel : autoentrepreneur.urssaf.fr
Références
N° Sécurité Sociale 0 00 00 00 000 000
Rappeler ce numéro de Sécurité sociale
pour toute correspondance
N° SIRET 000 000 000 00000
N° TI 000 000000000000000 0
Page 1/1
CODE DE SÉCURITÉ
ABCDEF0GHI000
La vérification de l'authenticité et de la
validité de ce document s'effectue sur
urssaf.fr/portail/home/utile-et-pratique/veri
fication-attestation.html
A VILLE, le 1 Avril 2026
MME CAMILLE EXEMPLE
12 RUE INVENTÉE
RÉSIDENCE LES TILLEULS BAT B
00000 AIX SUR VILLE
Madame,
Afin de vous aider à compléter votre déclaration fiscale, nous vous adressons le détail des recettes
déclarées à notre organisme au titre de l'année 2025.
Régime fiscal
Montant du chiffre d'affaires
Prestations BNC
31308.00 EUR
Ventes
0.00 EUR
Prestations BIC
0.00 EUR
Location de meublé de tourisme classé
0.00 EUR
Votre conseiller se tient à votre disposition pour tout renseignement complémentaire.
Pour toute question fiscale, nous vous invitons à consulter www.impots.gouv.fr ou à prendre
contact avec votre centre des finances publiques.
Cordialement,
Le Directeur, Dominique FICTIF
NAT / RSI-00D-RD00 / AE Avec variables / 27 / Novembre 2024
"""
OPTED_LETTER = """Vous avez opté pour le versement libératoire de l'impôt sur le revenu.
Nous vous rappelons que pour bénéficier du versement libératoire de l'impôt, vous devez relever du
régime micro fiscal et le revenu global de votre foyer fiscal ne doit pas dépasser, en 2023, 28797.00 EUR par part de quotient familial.
Si vous ne remplissez pas ces conditions, le centre des finances publiques effectuera une
régularisation, en déduisant du montant de l'impôt calculé sur vos revenus le montant dont vous
êtes redevable à l'Urssaf.
"""
RECEIPT = """Urssaf
Au service de notre protection sociale
Récapitulatif de votre déclaration en ligne
Régime micro-social simplifié - décembre 2026
SIRET 000 000 000 00000
Artisan
\uf00c Vous avez opté pour le versement libératoire de l'impôt sur le revenu.
Résumé de la déclaration et du paiement effectué
Nous prélèverons le montant de votre télépaiement à la date d'exigibilité de l'échéance.
Origine de la
déclaration
Chiffre d'affaires
Cotisations et
contributions
Montant du
paiement
Date du
paiement
Mode de
paiement
Site internet
2185.00 EUR
603.00 EUR
603.00 EUR
01/01/2027
Télépaiement
Déclaration de chiffre d'affaires
Nature du chiffre
d'affaires
Chiffre
d'affaires
Total des
cotisations et
contributions
Cotisations
CFP(1)
Taxe
CCI/CMA(2)
Versement
libératoire
Montant totaux
2185.00 EUR
603.00 EUR
538.00 EUR
7.00 EUR
10.00 EUR
48.00 EUR
Chiffre d'affaires des
activités de ventes de
marchandises et
assimilées (BIC ventes)
0.00 EUR
-
0.00 EUR
-
-
0.00 EUR
Recettes des activités
libérales (BNC)
2185.00 EUR
-
538.00 EUR
(24,6%)
-
-
48.00 EUR
(2,2%)
(1) CFP : Contribution à la Formation Professionnelle. Elle est calculée sur le total du chiffre d'affaires déclaré.
(2) Taxe CCI/CMA : Taxe Chambre de Commerce et d'Industrie (CCI)/ Chambre de Métiers et de l'Artisanat (CMA). Elle
est calculée globalement.
"""
WEB_PAGE = """Accueil > Gérer mon auto-entreprise > Mes documents > Historique de mes déclarations
Mes documents
Historique de mes
déclarations
Mes attestations
Bon à savoir
Cette page tient compte des mouvements jusqu'au : 17 février 2027.
Pour chacun de vos comptes, vous retrouverez l'historique complet avec le chiffre d'affaires global ainsi que les cotisations et contributions payées pour
chaque période.
Tout déplier Tout replier
N° de compte : 000 000000000000000 actif depuis le 05/07/2021
2026
""" + HISTORY.split("\n2026\n")[1]
LIST = "Urssaf\nRécapitulatif des chiffres d'affaires déclarés 2026\nT1 2026\n3 600 €\nT2 2026\n2 400 €\n"


class RealWording(unittest.TestCase):
    def test_the_attestation_letter(self):
        self.assertEqual(declared(extract_mistral.normalise_amounts(LETTER.replace("31308.00 EUR", "31308.0 €").replace("0.00 EUR", "0.0 €"))), [("AN", "BNC", 31308.0)])  # as printed
        for text, option in ((LETTER, None), (LETTER.replace("Votre conseiller", OPTED_LETTER + "Votre conseiller"), True), (LETTER.replace("Votre conseiller", NOT_SAID + "Votre conseiller"), None)):
            d = read(text)
            self.assertEqual((declared(text), d.urssaf.year, d.urssaf.versement_liberatoire, d.issuer.siret, d.notes), ([("AN", "BNC", 31308.0)], 2025, option, "00000000000000", []))

    def test_the_receipt_of_a_declaration(self):
        d = read(RECEIPT)
        self.assertEqual((declared(RECEIPT), d.urssaf.year, d.urssaf.versement_liberatoire, d.notes), ([("M12", "BNC", 2185.0)], 2026, True, []))

    def test_a_history_with_a_table_of_pending_payments_keeps_its_months(self):
        page = WEB_PAGE.replace("Février 2026", "Paiements en attente\nDate | Montant | Mode\n30/04/2026 | 660.00 EUR | Télépaiement\nFévrier 2026")
        with mock.patch.object(extract_mistral, "_ask_model", return_value=Document("h.pdf", "other")) as model:
            extract_mistral.extract_from_text(page, "h.pdf")
        self.assertIn("Janvier 2026", model.call_args.args[0])

    def test_the_web_page_of_the_declarations(self):
        self.assertEqual(declared(WEB_PAGE), [("M3", "UNKNOWN", 2400.0), ("M2", "UNKNOWN", 0.0), ("M1", "UNKNOWN", 1200.0)])
        printed = WEB_PAGE.replace("Février 2026", "https://www.autoentrepreneur.urssaf.fr/portail/declarations 1/2\n11/01/2027 10:32 Historique de mes déclarations\nFévrier 2026")
        self.assertEqual(declared(printed), declared(WEB_PAGE))                                                                 # what a browser adds to each page
        self.assertEqual(declared(WEB_PAGE.replace("0.00 EUR\nFévrier", "0.00 EUR\nVoir le détail\nFévrier")), declared(WEB_PAGE))
        self.assertIsNone(read(WEB_PAGE.replace("\n2026\nPériode", "\n2025\nPériode")))                                         # the year chosen in the list is not the one of the rows

    def test_a_column_with_the_day_of_the_declaration(self):
        text = "Historique de mes déclarations Urssaf\nPériode\nDéclarée le\nMontant du chiffre d'affaires\nJanvier 2026\n03/02/2026\n1 200 €\nFévrier 2026\n02/03/2026\n800 €\n"
        self.assertEqual(declared(text), [("M1", "UNKNOWN", 1200.0), ("M2", "UNKNOWN", 800.0)])

    def test_lodging_is_taxed_with_the_sales_not_with_the_services(self):                                                     # CGI art. 50-0, 1 ter: « fourniture de logement »
        sales = ATTESTATION.replace("Ventes\n0.00", "Ventes de marchandises, objets et denrées à emporter ou à consommer sur place, ou fourniture de logement\n900.00")
        self.assertEqual(declared(sales), [("AN", "BNC", 31308.0), ("AN", "BIC_VENTES", 900.0)])
        self.assertIsNone(read(ATTESTATION.replace("Prestations BIC\n0.00", "Prestations d'hébergement (BIC)\n900.00")))

    def test_small_differences_of_a_label(self):
        self.assertEqual(declared(LIST.replace("T1 2026\n", "T1 2026 : ").replace("T2 2026\n", "T2 2026 : ")), [("T1", "UNKNOWN", 3600.0), ("T2", "UNKNOWN", 2400.0)])
        self.assertEqual(declared(ATTESTATION + "Total année 2025\n31308.00 EUR\n"), [("AN", "BNC", 31308.0)])
        self.assertEqual(declared(ATTESTATION.replace("Prestations BNC", "Autres prestations de service")), [("AN", "BNC", 31308.0)])


class NothingElseOnThePage(unittest.TestCase):
    """What the page says around its table can change the meaning of every amount: a word these pages are not known to print sends it to the model."""

    def test_a_sentence_nobody_knows_anywhere_on_the_page(self):
        for page in (ATTESTATION, RECAP, HISTORY, LIST):
            self.assertIsNotNone(read(page))
            lines = page.splitlines()
            for sentence in ("Montants provisoires", "MONTANTS PROVISOIRES", "À venir", "Cumul", "hors ventes", "N-1", "Vu", "En milliers", "1 200", "mars 2026", "12 €", "?"):
                for i in range(len(lines) + 1):
                    text = "\n".join(lines[:i] + [sentence] + lines[i:])
                    self.assertIsNone(read(text), text)

    def test_contributions_taxes_and_payments_are_not_turnover(self):
        for title in ("Récapitulatif des cotisations calculées sur les chiffres d'affaires déclarés 2026", "Récapitulatif des sommes à payer, chiffre d'affaires déclaré 2026\nPrélèvement du",
                      "Récapitulatif des chiffres d'affaires déclarés 2026\nCotisations payées", "Récapitulatif des chiffres d'affaires déclarés 2026 (cotisations payées)",
                      "Récapitulatif de votre échéancier, cotisations dues sur le chiffre d'affaires déclaré 2026", "Montant des cotisations sur les chiffres d'affaires déclarés 2026"):
            self.assertIsNone(read(LIST.replace("Récapitulatif des chiffres d'affaires déclarés 2026", title)), title)
        for title in ("Cotisations et contributions payées sur les montants", "Montant du versement libératoire acquitté sur les montants"):
            text = f"ATTESTATION FISCALE\nUrssaf - Micro-entrepreneur\n{title} de chiffre d'affaires ou de recettes déclarés au titre de l'année 2026 :\n- Ventes de marchandises (BIC)\n148 €\n"
            self.assertIsNone(read(text), title)
            self.assertEqual(declared(text.replace(title, "Montants")), [("AN", "BIC_VENTES", 148.0)])

    def test_the_label_of_a_row_is_not_the_title_of_a_column(self):
        for title in ("Cotisations dues par activité", "Montant à payer par type d'activité", "Cotisations par nature"):
            for rows in ("Chiffre d'affaires ventes\n234 €\nChiffre d'affaires prestations BIC\n254 €\n", "Recettes BNC\n528 €\n"):
                self.assertIsNone(read(f"Récapitulatif de votre déclaration Urssaf\nPériode : mars 2026\n{title}\n{rows}"), title)

    def test_ceilings_under_any_name(self):
        rows = "Activité\nChiffre d'affaires\nVentes de marchandises\n188 700 €\nPrestations de services BIC\n77 700 €\n"
        self.assertIsNone(read("Urssaf\nAttestation fiscale\nLimites de chiffre d'affaires à ne pas excéder, rapportées aux recettes déclarées au titre de l'année 2026\n" + rows))
        self.assertIsNone(read("Urssaf\nRécapitulatif de votre déclaration\nPériode : mars 2026\n" + rows + "Au-delà de ces plafonds annuels vous changez de régime.\n"))

    def test_several_months_in_one_row(self):
        for row in ("De janvier à septembre 2026", "Du 1er au 3ème trimestre 2026", "Janvier à mars 2026", "Cumul de janvier à septembre 2026", "Total cumulé à fin septembre 2026"):
            self.assertIsNone(read(f"Urssaf\nRécapitulatif des chiffres d'affaires déclarés 2026\n{row}\n9 000 €\n"), row)
        self.assertIsNone(read(LIST.replace("déclarés 2026", "déclarés 2026 (montants cumulés)")))

    def test_the_last_period_is_not_declared_or_not_final(self):
        for status in ("À venir", "Non transmise", "Non enregistrée", "À transmettre", "À compléter", "Je déclare", "Déclaration attendue", "En retard", "Ouverte", "Échéance : 31/05/2026", "Rectifiée", "Remplacée", "Contestée"):
            for cells in ("1 900 €\n522 €\n0 €", "0 €\n0 €\n0 €"):
                self.assertIsNone(read(HISTORY.replace("Mars 2026", f"Avril 2026\n{cells}\n{status}\nMars 2026", 1)), status)
                newest_last = HISTORY.split("Mars 2026")[0] + f"Mars 2026\n2400.00 EUR\n660.00 EUR\n0.00 EUR\nAvril 2026\n{cells}\n{status}\n"
                self.assertIsNone(read(newest_last), status)
        self.assertEqual(len(declared(HISTORY + "Déclarée\n")), 3)

    def test_a_row_that_lost_its_euro_sign_is_not_the_end_of_the_table(self):
        self.assertIsNone(read(ATTESTATION + "Vente de marchandises\n4 200\n"))
        rows = "Vente de marchandises\n4 200 €\nPrestations de services commerciales ou artisanales\n3 100 €\nAutres prestations de services\n2 050"
        page = "\n".join(ATTESTATION.splitlines()[:11]) + "\nNature de l'activité\nChiffre d'affaires\n" + rows
        self.assertEqual(len(declared(page + " €\n")), 3)
        self.assertIsNone(read(page + "\n"))
        self.assertIsNone(read(HISTORY.replace("330.00 EUR\n0.00 EUR", "330.00\n0.00 EUR")))

    def test_a_label_that_goes_on_under_its_amount(self):
        head = "\n".join(ATTESTATION.splitlines()[:13]) + "\n"
        self.assertIsNone(read(head + "Ventes\n1 200 €\nAutres prestations de services\n4 000 €\ncommerciales ou artisanales (BIC)\n"))
        self.assertIsNone(read(head + "Ventes\n5 000 €\net prestations de services\n"))

    def test_an_amount_outside_the_table_even_under_a_printed_total(self):
        for sentence in ("Chiffre d'affaires rectifié le 12/05/2026 : 3 500 €", "À ajouter : recettes déclarées hors ligne 900 €", "Régularisation de chiffre d'affaires : + 400 €"):
            self.assertIsNone(read(RECAP + sentence + "\n"), sentence)
            self.assertIsNone(read(HISTORY + "Total\n3 600 €\n990.00 EUR\n0.00 EUR\n" + sentence + "\n"), sentence)
        self.assertIsNone(read(ATTESTATION + "Déclaration complémentaire de chiffre d'affaires reçue après la date limite : 4 200 €\n"))

    def test_the_period_is_the_one_declared(self):
        for period, after in (("Déclaration du mois d'avril 2026", "Prochaine période de déclaration : mai 2026"), ("Période du 1er janvier au 31 mars 2026", "Prochaine période : 2ème trimestre 2026"),
                              ("Période : 03/2026", "Prochaine échéance de déclaration : mai 2026"), ("Régime micro-social simplifié (T1 2026)", "Période de déclaration : T2 2026"),
                              ("Période 12/2026\nDate de déclaration : janvier 2027", ""), ("Déclaration de janvier 2027 portant sur le chiffre d'affaires encaissé du 1er au 31 décembre 2026", ""),
                              ("Attestation fiscale\nRégime micro-social simplifié - premier trimestre 2026\nChiffre d'affaires déclaré en 2026", ""), ("Déclaration de janvier 2027", "")):
            self.assertIsNone(read(RECAP.replace("Régime micro-social simplifié - mars 2026", period) + after + "\n"), period)
        self.assertIsNone(read("Attestation fiscale\n" + RECAP))                                                              # a link of the menu, and two titles

    def test_the_year_of_the_income_is_not_the_year_of_the_tax_return(self):
        for sentence in ("Montant des recettes déclarées, à reporter dans la déclaration de revenus pour l'année 2026 (revenus 2025).",
                         "Déclaration des revenus de l'année 2026 : recettes déclarées à notre organisme, encaissées du 1er janvier au 31 décembre 2025.", "Campagne fiscale : recettes déclarées pour l'année 2026"):
            text = ATTESTATION.replace(" 2025\n", "\n", 1).replace("recettes\ndéclarées à notre organisme au titre de l'année 2025.", "recettes\n" + sentence)
            self.assertIsNone(read(text), sentence)

    def test_pages_that_are_not_a_declaration_made_to_the_urssaf(self):
        table = "Période\nChiffre d'affaires\nMontant à payer\nMode de paiement\nT1 2026\n12 000 €\n2 400 €\nTélépaiement\n"
        self.assertEqual(declared("Urssaf\nHistorique de mes déclarations\n" + table), [("T1", "UNKNOWN", 12000.0)])
        for title in ("Urssaf\nHistorique de mes déclarations de TVA", "Historique de mes déclarations", "Urssaf\nRécapitulatif de vos déclarations non reçues", "Urssaf\nRécapitulatif des recettes à déclarer",
                      "Plateforme Fictive\nRécapitulatif annuel des opérations déclarées à l'administration fiscale\nCamille EXEMPLE, micro-entrepreneur", "Simulateur Urssaf\nHistorique de mes déclarations"):
            self.assertIsNone(read(title + "\n" + table), title)

    def test_an_amount_no_micro_entrepreneur_can_declare(self):
        self.assertIsNone(read(ATTESTATION.replace("31308.00", "1131308.00")))                                                # a footnote mark glued to the amount

    def test_a_name_is_accepted_where_a_letter_prints_one_and_nowhere_else(self):
        self.assertIsNotNone(read(ATTESTATION.replace("CAMILLE EXEMPLE", "MME CAMILLE DE L'EXEMPLE")))
        for line in ("DOCUMENT PROVISOIRE", "EN COURS", "NON TRANSMISE", "Camille EXEMPLE\nDominique FICTIF", "Montants arrondis", "EXEMPLE"):
            self.assertIsNone(read(ATTESTATION.replace("CAMILLE EXEMPLE", line)), line)
        for page in (RECAP, HISTORY, LIST):
            self.assertIsNone(read("CAMILLE EXEMPLE\n" + page))


class OptionUnclear(unittest.TestCase):
    def test_a_sentence_about_the_option_that_does_not_settle_it(self):
        """The amounts are read, and the option is left for the user to confirm: the model could take these sentences for an answer."""
        for sentence in ("• Vous avez opté pour le versement libératoire de l'impôt sur le revenu. Reportez ces montants lignes 5TA, 5TB ou 5TE.\n• Vous n'avez pas opté : reportez-les lignes 5KO, 5KP ou 5HQ.",
                         "Vous avez opté pour le versement libératoire de l'impôt sur le revenu. Cette option prend effet au 1er janvier 2026.", "Vous avez opté pour le versement libératoire. Cette option a pris fin le 31/12/2024.",
                         "Éligible au versement libératoire : oui", "Renonciation au versement libératoire : oui", "Fin du versement libératoire : non", "Versement libératoire : non indiqué",
                         "Versement libératoire : non disponible", "Versement libératoire : oui, à compter du 01/01/2026", "Option pour le versement libératoire : oui jusqu'au 31/12/2024"):
            d = read(ATTESTATION + sentence + "\n")
            self.assertEqual((d.urssaf.versement_liberatoire, len(d.urssaf.quarters)), (None, 1), sentence)

    def test_a_tax_nobody_paid(self):
        for sentence in ("À titre d'information, impôt dû si vous aviez choisi le versement libératoire : 688 €", "Avec le versement libératoire : 688 €", "Coût estimatif du versement libératoire : 688 €"):
            self.assertIsNone(read(ATTESTATION + sentence + "\n"), sentence)


class DeclaredAmountOnAPageOfPayments(unittest.TestCase):
    def test_it_is_not_said_to_hold_no_turnover(self):
        self.assertEqual(read("Mes paiements\nMes versements\nSituation de mon compte\nMes délais de paiement\nCette page tient compte des mouvements jusqu'au : 18 juillet 2026.\n2026\n"
                              "Date de versement\nMontant\nMode de versement\n18/04/2026\n169.00 EUR\nTELEPAIEMENT\nTotal\n169.00 EUR\n").doc_type, "other")
        for text in ("Mes versements\nTélépaiement du 30/04/2026 : 792 €\nMontant déclaré pour le T1 2026 : 3 600 €\nUrssaf\n", "Mes paiements\nTélépaiement Urssaf\nT1 2026\nRevenus déclarés\n3 600 €\nCotisations\n792 €\n",
                     "Urssaf\nÉchéancier de cotisations\nAssiette T1 2026 : 3 600 €\nCotisations : 792 €\n", VIGILANCE + "Montant des revenus déclarés sur la période : 12 400 €\n"):
            self.assertIsNone(read(text), text)


class Scan(unittest.TestCase):
    def test_the_letter_as_an_optical_reading_writes_it(self):
        table = "| Régime fiscal | Montant du chiffre d'affaires |\n| :-- | --: |\n| Prestations BNC | 31308.00 EUR |\n| **Ventes** | 0.00 EUR |\n"
        text = ("![img-0.jpeg](img-0.jpeg)\n\n# ATTESTATION FISCALE 2025\n\n## MICRO-ENTREPRENEUR\n\n**RÉGIME MICRO SOCIAL SIMPLIFIÉ**\n\nMME CAMILLE ANNE DE LA TOUR DE L'EXEMPLE<br>12 RUE INVENTÉE<br>00000 VILLE\n\n"
                + LETTER[LETTER.index("Madame"):LETTER.index("Régime fiscal")] + table)
        self.assertEqual(declared(text), [("AN", "BNC", 31308.0)])
        self.assertIsNone(read(text.replace("![img-0.jpeg]", "![Montants provisoires]")))


class CutPage(unittest.TestCase):
    """A photo that stops too early lacks a category: nothing else on the page can tell it."""

    def test_the_letter_prints_its_four_rows_even_at_zero(self):
        self.assertEqual((read(ATTESTATION).notes, read(LETTER).notes), ([], []))
        for lost in ("Prestations BNC\n31308.00 EUR\n", "Ventes\n0.00 EUR\n", "Location de meublé de tourisme classé\n0.00 EUR\n"):
            d = read(ATTESTATION.replace(lost, ""))
            self.assertEqual((len(d.notes), d.verified, d.confidence < DOUBTFUL), (1, [], True), lost)
            self.assertIn("incomplet", d.notes[0])

    def test_the_receipt_prints_its_total(self):
        without = RECEIPT[:RECEIPT.index("Résumé de la")] + RECEIPT[RECEIPT.index("Nature du chiffre"):RECEIPT.index("Montant totaux")] + RECEIPT[RECEIPT.index("Recettes des"):]
        self.assertIsNone(read(without))


class FreeText(unittest.TestCase):
    """A name, an address and a city cannot be listed: they are accepted by their place on the letter, and never when they speak of the amounts."""

    def test_a_line_in_capitals_is_a_name_only_where_the_letter_prints_it(self):
        page = ATTESTATION.replace("CAMILLE EXEMPLE\n", "")
        self.assertIsNotNone(read(page))
        for line in ("SITUATION INTERMEDIAIRE", "REGIME REEL", "COPIE CONFORME", "Premier JET"):
            for before in ("MICRO-ENTREPRENEUR\n", "Urssaf\n", "2025.\n", "Régime fiscal\n", "31308.00 EUR\n"):
                self.assertIsNone(read(page.replace(before, before + line + "\n", 1)), line)
            self.assertIsNone(read(page + line + "\n"), line)

    def test_an_address_or_a_field_that_says_something_else(self):
        self.assertIsNotNone(read(LETTER))
        for line in ("ARRETE AU 30 SEPTEMBRE 2025", "Situation au 30 juin", "Premiers mois"):                           # the letter prints an address in capitals
            self.assertIsNone(read(LETTER.replace("12 RUE INVENTÉE\n", f"12 RUE INVENTÉE\n{line}\n")), line)
        for field in ("Titulaire : montants provisoires", "Nom : Camille EXEMPLE, chiffres de son conjoint", "Nom : Alix EXEMPLE"):           # the last one: two people
            self.assertIsNone(read(ATTESTATION + field + "\n"), field)

    def test_the_first_page_of_two_may_miss_a_category(self):
        self.assertIsNone(read(ATTESTATION.replace("Page 1/1", "Page 1/2")))

    def test_an_amount_that_lost_its_first_digits(self):
        for printed in ("000.00 EUR", "01308.00 EUR", "0 308 €"):
            self.assertIsNone(read(ATTESTATION.replace("31308.00 EUR", printed)), printed)


class BetweenTheRows(unittest.TestCase):
    """Dates, rates and page numbers have one place in a table; anywhere else they say something about the amounts."""

    def test_a_rate_is_never_the_start_of_an_amount(self):
        self.assertIsNone(read(LIST.replace("3 600 €", "3 % 600 €")))
        self.assertIsNone(read(ATTESTATION.replace("31308.00 EUR", "31308.00 EUR\n(50%)")))                         # no contribution on this page: the rate is about the turnover
        self.assertEqual(declared(RECEIPT), [("M12", "BNC", 2185.0)])                                                # under each contribution, as printed

    def test_an_amount_on_a_given_day_is_not_the_one_of_the_year(self):
        for before, after in (("Prestations BNC\n", "Prestations BNC au 30/09/2025\n"), ("Montant du chiffre d'affaires\nP", "Montant du chiffre d'affaires\n30/09/2025\nP"),
                              ("Location de", "30 septembre 2025\nLocation de")):
            self.assertIsNone(read(ATTESTATION.replace(before, after)), after)
        self.assertIsNone(read(ATTESTATION + "30/09/2025\n"))
        self.assertIsNone(read(LIST.replace("T2 2026\n", "T2 2026 au 31/05/2026\n")))

    def test_the_foot_of_the_first_page_of_two(self):
        self.assertIsNone(read(ATTESTATION + "1/2\n"))

    def test_a_word_of_a_known_status_alone_is_not_one(self):
        self.assertEqual(declared(HISTORY + "Télécharger mon justificatif\n"), declared(HISTORY))
        self.assertEqual(declared(HISTORY + "Déclarée le 2 avril 2026\n"), declared(HISTORY))
        for status in ("Mon", "Le", "Déclarée 2", "Payée au 30/04/2026"):
            self.assertIsNone(read(HISTORY + status + "\n"), status)


if __name__ == "__main__":
    unittest.main()
