"""What institutions, firms and the user's own accounts send, both ways: the State pays the invoice of a painter and gives back a tax, an insurer pays a garage and an accident.
Each wording comes with its neighbours, and with the ones of other trades that must still count. Seam: rules.compute. All names are invented."""
import unittest
from pipeline import rules
from pipeline.test_rules_credits import statement
from pipeline.test_rules_defaut import Base, FAMILIES, LESSONS, monthly, year
from pipeline.test_rules_papers import PLUMBER as JOINER, bank, bought, work

WORK = [("2026-01-09", "VIR MME DELORME ODILE SEANCE JANVIER", 60.0), ("2026-05-22", "VIR INST AICHA DORVAL", 80.0), ("2026-08-17", "VIR CABINET LORMEL", 310.0)]      # 450 €
UNKNOWN = "Activité libérale (BNC)"              # what the page writes when the person only chose the kind of their activity


def trade(activity, category="BIC_SERVICES", label=None):
    return dict(clients=FAMILIES, label=label or activity, category=category, activity=activity)


WRITER, PAINTER, NURSE = {}, trade("Peinture en bâtiment"), trade("Infirmière libérale", "BNC", "Soins à domicile")
GARAGE, PLUMBER, TRAINER = trade("Réparation automobile"), trade("Plomberie, chauffage"), trade("Formation professionnelle pour adultes", "BNC", "Formation Excel")
CLEANER, COACH, DESIGNER = trade("Ménage à domicile"), trade("Coaching sportif", "BNC"), trade("Graphisme", "BNC", "Affiche")
HOST = trade("Location de gîte meublé", "BIC_SERVICES", "Nuitées au gîte")


class Bodies(Base):
    def result(self, label, amount, kw, day="2026-06-15"):
        """`kw`: a trade, next to its six paid invoices; None: no invoice, and nothing says the trade."""
        credits = [(day, label, amount)] if isinstance(label, str) else label
        return (statement(*WORK, *credits, activity=UNKNOWN), 450.0) if kw is None else (year(*credits, **kw), 3000.0)

    def counts(self, labels, *trades, amount=300.0):
        for label in labels:
            for kw in trades:
                with self.subTest(label, trade=(kw or {}).get("activity", "?" if kw is None else "rédaction")):
                    res, base = self.result(label, amount, kw)
                    self.total(res, base + amount)

    def out(self, labels, *trades, amount=300.0, asked=False, said=""):
        """Not in the box, and said: as an information, or `asked`, or either (None)."""
        for label in labels:
            for kw in trades:
                with self.subTest(label, trade=(kw or {}).get("activity", "?" if kw is None else "rédaction")):
                    res, base = self.result(label, amount, kw)
                    self.total(res, base)
                    told = [f for f in ([] if asked is False else res.flags) + ([] if asked else res.info + [f"{a['label']} {a['why']}" for a in res.aside]) if label in f]
                    self.assertTrue(told, (label, res.flags, res.info))
                    self.assertIn(said, " ".join(told))
                    self.assertEqual(asked, asked if asked is None else bool([f for f in res.flags if label in f]), res.flags)


