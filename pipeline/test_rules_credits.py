"""Credits without an invoice, and the box of each line: private money whoever the payer is, loans, pockets of a bank, market places, goods and labour.
Each wording that must change comes with the ones that must not. Seam: rules.compute. All names are invented."""
import unittest
from pipeline import rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap
from pipeline.test_rules_defaut import Base, FAMILIES, LESSONS, NAME, inv, monthly, year

MARKETING = dict(name="Priscilla de Courval", activity="Conseil en marketing et communication", label="Plan de communication")
SEWING = dict(name="Awa NGORAN-MOREL", activity="Retouches et couture sur mesure", label="Retouches", category="BIC_SERVICES", clients=("Mme Edwige N'Goran", "Pressing du Phare", "M. Paul Garance"))


def statement(*credits, activity=None, name="Clara Exemplaire", more=()):
    """No invoice: a statement, and what the user answered on the page."""
    lines = [BankLine(*l) for l in sorted([*credits, ("2026-01-02", "FRAIS TENUE DE COMPTE", -3.0), ("2026-12-30", "FRAIS TENUE DE COMPTE", -3.0)])]
    return rules.compute([Document("releve.pdf", "bank_statement", Issuer(name, "", ""), bank=BankStatement(2026, lines)), *more], 2026, vl=False, activity=activity)


