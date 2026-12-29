"""Credits that no invoice explains, and the word of their label that decides: counted (and to confirm), asked, or left out without a question.
Seam: rules.compute. The table was filled by reasoning on what each bank prints, before it was run. Names, numbers and amounts are fictitious."""
import time
import unittest
from pipeline import report, rules
from pipeline.schema import Issuer
from pipeline.test_rules_money import FEES, ME, Money, bank, inv, year_of

COUNTED, ASKED, OUT = "counted", "asked", "left out"
CLIENTS = ("Agence Lumen", "Studio Pavot SARL", "PME Atlas")       # each has one invoice, paid: F-2026-001 to F-2026-003

# (bank, label, outcome) of one more credit of 900 € in the dossier of Clara Exemplaire
TABLE = [
    # A client of the pile, or one of its invoices: always counted
    ("BNP", "VIR SEPA RECU /DE AGENCE LUMEN /MOTIF LIVRET A IMPRIMER /REF NOTPROVIDED", COUNTED),
    ("BNP", "VIR SEPA RECU /DE AGENCE LUMEN /MOTIF BROCHURE /REF NOTPROVIDED", COUNTED),
    ("Crédit Agricole", "VIREMENT EN VOTRE FAVEUR AGENCE LUMEN LIVRET A IMPRIMER", COUNTED),
    ("Crédit Agricole", "VIREMENT EN VOTRE FAVEUR PME ATLAS ATELIER EPARGNE SALARIALE", COUNTED),
    ("Société Générale", "VIR RECU 4829301745S DE: STUDIO PAVOT MOTIF: COMMANDE DEPUIS MON SITE REF: 12", COUNTED),
    ("LCL", "VIR SEPA PME ATLAS FORMATION PAIE", COUNTED),
    ("Crédit Mutuel", "VIR STUDIO PAVOT LOGICIEL SALAIRES", COUNTED),
    ("La Banque Postale", "VIREMENT DE AGENCE LUMEN LIVRET D'ACCUEIL", COUNTED),
    ("Boursorama", "VIR INST Agence Lumen Cadeau clients", COUNTED),
    ("Qonto", "AGENCE LUMEN - Guide livret épargne", COUNTED),
    ("Shine", "Virement de Studio Pavot - Anniversaire de la marque", COUNTED),
    ("Revolut", "Payment from PME Atlas livret jeune public", COUNTED),
    ("Boursorama", "VIR LIVRET A IMPRIMER F-2026-001", COUNTED),
    ("LCL", "VIR CLARA EXEMPLAIRE AGENCE LUMEN", COUNTED),
    # The user is the one who receives: the payer comes after
    ("La Banque Postale", "VIREMENT POUR CLARA EXEMPLAIRE DE AGENCE LUMEN", COUNTED),
    ("La Banque Postale", "VIREMENT POUR MME EXEMPLAIRE CLARA DE GALERIE DU PORT", COUNTED),
    ("Crédit Mutuel", "VIR EN FAVEUR DE CLARA EXEMPLAIRE PAR GALERIE DU PORT", COUNTED),
    ("BNP", "VIR SEPA RECU /BENEFICIAIRE CLARA EXEMPLAIRE /DE GALERIE DU PORT", COUNTED),
    ("Crédit Agricole", "VIREMENT GALERIE DU PORT POUR CLARA EXEMPLAIRE", COUNTED),
    # Witnesses: nothing in the label takes them out
    ("LCL", "VIR SEPA GALERIE DU PORT", COUNTED),
    ("Qonto", "Mme Aubin", COUNTED),
    ("Société Générale", "REMISE CHEQUE 0000123", COUNTED),
    ("Revolut", "Payment from Galerie du Port", COUNTED),

    # The word belongs to a description or to the name of a company that is not in the pile
    ("LCL", "VIR SEPA CABINET GESTION SALAIRES SARL", ASKED),
    ("Qonto", "CABINET GESTION SALAIRES", ASKED),
    ("BNP", "VIR SEPA RECU /DE CABINET GESTION SALAIRES /MOTIF MARS 2026 /REF 88", ASKED),
    ("Crédit Mutuel", "VIR SALAIRES SERVICES SARL", ASKED),
    ("Boursorama", "VIR SALAIRES ET CHARGES EXPERTS", ASKED),
    ("Shine", "Virement de Beta Formation paie", ASKED),
    ("Crédit Agricole", "VIREMENT EN VOTRE FAVEUR SARL BETA LOGICIEL DE PAIE", ASKED),
    ("La Banque Postale", "VIREMENT DE BETA EXPERTISE COMPTA ET PAIE", ASKED),
    ("LCL", "VIR SEPA GALERIE DU PORT AFFICHE SALAIRES DE LA CULTURE", ASKED),
    ("BNP", "VIR SEPA RECU /DE BETA RH /MOTIF GUIDE SALAIRE DES CADRES /REF 5", ASKED),
    ("Crédit Mutuel", "VIR BETA PAIE DU PERSONNEL AUDIT", ASKED),
    ("Boursorama", "VIR MARTIN COMMANDE DEPUIS MON SITE", ASKED),
    ("Boursorama", "VIR DEPUIS MON SITE", ASKED),
    ("Revolut", "Martin Léa réservation depuis mon espace client", ASKED),
    ("Société Générale", "VIR RECU 4829301745S DE: MARTIN LEA MOTIF: DEPUIS MON LIVRET A REF: 77", ASKED),
    ("BNP", "VIR SEPA RECU /DE HOTEL DU PORT /MOTIF LIVRET A IMPRIMER /REF 9", ASKED),
    ("Crédit Agricole", "VIREMENT EN VOTRE FAVEUR LIVRET A IMPRIMER", ASKED),
    ("LCL", "VIR SEPA LIVRET BLEU NUIT EDITIONS", ASKED),
    ("Qonto", "Théâtre du Port - livret jeune public", ASKED),
    ("Crédit Mutuel", "VIR HOTEL DU PORT LIVRET A5 COULEUR", ASKED),
    ("La Banque Postale", "VIREMENT INTERNE SARL GALERIE DU PORT", ASKED),
    ("La Banque Postale", "VIREMENT INTERNE DE M MARTIN PAUL", ASKED),
    ("LCL", "VIR SEPA MME AUBIN AIDE DECLARATION IMPOTS", ASKED),
    ("Crédit Agricole", "VIREMENT EN VOTRE FAVEUR CABINET BETA CONSEIL RETRAITE AGIRC", ASKED),
    ("Boursorama", "VIR GALERIE DU PORT ANNULATION CARTE DE VISITE", COUNTED),
    ("Shine", "Virement de Mme Aubin - paiement suite rejet prélèvement", COUNTED),
    ("BNP", "VIR SEPA RECU /DE BETA RH /MOTIF SOLDE DE TOUT COMPTE SITE WEB /REF 3", ASKED),
    # The name of the user, and something more: perhaps somebody else
    ("LCL", "VIR CLARA EXEMPLAIRE DUPONT", ASKED),
    ("Boursorama", "VIR SEPA EXEMPLAIRE CLARA DUPONT", ASKED),
    ("Crédit Mutuel", "VIR CLARA EXEMPLAIRE PHOTOGRAPHIE", ASKED),
    ("Qonto", "CLARA EXEMPLAIRE SARL", ASKED),
    ("BNP", "VIR SEPA RECU /DE CLARA EXEMPLAIRE /MOTIF FACTURE 12 /REF 8", ASKED),
    ("La Banque Postale", "VIREMENT POUR CLARA EXEMPLAIRE", ASKED),
    ("La Banque Postale", "VIREMENT POUR CLARA EXEMPLAIRE CONCERT PORT", ASKED),
    ("La Banque Postale", "VIREMENT DE MME EXEMPLAIRE", ASKED),
    # Asked before, asked still
    ("Crédit Mutuel", "PRLV AGENCE LUMEN", ASKED),
    ("Crédit Agricole", "VIREMENT EN VOTRE FAVEUR CPAM DES HAUTS", ASKED),
    ("LCL", "VIR SEPA AGENCE LUMEN REMBOURSEMENT FRAIS DEPLACEMENT", ASKED),
    ("BNP", "VIR SEPA RECU /DE SARL MAMAN LOUVE /MOTIF FACTURE 12", COUNTED),

    # Pay of a user who also has a job
    ("LCL", "VIR SEPA SALAIRE 03/2026 SARL MARTIN", OUT),
    ("Crédit Mutuel", "VIR PAIE MARS DUPONT INDUSTRIE", OUT),
    ("Crédit Mutuel", "SALAIRES MARS SARL MARTIN", OUT),
    ("Boursorama", "VIR SALAIRES SARL MARTIN", OUT),
    ("Boursorama", "VIR SALAIRES MAIRIE DE BOURG FICTIF", OUT),
    ("BNP", "VIR SEPA RECU /DE SARL MARTIN /MOTIF SALAIRE MARS 2026 /REF PAIE0326 LOT", OUT),
    ("BNP", "VIR SEPA RECU /DE DUPONT INDUSTRIE /MOTIF PAIE /REF NOTPROVIDED", OUT),
    ("Crédit Agricole", "VIREMENT EN VOTRE FAVEUR SARL MARTIN SALAIRE MARS", OUT),
    ("Crédit Agricole", "VIREMENT EN VOTRE FAVEUR DUPONT INDUSTRIE SALAIRES", OUT),
    ("Société Générale", "VIR RECU 4829301745S DE: SARL MARTIN MOTIF: SALAIRE 03 2026 REF: 123456", OUT),
    ("Société Générale", "VIR RECU 4829301745S DE: MARTIN SERVICES MOTIF: SALAIRE DE MARS REF: 12", OUT),
    ("LCL", "VIR SEPA MARTIN CONSEIL SALAIRE", OUT),
    ("LCL", "VIR SEPA DUPONT GESTION SALAIRE MARS", OUT),
    ("La Banque Postale", "VIREMENT DE SARL MARTIN SALAIRE MME CLARA EXEMPLAIRE", OUT),
    ("La Banque Postale", "VIREMENT DE SARL MARTIN PAIE DU MOIS DE MARS", OUT),
    ("Qonto", "SARL Martin - Salaire net mars", OUT),
    ("Shine", "Virement de SARL Martin - Acompte sur salaire", OUT),
    ("LCL", "VIR SEPA CABINET GESTION SALAIRES SARL SALAIRE MARS", OUT),
    ("Boursorama", "VIR SARL MARTIN SOLDE DE TOUT COMPTE", OUT),
    ("LCL", "VIR SEPA LYCEE FICTIF SALAIRE VACATIONS ET FRAIS", OUT),
    ("LCL", "VIR SEPA MARTIN ET FILS SALAIRES MARS 2026 LYON", OUT),
    ("La Banque Postale", "VIREMENT POUR CLARA EXEMPLAIRE DE SARL MARTIN SALAIRE MARS", OUT),
    # Public bodies and pensions
    ("BNP", "VIR SEPA RECU /DE CAF DES HAUTS /MOTIF ALLOCATIONS MARS /REF 1", OUT),
    ("Crédit Agricole", "VIREMENT EN VOTRE FAVEUR FRANCE TRAVAIL ALLOCATION ARE", OUT),
    ("LCL", "VIR SEPA FRANCE TRAVAIL ALLOCATION FORMATION", OUT),
    ("La Banque Postale", "VIREMENT DE CARSAT PENSION MARS", OUT),
    ("Crédit Mutuel", "VIR MALAKOFF AGIRC ARRCO RETRAITE", OUT),
    ("Société Générale", "VIR RECU 4829301745S DE: DRFIP ILE DE FRANCE MOTIF: REMB IMPOT REVENU", OUT),
    ("Boursorama", "VIR DGFIP RESTITUTION CFE", OUT),
    ("Boursorama", "VIR SERVICE DES IMPOTS REMBOURSEMENT", OUT),
    ("LCL", "VIR SEPA AGENCE FRANCE TRAVAIL ALLOCATION", OUT),
    ("LCL", "VIR SEPA M LE DIRECTEUR DES IMPOTS REMBOURSEMENT", OUT),
    # Savings, own accounts, own name
    ("Boursorama", "VIR DEPUIS MON LIVRET A", OUT),
    ("Boursorama", "VIR Depuis mon compte BoursoBank", OUT),
    ("Boursorama", "VIR DEPUIS MON ANCIEN COMPTE", OUT),
    ("Boursorama", "VIR LIVRET A CLARA EXEMPLAIRE", OUT),
    ("La Banque Postale", "VIREMENT DE LIVRET A MME EXEMPLAIRE CLARA", OUT),
    ("La Banque Postale", "VIREMENT DEPUIS LIVRET A VOYAGE LISBONNE", OUT),
    ("Crédit Mutuel", "VIR LIVRET BLEU 00012345678", OUT),
    ("Crédit Agricole", "VIREMENT INTERNE LIVRET A CAISSE D'EPARGNE", OUT),
    ("Crédit Agricole", "VIREMENT INTERNE PROVISION TVA", OUT),
    ("LCL", "VIR INTERNE", OUT),
    ("La Banque Postale", "VIREMENT INTERNE DE MME CLARA EXEMPLAIRE", OUT),
    ("LCL", "INTERETS CREDITEURS 1ER TRIMESTRE", OUT),
    ("Revolut", "Top-up by *1234", OUT),
    ("Revolut", "From EUR Vacances pocket", OUT),
    ("LCL", "VIR SEPA MME CLARA EXEMPLAIRE", OUT),
    ("BNP", "VIR SEPA RECU /DE EXEMPLAIRE CLARA /MOTIF VACANCES A LISBONNE /REF 6", OUT),
    ("Boursorama", "VIR INST CLARA EXEMPLAIRE VIREMENT MENSUEL", OUT),
    ("Boursorama", "VIR CLARA EXEMPLAIRE COMPTE COURANT BNP PARIBAS", OUT),
    ("La Banque Postale", "VIREMENT POUR CLARA EXEMPLAIRE DE CLARA EXEMPLAIRE", OUT),
    ("La Banque Postale", "VIREMENT POUR CLARA EXEMPLAIRE DEPUIS COMPTE JOINT", OUT),
    # Family, refunds of purchases
    ("Shine", "Virement de Maman", OUT),
    ("LCL", "VIR SEPA PAPA CADEAU ANNIVERSAIRE", OUT),
    ("Crédit Mutuel", "REMB CB BOUTIQUE ALPHA", OUT),
    ("Crédit Mutuel", "REMB CB AGENCE LUMEN", OUT),
    ("LCL", "RETOUR VIREMENT AGENCE LUMEN", OUT),
    ("Boursorama", "AVOIR CARTE 12/03 BOUTIQUE ALPHA", OUT),
    ("BNP", "BOUTIQUE ALPHA REMBOURSEMENT CB", OUT),
    ("Société Générale", "REJET PRLV TELECOM ALPHA", OUT),
    ("LCL", "REMBOURSEMENT COMMANDE AMAZON", OUT),

    # Pay, however the employer is called and whatever follows « SALAIRE »; what is sold with the word is still asked
    ("BNP", "VIR SEPA RECU /DE HYPER VALBRUNE SAS /MOTIF PAYE MARS 2026 /REF NOTPROVIDED", OUT),
    ("Crédit Mutuel", "VIR HYPER VALBRUNE PAYE 03 2026", ASKED),
    ("La Banque Postale", "VIREMENT DE HYPER VALBRUNE REMUNERATION MARS 2026", ASKED),
    ("Crédit Agricole", "VIREMENT EN VOTRE FAVEUR HYPER VALBRUNE SAL 03/26", ASKED),
    ("Crédit Mutuel", "VIR GALERIE DU PORT PAYE LE 12/03/2026", COUNTED),
    ("Crédit Mutuel", "VIR GALERIE DU PORT AFFICHE PAYE 12/03/2026", COUNTED),
    ("LCL", "VIR GALERIE DU PORT FACTURE 12 PAYE", COUNTED),
    ("LCL", "VIR SEPA HYPER VALBRUNE SALAIRE TEMPS PARTIEL", OUT),
    ("LCL", "VIR SEPA HYPER VALBRUNE SALAIRE PAUL EXEMPLAIRE", OUT),
    ("LCL", "VIR SEPA LYCEE FICTIF SALAIRE AED MARS", OUT),
    ("LCL", "VIR SEPA HYPER VALBRUNE SALAIRES ET PRIMES", OUT),
    ("LCL", "VIR SEPA BETA FORMATION PAIE MARS 2026", OUT),
    ("LCL", "VIR SEPA MARTIN GESTION PAIE 2026-03", OUT),
    ("LCL", "VIR SEPA DRFIP TRAITEMENT PAIE 03-2026", OUT),
    ("LCL", "VIR SEPA BETA RH BULLETIN DE SALAIRE", ASKED),
    ("LCL", "VIR SEPA GALERIE DU PORT SALAIRE AFFICHE DU FILM", ASKED),
    # Savings, whatever they are for; a printed booklet, or somebody named, is asked
    ("Crédit Mutuel", "VIR LIVRET A MARIAGE", OUT),
    ("Crédit Mutuel", "VIR LIVRET A PROJET MAISON", OUT),
    ("Crédit Mutuel", "VIR LIVRET A TAXE FONCIERE", OUT),
    ("Crédit Mutuel", "VIR LIVRET A COLORIER", ASKED),
    ("Crédit Mutuel", "VIR LIVRET A GALERIE DU PORT", ASKED),
    ("Crédit Mutuel", "VIR LIVRET A M MARTIN PAUL", ASKED),
    ("La Banque Postale", "VIREMENT INTERNE GALERIE DU PORT", ASKED),
    ("La Banque Postale", "VIREMENT INTERNE MARTIN PAUL", ASKED),
    ("Boursorama", "VIR DEPUIS MON COMPTE PRO GALERIE DU PORT", ASKED),
    # The user, and why the money moves, where from, or who holds the account with them
    ("LCL", "VIR SEPA CLARA EXEMPLAIRE NOTPROVIDED", OUT),
    ("LCL", "VIR SEPA CLARA EXEMPLAIRE BIC FICTFRPP", OUT),
    ("LCL", "VIR SEPA CLARA EXEMPLAIRE TELEPHONE", OUT),
    ("LCL", "VIR SEPA CLARA EXEMPLAIRE CREDIT IMMO", OUT),
    ("LCL", "VIR SEPA CLARA EXEMPLAIRE TRAVAUX CUISINE", OUT),
    ("LCL", "VIR SEPA CLARA EXEMPLAIRE TRADE REPUBLIC", OUT),
    ("LCL", "VIR SEPA CLARA EXEMPLAIRE REMBOURSEMENT", OUT),
    ("LCL", "VIR SEPA CLARA EXEMPLAIRE EPARGNE", OUT),
    ("LCL", "VIR SEPA CLARA EXEMPLAIRE APPORT", ASKED),
    ("LCL", "VIR SEPA CLARA EXEMPLAIRE BANQUE POPULAIRE GRAND OUEST", OUT),
    ("LCL", "VIR MME CLARA EXEMPLAIRE OU M PAUL DUPONT", OUT),
    ("LCL", "VIR M PAUL DUPONT OU MME CLARA EXEMPLAIRE", OUT),
    ("LCL", "VIR CLARA EXEMPLAIRE DUPONT SARL", ASKED),
    ("LCL", "VIR CLARA EXEMPLAIRE GALERIE DU PORT", ASKED),
    # Public bodies: an allowance has a file number, a service has a place or a client
    ("LCL", "VIR CAF AIDE DOSSIER 1234567", OUT),
    ("LCL", "VIR CAF AIDE DOSSIER MME AUBIN", ASKED),
    ("LCL", "VIR URSSAF AIDE A LA PERSONNE", ASKED),
    ("LCL", "VIR CAF AIDE AUX DEVOIRS", ASKED),
    ("LCL", "VIR DGFIP MAISON DE RETRAITE LES LILAS", ASKED),
    ("LCL", "VIR DRFIP COLLEGE FICTIF PRIME LECTURE", ASKED),
    ("LCL", "VIR CAF PRIME ACTIVITE", OUT),
    ("LCL", "VIR FRANCE TRAVAIL AIDE CREATION", OUT),
    # A payment sent again after a rejection, and the user's own direct debit that came back
    ("LCL", "VIR GALERIE DU PORT REMPLACE VIR REJETE", ASKED),
    ("LCL", "VIR GALERIE DU PORT SUITE DU REJET", ASKED),
    ("LCL", "VIR GALERIE DU PORT 2E ENVOI 1ER REJETE", ASKED),
    ("LCL", "VIR GALERIE DU PORT SUITE A UN REJET", ASKED),
    ("LCL", "PRLV TELECOM ALPHA REJETE", OUT),
    ("LCL", "REJET VIR GALERIE DU PORT", OUT),
    # Neither a client nor pay: an insurer, a landlord, a notary
    ("LCL", "VIR MACIF SINISTRE 2026-114", OUT),
    ("LCL", "VIR REGIE TOURELLE RESTITUTION DEPOT DE GARANTIE", OUT),
    ("LCL", "VIR NOTAIRE ME DURANDAL SUCCESSION", OUT),
    ("LCL", "VIR PENSION ALIMENTAIRE", OUT),
]