class MoreThanTheRestOfTheYear(Bodies):
    """The price of a house, a share or a boat, in a year of 3 000 €: nothing in the wording says work, and it is worth more than all the rest."""
    TRANSLATOR, GENEALOGIST, AGENT = trade("Traductrice assermentée", "BNC", "Traduction d'actes"), trade("Généalogiste", "BNC", "Recherches"), trade("Agent commercial en immobilier", "BNC", "Commission")
    FINDER, SURVEYOR, CLERK, PROOFS = trade("Apporteur d'affaires", "BIC_SERVICES", "Commission"), trade("Géomètre", "BNC", "Bornage"), trade("Formalités d'entreprise", "BIC_SERVICES", "Dossier"), trade("Correctrice", "BNC", "Relecture")
    A_HOUSE = ("VIR SEPA RECU OFFICE NOTARIAL PLACE DARCY VENTE MONTCHARMONT/ADELINE SOLDE PRIX", "VIR SCP LEMAIRE ET GOBERT NOTAIRES VENTE EXEMPLAIRE/ROCHAS", "VIR ETUDE DE ME CARLIN VENTE",
               "VIR ME CARLIN NOTAIRE COMPROMIS ROCHAS", "VIR NOTAIRES CONSEILS SOLDE PRIX IMMEUBLE", "VIR OFF NOT GOBERT CPTE VENDEUR SOLDE", "VIR SELARL NOTAIRES DU PORT APPARTEMENT", "VIR SCP GOBERT NOTAIRES PARCELLE AB 114")
    A_NOTARY = ("VIR SCP LEMAIRE NOTAIRES", "VIR SEPA MAITRE HELENE CARLIN NOTAIR", "VIR ETUDE GOBERT NOTAIRES", "VIR SAS ETUDE NOTARIALE RIVE GAUCHE", "VIR SEPA SCP CARLIN DUPUY NOTAIRES ASSO", "VIR CARPA DIJON")

    def test_a_notary_pays_the_price_of_a_house(self):
        for amount in (3000.0, 68412.55, 250000.0):
            self.out(self.A_HOUSE + self.A_NOTARY, TRAINER, PAINTER, WRITER, None, amount=amount, asked=True)
        self.out(self.A_HOUSE, TRAINER, CLEANER, amount=850.0, asked=True)
        self.out(self.A_HOUSE[:1] + self.A_HOUSE[2:4], None, amount=850.0, asked=True)

    def test_a_notary_pays_for_work(self):
        """A notary has the offices cleaned and the acts translated; who sells houses or looks for heirs is paid by them."""
        self.counts(self.A_NOTARY, TRAINER, CLEANER, None, amount=160.0)
        self.counts(self.A_NOTARY[:4] + self.A_HOUSE[:1] + self.A_HOUSE[2:5], self.TRANSLATOR, self.GENEALOGIST, self.AGENT, self.FINDER, self.SURVEYOR, self.CLERK, amount=1450.0)
        self.counts(("VIR OFFICE NOTARIAL DU LAC RELECTURE", "VIR SCP GOBERT NOTAIRES RELECTURE ACTES"), self.PROOFS, amount=4200.0)
        self.counts(("VIR SCP GOBERT NOTAIRES MENAGE BUREAUX",), CLEANER, amount=4200.0)

    def test_nothing_says_work(self):
        self.out(("VIR SARL MORVAN RACHAT PARTS", "VIR SAS LE PETIT PORT CESSION DROIT AU BAIL", "VIR SELARL HAMEL AVOCAT SOLDE DIVORCE", "VIR SAS WEBUYCARS FRANCE", "VIR SARL NAUTIC OUEST REPRISE BATEAU",
                  "VIR SEPA NEXITY FONCIER ACHAT TERRAIN LOT 4", "VIR FORTUNEO CLOTURE CAT", "VIR ONIAM REGLEMENT"), TRAINER, WRITER, COACH, amount=15000.0, asked=None)

    def test_a_big_order_that_says_what_it_is(self):
        self.counts(("VIR SARL MORVAN FORMATION EXCEL", "VIR SAS LE PETIT PORT FACTURE 2026-31"), TRAINER, amount=9000.0)
        self.counts(("VIR SARL MORVAN PEINTURE FACADE", "VIR SCI BELLEVUE RAVALEMENT", "VIR SARL MORVAN TRAVAUX VILLA"), PAINTER, PLUMBER, amount=9000.0)
        self.counts(("VIR SEPA RECU /DE DRFIP GRAND EST /MOTIF CNE VALCOURT PEINTURE SALLE DES FETES /REF 004418", "VIR SEPA GAEC DE LA HAIE BLANCHE DALLE BETON HANGAR", "VIR SEPA CABINET ALTIMA PARTNERS SOUS TRAITANCE MAI"), None, amount=5200.0)
        self.total(statement(*WORK, ("2026-06-15", "VIR SEPA MME CHARLES EVELYNE ACHAT TWINGO 2012", 4200.0), activity="Achat-revente de marchandises (BIC)"), 4650.0)
        self.counts(("VIR SEPA CABINET ALTIMA PARTNERS SOUS TRAITANCE MAI",), TRAINER, WRITER, amount=5200.0)
        self.counts(("VIR SARL MORVAN",), TRAINER, PAINTER, None, amount=440.0)

    def test_land(self):
        self.out(("VIR INST M ROYER PAUL ACHAT TERRAIN", "VIR SEPA NEXITY FONCIER ACHAT TERRAIN LOT 4", "VIR COMMUNE DE VALCOURT ACQUISITION PARCELLE"), TRAINER, WRITER, COACH, amount=900.0, asked=None)
        self.counts(("VIR SARL ROYER LOCATION TERRAIN",), COACH, amount=200.0)

    def test_an_insurer_gives_care_back(self):
        self.out(("VIR SEPA RECU SWISSLIFE PREVOYANCE SANTE", "VIR APRIL SANTE PREVOYANCE", "VIR AXA FRANCE IARD SANTE", "VIR GENERALI SANTE"), TRAINER, PAINTER, WRITER, amount=112.80)
        self.counts(("VIR SEPA RECU SWISSLIFE PREVOYANCE SANTE", "VIR SWISSLIFE", "VIR AXA FRANCE IARD SANTE"), NURSE, trade("Courtier en assurances", "BIC_SERVICES", "Commission"), amount=112.80)
        self.counts(("VIR AXA SANTE FORMATION EXCEL",), TRAINER, amount=112.80)