class Private(Base):
    """The joint account, the help of a relative, the words of a family: private whoever pays, a client of the pile included."""
    def out(self, res, label, total=3000.0):
        self.total(res, total)
        self.assertTrue(any(label in s for s in res.info + res.flags), (label, res.info, res.flags))

    def test_the_account_of_the_couple(self):
        for label in ("VIR SEPA M DE COURVAL AYMERIC COMPTE COMMUN", "VIREMENT DE M AYMERIC DE COURVAL REFERENCE : COMPTE JOINT", "VIR SEPA RECU /DE M ACHARD SIMON /MOTIF POT COMMUN /REF NOTPROVIDED", "VIR INST ACHARD SIMON BUDGET COMMUN",
                      "Virement de SIMON ACHARD, dépenses communes", "VIR PERM M LE GOFF YANN CPTE JOINT", "VIR SEPA SIMON ACHARD CPT COMMUN"):
            for kw in (MARKETING, LESSONS):
                res = year(*monthly(label, 800.0), **kw)
                self.out(res, label)
                self.assertFalse([f for f in res.flags if label in f], res.flags)

    def test_the_help_of_a_relative_who_is_a_client_too(self):
        for label in ("VIR MME N GORAN EDWIGE AIDE MENSUELLE", "VIR SEPA MME N'GORAN EDWIGE AIDE FAMILIALE", "VIR MME NGORAN EDWIGE ARGENT DE POCHE", "VIR INST MME EDWIGE N GORAN POUR TON LOYER", "VIR MME N GORAN EDWIGE JOYEUX NOEL", "Virement de EDWIGE N'GORAN, pour tes vacances ma fille", "VIR MME N GORAN EDWIGE SOUTIEN FAMILIAL", "VIR INST MME N GORAN EDWIGE TA PART GITE"):
            self.out(year(*monthly(label, 100.0), **SEWING), label)
            self.out(year(("2026-07-06", label, 100.0), **SEWING), label)
        self.asked(year(("2026-07-06", "VIR MME N GORAN EDWIGE", 100.0), **SEWING), "VIR MME N GORAN EDWIGE")          # nothing says why: neither her invoice nor the work

    def test_the_words_of_the_work_still_count(self):
        """A relative who orders, a home help paid each month, a lesson for the daughter of a client."""
        help_at_home = dict(clients=FAMILIES, label="Aide au repas et courses", category="BIC_SERVICES", activity="Aide à domicile")
        for label, amount, kw in (("VIR INST MME N GORAN EDWIGE RETOUCHES", 180.0, SEWING), ("VIR M LENTZ HUGO COUTURE MANTEAU", 95.0, SEWING), ("VIR MME LENTZ ANNE POUR MA FILLE", 95.0, SEWING), ("VIR MME VERVEINE ALIX AIDE MENSUELLE", 500.0, help_at_home),
                                  ("VIR MME VERVEINE ALIX COURS DE GUITARE POUR MA FILLE", 60.0, LESSONS), ("VIR MME VERVEINE ALIX COMMUNICATION", 400.0, MARKETING), ("VIR COMMUNE DE VALBRUNE BUDGET COMMUNICATION", 700.0, MARKETING),
                                  ("VIR SEPA SARL LES GLYCINES AIDE AU LANCEMENT", 400.0, MARKETING), ("VIR MME VERVEINE ALIX FACTURE AIDE MENSUELLE", 400.0, MARKETING)):
            with self.subTest(label):
                self.total(year(("2026-07-06", label, amount), **kw), 3000.0 + amount)

    def test_a_client_who_sends_wishes(self):
        """« Joyeux Noël » and « pour ma puce » are what a relative writes, and what the client of a teacher writes too."""
        for wish in ("BONNE ANNEE", "JOYEUSES FETES", "MERCI ET BONNE ANNEE", "JOYEUX NOEL A VOUS", "POUR MA PUCE", "MERCI POUR MON GRAND"):
            with self.subTest(wish):
                label = f"VIR MME DUVAL CLEMENCE {wish}"
                res = year(("2026-12-22", label, 60.0), **LESSONS)
                self.total(res, 3060.0)
                self.assertTrue([f for f in res.flags if label in f and "à confirmer" in f], res.flags)
                self.total(statement(*WithoutInvoice.WORK, ("2026-12-22", label, 60.0)), 690.0)
        for label in ("VIR M EXEMPLAIRE HENRI JOYEUX NOEL", "VIR MME EXEMPLAIRE ODILE BONNE ANNEE", "VIR MME DELORME YVETTE JOYEUX NOEL MA CHERIE", "VIR MME DELORME YVETTE BISOUS MA PUCE", "VIR MME DELORME YVETTE POUR TOI MON GRAND"):
            with self.subTest(label):
                res = year(("2026-12-24", label, 150.0), **LESSONS)
                self.out(res, label)
                self.assertFalse([f for f in res.flags if label in f], res.flags)

    def test_a_regular_client_pays_the_price_of_the_invoices(self):
        """« VACANCES », « CAGNOTTE MARIAGE » and « TRAVAUX MAISON » three months in a row are the words of these trades, whatever the sum; « MAISON » is nobody's, even at the price of the invoices."""
        candles = dict(clients=FAMILIES, label="Bougies", category="BIC_VENTES", activity="Vente de bougies")
        for label, kw in (("VIR MME DUVAL CLEMENCE VACANCES", dict(clients=FAMILIES, label="Séjour", category="BIC_SERVICES", activity="Gîte rural")), ("VIR MME DUVAL CLEMENCE CAGNOTTE MARIAGE", candles),
                          ("VIR M ROY TRAVAUX MAISON", dict(clients=FAMILIES, label="Dépannage", category="BIC_SERVICES", activity="Électricité"))):
            with self.subTest(label):
                res = year(*monthly(label, 500.0, (7, 8, 9)), **kw)
                self.total(res, 4500.0)
                self.assertTrue([f for f in res.flags if label in f and "à confirmer" in f], res.flags)
                self.total(year(*monthly(label, 333.0, (7, 8, 9)), **kw), 3999.0)
        for word in ("LOYER", "MAISON"):
            self.total(year(*monthly(f"VIR MME DUVAL CLEMENCE {word}", 500.0, (7, 8, 9)), **LESSONS), 3000.0)

    def test_what_a_party_is_made_of(self):
        """A birthday and pizzas are the work of a caterer. Of nobody else, and never when they wish it."""
        cook, design = dict(clients=FAMILIES, label="Buffet", category="BIC_SERVICES", activity="Traiteur, cuisine à domicile"), dict(label="Logo", activity="Graphiste (BNC)")
        for label in ("VIR MME DUVAL CLEMENCE ANNIVERSAIRE LEA", "VIR MME DUVAL CLEMENCE PIZZAS SAMEDI"):
            with self.subTest(label):
                res = year(("2026-07-06", label, 300.0), **cook)
                self.total(res, 3300.0)
                self.assertTrue([f for f in res.flags if label in f and "à confirmer" in f], res.flags)
                self.total(year(("2026-07-06", label, 300.0), **design), 3000.0)
        for label in ("VIR MME DUVAL CLEMENCE JOYEUX ANNIVERSAIRE", "VIR MME DUVAL CLEMENCE BON ANNIVERSAIRE", "VIR MME DUVAL CLEMENCE BISOUS ANNIVERSAIRE", "VIR MME DUVAL CLEMENCE CADEAU ANNIVERSAIRE", "VIR MME DUVAL CLEMENCE ANNIVERSAIRE CLARA",
                      "VIR MME EXEMPLAIRE YVETTE ANNIVERSAIRE", "VIR MME DUVAL CLEMENCE TA PART PIZZAS", "VIR MME DUVAL CLEMENCE TA PART RESTO"):
            with self.subTest(label):
                self.total(year(("2026-07-06", label, 30.0), **cook), 3000.0)
        self.total(year(("2026-07-06", "VIR RECU DE: MME DUVAL CLEMENCE POUR: CLARA EXEMPLAIRE MOTIF: ANNIVERSAIRE LEA", 300.0), **cook), 3300.0)      # the bank writes who receives

    def test_a_company_that_bears_the_name_of_the_user(self):
        for name, label in (("Yann Le Goff", "VIR LE GOFF MACONNERIE"), ("Yann Le Goff", "VIR LE GOFF PLOMBERIE CHAUFFAGE"), ("Paul Martin", "VIR MENUISERIE MARTIN"), ("Paul Martin", "VIR BOULANGERIE MARTIN"), ("Ana Dos Santos", "VIR DOS SANTOS COIFFURE")):
            with self.subTest(label):
                res = year(("2026-05-12", label, 300.0), name=name, **LESSONS)
                self.total(res, 3300.0)
                self.assertTrue([f for f in res.flags if label in f], res.flags)
        for name, label in (("Yann Le Goff", "VIR LE GOFF VALERIE"), ("Paul Martin", "VIR VALERIE MARTIN"), ("Paul Martin", "VIR M MARTIN JEAN ELECTRICITE")):
            with self.subTest(label):
                self.out(year(("2026-05-12", label, 300.0), name=name, **LESSONS), label)

    def test_a_name_with_a_particle_does_not_hide_the_reason(self):
        for label in ("VIR SEPA M VAN DER BERG JAN MAISON", "VIR SEPA LE GOFF YANN LOYER", "VIR M EL AMRANI KARIM MAISON", "VIR SEPA MME DE LA TOUR ALIX CHARGES", "VIR M DOS SANTOS PEDRO MAISON", "VIR SEPA M O BRIEN SEAN FOYER", "VIR MME D ALBRET LOU MAISON"):
            for kw in (MARKETING, LESSONS):
                with self.subTest(label):
                    self.out(year(*monthly(label, 600.0), **kw), label)

    def test_a_last_name_with_a_particle_makes_a_relative(self):
        for name, label in (("Awa NGORAN-MOREL", "VIR M N GORAN KOFFI"), ("Awa N'Goran", "VIR M NGORAN KOFFI"), ("Awa N’Goran", "VIR SEPA M N'GORAN KOFFI"), ("Lotte van der Berg", "VIR SEPA M VAN DER BERG JAN"), ("Yann Le Goff", "VIR MME LE GOFF ANNE"), ("Yann Le Goff", "VIR MME LEGOFF ANNE"),
                            ("Priscilla de Courval", "VIR M DE COURVAL AYMERIC"), ("Maureen O'Brien", "VIR M O BRIEN SEAN"), ("Lou d'Albret", "VIR M D ALBRET PAUL"), ("Mina El Amrani", "VIR M EL AMRANI KARIM"), ("Ana Dos Santos", "VIR M DOS SANTOS PEDRO")):
            with self.subTest(name=name, label=label):
                self.out(year(("2026-05-12", label, 300.0), name=name, **LESSONS), label)
        for name, label in (("Awa N'Goran", "VIR M GORAND KOFFI"), ("Lotte van der Berg", "VIR SEPA M VAN DER MEER JAN"), ("Yann Le Goff", "VIR MME LE GALL ANNE"), ("Mina El Amrani", "VIR M EL HADDAD KARIM"), ("Lou d'Albret", "VIR M D ALMEIDA PAUL"), ("Paul Martin", "VIR M ARTIN JULES")):
            with self.subTest(name=name, label=label):
                self.total(year(("2026-05-12", label, 300.0), name=name, **LESSONS), 3300.0)