class Labels(Money):
    def pile(self, *more, clients=CLIENTS):
        invoices = [inv(f"F-2026-{k:03d}", f"2026-02-{k:02d}", c, 1000.0) for k, c in enumerate(clients, 1)]
        return [*invoices, bank(*[(f"2026-02-{k + 10}", f"VIR {c.upper()} F-2026-{k:03d}", 1000.0) for k, c in enumerate(clients, 1)], *more, *FEES)]

    def outcome(self, label, amount=900.0, clients=CLIENTS):
        """What becomes of one more credit, and the points to check about it. Whatever is not left out must be named there, once."""
        res = rules.compute(self.pile(("2026-04-22", label, amount), clients=clients), 2026, vl=False)
        paid = 1000.0 * len(clients)
        said = [f for f in res.flags if not f.startswith(("Case 5HY", "Aucun document URSSAF", "Versement libératoire"))]
        self.assertIn(res.boxes["5HQ"], (paid, paid + amount), said)
        if res.boxes["5HQ"] > paid:
            self.assertTrue(len(said) == 1 and f"« {label} »" in said[0] and "à confirmer" in said[0], said)
            return COUNTED, said, res
        self.assertEqual([(a["label"], a["amount"]) for a in res.aside], [(label, amount)])
        if said:
            self.assertTrue(len(said) == 1 and all(w in said[0] for w in (f"« {label} »", "900,00 €", "22/04/2026", "non compté", "à vérifier")), said)
        return ASKED if said else OUT, said, res