class Grants(Bodies):
    """« les subventions reçues constituent des recettes professionnelles imposables au titre de l'année de leur encaissement » (BOI-BNC-BASE-20-20, § 110): the liberal trades.
    For the others, BOI-BIC-DECLA-10-10-20, § 1, only keeps them out of the turnover that is compared with the limits: Impia leaves them apart and asks."""
    PAID = ("VIR PAIERIE REGIONALE OCCITANIE AIDE CREATION DOSSIER 26-0774", "VIR DRAC OCCITANIE SUBVENTION", "VIR REGION BRETAGNE SUBVENTION PROJET", "VIR AGEFIPH AIDE A LA CREATION", "VIR VILLE DE VALCOURT AIDE A L INSTALLATION",
            "VIR SEPA CMA BRETAGNE SUBV 2026")
    APART = ("VIR FRANCE TRAVAIL ARCE", "VIR FRANCE TRAVAIL AIDE CREATION", "VIR REGION OCCITANIE AIDE PERMIS", "VIR METROPOLE DU PORT AIDE VELO", "VIR DEPARTEMENT DU LOT AIDE LOGEMENT", "VIR REGION BRETAGNE SUBVENTION APPRENTISSAGE EMBAUCHE",
             "VIR BPIFRANCE AVANCE REMBOURSABLE PROJET", "VIR REGION SUD SUBVENTION RENOVATION ENERGETIQUE")

    def test_a_liberal_trade_counts_a_grant_and_asks(self):
        for amount in (800.0, 4000.0):
            self.counts(self.PAID, TRAINER, WRITER, DESIGNER, amount=amount)
        for label in self.PAID:
            res = year(("2026-06-15", label, 2000.0), **TRAINER)
            self.assertTrue([f for f in res.flags if label in f and "§ 110" in f and "remplace un revenu" in f and "à vérifier" in f], res.flags)
            self.assertEqual(1, sum(label in f for f in res.flags), res.flags)

    def test_a_grant_that_was_not_declared(self):
        for quarters, corrected in (([("T1", 1500.0), ("T2", 1500.0)], True), ([("T1", 1500.0), ("T2", 3500.0)], False)):
            res = year(("2026-05-17", "VIR REGION BRETAGNE SUBVENTION PROJET", 2000.0), urssaf=quarters)
            self.total(res, 5000.0)
            self.assertEqual(corrected, any("sont à corriger" in f and "SUBVENTION PROJET" in f for f in res.flags), res.flags)

    def test_a_craft_or_a_shop_is_asked(self):
        self.out(self.PAID[1:3], PAINTER, PLUMBER, None, trade("Vente de bijoux", "BIC_VENTES", "Collier"), amount=1500.0, asked=True)
        self.out(self.PAID, PAINTER, amount=1500.0, asked=None)

    FOR_A_TRADE = ("VIR REGION CENTRE VAL DE LOIRE AIDE METIERS D ART", "VIR CMA BRETAGNE PRIME ARTISANS", "VIR CONSEIL DEPARTEMENTAL 35 SOUTIEN AUX ARTISANS D ART", "VIR VILLE DE VALCOURT BOURSE DES CREATEURS",
                   "VIR DRAC NORMANDIE AIDE CERAMISTES", "VIR BPIFRANCE CONCOURS METIERS D ART", "VIR ETAT DISPOSITIF ARTISANAT D ART", "VIR CHAMBRE DE METIERS 45 AIDE AUX BIJOUTIERS")
    JEWELLER, POTTER = trade("Création de bijoux artisanaux", "BIC_VENTES", "Bague argent"), trade("Céramiste, bijoutiers et métiers d'art", "BIC_VENTES", "Bol en grès")

    def test_the_trade_is_in_the_name_of_the_aid(self):
        self.out(self.FOR_A_TRADE, self.JEWELLER, self.POTTER, PAINTER, amount=1500.0, asked=True)
        self.counts(self.FOR_A_TRADE, DESIGNER, WRITER, amount=1500.0)

    def test_a_town_buys_from_the_craftsman(self):
        self.counts(("VIR MAIRIE DE VALCOURT 12 BAGUES METIERS D ART", "VIR COMMUNE DE VALCOURT COMMANDE BIJOUX CONCOURS ARTISANS", "VIR MAIRIE DE VALCOURT BIJOUX", "VIR REGION BRETAGNE FACTURE 26-04 SALON METIERS D ART",
                     "VIR VILLE DE VALCOURT 40 MEDAILLES CONCOURS COMMERCANTS"), self.JEWELLER, self.POTTER, amount=1500.0)
        self.counts(("VIR DEPARTEMENT DU LOT AIDE A DOMICILE MME ROUX",), trade("Aide à domicile"), amount=640.0)
        self.counts(("VIR MAIRIE DE VALCOURT SOUTIEN SCOLAIRE", "VIR DEPARTEMENT 45 SOUTIEN COLLEGIENS"), trade("Soutien scolaire", "BNC", "Cours"), amount=640.0)
        self.counts(("VIR MAIRIE DE VALCOURT AIDE JARDINAGE MARS",), trade("Jardinage"), amount=640.0)
        self.counts(("VIR VILLE DE VALCOURT SOUTIEN INFORMATIQUE",), trade("Dépannage informatique"), amount=640.0)
        self.counts(("VIR MAIRIE DE VALCOURT ATELIER BOURSE AUX JOUETS ARTISANS",), self.JEWELLER, amount=300.0)

    def test_what_replaces_a_wage_or_helps_a_household(self):
        for label in self.APART:
            for kw in (TRAINER, WRITER, PAINTER):
                with self.subTest(label):
                    self.total(year(("2026-06-15", label, 1500.0), **kw), 3000.0)


class TheStatePaysItsInvoices(Bodies):
    """The public treasury pays for the towns, the schools and the courts, and gives back the taxes: the wording tells which."""
    def test_a_town_a_school_or_a_court_is_named(self):
        self.counts(("DRFIP NOUVELLE AQUITAINE FRAIS DE JUSTICE CHORUS 2207714", "VIR SEPA RECU /DE DDFIP DU LOIRET /MOTIF CNE BEAUVAL RAVALEMENT ECOLE /REF 00771", "DRFIP BRETAGNE UNIV RENNES FACT 2026-31",
                     "VIR DGFIP LYCEE DES METIERS MANDAT 4471", "VIR DRFIP PACA MAIRIE DE VALCOURT BORDEREAU 77 MANDAT 12", "DDFIP 29 COLLEGE DU PORT INTERVENTION MARS"), WRITER, PAINTER, None)

    def test_what_the_state_pays_to_a_person(self):
        self.out(("VIR DRFIP BRETAGNE REMBOURSEMENT IMPOT REVENU", "DDFIP DU LOIRET DEGREVEMENT CFE", "VIR DDFIP DU LOIRET REMB TVA"), WRITER, PAINTER, None)
        for label in ("VIR SIE DE VALCOURT REMB CREDIT TVA", "VIR DRFIP OCCITANIE EXCEDENT DE VERSEMENT", "VIR DRFIP OCCITANIE", "VIR DRFIP PACA COLLEGE DU PORT PAIE 03/2026", "VIR DDFIP DU LOIRET UNIV DU PORT VACATIONS PAYE MARS"):
            for kw in (WRITER, PAINTER, None):
                res, base = self.result(label, 300.0, kw)
                self.total(res, base)


    def test_a_wage_of_the_state_comes_every_month(self):
        """A teacher or an agent of a town: nothing says so but the months, and 12 wages are not 12 invoices. A mandate pays a supplier, every month too."""
        for label in ("VIR DRFIP PACA ACADEMIE DE VALCOURT", "VIR DDFIP DU LOIRET MAIRIE DE VALCOURT", "VIR DRFIP PACA UNIV DU PORT VACATIONS"):
            for kw in (WRITER, None):
                with self.subTest(label, trade=kw):
                    res, base = self.result(monthly(label, 1700.0), 0, kw)
                    self.total(res, base)
                    self.assertTrue([f for f in res.flags if label in f and "à vérifier" in f], res.flags)
        res, base = self.result([(f"2026-{m:02d}-12", f"VIR DDFIP DU LOIRET MAIRIE DE VALCOURT MANDAT {m}18", 900.0) for m in range(1, 7)], 0, PAINTER)
        self.total(res, base + 5400.0)