class Loans(Base):
    """Money that has to be paid back is no turnover, with or without an invoice in the pile."""
    LOANS = ("VIR ADIE MICROCREDIT PROFESSIONNEL", "VIR SEPA ADIE MICRO-CREDIT 2026-0412", "DEBLOCAGE PRET 00412", "VIR DEBLOCAGE DE FONDS PRET PRO", "REALISATION DE PRET 0031254", "VERSEMENT PRET PERSONNEL", "MISE A DISPOSITION CREDIT CONSO",
             "VIR INITIATIVE LOIRE PRET D'HONNEUR", "VIR RESEAU CREER PRET HONNEUR 2026", "VIR SEPA BPIFRANCE PRET CREATION", "VIR SOFINCO CREDIT RENOUVELABLE", "VIR SEPA COFIDIS", "VIR INST YOUNITED CREDIT PERSONNEL", "VIR BANQUE POPULAIRE PRET ETUDIANT",
             "VIR BPI FRANCE AVANCE REMBOURSABLE", "VIR INST M ACHARD SIMON PRET", "Virement de SIMON ACHARD, je te prête jusqu'à mars")

    def test_a_loan_is_not_counted(self):
        for label in self.LOANS:
            with self.subTest(label):
                res = year(("2026-03-12", label, 3000.0), **LESSONS)
                self.total(res, 3000.0)
                self.assertTrue(any(label in s for s in res.flags + [a["label"] for a in res.aside]), res.flags)
                self.total(statement(("2026-03-12", label, 3000.0), ("2026-04-12", "VIR MME VERVEINE ALIX", 200.0)), 200.0)

    def test_a_loan_said_as_such_is_not_asked(self):
        for label in self.LOANS[:9]:
            with self.subTest(label):
                self.assertFalse([f for f in year(("2026-03-12", label, 3000.0), **LESSONS).flags if label in f])

    def test_who_lends_may_be_a_client(self):
        web = dict(clients=("Adie", "SARL Lourmel", "Studio Aubin"), label="Articles", activity="Rédaction web")
        for label, kw in (("VIR ADIE ARTICLES MICROCREDIT", web), ("VIR SEPA PRET A PORTER LILAS", LESSONS), ("VIR CREDIT AGRICOLE ARTICLES DE MARS", web), ("VIR SARL LOURMEL CREDITS PHOTO", web), ("VIR BANQUE LORMEL COMMISSION PRET IMMOBILIER DURAND", dict(activity="Courtage en prêts immobiliers", label="Commission de courtage")), ("VIR MME VERVEINE ALIX COURS PRETE", LESSONS), ("VIR ADIE", web)):
            with self.subTest(label):
                self.total(year(("2026-03-12", label, 400.0), **kw), 3400.0)