class TheTable(Labels):
    def test_the_table(self):
        self.assertGreaterEqual(len(TABLE), 90)
        self.assertEqual(len({label for _, label, _ in TABLE}), len(TABLE))
        self.assertGreaterEqual(len({b for b, _, _ in TABLE}), 10)
        for name, label, expected in TABLE:
            with self.subTest(bank=name, label=label):
                got, said, _ = self.outcome(label)
                self.assertEqual(got, expected, said)

    def test_capitals_and_accents_change_nothing(self):
        for _, label, expected in TABLE:
            for written in (label.lower(), label.upper()):
                with self.subTest(written):
                    self.assertEqual(self.outcome(written)[0], expected)


class AClientOfThePile(Labels):
    def test_a_client_whose_own_name_holds_the_word(self):
        for client in ("Cabinet Gestion Salaires SARL", "Livret Bleu Nuit", "Maman Louve", "Atelier Papa Poule", "Epargne Conseil Beta"):
            with self.subTest(client):
                label = f"VIR SEPA {client.upper().removesuffix(' SARL')} MARS"
                self.assertEqual(self.outcome(label, clients=(*CLIENTS, client))[0], COUNTED)

    def test_a_client_who_is_also_the_employer_is_said_once(self):
        lines = [(f"2026-{m:02d}-28", f"VIR SEPA SALAIRE {m:02d}/2026 AGENCE LUMEN", 1850.0) for m in range(1, 13)]
        res = self.counts(3000.0, *self.pile(*lines))
        self.done(res, "12 crédits non comptés", "22 200,00 €", "VIR SEPA SALAIRE 01/2026 AGENCE LUMEN", "salaire")

    def test_pay_from_a_client_never_settles_an_invoice_numbered_like_a_month(self):
        res = self.counts(400.0, inv("01/2026", "2026-01-05", "Studio Nord", 400.0),
                          bank(("2026-01-10", "VIR STUDIO NORD SALAIRE 01/2026", 1850.0), ("2026-01-20", "VIR STUDIO NORD FACT 01/2026", 400.0), *FEES))
        self.told(res, "SALAIRE 01/2026", "1 850,00 €", "non compté", "à vérifier")

    def test_a_public_body_that_is_a_client_does_not_turn_an_allowance_into_turnover(self):
        for label in ("VIR SEPA FRANCE TRAVAIL", "VIR FRANCE TRAVAIL ALLOCATION ARE"):
            self.assertEqual(self.outcome(label, clients=(*CLIENTS, "France Travail"))[0], ASKED, label)
        self.assertEqual(self.outcome("VIR MSA ILE DE FRANCE", clients=(*CLIENTS, "MSA Ile de France"))[0], ASKED)
        self.assertEqual(self.outcome("VIR AGENCE LUMEN GUIDE PRIME CAF")[0], COUNTED)

    def test_a_client_with_the_name_of_a_bank_or_of_a_house(self):
        """« BNP Paribas » and « La Maison » are clients, and so are the bank of the user and the works in her house."""
        for client, label in (("BNP Paribas", "VIR CLARA EXEMPLAIRE BNP PARIBAS"), ("Banque Populaire", "VIR INTERNE BANQUE POPULAIRE"), ("La Maison", "VIR LIVRET A TRAVAUX MAISON"),
                              ("La Maison", "VIR CLARA EXEMPLAIRE TRAVAUX MAISON"), ("Prime", "VIR HYPER VALBRUNE SALAIRE ET PRIME")):
            with self.subTest(label):
                self.assertEqual(self.outcome(label, clients=(*CLIENTS, client))[0], OUT)
        for label in ("VIR BNP PARIBAS", "VIR SEPA BNP PARIBAS HONORAIRES", "VIR LA MAISON F-2026-004"):
            self.assertEqual(self.outcome(label, clients=(*CLIENTS, "BNP Paribas"))[0], COUNTED, label)

    def test_an_invoice_numbered_like_a_month_is_not_paid_by_what_dates_a_payslip(self):
        for number in ("202603", "032026", "2026-03"):
            for label, amount in ((f"VIR HYPER VALBRUNE SALAIRE {number}", 1400.0), (f"VIR CAF APL {number}", 140.0), (f"VIR LIVRET A {number}", 90.0)):
                for paid in ("VIR SEPA AGENCE LUMEN", f"VIR SEPA AGENCE LUMEN {number}"):
                    with self.subTest(label, paid=paid):
                        self.quiet(self.counts(500.0, inv(number, "2026-03-03", "Agence Lumen", 500.0), bank(("2026-03-11", paid, 500.0), ("2026-03-28", label, amount), *FEES, iss=ME)))
        self.assertEqual(self.counts(300.0, inv("202603", "2026-03-03", "Agence Lumen", 500.0), bank(("2026-03-11", "VIR SEPA AGENCE LUMEN 202603", 300.0), *FEES)).aside, [])

    def test_a_relative_among_the_clients_does_not_make_own_transfers_turnover(self):
        for client in ("Mme Exemplaire", "Exemplaire Conseil"):
            self.assertEqual(self.outcome("VIR SEPA CLARA EXEMPLAIRE", clients=(*CLIENTS, client))[0], OUT, client)

    def test_half_a_name_is_not_a_client(self):
        """« DUPONT INDUSTRIE » employs the user, « Marie Dupont » is a client."""
        self.assertEqual(self.outcome("VIR PAIE MARS DUPONT INDUSTRIE", clients=(*CLIENTS, "Marie Dupont"))[0], OUT)

    def test_an_invoice_paid_with_the_word_is_simply_paid(self):
        for label in ("VIR HOTEL DU PORT LIVRET A F-9", "VIR LIVRET A IMPRIMER F-9", "VIR SALAIRES FORMATION F-9"):
            for paid in (900.0, 500.0):
                with self.subTest(label, paid=paid):
                    res = self.counts(paid, inv("F-9", "2026-04-02", "Hôtel du Port", 900.0), bank(("2026-04-22", label, paid), *FEES))
                    self.assertEqual(res.aside, [])

    def test_two_exports_one_of_which_names_the_client(self):
        for lines in (("VIR SEPA AGENCE LUMEN", "Livret A à imprimer"), ("Livret A à imprimer", "VIR SEPA AGENCE LUMEN")):
            a, b = [bank(("2026-04-22", label, 900.0), ("2026-05-02", "VIR SEPA MME AUBIN", 60.0), *FEES, file=f"{k}.pdf") for k, label in enumerate(lines)]
            res = self.counts(1960.0, inv("F-1", "2026-02-05", "Agence Lumen", 1000.0), bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 1000.0), file="fev.pdf"), a, b)
            self.assertEqual(res.aside, [])