class ABodyWhoseNameSharesAWordWithTheTrade(Bodies):
    def test_it_stays_a_body(self):
        """« CONGES SPECTACLES » pays holidays to an actor, whose trade says « spectacle »."""
        self.out(("VIR AUDIENS CONGES SPECTACLES 2025/2026",), trade("Comédien voix off, ateliers de théâtre", label="Atelier"), WRITER, None, amount=612.09, asked=None)
        self.counts(("VIR SARL SPECTACLES DU PHARE",), trade("Comédien voix off, ateliers de théâtre", label="Atelier"), amount=612.09)


    def test_what_friends_collected(self):
        """For somebody's present: private, whatever the trade; unless it pays an invoice."""
        self.out(("Virement de Collecte Commune Les Copains - cadeau Ferdinand", "VIR LEETCHI CADEAU FERDINAND"), WRITER, None, trade("Potière, vente de pièces en grès", "BIC_VENTES", "Bols en grès"), amount=65.0, asked=None)
        self.counts(("VIR LEETCHI FACTURE 2026-04 BOLS GRES", "VIR LEETCHI CADEAU FACTURE 2026-04"), trade("Potière, vente de pièces en grès", "BIC_VENTES", "Bols en grès"), amount=65.0)


class HealthInsurance(Bodies):
    """It pays the acts of a nurse, and gives anybody back their own care."""
    ACTS = ("VIR CPAM DU LOT TIERS PAYANT 2611180", "VIR CPAM DES VOSGES ACTES INF LOT 31", "VIR SEPA RECU /DE CPAM DU LOT /MOTIF TP FACT 000412-000420 /REF NOEMIE", "VIR SEPA CPAM DU LOT 114 PRESTATIONS PS 771200",
            "VIR MSA GRAND SUD TP SOINS", "VIR CPAM DU LOT IND KM ET SOINS LOT 0088", "VIR MGEN TIERS PAYANT AMC 0931")

    def test_the_acts_of_a_professional(self):
        self.counts(self.ACTS, NURSE, None)

    def test_the_lot_is_a_department(self):
        for label in ("VIR SEPA CPAM DU LOT", "VIR CPAM LOT ET GARONNE"):
            res, base = self.result(label, 640.0, None)
            self.total(res, base)

    def test_the_same_words_pay_no_other_trade(self):
        for label in self.ACTS[:1] + self.ACTS[3:4]:
            self.total(self.result(label, 46.8, WRITER)[0], 3000.0)

    def test_care_given_back(self):
        for label in ("VIR CPAM DU LOT REMB SOINS", "VIR SEPA CPAM DU LOT REMBOURSEMENT SOINS 12/03", "VIR CPAM DU LOT INDEMNITES JOURNALIERES"):
            for kw in (NURSE, WRITER, None):
                res, base = self.result(label, 46.8, kw)
                self.total(res, base)


    def test_a_mutual_insurance_that_only_gives_its_name(self):
        """Small sums from the insurance of the user: said as an information. A nurse, a round price, a large year or an unknown trade: counted, and asked."""
        few = lambda label, amount, n=4: [(f"2026-0{m}-1{m}", label, amount + m) for m in range(1, n + 1)]
        for label in ("VIR SEPA HARMONIE MUTUELLE", "VIR SEPA MGEN", "VIR MUTUELLE DU PHARE", "VIR SEPA AESIO"):
            for kw in (WRITER, PAINTER):
                with self.subTest(label, trade=kw):
                    res, base = self.result(few(label, 23.4), 0, kw)
                    self.total(res, base)
                    self.assertTrue([i for i in res.info if label in i and "santé" in i], res.info)
            for lines, kw in ((few(label, 23.4), NURSE), (few(label, 23.4), None), (few(label, 180.4), WRITER), ([("2026-03-04", label, 250.0)], WRITER)):
                with self.subTest(label, trade=kw, lines=lines[0]):
                    res, base = self.result(lines, 0, kw)
                    self.total(res, base + sum(a for *_, a in lines))
        self.counts(("VIR MUTUELLE DU PHARE GUIDE SANTE",), WRITER, amount=46.8)