class WithoutInvoice(Base):
    """The statement is the only source: what a label calls private still is, and the rest counts."""
    WORK = [("2026-01-09", "Virement de MONIQUE FABRE, ménage janvier", 60.0), ("2026-02-09", "Virement de CABINET ARCHI LORMEL, nettoyage bureaux", 180.0), ("2026-05-22", "Virement de AICHA DORVAL", 80.0), ("2026-08-17", "Virement de FAMILLE DELMAS, garde des 2 chiens", 310.0)]

    def test_a_private_reason(self):
        for label, amount in (("Virement de MARINE JOLIVET, resto samedi", 18.5), ("Virement de VAN HOA EXEMPLAIRE, pour tes vacances ma fille", 150.0), ("VIR INST M ACHARD SIMON TA PART ESSENCE", 22.0), ("VIR MME ACHARD ODILE COMPTE COMMUN", 600.0), ("VIR SEPA M ACHARD SIMON LOYER", 420.0),
                              ("VIR INST SIMON ACHARD COURSES", 24.0), ("VIR MME ACHARD ODILE AIDE MENSUELLE", 100.0), ("Virement de SIMON ACHARD, pizza", 12.0)):
            for activity in (None, "Prestations de services (BIC prestations)"):
                with self.subTest(label, activity=activity):
                    res = statement(*self.WORK, ("2026-06-15", label, amount), activity=activity)
                    self.total(res, 630.0)
                    self.assertTrue(any(label in a["label"] for a in res.aside))

    def test_the_budget_of_a_house(self):
        """« BUDGET MAISON » is the share of a house, whoever works for private people; with a word of the work, it is a client. « BUDGET » alone is asked."""
        for reason in ("BUDGET MAISON", "FRAIS MAISON", "DEPENSES FOYER", "PART CHARGES", "FRAIS ECOLE ENFANTS"):
            with self.subTest(reason):
                label = f"VIR M LORMEL HUGO {reason}"
                self.total(year(*monthly(label, 650.0), **LESSONS), 3000.0)
                self.total(year(("2026-05-12", label, 60.0), **LESSONS), 3000.0)
        self.total(year(*monthly("VIR M LORMEL HUGO COURS A LA MAISON", 65.0), **LESSONS), 3000.0 + 12 * 65)
        res = year(*monthly("VIR M LORMEL HUGO BUDGET", 65.0), **LESSONS)
        self.total(res, 3000.0)
        self.assertTrue([f for f in res.flags if "HUGO BUDGET" in f and "à vérifier" in f], res.flags)

    def test_rents_that_are_the_whole_year(self):
        """Nobody said what the user does: what the money looks like is no answer. The rents are left out, with the question when nothing else comes in."""
        rents = [(f"2026-{m:02d}-{d}", f"VIR SEPA {who} LOYER", a) for m in range(1, 7) for d, who, a in (("03", "M ACHARD SIMON", 420.0), ("05", "MME VERVEINE ALIX", 510.0))]
        for more, amount in ([], 0), ([("2026-07-09", "VIR LORMEL MENAGE", 60.0)], 60.0):
            res = statement(*rents, *more)
            self.total(res, amount)
            self.assertTrue([f for f in res.flags if "ACHARD SIMON LOYER" in f and "non compté" in f] or more and [i for i in res.info if "ACHARD SIMON LOYER" in i], res.flags)
        self.total(statement(*rents, activity="Location meublée"), 5580.0)
        self.total(statement(*rents[:2], *[(f"2026-{m:02d}-20", "VIR CABINET LORMEL NETTOYAGE", 900.0) for m in range(1, 7)]), 5400.0)

    def test_the_pockets_of_a_bank(self):
        """Their names are free: « Japon 2027 », « Impôts »."""
        for label in ("Depuis coffre Vacances", "Depuis le coffre Japon avec Léa", "Retrait du coffre Impôts", "From EUR Travaux Pocket", "Pocket Withdrawal", "Depuis l'espace Vacances", "Depuis Espace Japon Eté 2027", "Depuis Espace Projets", "Depuis l'espace Provisions", "Depuis espace Protection", "VIREMENT DEPUIS SOUS-COMPTE TVA", "Virement depuis poche URSSAF",
                      "Depuis enveloppe Noël", "Depuis tirelire Voiture", "VIR DEPUIS SOUS COMPTE PROVISIONS", "To EUR Vacances Pocket", "Vault withdrawal", "Depuis Vacances vers Compte principal", "VIRT DEPUIS ESPACE EPARGNE", "Transfert depuis Livret Bourso+", "VIR DEPUIS COMPTE EPARGNE LORMEL BANQUE", "From Vacances to Main Account"):
            for res, total in ((statement(*self.WORK, ("2026-11-03", label, 400.0)), 630.0), (year(("2026-11-03", label, 400.0), **LESSONS), 3000.0)):
                with self.subTest(label):
                    self.total(res, total)
                    self.assertFalse([f for f in res.flags if label in f], res.flags)

    def test_a_friend_who_gives_money_back(self):
        """Every reason that this person ever gave is private: the transfer without one is left out, and asked about."""
        res = statement(*self.WORK, ("2026-03-16", "Virement de MARINE JOLIVET, resto samedi", 18.5), ("2026-09-21", "Virement de MARINE JOLIVET", 140.0))
        self.total(res, 630.0)
        self.assertTrue([f for f in res.flags if "MARINE JOLIVET" in f and "140,00" in f and "à vérifier" in f], res.flags)
        for other in (("2026-04-16", "Virement de MARINE JOLIVET, ménage avril", 60.0), ("2026-04-16", "Virement de MARINE JOLIVET", 140.0)):
            self.total(statement(*self.WORK, ("2026-03-16", "Virement de MARINE JOLIVET, resto samedi", 18.5), ("2026-09-21", "Virement de MARINE JOLIVET", 140.0), other), 770.0 + other[2])

    def test_what_pays_for_work_counts(self):
        for label, amount in (("VIR M ACHARD SIMON", 420.0), ("VIR SEPA M ACHARD SIMON CHAT AOUT", 144.0), ("VIR LA CANTINE BLEUE", 300.0), ("VIR SARL RESTO DU PORT NETTOYAGE", 300.0), ("Payment from POCKET THEATRE", 250.0), ("VIR ESPACE BIEN ETRE LORMEL", 250.0), ("VIR DEPUIS ESPACE CLIENT LORMEL", 250.0), ("VIR DEPUIS ESPACE PRO LORMEL", 250.0), ("VIR SEPA COFFRES ET SERRURES LORMEL", 250.0),
                              ("VIR INST MME VERVEINE ALIX MON FILS TOM", 45.0), ("VIR MME ACHARD ODILE COURSES ET MENAGE", 200.0), ("VIR GARAGE LORMEL VOITURE", 200.0), ("VIR SCI LORMEL LOYER ATELIER NETTOYE", 200.0), ("VIR SEPA ACHARD CONSEIL 1500", 1500.0)):
            with self.subTest(label):
                self.total(statement(*self.WORK, ("2026-06-15", label, amount)), 630.0 + amount)
        self.total(statement(*monthly("VIR SEPA ACHARD CONSEIL MISSION", 1500.0), *[(f"2026-{m:02d}-28", "VIR SEPA LORMEL ODILE", 1200.0 + m * 1.37) for m in range(1, 13)]), 18000.0 + 14400.0 + 78 * 1.37)