class NothingMoreToCheck(Labels):
    def test_a_normal_year_beside_a_job(self):
        lines = [*year_of("VIR SEPA SALAIRE {m:02d}/2026 SARL MARTIN", 1850.0), *year_of("VIR DEPUIS MON LIVRET A", 100.0, (3, 8)), *year_of("VIR SEPA CLARA EXEMPLAIRE", 300.0, (2, 5, 9)),
                 *year_of("VIR CAF ALLOCATION", 180.0, day=5), *year_of("PRLV SEPA LOYER SCI LILAS", -700.0, day=6), ("2026-07-02", "VIR DGFIP REMB IMPOT", 212.0), ("2026-05-04", "REMB CB BOUTIQUE ALPHA", 40.0),
                 ("2026-06-04", "VIR DE MAMAN", 50.0), ("2026-06-14", "VIREMENT INTERNE EPARGNE", 400.0), ("2026-09-04", "PRLV SEPA URSSAF", -220.0)]
        self.quiet(self.counts(3000.0, *self.pile(*lines)))

    def test_twelve_payslips_of_one_company_are_one_question(self):
        self.told(self.counts(3000.0, *self.pile(*year_of("VIR SEPA CABINET GESTION SALAIRES SARL", 900.0))), "12 crédits non comptés", "10 800,00 €", "12 fois", "à vérifier")

    def test_the_same_pay_every_month_from_a_company_named_like_a_trade(self):
        for label in ("VIR SEPA MARTIN FORMATION SALAIRES", "VIR SEPA BETA GESTION SALAIRES"):
            self.quiet(self.counts(3000.0, *self.pile(*year_of(label, 1800.0))))
            self.assertEqual(self.outcome(label)[0], ASKED, "once, it may be what is sold")

    def test_the_user_without_a_name(self):
        """A statement that prints no holder and no invoice: pay, savings and allowances still say what they are."""
        for label in ("VIR SEPA SALAIRE 03/2026 SARL MARTIN", "VIREMENT DE SARL MARTIN SALAIRE MME CLARA EXEMPLAIRE", "VIR DEPUIS MON LIVRET A", "VIR CAF ALLOCATION"):
            res = rules.compute([bank(("2026-04-22", label, 900.0), ("2026-05-02", "VIR SEPA GALERIE DU PORT", 300.0), *FEES, iss=Issuer())], 2026, vl=False, activity="Activité libérale (BNC)")
            self.assertEqual(res.boxes, {"5HQ": 300.0})
            self.assertFalse([f for f in res.flags if label in f], res.flags)