class ThoseWhoPayForWork(Bodies):
    def test_the_urssaf_pays_half_of_a_lesson(self):
        labels = ("VIR URSSAF AVANCE IMMEDIATE CREDIT D IMPOT", "URSSAF AVANCE IMMEDIATE DE CREDIT D'IMPOT 118", "VIR URSSAF AICI 4471200", "VIR URSSAF AICI DEMANDE DE PAIEMENT 88")
        self.counts(labels, CLEANER, COACH, None)
        for label in ("VIR URSSAF REMBOURSEMENT COTISATIONS", "VIR URSSAF AVANCE IMMEDIATE REMBOURSEMENT"):
            self.total(self.result(label, 300.0, CLEANER)[0], 3000.0)

    def test_the_employment_agency_is_a_client_too(self):
        self.counts(("VIR FRANCE TRAVAIL ATELIER CV PRESTATION JUIN", "VIR FRANCE TRAVAIL ANIMATION ATELIERS", "VIR FRANCE TRAVAIL INTERVENTION SALON EMPLOI"), WRITER, trade("Conseil en organisation", "BNC"), None)
        for label in ("VIR FRANCE TRAVAIL ALLOCATION ARE JUIN", "VIR FRANCE TRAVAIL AIDE MOBILITE", "VIR FRANCE TRAVAIL PRESTATIONS"):
            for kw in (WRITER, None):
                res, base = self.result(label, 300.0, kw)
                self.total(res, base)

    def test_a_voucher_is_a_payment_even_when_it_is_called_a_refund(self):
        self.counts(("Virement reçu de SAS PASS CULTURE - Remboursement VIR2026-04 offre collective lycée", "VIR SAS PASS CULTURE REMBOURSEMENT 0426", "VIR ANCV REMBT CHEQUES VACANCES"), trade("Visites guidées et jeux"), None)