class NothingToAsk(Base):
    """What a careful accountant settles alone. Each sentence stays among the information."""
    TOYS = dict(clients=("Mme Alix Verveine", "Studio Aubin", "M. Paul Garance"), label="Jouet en bois", category="BIC_VENTES", activity="Fabrication et vente de jouets en bois")

    def silent(self, res, label):
        self.assertFalse([f for f in res.flags if label in f], res.flags)

    def test_the_account_of_two_parents(self):
        """« NOM PRENOM OU PRENOM » is an account that two people hold: the last name comes first."""
        for name, label in (("Théo Rakotomal", "Virement de RAKOTOMAL HERY OU LALAO"), ("Lou GARANCEL", "VIR SEPA GARANCEL PIERRE OU ANNE"), ("Lou Garancel", "VIR SEPA M OU MME GARANCEL")):
            for months in (range(1, 11), range(3, 4)):
                with self.subTest(label, months=months):
                    res = year(*monthly(label, 150.0, months), name=name, **LESSONS, urssaf=(("T1", 1500.0), ("T2", 1500.0), ("T3", 1.0), ("T4", 1.0)) if len(months) < 4 else (("AN", 3000.0),))
                    self.total(res, 3000.0)
                    self.silent(res, label)
        self.total(year(("2026-07-03", "VIR SEPA GARANCEL PIERRE OU ANNE", 150.0), name="Pierre Durandal", **LESSONS), 3150.0)

    def test_care_paid_back_by_an_insurer(self):
        for label in ("VIREMENT DE MUTUELLE DES ANCIENS DU BOIS REFERENCE : SOINS DENTAIRES", "VIR SEPA MUTUELLE DU PHARE OPTIQUE", "VIR MUTUELLE DU PHARE REMBT LUNETTES", "VIR MUTUELLE DU PHARE HOSPITALISATION 12/03"):
            with self.subTest(label):
                res = year(("2026-07-03", label, 186.4), **self.TOYS)
                self.total(res, 3000.0)
                self.silent(res, label)
                self.assertTrue([i for i in res.info if label in i], res.info)
        for kw in (dict(clients=("Mme Alix Verveine", "M. Paul Garance"), label="Consultation", activity="Pédicure podologue"), dict(label="Articles", activity="Rédaction web")):
            res = year(("2026-07-03", "VIR SEPA MUTUELLE DU PHARE SOINS M GARANCE" if "Péd" in kw["activity"] else "VIR SEPA MUTUELLE DU PHARE ARTICLES", 186.4), **kw)
            self.total(res, 3186.4)

    def test_an_insurer_that_buys_a_workshop(self):
        """« MUTUELLE … PRESTATION » pays for care, « PRESTATION ATELIER » may pay for work: it is asked."""
        for label, asked in (("VIR MUTUELLE DES ARTS PRESTATION ATELIER", True), ("VIR MUTUELLE DES ARTS PRESTATION ANIMATION", True), ("VIR MUTUELLE DES ARTS PRESTATIONS 12/03", False)):
            res = year(("2026-07-03", label, 300.0), **self.TOYS)
            self.assertEqual(bool([f for f in res.flags if label in f]), asked, res.flags)

    def test_a_deposit_given_back_by_an_agency(self):
        """The agency that let the flat, while another « Agence » is a client: a trade in common is no name."""
        for label in ("VIR AGENCE DU LAC RESTITUTION DEPOT DE GARANTIE", "VIR AGENCE DU LAC REMBOURSEMENT CAUTION"):
            res = year(("2026-07-03", label, 540.0), clients=("Agence Orion", "Studio Pavot"))
            self.total(res, 3000.0)
            self.silent(res, label)
        res = year(("2026-07-03", "VIR AGENCE ORION RESTITUTION CAUTION", 540.0), clients=("Agence Orion", "Studio Pavot"))
        self.assertTrue([f for f in res.flags if "ORION RESTITUTION" in f], res.flags)

    def test_what_every_home_pays_for_given_back(self):
        """Power, water, telephone, trains: nobody is asked about 12 €, unless this supplier is a client of the pile or the label quotes an invoice."""
        for label in ("VIR EDF REMBOURSEMENT TROP PERCU", "VIR ENGIE REMBOURSEMENT TROP PERCU", "VIR FREE TELECOM REMBOURSEMENT", "VIR SNCF CONNECT REMBOURSEMENT BILLET", "VIR SEPA ORANGE SA REMBT", "VIR TOTALENERGIES TROP PERCU 0412", "REMBOURSEMENT VEOLIA EAU"):
            with self.subTest(label):
                res = year(("2026-07-03", label, 38.0), **self.TOYS)
                self.total(res, 3000.0)
                self.silent(res, label)
                self.total(statement(("2026-07-03", label, 38.0), ("2026-08-03", "VIR MME VERVEINE ALIX", 3000.0)), 3000.0)      # nobody said what the user does: it is asked
        for label, kw in (("VIR EDF REMBOURSEMENT FACTURE 12", self.TOYS), ("VIR EDF REMBOURSEMENT TROP PERCU", {**self.TOYS, "clients": ("EDF SA", "Mme Alix Verveine")}), ("VIR MME ORANGE LEA REMBOURSEMENT", self.TOYS), ("VIR GARAGE DU PORT REMBOURSEMENT", self.TOYS), ("VIR EDF REMBOURSEMENT FRAIS DE MISSION", self.TOYS)):
            with self.subTest(label):
                self.assertTrue([f for f in year(("2026-07-03", label, 38.0), **kw).flags if label in f])

    def test_contributions_given_back(self):
        for label in ("VIR SEPA URSSAF CHAMPAGNE REMBT TROP VERSE", "VIR URSSAF RHONE ALPES TROP-VERSE 2025", "VIR DGFIP REMBT TVA", "VIR URSSAF REMBT COTISATIONS"):
            for res in (year(("2026-07-03", label, 138.0), **self.TOYS), statement(("2026-07-03", label, 138.0), ("2026-08-03", "VIR MME VERVEINE ALIX", 3000.0))):
                with self.subTest(label):
                    self.total(res, 3000.0)
                    self.silent(res, label)

    def test_aids_that_name_themselves(self):
        for label in ("VIR SEPA DEPARTEMENT DU RHONE RSA", "VIR METROPOLE DE VALBRUNE RSA JUIN", "VIR CCAS DE VALBRUNE AIDE ALIMENTAIRE", "VIR ASP PRIME APPRENTISSAGE"):
            for res in (year(("2026-07-03", label, 138.0), **self.TOYS), statement(("2026-07-03", label, 138.0), ("2026-08-03", "VIR MME VERVEINE ALIX", 3000.0))):
                with self.subTest(label):
                    self.total(res, 3000.0)
                    self.silent(res, label)
        for label in ("VIR CCAS DE VALBRUNE AIDE AUX DEVOIRS", "VIR DEPARTEMENT DU RHONE ATELIER"):
            self.total(year(("2026-07-03", label, 138.0), activity="Aide aux devoirs, ateliers et articles", label="Aide aux devoirs"), 3138.0)

    def test_old_things_sold_by_who_sells_no_goods(self):
        """The invoices show no goods at all. Without an invoice nothing shows it: counted, and Back Market pays shops."""
        for label in ("VIR MANGOPAY SA VINTED PAIEMENT", "VIR SEPA LEBONCOIN VELO", "VIR MOMOX SE 4410", "VIR EBAY SARL P 0912", "VIR RAKUTEN FRANCE"):
            with self.subTest(label):
                res = year(("2026-07-03", label, 38.0))
                self.total(res, 3000.0)
                self.silent(res, label)
                for activity in (None, "Prestations de services (BIC prestations)", "Vente de marchandises (BIC ventes)"):
                    self.total(statement(("2026-07-03", label, 38.0), ("2026-08-03", "VIR MME VERVEINE ALIX", 3000.0), activity=activity), 3038.0)

    def test_an_aid_without_an_invoice_in_the_pile(self):
        """The trade says that this body pays the user as a person, whether they send invoices or not."""
        credits = [*monthly("VIR CAF DU NORD 7661144", 271.4), ("2026-08-03", "VIR MME VERVEINE ALIX", 3000.0)]
        for activity in ("Coiffeuse à domicile", "Vente de vêtements d'occasion", "Chauffeur VTC"):
            res = statement(*credits, activity=activity)
            self.total(res, 3000.0)
            self.silent(res, "CAF DU NORD")
            self.assertTrue([i for i in res.info if "CAF DU NORD" in i], res.info)
        for activity in ("Animation d'ateliers parents enfants", None, "Prestations de services (BIC prestations)"):          # the CAF may be a client, or nobody knows
            self.assertTrue([f for f in statement(*credits, activity=activity).flags if "CAF DU NORD" in f], activity)

    def test_the_other_account_of_the_user_and_the_pay_of_a_show(self):
        """Nobody is named beside « COMPTE CHEQUES »; the GUSO only pays the wages of occasional shows."""
        for label in ("VIREMENT RECU COMPTE CHEQUES", "VIR SEPA DEPUIS COMPTE CHEQUE 00412", "VIR RECU DE GUSO CACHET 07/26", "Paiement de GUSO", "VIR SEPA RECU /DE GUSO /MOTIF CACHET 10/2026"):
            for res in (year(("2026-07-03", label, 300.0), **LESSONS), statement(("2026-07-03", label, 300.0), ("2026-08-03", "VIR MME VERVEINE ALIX", 3000.0))):
                with self.subTest(label):
                    self.total(res, 3000.0)
                    self.silent(res, label)
        for label in ("REMISE CHEQUES COMPTE CHEQUES", "VIREMENT RECU", "VERSEMENT", "VIR ASSOCIATION LES MOUETTES CACHET 02/26"):
            self.total(year(("2026-07-03", label, 300.0), **LESSONS), 3300.0)

    def test_a_market_place_that_the_buyer_pays(self):
        """Vinted keeps nothing on the sale: nothing to add to the payout."""
        payouts = [(f"2026-{m:02d}-09", "VIR VINTED MANGOPAY VINTED PRO 5227957", 143.5) for m in range(1, 5)]
        for res in (statement(*payouts, activity="Vente de marchandises (BIC ventes)"), year(*payouts, **self.TOYS)):
            self.assertFalse([f for f in res.flags if "commission" in f], res.flags)
            self.assertEqual(len([f for f in res.flags if "Pas de factures" in f or "Vinted" in f or "VINTED" in f]), 1, res.flags)
        self.assertTrue([f for f in statement(*payouts, ("2026-06-09", "VIR ETSY PAYMENTS PAYOUT 55", 90.0), activity="Vente de marchandises (BIC ventes)").flags if "1 versement de plateforme (Etsy)" in f])