class WhoPaysAndForWhat(Labels):
    def each(self, expected, *labels):
        for label in labels:
            with self.subTest(label):
                self.assertEqual(self.outcome(label)[0], expected, self.outcome(label)[1])

    def test_what_a_public_body_pays_a_provider_for(self):
        self.each(ASKED, "VIR CARSAT SUD EST AIDE MENAGE 03/2026", "VIR MSA REMBOURSEMENT TIERS PAYANT 0301", "VIR SEPA MSA SUD EST REMB SOINS TP", "VIR DDFIP DU GARD AIDE SOCIALE A L ENFANCE 03/2026",
                  "VIR CAF DU RHONE AIDE AUX LOISIRS", "VIR FRANCE TRAVAIL AIDE INDIVIDUELLE FORMATION", "VIR DDFIP 69 FACTURE 2026-12 AIDE EDUCATIVE", "VIR MSA PRESTATION AIDE REPAS")
        self.each(OUT, "VIR CAF AIDE AU LOGEMENT", "VIR CAF AIDE EXCEPTIONNELLE", "VIR CAF AIDE MARS 2026", "VIR FRANCE TRAVAIL AIDE MOBILITE", "VIR FRANCE TRAVAIL AIDE RETOUR EMPLOI", "VIR CAF DU RHONE APL", "VIR MSA REMBOURSEMENT TROP PERCU",
                  "VIR DGFIP REMBOURSEMENT IMPOT 2025", "VIR DIRECTION GENERALE DES FINANCES PUBLIQUES REMBOURSEMENT")

    def test_somebody_who_pays_for_help_with_a_public_body(self):
        self.each(ASKED, "VIR SOPHIE DELMAS DOSSIER RETRAITE CNAV", "VIR SOPHIE DELMAS AIDE IMPOTS", "VIR SOPHIE DELMAS DOSSIER APL CAF")
        self.each(OUT, "VIR CAISSE NATIONALE ASSURANCE VIEILLESSE CNAV RETRAITE", "VIR PENSION RETRAITE CARSAT", "VIR MALAKOFF HUMANIS AGIRC ARRCO RETRAITE", "VIR ALLOCATION LOGEMENT CAF")

    def test_paye_means_paid_after_what_is_sold(self):
        self.each(ASKED, "VIR MME DURAND SEANCES PAYE MARS", "VIR COURS PIANO PAYE MARS", "VIR ASSO YOGA LOCATION SAL 03 2026")
        self.each(ASKED, "VIR HYPER VALBRUNE PAYE MARS", "VIR LEA AUBIN PORTRAIT PAYE MARS")            # one alone may have paid
        self.each(OUT, "VIR SARL MARTIN SAL 03 2026")

    def year(self, label, months=range(1, 13)):
        return self.counts(3000.0, *self.pile(*year_of(label, 1500.0, months)))

    def test_the_same_payer_every_month_is_an_employer(self):
        for label in ("VIR HYPER VALBRUNE PAYE {m:02d}/2026", "VIR HYPER VALBRUNE SAL {m:02d}/2026", "VIR MARTIN FORMATION SALAIRES"):
            self.quiet(self.year(label))
            self.quiet(self.year(label, (4, 5, 6)))
            self.told(self.year(label, (4, 5)), "2 crédits non comptés", "3 000,00 €", "à vérifier")
        self.told(self.year("VIR MME DURAND SEANCES PAYE {m:02d}/2026"), "12 crédits non comptés", "18 000,00 €", "à vérifier")
        self.told(self.year(f"VIR {CLIENTS[0].upper()} PAYE {{m:02d}}/2026"), "12 crédits non comptés", "18 000,00 €", "à vérifier")

    def test_one_invoice_about_payroll_does_not_make_a_trade(self):
        lines = lambda *labels: [(l, 1000.0 / len(labels)) for l in labels]
        for sold, asks in ((("Rédaction", "Mise en page", "Guide de la paie"), False), (("Traitement des salaires", "Paie de mars", "Conseil"), True)):
            docs = inv("F-1", "2026-02-01", "Studio Pavot", 1000.0, lines=lines(*sold)), bank(("2026-02-10", "VIR STUDIO PAVOT F-1", 1000.0), *year_of("VIR MARTIN FORMATION SALAIRES", 1500.0), *FEES)
            res = self.counts(1000.0, *docs)
            self.told(res, "MARTIN FORMATION SALAIRES", "à vérifier") if asks else self.quiet(res)

    def test_an_aid_for_the_user_and_one_for_what_a_provider_does(self):
        self.each(OUT, "VIR CAF DU RHONE AIDE PERSONNELLE AU LOGEMENT", "VIR FRANCE TRAVAIL AIDE A LA MOBILITE", "VIR FRANCE TRAVAIL AIDE AU PERMIS", "VIR CAF AIDE AUX VACANCES", "VIR FRANCE TRAVAIL AIDE A LA REPRISE",
                  "VIR URSSAF AIDE ACRE", "VIR CAF AIDE GARDE D ENFANTS", "VIR CAF DE LA MARCHE ALLOCATIONS")
        self.each(ASKED, "VIR FRANCE TRAVAIL AIDE INDIVIDUELLE A LA FORMATION", "VIR CAF AIDE A LA CREATION ATELIER THEATRE")

    def test_a_public_body_that_pays_for_work(self):
        self.each(COUNTED, "VIR DDFIP DE L AIN RESTITUTION RETENUE DE GARANTIE")          # the 5 % of a building site: nobody else is paid that
        self.each(ASKED, "VIR DRFIP RHONE RESTITUTION RETENUE MARCHE 25014", "VIR TRESOR PUBLIC REMB AVANCE CHANTIER ECOLE", "VIR URSSAF AVANCE IMMEDIATE REMBOURSEMENT", "VIR CPAM MSA REMB SOINS TP")
        self.each(OUT, "VIR DGFIP RESTITUTION TVA", "VIR MSA REMBOURSEMENT TROP PERCU", "VIR DGFIP DEGREVEMENT CFE 2025")

    def test_a_pension_every_month(self):
        self.each(OUT, "VIR MINISTERE DES FINANCES DGFIP PENSION", "VIR IRCEM RETRAITE AGIRC ARRCO", "VIR CRAM CARSAT RETRAITE")
        self.told(self.year("VIR LOURMEL ARRCO RETRAITE", (4,)), "LOURMEL", "à vérifier")
        self.quiet(self.year("VIR LOURMEL ARRCO RETRAITE"))
        self.told(self.year("VIR SOPHIE DELMAS CONSEIL RETRAITE CNAV"), "12 crédits non comptés", "18 000,00 €", "à vérifier")

    def test_the_name_of_the_user_after_the_words_of_the_bank(self):
        for label in ("VIREMENT WEB CLARA EXEMPLAIRE", "Received money from Clara Exemplaire with reference Virement", "VIR SEPA PERM CLARA EXEMPLAIRE", "VIR INST RE 543210 DE: CLARA EXEMPLAIRE", "WERO RECU DE CLARA EXEMPLAIRE"):
            self.quiet(self.counts(2000.0, *self.named(("2026-04-22", label, 900.0))))
        for label in ("PAYLIB RECU DE CLARA P", "Received money from Clara Pavot"):          # somebody else, or anybody
            self.told(self.counts(2900.0, *self.named(("2026-04-22", label, 900.0))), label, "à confirmer")
        self.told(self.counts(2000.0, *self.named(("2026-04-22", "VIR WEB PAUL EXEMPLAIRE", 900.0))), "VIR WEB PAUL EXEMPLAIRE", "il compte : à vérifier")          # a relative

    def named(self, *lines):
        docs = self.pile(*lines, clients=("Studio Kiwi", "PME Atlas"))
        docs[-1].issuer = ME
        return docs

    def test_card_receipts_whose_label_starts_with_the_card(self):
        self.each(COUNTED, "CB COMMERCANT 01 NB 14", "CB REMISE 77451 01", "CARTE BANCAIRE REMISE 01", "CB ENCAISSEMENT TPE 01", "CREDIT CB TPE 01", "PAIEMENT CB CLIENTS 01")
        self.each(ASKED, "CB IKEA SERVICE CLIENT", "CB REMISE FIDELITE BOUTIQUE ALPHA", "CB BOUTIQUE ALPHA 12/03", "CREDIT CARTE BOUTIQUE ALPHA RETOUR")
        self.each(OUT, "REMBOURSEMENT CB TPE BOUTIQUE ALPHA")

    def test_the_terminal_with_its_date_before_the_word(self):
        self.each(COUNTED, "CREDIT CARTE BANCAIRE 020626 REMISE 3424995", "CREDIT CB COMMERCE 0206", "CB 02/06 REMISE 77451", "CREDIT CARTE 0206 REMISE N 12", "CREDIT CB 0206")
        self.each(ASKED, "CREDIT CB COMMERCE DU PORT 0206", "CREDIT CARTE BANCAIRE 020626 BOUTIQUE ALPHA", "CREDIT CB 0206 REMISE FIDELITE", "CREDIT CB 0206 REMISE COMMERCIALE BOUTIQUE ALPHA", "CB 1234")

    def test_a_payer_whose_name_starts_like_a_card_payment(self):
        self.each(COUNTED, "CARTE BLANCHE SAS", "RETRAIT EXPRESS SARL", "CB CONSTRUCTION SARL")
        self.each(ASKED, "CB CONSTRUCTION", "CARTE BANCAIRE ALPHA SAS", "CARTE 1234 ALPHA SAS", "CB ALPHA SAS 12/03", "PRLV TELECOM ALPHA SAS", "COTISATION ALPHA SA", "CARTE BLANCHE SAS REMBOURSEMENT", "CB AMAZON EU SARL")
        self.each(OUT, "REMBOURSEMENT CARTE BLANCHE SAS", "CARTE BLANCHE SAS SALAIRE MARS")
        for spent in (("2026-04-10", "CARTE BLANCHE SAS", -900.0), ("2026-05-02", "CARTE GALERIE DU PORT", -12.0)):      # the purchase that comes back, or a bank that writes its card payments this way
            res = self.counts(3000.0, *self.pile(spent, ("2026-04-22", "CARTE BLANCHE SAS", 900.0)))
            self.told(res, "« CARTE BLANCHE SAS »", "900,00 €", "non compté", "à vérifier")

    def test_a_client_of_the_pile_whose_name_starts_like_a_card_payment(self):
        for client, label in (("CB Construction", "CB CONSTRUCTION"), ("Carte Blanche SAS", "CARTE BLANCHE"), ("Carte Blanche", "Carte Blanche SAS situation 2"), ("Retrait Express SARL", "RETRAIT EXPRESS"), ("Echeance Conseil", "ECHEANCE CONSEIL"), ("Rejet Zero SAS", "REJET ZERO")):
            with self.subTest(label):
                self.assertEqual(self.outcome(label, clients=(*CLIENTS, client))[0], COUNTED)
        for client, label in (("Construction Alpha", "CB CONSTRUCTION ALPHA 12/03"), ("Mme Leroy", "CB LEROY"), ("CB SAS", "CB GALERIE DU PORT"), ("CB Construction", "CB CONSTRUCTION REMBOURSEMENT")):
            with self.subTest(label):
                self.assertEqual(self.outcome(label, clients=(*CLIENTS, client))[0], ASKED)

    def test_a_cheque_or_a_direct_debit_paid_again(self):
        self.each(COUNTED, "VIR M PAUL GARNIER REMPLACE CHEQUE REJETE", "VIR M PAUL GARNIER RATTRAPAGE PRLV REJETE", "VIR GALERIE DU PORT REGUL REJET PRELEVEMENT", "GALERIE DU PORT REMPLACEMENT DU CHEQUE REJETE", "VIR GALERIE DU PORT REMPLACE LE PRLV REJETE")
        self.each(OUT, "REGUL REJET PRLV TELECOM ALPHA", "PRLV TELECOM ALPHA REGUL REJET PRLV", "VIR REGUL REJET CHEQUE", "REJET CHEQUE 0045")

    def test_a_payer_whose_name_starts_with_a_rejection(self):
        """A transfer that came back left the account before; when nothing did, somebody is called this way, or is at least asked about."""
        self.each(COUNTED, "VIR REJET ZERO SAS FACTURE 12", "VIR SEPA REJET ZERO SAS")
        self.each(ASKED, "VIR REJET GALERIE DU PORT", "REJET ZERO SAS")
        self.each(OUT, "VIR REJET", "VIR SEPA REJETE 12/04", "REJET VIR ZERO SAS", "REJET PRLV ZERO SAS")
        for label in ("VIR REJET ZERO SAS FACTURE 12", "VIR REJET GALERIE DU PORT", "REJET ZERO SAS"):
            self.quiet(self.counts(3000.0, *self.pile(("2026-04-20", "VIR EMIS ZERO SAS FACTURE 12", -900.0), ("2026-04-22", label, 900.0))))

    def test_vouchers_are_paid_back_to_a_shop(self):
        """Only a professional sends ANCV, UP or Edenred the vouchers that its customers paid with."""
        self.each(COUNTED, "VIR UP COOP REMB TITRES", "VIR ANCV REMBOURSEMENT CHEQUES VACANCES", "VIR EDENRED FRANCE REMBOURSEMENT TICKET RESTAURANT", "VIR SWILE REMB TITRES RESTAURANT", "PLUXEE FRANCE REMBOURSEMENT",
                  "VIR CONECS REMB TITRES", "VIR CRT REMBOURSEMENT", "VIR CR CESU REMBOURSEMENT", "VIR SEPA RECU /DE CENTRE DE REMBOURSEMENT DU CESU /MOTIF REMB 12")
        self.each(ASKED, "VIR HYPER VALBRUNE REMBOURSEMENT TICKET RESTAURANT", "VIR BANQUE ALPHA REMB TITRES", "VIR URSSAF CN CESU")
        self.each(OUT, "REMBOURSEMENT CB SWILE", "VIR CR CESU SALAIRE MARS 2026")