class MoneyThatPaysForNoWork(Bodies):
    """Decision 27. Each kind with its neighbours, then with the trade that lives from exactly that."""
    def test_shares_and_crypto_assets(self):
        self.out(("VIR COINHOUSE SAS VENTE BTC", "VIR SEPA COINHOUSE", "VIR BITSTAMP LTD WITHDRAWAL"), WRITER, PAINTER, said="crypto-actifs")
        self.out(("VIR SEPA COURTAGE BOURSIVA VENTE TITRES", "VIR BANQUE DU PORT DIVIDENDES", "VIR BANQUE DU PORT INTERETS", "VIR INTERETS PARTS SOCIALES"), WRITER, PAINTER, said="placement")
        self.counts(("VIR COINHOUSE SAS ARTICLES MARS",), WRITER)
        self.out(("VIR KRAKEN STUDIO",), WRITER, asked=True)          # perhaps another firm
        self.counts(("VIR STUDIO PAVOT INTERETS DE RETARD", "VIR SEPA COURTAGE BOURSIVA REDACTION SITE"), WRITER)

    def test_ones_own_money(self):
        self.out(("WISE EUROPE SA TOP UP OWN ACCOUNT", "VIR COMPENSATION ENTRE COMPTES", "equilibrage comptes", "TRANSFERT INTERNE"), WRITER, None, said="votre propre argent")
        self.counts(("VIR INST AICHA DORVAL EQUILIBRAGE ROUES", "VIR WISE EUROPE SA STUDIO PAVOT"), GARAGE)
        self.counts(("VIR CSE NORDIS JOURNAL INTERNE",), WRITER, None)

    def test_a_fund_pays_back_the_training_of_the_user(self):
        self.out(("VIR FIF PL REMBOURSEMENT FORMATION", "VIR FIFPL DOSSIER 2026 118", "VIR AGEFICE PRISE EN CHARGE FORMATION"), WRITER, NURSE, said="votre propre formation")
        self.out(("VIR FIFPL",), None, asked=True, said="votre propre formation")
        self.counts(("VIR FIFPL STAGE MARS",), TRAINER)

    def test_an_employer(self):
        self.out(("VIR TP CHU DU PORT PAYE AGENT MARS", "VIR SARL NORDIS 13EME MOIS", "VIR SARL NORDIS ICCP CONGES PAYES"), NURSE, WRITER, asked=None, said="")
        self.out(("VIR CSE NORDIS CHEQUES CADEAUX NOEL",), WRITER, PAINTER, said="avantage d'employeur")
        self.counts(("VIR TP CHU DU PORT HONORAIRES MARS",), NURSE)
        self.counts(("VIR CSE NORDIS 12 BONS CADEAUX",), trade("Massage bien-être"))
        self.counts(("VIR CSE NORDIS SPECTACLE NOEL",), trade("Magicien"))

    def test_an_aid(self):
        self.out(("VIR CCAS DE VALCOURT AIDE ENERGIE", "VIR EFFY PRIME ENERGIE DOSSIER 7741209", "VIR CONSEIL DEPARTEMENTAL AIDE RENTREE SCOLAIRE"), WRITER, trade("Naturopathie", "BNC"), said="")
        self.out(("Caisse d'allocations familiales de Valcourt",), WRITER, None, asked=True, said="allocation")
        self.counts(("VIR CCAS DE VALCOURT ATELIER ECRITURE", "VIR EFFY MARTIN"), WRITER)

    def test_a_renovation_grant_is_paid_to_the_builder_too(self):
        labels = ("ANAH MAPRIMERENOV 0023", "VIR HELLIO PRIME CEE")
        self.out(labels, WRITER, COACH, said="prime de rénovation")
        self.counts(labels, trade("Rénovation intérieure"), PLUMBER)

    def test_an_insurer(self):
        self.out(("VIR ASSURANCE DU PORT RESILIATION AUTO PRORATA", "VIR MAIF SINISTRE 2026 118842", "VIR DEGAT DES EAUX MAIF"), WRITER, NURSE, said="assurance")
        self.counts(("VIR MAIF ARTICLE MAGAZINE", "VIR ASSURANCE DU PORT REDACTION SITE"), WRITER)
        self.out(("VIR MAIF SINISTRE 2026 118842",), PLUMBER, asked=True)          # it may be paying the repair

    def test_a_shop_or_a_landlord_gives_back(self):
        self.out(("VIR SEPA EDF CLIENTS PARTICULIERS REGUL", "VIR SEPA BAILLEUR SCI LA TREILLE RESTITUTION DG CABINET", "VIR AGENCE DU PORT RETOUR DG"), WRITER, PAINTER, said="")
        self.out(("VIR FITNESS BOUTIQUE RETOUR CDE HALTERES", "VIR AGENCE DU PORT REGUL CHARGES 2025"), COACH, asked=True, said="remboursement d'un achat")
        self.counts(("VIR EDF RELECTURE GUIDE",), WRITER)

    def test_games_an_estate_and_shared_costs(self):
        self.out(("VIR FDJ GAIN LOTO", "VIR SEPA PMU GAIN"), WRITER, said="gain de jeu")
        self.counts(("VIR COMITE DES FETES LOTO DU 12",), trade("Animation musicale"), None)
        self.out(("VIR SCP GOBERT NOTAIRES SOULTE", "VIR ETUDE GOBERT NOTAIRES HERITAGE", "VIR CABINET NOTAIRES DU PORT DONATION"), WRITER, PAINTER, said="héritage")
        self.counts(("VIR ETUDE GOBERT NOTAIRES RELECTURE ACTE", "VIR HERITAGE CONSEIL SARL"), WRITER)
        self.out(("BLABLACAR VIREMENT", "VIR COMUTO SA COVOITURAGE LYON", "LEETCHI SA - Cagnotte Mariage Lea et Julien"), WRITER, trade("Coiffure à domicile"), None, said="frais partagés")

    def test_the_work_is_named_as_well(self):
        """What the user sells stands next to the word of an institution: somebody pays for it."""
        self.counts(("VIR ASSUREUR DU PORT FLYER ASSURANCE VIE", "VIR SARL NORDIS AFFICHE CRYPTO"), DESIGNER)
        self.counts(("VIR AGENCE DU PORT PHOTOS VENTE APPARTEMENT",), trade("Photographe", "BNC"))
        self.counts(("VIR ETUDE GOBERT NOTAIRES TRADUCTION SUCCESSION",), trade("Traduction", "BNC"))
        for label, kw in (("DEPART RETRAITE", trade("Traiteur")), ("DEMI PENSION", trade("Écurie, cours d'équitation")), ("ASSURANCE EMPRUNTEUR", trade("Apporteur d'affaires")), ("RESTITUTION VEHICULE", trade("Convoyage de véhicules")),
                          ("PARRAINAGE EQUIPE", trade("Agent immobilier indépendant"))):          # the words of a list inside the words of a trade
            self.counts((f"VIR SEPA AICHA DORVAL {label}", f"VIR BANQUE DU PORT {label}"), kw)

    def test_a_deposit_that_is_not_there(self):
        """« Sans caution », « hors caution »: the price alone. A deposit, or a deposit given back, is still none."""
        self.counts(("VIR INST MME PREVOT LAURENCE TENTE SANS CAUTION", "VIR MME PREVOT SEANCE PHOTO HORS CAUTION"), trade("Location de matériel de réception"), None)
        self.out(("VIR INST MME PREVOT LAURENCE CAUTION", "VIR AGENCE DU PORT RETOUR CAUTION"), WRITER, trade("Location de matériel de réception"), said="caution")

    def test_the_health_insurance_pays_batches_of_care(self):
        """« LOT », « NOEMIE », « TIERS PAYANT », « PS » (professionnel de santé): what whoever cares or carries patients is paid. The same payer sends daily allowances, care given back and family benefits to anybody."""
        batches = ("VIR CPAM COTES D ARMOR 226104 LOT 419 A 425", "VIR MSA D ARMORIQUE PS 226104417", "VIR CPAM DU FINISTERE TIERS PAYANT 0412", "VIR CPAM NOEMIE 581422", "VIR HARMONIE MUTUELLE TP 4471")
        carers = [NURSE, None, *(trade(a, "BNC", "Séances") for a in ("Masseur-kinésithérapeute", "Orthophoniste", "Sage-femme libérale", "Pédicure-podologue")), trade("Taxi conventionné", label="Course"), trade("Ambulancier", label="Transport")]
        self.counts(batches, *carers, amount=412.35)
        self.out(batches[:2], trade("Coiffure à domicile"), amount=412.35, asked=None)
        self.out(("VIR CPAM DU FINISTERE IJ DU 02/03 AU 15/03", "VIR CPAM REMB SOINS 260303", "VIR MSA D ARMORIQUE INDEMNITES JOURNALIERES", "VIR MSA PRESTATIONS FAMILIALES", "VIR HARMONIE MUTUELLE REMBOURSEMENT OPTIQUE"), *carers, amount=212.35, asked=None)

    def test_somebody_else_pays_the_invoice_of_a_client(self):
        """A notary or a life insurance that names the client, at the exact price of the invoice: it is paid, to confirm. At another price it is not."""
        for client, label in (("Succession Fernande Poupard", "VIR SEPA SCP GOBERT NOTAIRES SUCC POUPARD F2026-03"), ("M. Olivier Texier", "VIR CNP ASSURANCE VIE TEXIER")):
            for amount, day, counted in ((890.0, "2026-04-03", 890.0), (615.0, "2026-04-03", 0.0), (890.0, "2026-02-03", 0.0)):
                with self.subTest(label, amount=amount, day=day):
                    res = rules.compute([work("2026-03", "2026-02-27", client, 890.0, iss=JOINER), work("2026-01", "2026-01-05", "Mme Lise Tilleul", 210.0, iss=JOINER),
                                         bank(("2026-01-12", "VIR MME TILLEUL LISE", 210.0), (day, label, amount))], 2026, vl=False)
                    self.assertEqual(sum(r.amount_ht for r in res.receipts), 210.0 + counted, res.flags + res.info)

    def test_the_payer_of_the_pile_is_a_client(self):
        """A client of the invoices keeps its credits, whatever its name is."""
        client = dict(clients=("Coinhouse SAS", "Studio Pavot", "Agence Lumen"), label="Articles", category="BNC", activity="Rédaction web")
        res, base = self.result("VIR COINHOUSE SAS", 300.0, client)
        self.total(res, base + 300.0)