def bills(activity, *invoices, answer=None, credits=(), urssaf=None):
    """[[(label, amount, category), ...], ...] -> one invoice a month, paid with its number, and its credit note when the amounts are negative."""
    me, docs, lines = Issuer(NAME, activity, ""), [], [("2026-01-02", "FRAIS TENUE DE COMPTE", -3.0), ("2026-12-30", "FRAIS TENUE DE COMPTE", -3.0), *credits]
    for k, ls in enumerate(invoices, 1):
        total = sum(a for _, a, _ in ls)
        docs.append(Document(f"{k}.pdf", "credit_note" if total < 0 else "invoice", me, invoice=Invoice(f"F-{k}", f"2026-{k:02d}-05", "Agence Lumen", [InvoiceLine(*l) for l in ls], total, 0.0, total, total < 0)))
        lines.append((f"2026-{k:02d}-20", f"VIR SEPA AGENCE LUMEN F-{k}" if total > 0 else f"VIR SEPA EMIS AGENCE LUMEN REMBOURSEMENT F-{k}", total))
    docs.append(Document("releve.pdf", "bank_statement", Issuer(NAME, "", ""), bank=BankStatement(2026, [BankLine(*l) for l in sorted(lines)])))
    if urssaf:
        docs.append(Document("urssaf.pdf", "urssaf_recap", Issuer(NAME, "", ""), urssaf=UrssafRecap(2026, False, [UrssafQuarter(*q) for q in urssaf])))
    return rules.compute(docs, 2026, vl=False, activity=answer or (None if invoices else activity))