class MoneyOfThisTrade(Labels):
    """A label that says nothing sure counts when it is how this person is paid: the State for a town hall, the health insurance for a nurse."""
    def painter(self, *lines, others=(), ht=4845.0, client="Mairie de Valbrune", box=0.0, **kw):
        me = Issuer("Clara EXEMPLAIRE", "Peinture en bâtiment", "")
        return self.counts(box, inv("0013", "2026-03-02", client, ht, iss=me, cat="BIC_SERVICES"), *others, bank(*lines, *FEES), box="5KP", **kw)

    def test_the_state_pays_the_invoices_of_a_town_hall(self):
        for label in ("VIR SEPA TRESOR PUBLIC VALBRUNE REF 4367163 MANDAT 1034", "DGFIP", "VIR DDFIP DE L AIN", "SGC VALBRUNE", "VIR FINANCES PUBLIQUES VALBRUNE MANDAT 12"):
            with self.subTest(label):
                res = self.painter(("2026-04-12", label, 4845.0), box=4845.0)
                self.told(res, f"« {label} »", "0013", "à confirmer")
        for client in ("Lycée Beaupré", "Centre hospitalier de Valbrune", "Commune de Valbrune", "CCAS de Valbrune", "Département de l'Ain"):
            self.told(self.painter(("2026-04-12", "VIR TRESOR PUBLIC VALBRUNE MANDAT 7", 4845.0), client=client, box=4845.0), "à confirmer")

    def test_the_state_keeps_a_part_back(self):
        """95 % of the invoice, then the rest: two credits that no amount explains, and that the invoice covers."""
        for rest in ("VIR DGFIP RESTITUTION RETENUE DE GARANTIE", "SGC VALBRUNE REMB RETENUE GARANTIE"):
            res = self.painter(("2026-04-12", "DGFIP MANDAT 55", 4602.75), ("2026-11-12", rest, 242.25), box=4845.0)
            self.told(res, "2 crédits sans facture", "4 845,00 €", "à confirmer")
            self.assertEqual(res.aside, [])

    def test_the_state_when_the_town_hall_owes_nothing(self):
        paid = ("2026-04-12", "VIR MAIRIE DE VALBRUNE 0013", 4845.0)
        self.told(self.painter(paid, ("2026-05-12", "VIR DGFIP", 600.0), box=4845.0), "VIR DGFIP", "non compté", "à vérifier")
        self.told(self.painter(paid, ("2026-05-12", "VIR TRESOR PUBLIC VALBRUNE MANDAT 9", 600.0), box=5445.0), "MANDAT 9", "à confirmer")          # a mandate pays a supplier
        res = self.painter(*year_of("VIR DRFIP RHONE {m:02d}", 1900.0))                        # she also works for the State: twelve pays are not one invoice
        self.told(res, "12 crédits non comptés", "22 800,00 €", "à vérifier")

    def test_a_tax_credit_pays_no_invoice(self):
        for client in ("Mairie de Valbrune", "Agence Lumen"):
            for label in ("VIR DGFIP CREDIT D IMPOT", "VIR DRFIP CREDIT IMPOT 2025", "VIR CPAM INDEMNITES JOURNALIERES", "VIR DGFIP IMPOT SUR LE REVENU"):
                with self.subTest(label, client=client):
                    self.told(self.painter(("2026-04-12", label, 4845.0), client=client), label, "non compté", "à vérifier")
            for label in ("VIR DGFIP REMBOURSEMENT IMPOT REVENU", "VIR TRESOR PUBLIC RBT TROP PERCU TAXE", "VIR DGFIP DEGREVEMENT CFE"):
                self.assertEqual([a["label"] for a in self.painter(("2026-04-12", label, 4845.0), client=client).aside], [label])

    def nurse(self, label, trade="Psychologue (BNC)", counted=True, **kw):
        me = Issuer("Clara EXEMPLAIRE", trade, "")
        return self.counts(980.0 if counted else 500.0, inv("F-1", "2026-03-02", "M. Paul Garnier", 500.0, iss=me), bank(("2026-03-12", "VIR M PAUL GARNIER F-1", 500.0), ("2026-04-12", label, 480.0), *FEES), **kw)

    def test_the_health_insurance_pays_a_nurse(self):
        for label in ("VIR CPAM DE PARIS TIERS PAYANT 347036", "VIR CPAM RHONE 201872", "VIR SEPA MSA SUD EST 728835", "VIR MSA REMBOURSEMENT TIERS PAYANT 0301"):
            for trade in ("Psychologue (BNC)", "Infirmière libérale (BNC)", "Ostéopathe", "Orthophoniste", "Sage-femme", "Masseur-kinésithérapeute"):
                with self.subTest(label, trade=trade):
                    if trade == "Ostéopathe" and "TIERS PAYANT" not in label:                # no agreement with the health insurance: it may be their own care
                        self.told(self.nurse(label, trade, activity="BNC", counted=False), label, "non compté", "à vérifier")
                        continue
                    self.done(self.nurse(label, trade, activity="BNC"), label, "480,00 €", "compté")
            if "TIERS PAYANT" in label:
                self.told(self.nurse(label, "Graphiste (BNC)", counted=False), label, "non compté", "à vérifier")
            else:                                # nobody pays a graphic designer for care: information
                self.done(self.nurse(label, "Graphiste (BNC)", counted=False), label, "non compté")
        for label in ("VIR CPAM INDEMNITES JOURNALIERES", "VIR CPAM RHONE INDEMN JOURN", "VIR CPAM IND JOURNAL 0305", "VIR CPAM REMB SOINS DU 1205", "VIR CPAM RHONE IJ 0305", "VIR REMBOURSEMENT CPAM RHONE", "VIR MSA PRESTATION MATERNITE"):
            self.told(self.nurse(label, counted=False), label, "non compté", "à vérifier")
        for label in ("VIR MSA RETRAITE MARS", "VIR MSA PRIME ACTIVITE"):
            self.quiet(self.nurse(label, counted=False))

    def test_a_present_bought_from_a_shop(self):
        """« SAC CADEAU » is what a customer bought. « CADEAU NOEL » as well, from somebody who sells goods, and money of the family for anybody else."""
        for activity, box in (("Vente de bijoux (BIC ventes)", "5KO"), ("Graphiste (BNC)", "5HQ")):
            for label, counted in (("VIR MME LEA AUBIN CADEAU NOEL", box == "5KO"), ("VIR MME LEA AUBIN CADEAU MARIAGE", False), ("VIR SEPA MME LEA AUBIN THEIERE CADEAU", True), ("VIR SEPA RECU /DE MME LEA AUBIN /MOTIF TROUSSE + SAC CADEAU /REF NOTPROVIDED", True), ("VIR MME LEA AUBIN PARTICIPATION CADEAU MARC", False), ("VIR MME LEA AUBIN CADEAU COMMUN MARC", False)):
                res = self.counts(390.0 if counted else 60.0, bank(("2026-04-12", label, 330.0), ("2026-05-12", "VIR M PAUL GARNIER", 60.0), *FEES, iss=ME), box=box, activity=activity)
                self.assertEqual([a["label"] for a in res.aside], [] if counted else [label])
            for label in ("VIR MAMAN CADEAU NOEL", "VIR CADEAU NOEL", "VIR MME ODILE EXEMPLAIRE CADEAU"):
                self.counts(60.0, bank(("2026-04-12", label, 330.0), ("2026-05-12", "VIR M PAUL GARNIER", 60.0), *FEES, iss=ME), box=box, activity=activity)