class ALettingPlatform(Bodies):
    """Decision 38: what Airbnb pays to a piano teacher goes in other boxes, and the sentence that names them says how much."""
    LABELS = ("VIR SEPA RECU /DE AIRBNB PAYMENTS LUXEMBOURG SA /MOTIF G-X4QZ81TT /REF AIRBNB", "VIR BOOKING.COM BV", "VIR ABRITEL VERSEMENT 118")

    def test_not_in_the_box_of_another_trade(self):
        for label in self.LABELS:
            for kw in (WRITER, PAINTER, None):          # the person of None chose « libérale »: letting is no liberal profession
                with self.subTest(label, trade=kw and kw.get("activity")):
                    res, base = self.result(label, 300.0, kw)
                    self.total(res, base)
                    told = [f for f in res.flags if "Location meublée" in f]
                    self.assertEqual(len(told), 1, res.flags)
                    for word in ("300,00 €", "non compté", "5NJ", "5NK", "5NL", "à vérifier"):
                        self.assertIn(word, told[0])
                    self.assertFalse([f for f in res.flags if label in f and f != told[0]], res.flags)

    def test_several_payouts_are_one_sentence(self):
        res, base = self.result([(f"2026-0{m}-12", "VIR AIRBNB PAYMENTS LUXEMBOURG", 100.0 + m) for m in (2, 3, 4)], 0, WRITER)
        self.total(res, base)
        self.assertEqual(len([f for f in res.flags if "AIRBNB" in f and "3 versements" in f and "309,00 €" in f and "non comptés" in f]), 1, res.flags)

    def test_who_lives_from_it(self):
        for kw in (HOST, trade("Conciergerie de locations saisonnières"), CLEANER, trade("Chambres d'hôtes", "BIC_VENTES"), trade("Guide touristique", "BNC")):
            self.counts(self.LABELS[:2], kw)

    def test_a_client_that_writes_the_name_of_the_platform(self):
        self.counts(("VIR STUDIO PAVOT AIRBNB", "VIR AIRBNB REDACTION ANNONCES"), WRITER)