class GoodsAndLabour(Base):
    """Each category keeps its own turnover (BOI-BIC-DECLA-10-10-20, § 70 and 90): the goods billed on their own lines, and the work."""
    KO, KP, HQ = "BIC_VENTES", "BIC_SERVICES", "BNC"

    def told(self, sentences, *words):
        self.assertEqual(len([s for s in sentences if all(w in s for w in words)]), 1, (words, sentences))

    def test_the_header_names_one_nature_and_the_lines_two(self):
        for activity, work, goods, boxes in (
                ("Création et entretien de jardins", [("Taille des haies", 900.0, self.KP)], [("Lauriers x20", 100.0, self.KO)], {"5KP": 900.0, "5KO": 100.0}),
                ("Artisan plombier : pose et entretien", [("Pose", 500.0, self.KP)], [("Chaudière", 2000.0, self.KO)], {"5KP": 500.0, "5KO": 2000.0}),
                ("Dépannage informatique", [("Dépannage", 800.0, self.KP)], [("Disque dur 1 To", 200.0, self.KO)], {"5KP": 800.0, "5KO": 200.0}),
                ("Graphiste (BNC)", [("Logo", 700.0, self.HQ)], [("500 affiches imprimées", 300.0, self.KO)], {"5HQ": 700.0, "5KO": 300.0}),
                ("Graphiste (BNC)", [("Logo", 700.0, self.KP)], [("500 affiches imprimées", 300.0, self.KO)], {"5HQ": 700.0, "5KO": 300.0}),
                ("Vente de bijoux", [("Atelier bague", 600.0, self.KP)], [("Bague en argent", 400.0, self.KO)], {"5KP": 600.0, "5KO": 400.0}),
                ("Vente de cycles", [("Révision", 250.0, self.KP)], [("Vélo d'occasion", 750.0, "UNKNOWN")], {"5KP": 250.0, "5KO": 750.0})):
            for docs in ([work, goods], [work + goods], [goods + work]):
                with self.subTest(activity=activity, docs=docs):
                    res = bills(activity, *docs)
                    self.assertEqual(res.boxes, boxes)
                    small, other = sorted(boxes, key=lambda b: (b == "5KO") == ("Vente" in activity))
                    self.told(res.flags, "à vérifier", f"{boxes[small]:.2f}".replace(".", ",") if boxes[small] < 1000 else "2 000,00", small, other)

    def test_what_is_given_back_and_a_discount_follow_their_line(self):
        res = bills("Photographe - reportages et vente de tirages encadrés", [("Reportage", 780.0, self.KP)], [("Mariage, acompte", 450.0, self.KP)], [("Tirages encadrés", 725.0, self.KO)], [("Avoir, mariage annulé", -450.0, self.KP)],
                    [("Reportage des salons", 600.0, self.KP), ("Tirages encadrés", 720.0, self.KO), ("Remise", -20.0, "UNKNOWN")])
        self.assertEqual(res.boxes, {"5KP": 1380.0, "5KO": 1425.0})
        res = bills("Entretien de jardins (BIC)", [("Taille", 900.0, self.KP), ("Remise fidélité", -50.0, "UNKNOWN")], [("Rosiers", 200.0, self.KO), ("Frais de livraison", 15.0, self.KP)])
        self.assertEqual(res.boxes, {"5KP": 850.0, "5KO": 215.0})

    def test_a_small_share_and_accessories_stay_with_the_work(self):
        for goods in ([("Terreau", 40.0, self.KO)], [("Petites fournitures", 90.0, self.KO)], [("Consommables", 90.0, self.KO)], [("Petit matériel", 90.0, self.KO)], [("Fournitures diverses", 90.0, self.KO)], [("Visserie et joints", 90.0, self.KO)], [("Petit outillage", 90.0, self.KO)], [("Frais de livraison", 90.0, self.KO)], [("Transport", 90.0, self.KO)]):
            res = bills("Entretien de jardins (BIC)", [("Taille des haies", 900.0, self.KP), *goods])
            self.assertEqual(list(res.boxes), ["5KP"], goods)
        self.assertEqual(bills("Vente de bijoux", [("Bagues", 990.0, self.KO)], [("Gravure", 30.0, self.KP)]).boxes, {"5KO": 1020.0})
        # beside goods of its own kind it stays with them; alone on its invoice, with the work
        work, boiler = ("Pose", 500.0, self.KP), ("Chaudière", 2000.0, self.KO)
        self.assertEqual(bills("Artisan plombier : pose et entretien", [work, boiler, ("Petites fournitures", 40.0, self.KO)]).boxes, {"5KP": 500.0, "5KO": 2040.0})
        self.assertEqual(bills("Artisan plombier : pose et entretien", [work, boiler], [("Petites fournitures", 40.0, self.KO)]).boxes, {"5KP": 540.0, "5KO": 2000.0})
        for goods in ("Fournitures", "Petit matériel de dessin", "Petits matériels pour enfants", "Matériel", "Fournitures scolaires"):      # sold, for all we know
            self.assertEqual(bills("Entretien de jardins (BIC)", [("Taille des haies", 900.0, self.KP), (goods, 90.0, self.KO)]).boxes, {"5KP": 900.0, "5KO": 90.0}, goods)

    def test_the_work_that_is_billed_with_the_delivery(self):
        for label in ("Livraison et mise en place", "Livraison, pose", "Livraison + montage", "Transport et installation", "Livraison et mise en service", "Déplacement et main-d'œuvre", "Frais de livraison et d'installation"):
            with self.subTest(label):
                res = bills("Fleurs séchées - compositions et décors de mariage", [("Arche et décor de table", 1120.0, self.KO), (label, 280.0, self.KP)], [("Couronnes", 600.0, self.KO)])
                self.assertEqual(res.boxes, {"5KO": 1720.0, "5KP": 280.0})
        for label in ("Livraison", "Livraison et emballage", "Livraison à domicile", "Frais de port et d'emballage", "Livraison sur le lieu de pose", "Livraison sans montage"):
            with self.subTest(label):
                res = bills("Fleurs séchées - compositions et décors de mariage", [("Arche et décor de table", 1120.0, self.KO), (label, 280.0, self.KP)], [("Couronnes", 600.0, self.KO)])
                self.assertEqual(res.boxes, {"5KO": 2000.0})

    def test_a_header_that_every_line_contradicts_is_believed(self):
        """One nature on the lines and another in the header is a doubt about the reading, not two activities."""
        res = bills("Vente de bijoux", [("Bague", 300.0, self.KP)], [("Collier", 200.0, self.KP)])
        self.assertEqual(res.boxes, {"5KO": 500.0})
        self.told(res.flags, "500,00", "5KP", "5KO", "à vérifier")

    def test_a_trade_that_does_both_is_not_asked(self):
        """The header names a trade, not a category: nothing is moved, and an electrician or a florist does both."""
        for activity in ("Artisan jardinier", "Électricité générale", "Fleuriste"):
            res = bills(activity, [("Pose", 600.0, self.KP)], [("Fourniture", 400.0, self.KO)])
            self.assertEqual(res.boxes, {"5KP": 600.0, "5KO": 400.0})
            self.told(res.info, activity, "5KO", "5KP")
            self.assertFalse([f for f in res.flags if "5KO" in f], res.flags)

    def test_who_says_both_is_not_asked(self):
        work, goods = [("Révision", 600.0, self.KP)], [("Casque", 400.0, self.KO)]
        for activity, answer in (("Vente et réparation de vélos", None), ("Réparation de vélos", "Ventes + prestations de services (activité mixte)")):
            res = bills(activity, work, goods, answer=answer)
            self.assertEqual(res.boxes, {"5KP": 600.0, "5KO": 400.0})
            self.told(res.info, "400,00", "5KO", "5KP")
            self.assertFalse([f for f in res.flags if "5KO" in f], res.flags)
        for activity, label in (("Sophrologue, vente de livres", "Séance"), ("Ostéopathe - vente d'huiles", "Séance"), ("Vente de livres et sophrologie", "Séance"), ("Graphiste, vente d'affiches", "Logo")):
            res = bills(activity, [(label, 600.0, self.HQ)], [("Livre", 400.0, self.KO)])
            self.assertEqual(res.boxes, {"5HQ": 600.0, "5KO": 400.0})
            self.told(res.info, "se lit comme", "5KO", "5HQ")
            self.assertFalse([f for f in res.flags if "5KO" in f], res.flags)
        for activity in ("Vente de livres", "Sophrologue", "Conseil en vente"):      # one nature is written, the other one is only read
            self.told(bills(activity, [("Séance", 600.0, self.HQ)], [("Livre", 400.0, self.KO)]).flags, "5KO", "5HQ", "à vérifier")

    def test_the_answer_and_the_declarations_win(self):
        work, goods = [("Pose", 600.0, self.KP)], [("Chaudière", 400.0, self.KO)]
        res = bills("Artisan plombier", work, goods, answer="Prestations de services (BIC prestations)")
        self.assertEqual(res.boxes, {"5KP": 1000.0})
        self.told(res.flags, "400,00", "5KO", "à vérifier")
        res = bills("Artisan plombier", work, goods, urssaf=[("T1", "BIC_SERVICES", 1000.0)])          # one category declared for both: the lines have their boxes, and it is asked (test_rules_unsaid)
        self.assertEqual(res.boxes, {"5KP": 600.0, "5KO": 400.0})
        self.told(res.flags, "1 000,00 €", "400,00", "5KO", "corriger", "à vérifier")
        self.assertEqual(bills("Artisan plombier", work, goods, urssaf=[("T1", "BIC_SERVICES", 700.0), ("T1", "BIC_VENTES", 300.0)]).boxes, {"5KP": 600.0, "5KO": 400.0})

    def test_who_only_carries_or_cleans_is_not_asked(self):
        """Services that are BIC for everybody and sell nothing. The sentence is among the information."""
        for activity in ("Chauffeur VTC", "Transport de personnes - VTC", "Taxi", "Coursier à vélo", "Livraison de repas à vélo", "Livreur indépendant", "Déménagement et transport de marchandises", "Ménage et repassage à domicile - services à la personne", "Nettoyage de bureaux", "Toilettage canin et félin", "Transport de personnes et de marchandises",
                         "Conducteur de taxi", "Conductrice VTC", "Ambulancier", "Transport en ambulance", "Lavage de vitres", "Laveur de carreaux"):
            for res in (bills(activity, credits=[("2026-03-12", "VIR SEPA MME VERVEINE ALIX", 60.0)]), bills(activity, [("Mars", 60.0, "UNKNOWN")]), bills(activity, [("Mars", 40.0, self.KP), ("Suite", 20.0, "UNKNOWN")])):
                with self.subTest(activity):
                    self.assertEqual((res.boxes, res.activity_source), ({"5KP": 60.0}, "documents"))
                    self.told(res.info, activity, "5KP", "espace Urssaf")
                    self.assertFalse([f for f in res.flags if "Activité" in f], res.flags)

    def test_who_may_be_two_things_is_asked(self):
        credit = [("2026-03-12", "VIR SEPA MME VERVEINE ALIX", 60.0)]
        for activity in ("Coiffeuse à domicile", "Photographe", "Fleuriste", "Livraison de paniers de légumes", "Traiteur, livraison de repas", "Nettoyage et vitrerie", "Transport et négoce de bois", "Transport, traduction", "Conseil en transport", "Formation de chauffeurs", "Traduction, transport", "Couture", "Taxidermiste", "Conducteur de travaux", "Peintre en bâtiment", "Conciergerie", "Logiciels de transport"):
            with self.subTest(activity):
                self.told(bills(activity, credits=credit).flags, activity, "ne tranchent pas", "à vérifier")
        self.told(bills("Nettoyage de bureaux", [("Mission", 300.0, self.HQ)]).flags, "ne tranchent pas", "à vérifier")
        self.assertEqual(bills("Toilettage canin", [("Toilettage", 300.0, self.KP)], [("Croquettes", 200.0, self.KO)]).boxes, {"5KP": 300.0, "5KO": 200.0})

    def test_the_word_craftsman_settles_a_trade_of_both_kinds(self):
        for activity, asked in (("Photographe - reportages de mariage (artisan)", False), ("Artisan photographe", False), ("Photographe - reportages de mariage", True), ("Photographe d'artisanat", True)):
            res = bills(activity, [("Reportage", 300.0, self.KP)])
            self.assertEqual((res.boxes, any("ne tranchent pas" in f for f in res.flags)), ({"5KP": 300.0}, asked), activity)

    def test_the_name_of_a_category_is_an_answer(self):
        for answer, box in ((self.KO, "5KO"), (self.KP, "5KP"), (self.HQ, "5HQ"), ("bic_ventes", "5KO")):
            res = bills("", [("Travail", 500.0, "UNKNOWN")], answer=answer)
            self.assertEqual((res.boxes, res.activity_source), ({box: 500.0}, "user"), answer)
            self.assertFalse([f for f in res.flags if "Activité" in f], res.flags)

    def test_liberal_or_commercial_services_are_another_question(self):
        self.assertEqual(bills("Graphiste (BNC)", [("Logo", 500.0, self.HQ)], [("Site", 500.0, self.KP)]).boxes, {"5HQ": 1000.0})

    def test_a_payout_of_a_market_place_is_a_sale_of_goods(self):
        """In an activity that sells and serves. A payment service says nothing of what was sold, and who only serves keeps one box."""
        work, goods = [("Révision", 600.0, self.KP)], [("Vélo d'occasion", 400.0, self.KO)]
        for label in ("VIR MANGOPAY LEBONCOIN 88120", "VIR SEPA VINTED PRO 5227957", "VIR EBAY SARL P 0912", "VIR SEPA ETSY IRELAND UC PAYOUT", "VIR AMAZON PAYMENTS EUROPE", "VIR RAKUTEN FRANCE", "VIR MOMOX SE 4410", "VIR BACK MARKET PAYOUT"):
            for activity in ("Réparation et vente de cycles d'occasion", "Artisan réparateur de cycles", "Atelier vélo"):
                with self.subTest(label, activity=activity):
                    self.assertEqual(bills(activity, work, goods, credits=[("2026-06-15", label, 310.0)]).boxes, {"5KP": 600.0, "5KO": 710.0})
        for label in ("VIR STRIPE PAYOUT", "VIR SEPA SUMUP PAYMENTS PID88", "VIR PLANITY"):
            self.assertEqual(bills("Réparation et vente de cycles d'occasion", work, goods, credits=[("2026-06-15", label, 310.0)]).boxes, {"5KP": 910.0, "5KO": 400.0})
        self.assertEqual(bills("Graphiste (BNC)", [("Logo", 500.0, self.HQ)], credits=[("2026-06-15", "VIR SEPA ETSY IRELAND UC PAYOUT", 310.0)]).boxes, {"5HQ": 810.0})


if __name__ == "__main__":
    unittest.main()