class TheOtherQuestions(Labels):
    def test_who_sells_payroll_is_asked_every_month(self):
        me = Issuer("Clara EXEMPLAIRE", "Gestionnaire de paie indépendante (BNC)", "")
        year = [("2026-02-10", "VIR STUDIO PAVOT F-1", 800.0), *year_of("VIR SEPA SARL ATLAS TRAITEMENT DES SALAIRES", 300.0), *FEES]
        self.told(self.counts(800.0, inv("F-1", "2026-02-01", "Studio Pavot", 800.0, iss=me), bank(*year)), "TRAITEMENT DES SALAIRES", "3 600,00 €", "non compté", "à vérifier")
        self.told(self.counts(800.0, inv("F-1", "2026-02-01", "Studio Pavot", 800.0, iss=me), bank(year[0], ("2026-04-03", "VIR SEPA ATLAS INDUSTRIE FORMATION PAIE MARS 2026", 300.0), *FEES)), "FORMATION PAIE MARS", "300,00 €", "à vérifier")
        self.quiet(self.counts(800.0, inv("F-1", "2026-02-01", "Studio Pavot", 800.0, iss=me), bank(year[0], *year_of("VIR SEPA HYPER VALBRUNE SALAIRE {m:02d}/2026", 1500.0), *FEES)))      # she also has a job

    def test_one_of_two_exports_leaves_out_the_word_of_pay(self):
        invoice, paid = inv("F-1", "2026-02-20", "Lycee Beaupre", 680.0), ("2026-03-10", "VIR SEPA LYCEE BEAUPRE F-1", 680.0)
        pay, short = year_of("VIR SEPA LYCEE BEAUPRE SALAIRE {m:02d}/2026", 1800.0), year_of("VIR SEPA LYCEE BEAUPRE", 1800.0)
        for files in ((pay, short), (short, pay)):
            for names in (("a.pdf", "b.csv"), ("b.csv", "a.pdf")):
                res = self.counts(680.0, invoice, *[bank(paid, *lines, *FEES, file=name) for lines, name in zip(files, names)])
                self.done(res, "12 crédits non comptés", "BEAUPRE SALAIRE", "21 600,00 €")