class GivenBackToABuyer(Base):
    """A site or a shop pays for buyers it does not name; one of them gets their money back by a transfer that says what was sold: the sales fall, and it is asked."""
    JEWELLER, CLOTHES, SOAP = trade("Création de bijoux artisanaux", "BIC_VENTES", "Bague argent"), trade("Vente de vêtements", "BIC_VENTES", "Robe"), trade("Vente de savons artisanaux", "BIC_VENTES", "Savon")
    SITE = (("2026-03-02", "VIR ETSY PAYMENTS IRELAND", 640.0), ("2026-04-02", "VIR ETSY PAYMENTS IRELAND", 410.0))
    SHOP = (("2026-03-02", "VIR BOUTIQUE LILAS VENTES FEVRIER", 640.0), ("2026-04-02", "VIR BOUTIQUE LILAS VENTES MARS", 410.0))

    def lowers(self, label, amount, kw, paid=SITE, *more):
        with self.subTest(label, trade=kw["activity"], paid=paid[0][1], more=more):
            res = year(*paid, *more, ("2026-05-04", label, -68.0), **kw)
            self.total(res, 4050.0 + sum(m[2] for m in more if m[2] > 0 and "BAGUE" in m[1]) - amount)
            self.assertEqual(bool(amount), any("Rendu à un client, déduit" in f and label in f and "à vérifier" in f for f in res.flags), res.flags)

    def test_the_wording_says_what_was_sold(self):
        for label in ("Virement émis Noémie Kaczmarek remboursement bague trop petite", "VIR EMIS LEA MORIN AVOIR COLLIER CASSE", "VIR INST VERS MME PETIT RETOUR BOUCLES D OREILLES", "Virement émis bracelet trop perçu Julie Roux",
                      "VIR EMIS PAUL DURAND ANNULATION COMMANDE BAGUE", "VIR SEPA EMIS M LOPEZ REMB BAGUE PERDUE PAR LA POSTE", "VIR EMIS MLLE LEA NOEL REMB BAGUE"):
            self.lowers(label, 68.0, self.JEWELLER)
        for paid in (self.SITE, self.SHOP):
            for label in ("VIR EMIS ZOE LAMY REMB ROBE TROP GRANDE", "VIR EMIS ZOE LAMY AVOIR VESTE DECHIREE"):
                self.lowers(label, 68.0, self.CLOTHES, paid)
            self.lowers("VIR EMIS ZOE LAMY REMB SAVONS CASSES", 68.0, self.SOAP, paid)

    def test_a_loan_a_gift_shared_a_guarantee_or_a_purchase(self):
        for label in ("VIR EMIS PAUL DURAND REMBOURSEMENT PRET BAGUE", "VIR EMIS LEA MORIN REMBOURSEMENT PART BAGUE MAMAN", "VIR EMIS LEA MORIN REMBOURSEMENT CADEAU COLLIER", "VIR EMIS LEA MORIN REMBOURSEMENT RESTAURANT",
                      "VIR EMIS PERLES DU SUD ACHAT BAGUE RETOUR", "VIR EMIS LEA MORIN REMBOURSEMENT COLLIER ACHETE POUR MOI", "VIR EMIS LEA MORIN REMBOURSEMENT CAUTION VITRINE BIJOUX", "CB BIJOUTERIE DU PORT RETOUR BAGUE",
                      "VIR EMIS LEA MORIN REMBOURSEMENT COMMANDE GROUPEE BIJOUX", "VIR EMIS LEA MORIN BAGUE", "VIR EMIS LEA MORIN RETOUR DE WEEK END COLLIER", "VIR EMIS LEA MORIN REMBOURSEMENT"):
            self.lowers(label, 0.0, self.JEWELLER)
        self.lowers("VIR EMIS ZOE LAMY REMBOURSEMENT PARTAGE LOCATION ROBES", 0.0, self.CLOTHES)
        for label in ("VIR EMIS ZOE LAMY REMBOURSEMENT TRAVAUX SALLE DE BAIN", "VIR EMIS ZOE LAMY REMB CHAUFFE EAU"):      # a couple pays for its own bathroom
            self.lowers(label, 0.0, PLUMBER)

    def test_somebody_who_is_something_else_for_the_user(self):
        label = "Virement émis Noémie Kaczmarek remboursement bague trop petite"
        for more in (("2026-04-20", "VIR NOEMIE KACZMAREK PRET", 68.0), ("2026-04-20", "VIR NOEMIE KACZMAREK CAUTION", 300.0), ("2026-04-20", "VIR EMIS NOEMIE KACZMAREK LOYER COLOC", -300.0)):
            self.lowers(label, 0.0, self.JEWELLER, self.SITE, more)
        self.lowers(label, 68.0, self.JEWELLER, self.SITE, ("2026-04-20", "VIR NOEMIE KACZMAREK BAGUE", 168.0))

    def test_a_maker_whose_sales_were_placed_as_work(self):
        for activity in ("Création de bijoux artisanaux", "Potière céramiste"):
            res = statement(*self.SITE, ("2026-05-04", "VIR EMIS LEA MORIN REMBOURSEMENT BAGUE BOL CASSE", -68.0), activity=activity)
            self.total(res, 982.0)
            self.assertTrue([f for f in res.flags if "Rendu à un client, déduit" in f], res.flags)

    def test_the_year_of_a_jeweller(self):
        """An aid named after the trade, a refund, and the statement of a shop that keeps the photos too: 640 + 410 + 480 - 68."""
        paper = bought("D-6", "2026-06-30", "La Grange des Créateurs", 168.0, "Décompte juin : ventes 480,00 EUR, commission 168,00 EUR, séance photo 90,00 EUR, net versé 222,00 EUR", vat=0.0)
        photos = bought("PH-3", "2026-06-12", "La Grange des Créateurs", 90.0, "Séance photo produits", vat=0.0)
        money = bank(*self.SITE, ("2026-05-04", "Virement émis Noémie Kaczmarek remboursement bague trop petite", -68.0), ("2026-05-20", "Virement reçu REGION CENTRE VAL DE LOIRE AIDE METIERS D ART", 1500.0),
                     ("2026-07-05", "VIR LA GRANGE DES CREATEURS", 222.0))
        for docs in ((paper, money), (photos, money, paper)):
            res = rules.compute(list(docs), 2026, activity="BIC_VENTES", vl=False)
            self.total(res, 1462.0)
            self.assertTrue(any("AIDE METIERS D ART" in f for f in res.flags) and any("bague trop petite" in f for f in res.flags), res.flags)

    def test_nothing_says_the_trade(self):
        """« J'achète pour revendre ou je fabrique »: all the page knows. The goods come back for a reason, a friend is paid back without one."""
        for label, fall in (("VIR EMIS LEA MORIN REMBOURSEMENT BAGUE TROP PETITE", 68.0), ("VIR EMIS LEA MORIN RETOUR ROBE", 68.0), ("VIR EMIS LEA MORIN AVOIR VASE CASSE", 68.0), ("VIR EMIS LEA MORIN REMBOURSEMENT PIZZAS", 0.0),
                            ("VIR EMIS LEA MORIN REMB LIVRES", 0.0), ("VIR EMIS LEA MORIN REMBOURSEMENT PART TABLE CASSEE", 0.0), ("VIR EMIS LEA MORIN REMBOURSEMENT BILLET ANNULE", 0.0)):
            with self.subTest(label):
                res = rules.compute([bank(*self.SITE, ("2026-05-04", label, -68.0))], 2026, activity="BIC_VENTES", vl=False)
                self.total(res, 1050.0 - fall)
                res = rules.compute([bank(*self.SITE, ("2026-05-04", label, -68.0))], 2026, activity="BNC", vl=False)
                self.total(res, 1050.0)

    def test_nothing_was_sold_before(self):
        self.total(year(("2026-08-02", "VIR ETSY PAYMENTS IRELAND", 640.0), ("2026-05-04", "VIR EMIS LEA MORIN AVOIR COLLIER CASSE", -68.0), **self.JEWELLER), 3640.0)


if __name__ == "__main__":
    unittest.main()