class WhatThePageSays(Labels):
    def test_the_reason_fits_the_movement(self):
        for label, says, never in (("VIR SALAIRES ET CHARGES EXPERTS", "salaire", "allocation"), ("VIR LIVRET A COLORIER", "épargne", "allocation"), ("VIREMENT EN VOTRE FAVEUR DGFIP DES HAUTS", "allocation", "salaire")):
            said = self.outcome(label)[1][0]
            self.assertIn(says, said.split(" : ")[1] + said.split("€). ")[1])
            self.assertNotIn(never, said)

    def test_labels_that_differ_by_the_month_are_one(self):
        lines = [(f"2026-{m:02d}-28", f"VIR SEPA BETA RH FICHES DE PAIE {word}", 100.0) for m, word in enumerate(("JANVIER", "FEVRIER", "MARS", "AVRIL"), 1)]
        self.told(self.counts(3000.0, *self.pile(*lines)), "« VIR SEPA BETA RH FICHES DE PAIE JANVIER » et semblables (4 fois, 400,00 €)")

    def test_somebody_with_the_name_of_the_user_is_not_called_personal(self):
        _, said, res = self.outcome("VIR CLARA EXEMPLAIRE DUPONT")
        self.assertIn("porte votre nom", said[0])
        self.assertNotIn("personnel", " ".join(said + res.info + res.excluded + [a["why"] for a in res.aside]))
        self.assertIn("personnel", self.outcome("VIR SEPA CLARA EXEMPLAIRE")[2].aside[0]["why"])

    def test_the_question_is_among_the_points_to_check_of_the_page(self):
        for label in ("VIR SEPA CABINET GESTION SALAIRES SARL", "VIR CLARA EXEMPLAIRE DUPONT"):
            html = report.render(self.outcome(label)[2].to_dict())
            points = html[html.index("Points à vérifier avant de déclarer"):]
            self.assertIn(label, points[:points.index("Information")])

    def test_three_thousand_labels_and_very_long_ones_are_read_in_no_time(self):
        started = time.process_time()
        in_pile = rules._names_the_pile([inv(f"F-2026-{k:03d}", "2026-01-05", f"Client Fictif{chr(97 + k % 26)}{chr(97 + k // 26)}", 7.77).invoice for k in range(200)], [ME.name])
        for k in range(3000):
            rules._set_aside(rules._fold(TABLE[k % len(TABLE)][1]), [ME.name], in_pile)
        for words in ("depuis mon ", "livret a ", "salaires et ", "gestion de la ", "pour clara exemplaire de ", "suite rejet ", "caf aide "):
            rules._set_aside(words * 2000, [ME.name], in_pile)
        self.assertLess(time.process_time() - started, 2)


if __name__ == "__main__":
    unittest.main()
