"""Where a plainer reading was nearer to the truth than these rules: the money of a relative, of an employer, of the house, and what a client writes that looks like it.
Each cause comes with the wordings beside it and with the ones that must not move. Seam: rules.compute. All names are invented."""
import unittest
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap
from pipeline.rules import compute
from pipeline.test_rules_credits import statement
from pipeline.test_rules_defaut import FAMILIES, FIRMS, LESSONS, inv, monthly, year
from pipeline.test_rules_private import CARS, PARTY, TRADES, WOOD, WORK, Private

CLEANING = dict(clients=FAMILIES, label="Ménage à domicile", category="BIC_SERVICES", activity="Ménage et repassage à domicile")
HANDY = dict(clients=FAMILIES, label="Petits travaux", category="BIC_SERVICES", activity="Homme toutes mains, petits travaux")
WEB = dict(clients=FIRMS, label="Site vitrine", activity="Développeur web (BNC)")
LIBERAL, SERVICES, GOODS = "Activité libérale (BNC)", "Prestations de services (BIC prestations)", "Vente de marchandises (BIC ventes)"


class TheirName(Private):
    """The last name of the user is a first name, a trade or an everyday word for one person in five."""
    def test_a_last_name_that_is_a_first_name_or_a_trade(self):
        for name, label in (("Samuel MARTIN", "VIR SEPA MARTIN JACQUELINE"), ("Léa BERNARD", "VIR SEPA BERNARD MONIQUE"), ("Kevin ROBERT", "VIR SEPA M ROBERT JEANNOT"), ("Manon RICHARD", "VIR SEPA ODILE RICHARD"), ("Théo PETIT", "VIR SEPA PETIT MICHELINE"), ("Axel MATHIEU", "VIR SEPA MATHIEU JOSIANE"),
                            ("Emma CHARPENTIER", "VIR SEPA CHARPENTIER GUY"), ("Antoine BOULANGER", "VIR SEPA NICOLE BOULANGER"), ("Louis JARDIN", "VIR SEPA JARDIN BRIGITTE"), ("Clara BARBIER", "VIR SEPA BARBIER YVONNE"), ("Hugo TRAVAUX", "VIR SEPA TRAVAUX YVONNE"), ("Ana DOS SANTOS", "VIR SEPA M SANTOS MANUEL"), ("Julien ROSE", "VIR SEPA ROSE EMILIENNE")):
            with self.subTest(name, label=label):
                self.total(year(*monthly(label, 200.0), name=name), 3000.0)
                self.left_out(label, 200.0, name=name)
                self.left_out(label, 200.0, name=name.upper())          # as a statement prints its holder

    def test_what_still_counts(self):
        for name, label in (("Julie THOMAS", "VIR SEPA THOMAS LEROUX"), ("Paul MARTIN", "VIR SEPA MARTIN DELORME"), ("Emma CHARPENTIER", "VIR SEPA CHARPENTIER BOIS SARL"), ("Emma BOULANGER", "VIR SEPA BOULANGERIE DU PORT"), ("Louis JARDIN", "VIR SEPA JARDINERIE VERTE"), ("Hugo MACON", "VIR SEPA LEBLOND MACONNERIE")):
            with self.subTest(name, label=label):
                self.counts(label, 200.0, name=name)


class TheirWork(Private):
    """« M FERREIRA JOSE PART MENAGE » pays his part of the house, not the work of Maria Ferreira who cleans houses. A relative buys with an invoice, or once they have one."""
    def test_a_relative_who_writes_a_word_of_the_trade(self):
        for label, amount, kw in (("VIR SEPA M FERREIRA JOSE PART MENAGE", 400.0, CLEANING), ("VIR SEPA M FERREIRA JOSE MENAGE", 600.0, CLEANING), ("VIR SEPA FERREIRA HENRI PART TRAVAUX TOITURE", 4000.0, HANDY), ("VIR SEPA FERREIRA YVES REPARATION VOITURE", 400.0, CARS), ("VIR SEPA FERREIRA ALAIN COURS DE CONDUITE", 300.0, TRADES[0]),
                                  ("VIR SEPA MME FERREIRA ANNIE VAISSELLE ET DECORATION", 700.0, PARTY), ("VIR SEPA FERREIRA ALAIN BIJOUX MAMAN", 90.0, TRADES[2]), ("VIR SEPA FERREIRA LUIS MISSION HUMANITAIRE", 300.0, WEB)):
            with self.subTest(label):
                self.left_out(label, amount, asked=True, name="Maria Ferreira", **kw)
                self.total(year(*monthly(label, amount), name="Maria Ferreira", **kw), 3000.0)
                self.left_out(label, amount, name="Maria Ferreira", activity=kw["activity"])

    def test_a_relative_who_buys(self):
        kw = CLEANING | {"clients": ("M. José Ferreira", "Mme Odile Verdon"), "name": "Maria Ferreira"}
        for label in ("VIR SEPA M FERREIRA JOSE MENAGE JUIN", "VIR SEPA M FERREIRA JOSE FACTURE JUIN"):
            self.counts(label, 90.0, **kw)
        self.counts("VIR SEPA M FERREIRA JOSE FACT 2026-09", 90.0, name="Maria Ferreira", **CLEANING)
        self.counts("VIR SEPA FERREIRA NETTOYAGE SARL", 90.0, name="Maria Ferreira", **CLEANING)

    def test_who_signs_papa(self):
        for label, amount, kw in (("VIR SEPA PAPA TRAVAUX", 2000.0, HANDY), ("VIR SEPA MAMAN MENAGE", 100.0, CLEANING), ("VIREMENT DE PAPA REPARATION VOITURE", 420.0, CARS), ("VIR INST MAMIE COURS DE CONDUITE", 400.0, TRADES[0])):
            with self.subTest(label):
                self.left_out(label, amount, asked=True, **kw)
                self.left_out(label, amount, activity=kw["activity"])
        for label, kw in (("VIR SEPA MME VERVEINE ALIX MENAGE MAMAN", CLEANING), ("VIR SEPA M BASILIC NOUR TRAVAUX CHEZ PAPA", HANDY), ("VIR SEPA PAPA FACTURE 2026-04", HANDY)):
            self.counts(label, 90.0, **kw)


class OneWordOfPay(Private):
    """« AGENCE KELTIA PAYE AVRIL » once among its payments is a client who writes that he pays. An employer writes it each month."""
    def test_once(self):
        for payer, word, kw in (("AGENCE KELTIA", "PAYE AVRIL", {}), ("PME ATLAS", "PAYE 04/2026", {}), ("MME PONCET LEA", "PAYE MARS", CLEANING)):
            for more in (kw, {"activity": kw.get("activity", "Rédaction web")}):
                some = [(f"2026-{m:02d}-04", f"VIR SEPA {payer}{' ' + word if m == 4 else ''}", 330.0 + 10 * m) for m in range(1, 9)]
                with self.subTest(payer, invoices="clients" in more or not more):
                    res = year(*some, **more) if more is kw else statement(*WORK, *some, **more)
                    self.total(res, (3000.0 if more is kw else 450.0) + 3000.0)
                    self.assertTrue([f for f in res.flags if word in f or "à confirmer" in f or "Vérifiez chaque ligne" in f], res.flags)

    def test_an_employer(self):
        for label in ("VIR SEPA HYPER VALBRUNE PAYE {}", "VIR SEPA HYPER VALBRUNE SALAIRE {}"):
            pay = [(f"2026-{m:02d}-28", label.format(name), 1420.0 + m) for m, name in enumerate(("JANVIER", "FEVRIER", "MARS", "AVRIL"), 1)]
            self.total(year(*pay, ("2026-05-12", "VIR SEPA HYPER VALBRUNE PRIME", 200.0)), 3000.0)
        self.total(year(("2026-04-28", "VIR SEPA HYPER VALBRUNE SALAIRE AVRIL", 1420.0), ("2026-05-12", "VIR SEPA HYPER VALBRUNE FRAIS", 60.0)), 3000.0)


class Letting(Private):
    """A rent is turnover when a paper or the person names letting, never because rents are most of what comes in."""
    RENTS = monthly("VIR SEPA M CARLIER JEAN LOYER", 450.0)

    def test_most_of_the_credits_are_rents(self):
        for activity in (LIBERAL, SERVICES, "Couture, retouches", None):
            for name in ("Justine CARLIER", "Olena Kovalenko"):
                with self.subTest(activity, name=name):
                    self.total(statement(WORK[0], *self.RENTS, activity=activity, name=name), 60.0)
        self.total(statement(*self.RENTS, name="Olena Kovalenko"), 0.0)
        self.assertTrue(statement(*self.RENTS, name="Olena Kovalenko").flags)

    def test_who_lets(self):
        for activity in ("Location meublée", "Gîte rural", "Chambres d'hôtes"):
            self.total(statement(*self.RENTS, activity=activity, name="Olena Kovalenko"), 5400.0)


trade = lambda activity, label="Travail", category="BIC_SERVICES", clients=FAMILIES: dict(clients=clients, label=label, category=category, activity=activity)


class WhatClientsWrite(Private):
    """A client names the work with other words than the header: « MOITIE DU GAZ » to a plumber, « ENFANTS MARS » to who keeps children, « PRESTATIONS GRAPHISME » to a graphic designer."""
    def test_a_share_that_is_the_work(self):
        for label, activity in (("VIR SEPA MME ROLLET EVA MOITIE DU GAZ", "Plombier chauffagiste"), ("VIR SEPA M GARNIER PAUL 1/2 EAU CHAUDE", "Plombier"), ("VIR SEPA M GARNIER PAUL PART DES FOURNITURES", "Plaquiste"), ("VIR SEPA M GARNIER PAUL PART FOURNITURES", "Peinture intérieure"), ("VIR SEPA M GARNIER PAUL MOITIE ELECTRICITE", "Électricien"),
                                ("VIR SEPA M GARNIER PAUL PART ELEC", "Homme toutes mains"), ("VIR INST TOM PONCET MA PART DU DJ", "DJ"), ("VIR INST TOM PONCET MA PART DU VTC", "Chauffeur VTC")):
            with self.subTest(label, trade=activity):
                self.counts(label, 390.0, **trade(activity))
                self.counts(label, 390.0, activity=activity)
        for label, activity in (("VIR SEPA MME ROLLET EVA MOITIE DU GAZ", "Coiffure à domicile"), ("VIR SEPA M GARNIER PAUL PART ELEC", "Cours de guitare"), ("VIR SEPA M GARNIER PAUL MOITIE EAU", "DJ")):
            self.left_out(label, 39.0, **trade(activity))
            self.left_out(label, 39.0, activity=activity)

    def test_a_word_of_the_house_that_is_the_work(self):
        for label, activity in (("VIR SEPA MME ROLLET EVA ENFANTS {}", "Garde d'enfants"), ("VIR SEPA MME ROLLET EVA ECOLE {}", "Nounou, sortie d'école"), ("VIR SEPA MME ROLLET EVA ENFANTS {}", "Professeur de piano"), ("VIR SEPA M PONCET REMI VOITURE {}", "Nettoyage de voitures"), ("VIR SEPA MME ROLLET EVA EAU {}", "Entretien de piscines"),
                                ("VIR SEPA M PONCET REMI PENSION {}", "Pension pour chiens"), ("VIR SEPA M PONCET REMI VACANCES {}", "Garde d'animaux à domicile")):
            some = [(f"2026-{m:02d}-03", label.format(name), 90.0) for m, name in enumerate(("JANVIER", "FEVRIER", "MARS", "AVRIL", "MAI", "JUIN"), 1)]
            with self.subTest(label, trade=activity):
                self.total(year(*some, **trade(activity)), 3540.0)
                self.total(statement(*WORK, *some, activity=activity), 990.0)
            for said, res, total in (("another one", year(*some, **trade("Couture, retouches")), 3000.0), ("not said", statement(*WORK, *some, activity=SERVICES), 990.0 if "ENFANTS" in label or "VOITURE" in label else 450.0)):          # some trade lives from children, another from cars
                self.total(res, total)                               # nothing says that it is the work: left out, and asked
                self.assertTrue([f for f in res.flags if "ROLLET" in f or "PONCET" in f] or total == 990.0 or not any(w in label for w in ("ENFANTS", "ECOLE")), (label, res.flags, res.info))

    def test_the_house_stays_the_house(self):
        for label in ("VIR SEPA MME PONCET SOLENE MAISON {}", "VIR SEPA MME PONCET SOLENE CHARGES {}", "VIR SEPA M PONCET REMI COURSES ET MAISON {}", "VIR SEPA M PONCET REMI PENSION ENFANTS {}", "VIR SEPA M PONCET REMI PART CANTINE {}"):
            some = [(f"2026-{m:02d}-03", label.format(name), 450.0) for m, name in enumerate(("JANVIER", "FEVRIER", "MARS", "AVRIL", "MAI", "JUIN"), 1)]
            for activity in ("Couture, retouches", "Professeur de piano", "Traiteur à domicile"):
                with self.subTest(label, trade=activity):
                    self.total(year(*some, **trade(activity)), 3000.0)

    def test_who_the_work_is_for(self):
        for label, activity in (("VIR SEPA MME ROLLET EVA CHEZ MA BELLE MERE", "Ménage à domicile"), ("VIR SEPA MME ROLLET EVA PORTRAIT BEAU PERE", "Artiste peintre"), ("VIR SEPA MME ROLLET EVA FETE BEAUX PARENTS", "Traiteur à domicile"), ("VIR SEPA MME ROLLET EVA HAIE BEAUX PARENTS", "Jardinier"), ("VIR SEPA LA BELLE MERE", "Graphiste")):
            with self.subTest(label, trade=activity):
                self.counts(label, 180.0, **trade(activity))
                self.counts(label, 180.0, activity=activity)
        self.left_out("VIR MME DUCHENE NOELLE BELLE MAMAN", 300.0, **trade("Ménage à domicile"))

    def test_the_same_word_with_another_ending(self):
        for label, activity in (("VIR SEPA MUTUELLE DU PHARE PRESTATIONS GRAPHISME", "Graphiste"), ("VIR SEPA MUTUELLE DU PHARE PRESTATIONS DEVELOPPEMENT", "Développeur web"), ("VIR SEPA MUTUELLE DU PHARE PRESTATIONS REDACTION", "Rédactrice"), ("VIR SEPA MGEN PRESTATIONS SOPHROLOGIE", "Sophrologue"),
                                ("VIR SEPA MUTUELLE DU PHARE PRESTATION PHOTOGRAPHIE", "Photographe"), ("VIR SEPA MUTUELLE DU PHARE PRESTATIONS CONSEIL", "Consultant")):
            with self.subTest(label, trade=activity):
                self.counts(label, 900.0, **trade(activity, category="BNC", clients=FIRMS))
                self.counts(label, 900.0, activity=activity)
                self.counts(label, 900.0, activity=LIBERAL)
        for label in ("VIR MUTUELLE DU PHARE PRESTATIONS SANTE", "VIR MUTUELLE DU PHARE PRESTATIONS 03/2026", "VIR MGEN PRESTATIONS DENTAIRES", "VIR MGEN PRESTATIONS", "VIR MUTUELLE DU PHARE PRESTATIONS PHARMACIE AVRIL"):
            self.left_out(label, 41.0, activity="Graphiste")
            self.left_out(label, 41.0, activity=LIBERAL)

    def test_what_a_private_person_buys(self):
        for label, kw in (("VIR SEPA M ET MME GARNIER ACHAT OEUVRE", trade("Artiste peintre", "Exposition", "BNC")), ("VIR SEPA MME GARNIER SOPHIE ACHAT TABLEAU", trade("Artiste peintre", "Exposition", "BNC")), ("VIR SEPA MME GARNIER SOPHIE ACHAT TIRAGE D ART", trade("Photographe", "Reportage", "BNC")), ("VIR INST MME ROLLET EVA ACHAT PLACO", trade("Plaquiste")),
                          ("VIR SEPA MME GARNIER SOPHIE VELO D OCCASION", trade("Réparation de vélos"))):
            with self.subTest(label):
                self.counts(label, 180.0, **kw)
        for label, kw in (("VIR SEPA MME GARNIER SOPHIE ACHAT TABLEAU", trade("Plombier")), ("VIR SEPA M GARNIER PAUL ACHAT VELO", trade("Coiffure à domicile")), ("VIR SEPA M GARNIER PAUL ACHAT VOITURE", trade("Mécanique automobile"))):
            self.left_out(label, 180.0, **kw)

    def test_a_shop_called_after_what_it_sells(self):
        for label in ("VIR SEPA PIZZA ROMA", "VIR SEPA MARIO PIZZA", "VIR SEPA RESTO LA TABLE", "VIR SEPA COVOIT FACILE", "VIR SEPA CHEZ LEA RESTO"):
            for kw in (trade("Plombier"), WEB):
                with self.subTest(label, trade=kw["activity"]):
                    self.counts(label, 280.0, **kw)
        for label in ("VIR SEPA MME ROLLET EVA PIZZA", "VIR INST SAVARY INES RESTO", "VIR INST ROLLET EVA COVOIT LYON", "Virement de Joris, pizza"):
            self.left_out(label, 18.0, **trade("Plombier"))


class PublicMoney(Private):
    """The treasury pays the suppliers of a town, a school or a court, and gives a tax back; the other bodies pay a person nearly always."""
    def test_the_treasury_pays_a_supplier(self):
        graph, clean = trade("Graphiste", category="BNC"), trade("Nettoyage de locaux")
        for label, kw in (("VIR DDFIP DU MORBIHAN MAIRIE DE BADEN PLAQUETTE", graph), ("VIR DDFIP DU MORBIHAN COMMUNE DE BADEN MANDAT 412", graph), ("VIR DRFIP PAYS DE LA LOIRE LYCEE LA COLINIERE", graph), ("VIR SGC DE FOUGERES MANDAT 1142 TONTE CIMETIERE", trade("Entretien d'espaces verts")), ("VIR DRFIP BRETAGNE FRAIS DE JUSTICE 2026 0587", trade("Interprète", category="BNC")),
                          ("VIR DDFIP VAR ENTRETIEN SALLE DES FETES", clean), ("VIR DDFIP VAR DEBROUSSAILLAGE CHEMIN COMMUNAL", trade("Paysagiste")), ("VIR DRFIP CORSE TRAVAUX LYCEE", trade("Menuisier")), ("VIR DRFIP ILE DE FRANCE MISSION AUDIT T1", trade("Consultant", category="BNC")), ("VIR DRFIP OCCITANIE GRETA MARS", trade("Formateur", category="BNC"))):
            with self.subTest(label):
                self.counts(label, 900.0, **kw)
                self.counts(label, 900.0, activity=LIBERAL)
        for label in ("VIR DGFIP FINANCES PUBLIQUES REMB IMPOT 2026", "VIR DRFIP BRETAGNE 2659IR", "VIR DRFIP OCCITANIE PAIE 042026 LYCEE BELLEVUE", "VIR DRFIP BRETAGNE BOURSE CROUS UNIVERSITE", "VIR DDFIP VAR DEGREVEMENT CFE", "VIR SGC MURET PAIE 042026 ECOLE MUSIQUE", "VIR DRFIP HAUTS DE FRANCE PENSION ETAT", "VIR DRFIP BRETAGNE"):
            with self.subTest(label):
                self.left_out(label, 212.0, **clean)
                self.left_out(label, 212.0, activity=LIBERAL)

    def test_the_treasury_names_what_the_user_bills(self):
        """A person receives a tax, a wage, a pension or a grant from the treasury, and it says so."""
        for word, kw in (("AFFICHE FETE DE LA MER", trade("Graphiste (BNC)", "Affiche", "BNC")), ("MIEL COLIS DES AINES", trade("Apiculteur, vente de miel", "Pots de miel", "BIC_VENTES")), ("BUFFET CEREMONIE", trade("Traiteur", "Buffet", "BIC_VENTES"))):
            with self.subTest(word):
                self.counts(f"VIR DDFIP VAR {word}", 640.0, **kw)
                self.left_out(f"VIR DDFIP VAR REMB IMPOT {word}", 640.0, **kw)

    def test_the_other_bodies(self):
        train, relax, drive = trade("Formatrice en bureautique", category="BNC"), trade("Sophrologue", category="BNC"), trade("Auto-école, moniteur")
        for label, kw in (("VIR FRANCE TRAVAIL AIDE INDIVIDUELLE FORMATION MME ROLLET", train), ("VIR FRANCE TRAVAIL AIDE PERMIS B M DIOP", drive), ("VIR MSA PORTES DE BRETAGNE ATELIERS SENIORS", relax), ("VIR CARSAT BRETAGNE ATELIER BIEN VIEILLIR", relax), ("VIR CARSAT BIEN VIEILLIR SEANCES", relax)):
            with self.subTest(label):
                self.counts(label, 900.0, **kw)
        for label, kw in (("VIR FRANCE TRAVAIL", train), ("VIR FRANCE TRAVAIL REMUNERATION FORMATION", train), ("VIR FRANCE TRAVAIL AIDE PERMIS B", drive), ("VIR FRANCE TRAVAIL ARE MARS", drive), ("VIR CAF DU VAR PRESTATIONS", relax), ("VIR CPAM DU VAR SEANCES 04/2026", relax), ("VIR FRANCE TRAVAIL AIDE PERMIS B M DIOP", trade("Plombier"))):
            with self.subTest(label):
                self.left_out(label, 212.0, **kw)

    def test_the_pay_of_a_teacher(self):
        """The school is a client and an employer: « SALAIRE FORMATION » is a pay slip, « FORMATION » an invoice."""
        school = dict(clients=("CFA des Métiers", "Studio Pavot", "Agence Lumen"), label="Formation", category="BNC", activity="Formatrice")
        for word in ("SALAIRE FORMATION", "SALAIRE FORMATEUR", "SALAIRE COURS", "SALAIRE ENSEIGNEMENT", "SALAIRE CONSEIL"):
            some = [(f"2026-{m:02d}-28", f"VIR SEPA CFA DES METIERS {word}", 980.0) for m in range(1, 11)]
            with self.subTest(word):
                self.total(year(*some, **school), 3000.0)
                self.total(year(*[(d, l.replace("CFA DES METIERS", "GRETA DU LITTORAL"), a) for d, l, a in some], **school), 3000.0)
        self.counts("VIR SEPA CFA DES METIERS FORMATION", 980.0, **school)


V, S, B = "BIC_VENTES", "BIC_SERVICES", "BNC"


def boxed(header, lines, label, amount, declared=()):
    """The boxes of a dossier with one paid invoice for each of `lines` and one credit without an invoice."""
    me, clients = Issuer("Camille DUROC", header, ""), ("Pharmacie Tilleul", "Garage Moreau", "Boulangerie Petit")
    docs = [Document(f"f{k}.pdf", "invoice", me, invoice=Invoice(f"FA-{k + 11}", f"2026-0{k + 1}-05", clients[k % 3], [InvoiceLine(what, a, c)], a, 0.0, a)) for k, (what, c, a) in enumerate(lines)]
    credits = [BankLine(f"2026-0{k + 1}-20", f"VIR SEPA {clients[k % 3].upper()} FA-{k + 11}", a) for k, (*_, a) in enumerate(lines)] + [BankLine(day, l, a) for day, l, a in (label if isinstance(label, list) else [("2026-06-12", label, amount)])]
    docs.append(Document("releve.pdf", "bank_statement", Issuer(), bank=BankStatement(2026, credits)))
    if declared:
        docs.append(Document("urssaf.pdf", "urssaf", me, urssaf=UrssafRecap(2026, None, [UrssafQuarter(*q) for q in declared])))
    return compute(docs, 2026).boxes


class BoxOfACredit(unittest.TestCase):
    """What a credit without an invoice pays for: what is done comes before the thing, then the thing that is sold, then what the header lives from."""
    def test_a_craft_that_bills_materials(self):
        """The materials weigh more than the labour on the invoices, and an electrician still lives from his work."""
        for header, lines in (("Électricien", (("Main d'œuvre", S, 600.0), ("Bornes de recharge", V, 1900.0))), ("Peintre en bâtiment", (("Main d'œuvre", S, 600.0), ("Peintures et enduits", V, 700.0))), ("Plombier (prestations de services)", (("Dépannage", S, 600.0), ("Lavabo et meuble de salle de bain", V, 1900.0)))):
            for label in ("VIR SARL BATI OUEST", "VIR SCI HORIZON CHANTIER RUE VERTE", "VIR M BEC RENOVATION SALLE DE BAIN", "VIR M BEC PEINTURE SALON", "VIR M BEC MURET", "VIR M BEC REMPLACEMENT TABLEAU"):
                with self.subTest(header, label=label):
                    self.assertEqual(boxed(header, lines, label, 1800.0), {"5KP": 2400.0, "5KO": lines[1][2]})
            self.assertEqual(boxed(header, lines, f"VIR M BEC ACHAT {lines[1][0].split()[0].upper()}", 180.0), {"5KP": 600.0, "5KO": lines[1][2] + 180.0})

    def test_a_liberal_trade_that_sells_a_little(self):
        for header, lines, labels in (("Photographe (BNC)", (("Reportage entreprise", B, 600.0), ("Album mariage", V, 120.0)), ("MARIAGE 12 JUIN", "NAISSANCE LEO", "PHOTOS FAMILLE", "ACOMPTE MARIAGE JUIN")), ("Yoga (BNC)", (("Cours collectifs", B, 600.0), ("Tapis de yoga", V, 60.0)), ("YOGA T1", "YOGA MARS")),
                                      ("Professeur de musique (BNC)", (("Cours collectif", B, 600.0), ("Méthode piano", V, 50.0)), ("GUITARE LEO MARS", "MME ROUX"))):
            for label in labels:
                with self.subTest(header, label=label):
                    self.assertEqual(boxed(header, lines, f"VIR MJC NORD {label}", 900.0), {"5HQ": 1500.0, "5KO": lines[1][2]})
            self.assertEqual(boxed(header, lines, f"VIR MJC NORD {lines[1][0].split()[0].upper()}", 60.0), {"5HQ": 600.0, "5KO": lines[1][2] + 60.0})

    def test_a_shop_that_serves_a_little(self):
        for header, thing, service, labels in (("Vente de vélos", "Vélos", "Révision vélo enfant", ("VELO ENFANT", "2 VELOS")), ("Vente de meubles", "Tables", "Restauration chaise", ("4 CHAISES", "TABLE CHENE")), ("Vente de bijoux", "Colliers", "Réparation montre", ("MONTRE FEMME", "COLLIER")),
                                               ("Vente de fleurs", "Bouquets", "Décoration mariage", ("FLEURS MARIAGE", "BOUQUET")), ("Vente de robes de mariée", "Robes", "Retouche", ("ROBE MARIAGE", "ACOMPTE MARIAGE JUIN"))):
            for label in labels:
                with self.subTest(header, label=label):
                    self.assertEqual(boxed(header, ((thing, V, 600.0), (service, S, 60.0)), f"VIR MME ROUX {label}", 280.0), {"5KO": 880.0, "5KP": 60.0})
            self.assertEqual(boxed(header, ((thing, V, 600.0), (service, S, 60.0)), f"VIR MME ROUX {service.split()[0].upper()}", 30.0), {"5KO": 600.0, "5KP": 90.0})

    def test_a_shop_whose_header_says_services_too(self):
        for header, thing, work, sale in (("Informatique : vente de matériel et prestations de services", "PC portable", ("CONTRAT MAINTENANCE", "DEPANNAGE ORDI", "INTERVENTION DU 12"), "PC PORTABLE"), ("Vente de cosmétiques et prestations de services", "Crèmes", ("SOIN VISAGE", "EPILATION", "MAQUILLAGE MARIEE"), "2 CREMES"),
                                          ("Vente de photos et prestations de services", "Tirages", ("MARIAGE 12 JUIN", "BAPTEME LOU"), "TIRAGES"), ("Vente de meubles et prestations de services", "Table chêne", ("RESTAURATION COMMODE", "RELOOKING BUFFET"), "TABLE")):
            for label in work:
                with self.subTest(header, label=label):
                    self.assertEqual(boxed(header, ((thing, V, 900.0),), f"VIR MME HUET {label}", 120.0), {"5KO": 900.0, "5KP": 120.0})
            self.assertEqual(boxed(header, ((thing, V, 900.0),), f"VIR MME HUET {sale}", 120.0), {"5KO": 1020.0})
            self.assertEqual(boxed(header, ((thing, V, 900.0),), "VIR MME HUET", 120.0), {"5KO": 1020.0})

    def test_what_a_goods_line_sells(self):
        """« Tapis de yoga » sells a mat and no yoga, « Méthode piano » a book: a lesson that names the yoga or the piano stays a lesson, with or without a header."""
        for header, work, thing, lessons, sale in (("Professeur de yoga (BNC)", "Cours collectifs", "Tapis de yoga", ("YOGA 1ER TRIMESTRE", "YOGA MARS"), "2 TAPIS"), ("Professeur de piano (BNC)", "Cours collectifs", "Méthode piano et partitions", ("PIANO LOUISE", "PIANO AVRIL"), "PARTITIONS CHOPIN"),
                                                   ("Graphiste (BNC)", "Création logo", "Impression 50 affiches", ("AFFICHE FESTIVAL", "CREATION AFFICHE"), "IMPRESSION FLYERS"), ("Formatrice en couture (BNC)", "Stage collectif", "Kit de couture", ("COUTURE JUIN",), "KIT DEBUTANT")):
            for head in (header, ""):
                for label in lessons:
                    with self.subTest(head, label=label):
                        self.assertEqual(boxed(head, ((work, B, 600.0), (thing, V, 60.0)), f"VIR MJC NORD {label}", 250.0), {"5HQ": 850.0, "5KO": 60.0})
                self.assertEqual(boxed(head, ((work, B, 600.0), (thing, V, 60.0)), f"VIR MME ROUX {sale}", 40.0), {"5HQ": 600.0, "5KO": 100.0})
        for thing, label in (("Pots de miel", "MIEL"), ("12 paires de boucles d'oreilles", "BOUCLES PERLES"), ("Vente de bougies", "BOUGIES LAVANDE"), ("Paniers de légumes", "LEGUMES MARS"), ("Petits savons", "SAVONS")):
            with self.subTest(thing):
                self.assertEqual(boxed("Ventes et ateliers", ((thing, V, 300.0), ("Atelier enfants", S, 500.0)), f"VIR MME ROUX {label}", 45.0), {"5KO": 345.0, "5KP": 500.0})

    def test_what_is_done_on_a_thing_that_is_sold_too(self):
        for header, thing, labels in (("Plombier (prestations de services)", "Chauffe-eau 200 L", ("DETARTRAGE CHAUFFE EAU", "FUITE CHAUFFE EAU")), ("Mécanicien (prestations de services)", "Pneus", ("EQUILIBRAGE PNEUS", "MONTAGE 4 PNEUS")), ("Informatique (prestations de services)", "Imprimante", ("CONFIGURATION IMPRIMANTE",))):
            for label in labels:
                with self.subTest(label):
                    self.assertEqual(boxed(header, (("Main d'œuvre", S, 600.0), (thing, V, 200.0)), f"VIR M BEC {label}", 140.0), {"5KP": 740.0, "5KO": 200.0})
            self.assertEqual(boxed(header, (("Main d'œuvre", S, 600.0), (thing, V, 200.0)), f"VIR M BEC {thing.split()[0].upper()}", 140.0), {"5KP": 600.0, "5KO": 340.0})

    def test_a_small_second_activity_that_the_bank_shows(self):
        """« 310 € de ventes » declared beside 16,000 € of lessons is no misread line when a marketplace paid 310 € that quarter."""
        lessons = [(f"2026-{m:02d}-28", "VIR ECOLE DO RE MI PIANO", 1600.0) for m in range(1, 11)]
        told = [("T1", B, 4800.0), ("T2", B, 4800.0), ("T3", B, 4800.0), ("T4", B, 1600.0)]
        self.assertEqual(boxed("Professeur de piano", (), [*lessons, ("2026-05-10", "VIR ETSY IRELAND UC", 310.0)], 0, [*told, ("T2", V, 310.0)]), {"5HQ": 16000.0, "5KO": 310.0})
        self.assertEqual(boxed("Professeur de piano", (), [*lessons, ("2026-05-10", "VIR ETSY IRELAND UC", 310.0), ("2026-11-10", "VIR ETSY IRELAND UC", 280.0)], 0, [("AN", B, 16000.0), ("AN", V, 590.0)]), {"5HQ": 16000.0, "5KO": 590.0})
        sales = [("2026-05-10", "VIR ETSY IRELAND UC", 310.0), ("2026-06-10", "VIR MME BEC ACHAT PARTITIONS", 280.0)]          # the year adds up to the euro
        self.assertEqual(boxed("Professeur de piano", (), [*lessons, *sales], 0, [("AN", B, 16000.0), ("AN", V, 590.0)]), {"5HQ": 16000.0, "5KO": 590.0})
        self.assertEqual(boxed("Professeur de piano", (), lessons, 0, [*told, ("T2", V, 310.0)]), {"5HQ": 16000.0})

    def test_a_line_read_as_the_wrong_kind(self):
        """A reader takes « Robe sur mesure » for work and « Cession de droits » for goods. What is made and sold is a sale; rights and lessons are not things."""
        for header, label in (("Vente de robes sur mesure", "Robe de cérémonie sur mesure"), ("Vente de pâtisseries", "Wedding cake personnalisé 60 parts"), ("Vente de plats cuisinés", "Prestation buffet 40 personnes"), ("Vente de meubles", "Fabrication table sur mesure")):
            with self.subTest(header):
                self.assertEqual(boxed(header, ((label, S, 380.0), ("Autre pièce", V, 220.0)), "VIR MME SISSOKO", 180.0), {"5KO": 780.0})
                self.assertEqual(boxed(header, (("Réparation", S, 380.0), ("Autre pièce", V, 220.0)), "VIR MME SISSOKO", 180.0), {"5KO": 400.0, "5KP": 380.0})
        for header, label, c, box in (("Photographe (BNC)", "Cession de droits, 12 photos", B, "5HQ"), ("Location de matériel de fête", "Location sono", S, "5KP")):
            with self.subTest(header):
                self.assertEqual(boxed(header, ((label, V, 600.0), ("Séance", c, 150.0)), "VIR MME PETIT", 60.0), {box: 810.0})

    def test_a_declaration_of_nothing_names_no_category(self):
        lines = (("Logo", B, 500.0), ("Affiche", B, 700.0))
        self.assertEqual(boxed("Graphiste (BNC)", lines, [], 0, [("T1", V, 0.0), ("T2", V, 0.0)]), {"5HQ": 1200.0})
        self.assertEqual(boxed("", (), [("2026-02-20", "VIR AGENCE LUMEN", 1200.0)], 0, [("T1", V, 0.0), ("T2", V, 0.0)]), {"5KO": 1200.0})


class InsurersAndNotaries(Private):
    """An insurer pays a person for a car or a kitchen, and pays the garage or the plumber of its clients as well."""
    def test_an_insurer_pays_a_repairer(self):
        body, glass, wall = trade("Carrosserie peinture auto"), trade("Pose de pare-brise"), trade("Plaquiste")
        for label, kw in (("VIR MAIF SINISTRE 4412 CLIO", body), ("VIR AXA FRANCE SINISTRE 4412 M SOREL", body), ("VIR GROUPAMA BRIS DE GLACE 4412", glass), ("VIR GMF ASSURANCES SINISTRE 881 MME LAM", trade("Vitrier")), ("VIR SEPA MACIF SINISTRE 2026114 MME ROLLET", wall), ("VIR AXA SINISTRE 551", trade("Nettoyage après sinistre"))):
            with self.subTest(label, trade=kw["activity"]):
                self.counts(label, 640.0, **kw)
        for label, kw in (("VIR SEPA MACIF SINISTRE 26-4471", wall), ("VIR GROUPAMA SINISTRE BRIS DE GLACE", trade("Peinture intérieure")), ("VIR SEPA PACIFICA SINISTRE GRELE 2604118", trade("Mécanique automobile")), ("VIR SEPA MACIF SINISTRE 26-4471", trade("Homme toutes mains"))):
            with self.subTest(label, trade=kw["activity"]):
                self.left_out(label, 640.0, asked=True, **kw)
        self.left_out("VIR SEPA MACIF SINISTRE 2026114 MME ROLLET", 640.0, **WEB)
        self.left_out("VIR SEPA MACIF SINISTRE COMMODE", 640.0, asked=True, activity=GOODS)          # nobody says which goods
        self.left_out("VIR SEPA MACIF SINISTRE 2026114 MME FERREIRA MARIA", 640.0, name="Maria Ferreira", **wall)

    def test_a_notary_pays_who_empties_a_house(self):
        for activity in ("Débarras de maisons", "Généalogiste"):
            self.counts("VIR ETUDE NOTARIALE SUCCESSION LAM", 1290.0, **trade(activity))
            self.left_out("VIR SCP LAFFARGUE NOTAIRES SUCCESSION FERREIRA ODILE", 1290.0, name="Maria Ferreira", **trade(activity))
        self.left_out("VIR ETUDE NOTARIALE SUCCESSION LAM", 1290.0, **trade("Plombier"))

    def test_the_syndic_and_the_home_help(self):
        self.counts("VIR SYNDIC LAM CHARGES COMMUNES NETTOYAGE", 335.0, **trade("Agent d'entretien"))
        self.counts("VIR MME LAM COURSES ET MENAGE", 85.0, **trade("Aide à domicile"))
        self.left_out("VIR MME LAM CHARGES COMMUNES", 335.0, **trade("Agent d'entretien"))
        self.left_out("VIR MME LAM COURSES", 85.0, **trade("Plombier"))


def settled(client, label, credit, amount=None, me="Marc LEDUC", header="Plombier (prestations BIC)", day="2026-06-12", what="Travaux", price=2300.0, c=S, billed="2026-05-12", more=()):
    """Is the only open invoice of the dossier paid by this credit? (its boxes, what is said)"""
    docs = [inv(7, billed, client, price, what, c, header, me), inv(8, "2026-05-20", "SAS Orvelle", 300.0, "Autre", c, header, me)]
    lines = [BankLine("2026-06-15", "VIR SAS ORVELLE 2026-08", 300.0), BankLine(day, label, credit if amount is None else amount), *(BankLine(*l) for l in more)]
    docs.append(Document("releve.pdf", "bank_statement", Issuer(me, "", ""), bank=BankStatement(2026, sorted(lines, key=lambda l: l.date))))
    return compute(docs, 2026)


class OpenInvoice(Private):
    """An invoice still open, its amount to the cent and the name of its client explain a credit, whatever private word stands beside them (decision 19). It is asked."""
    def test_the_words_beside_the_name(self):
        couple, firm, writer = "M. et Mme Sébastien Carton", "Cabinet Kervella et Associés", dict(me="Klára NOVAK", header="Rédactrice, communication (BNC)", price=900.0, c=B)
        for client, label, kw in ((couple, "VIR CARTON S DEBLOCAGE PRET TRAVAUX", {}), (couple, "VIR MACIF SINISTRE CARTON", {}), (couple, "VIR CARTON REMBOURSEMENT TRAVAUX", {}), (couple, "VIR CARTON S EPARGNE TRAVAUX", {}),
                                  ("Mme Rose Carton", "VIR PAPA CARTON SEANCES LEO", dict(price=420.0)), ("Mme Rose Carton", "VIR ME LEROUX NOTAIRE SUCCESSION CARTON", dict(price=420.0)), ("Syndic Nexity Brest", "VIR NEXITY COPROPRIETE LES PINS SINISTRE 4412", {}),
                                  (firm, "VIR KERVELLA COMMUNICATION INTERNE", writer), (firm, "VIR KERVELLA LIVRET ACCUEIL", writer), (firm, "VIR KERVELLA REGLEMENT AVOIR DEDUIT", writer), ("Agence Pixelle", "VIR PIXELLE REMB FRAIS ET ARTICLES", writer),
                                  ("M. Bilal Cherif", "VIR CHERIF BILEL ANNIV 30 ANS", dict(price=350.0)), ("Mme Mariam Leduc", "VIR M LEDUC", dict(price=240.0, me="Awa LEDUC")), ("Mme Sandrine Garnier", "VIR GARNIER THOMAS CADEAU MAMAN", dict(price=240.0, header="Bijoutier créateur (ventes)", c=V)),
                                  ("CPAM du Finistère", "VIR CPAM 29 INDEMNITES FORMATEUR", dict(price=1200.0, header="Formateur (BNC)", c=B)), ("Amazon Logistics Brétigny", "VIR AMAZON FRANCE LOGISTIQUE", dict(price=1200.0, header="Formateur (BNC)", c=B))):
            price = kw.get("price", 2300.0)
            with self.subTest(label):
                res = settled(client, label, price, **kw)
                self.assertEqual(sum(res.boxes.values()), price + 300.0, res.flags)
                self.assertTrue(any(label in f for f in res.flags), res.flags)

    def test_what_is_not_the_payment(self):
        couple = "M. et Mme Sébastien Carton"
        for client, label, amount, kw in ((couple, "VIR CARTON DEBLOCAGE PRET", 2290.0, {}), (couple, "VIR EPARGNE LIVRET A", 2300.0, {}), (couple, "VIR CARTON DEBLOCAGE PRET", 2300.0, dict(day="2026-05-02")),
                                          ("Mme Awa Leduc", "VIR LEDUC MARC EPARGNE", 2300.0, {}), ("Mme Awa Leduc", "VIR LEDUC EPARGNE", 2300.0, {}), ("Mme Clara Bonnefoy", "VIR CLARA LEDUC PART LOYER", 2300.0, {}),
                                          ("Mairie de Brest", "VIR CAF DE BREST ALLOCATIONS", 2300.0, {}), (couple, "VIR SEPA CAF DU MORBIHAN", 2300.0, {}), (couple, "VIR SEPA CPAM DU MORBIHAN", 2300.0, {}), ("Agence Pixelle", "VIR AGENCE DU SUD REMBOURSEMENT CAUTION", 2300.0, {})):
            with self.subTest(label, amount=amount):
                self.assertEqual(sum(settled(client, label, amount, **kw).boxes.values()), 300.0)

    def test_the_day_written_beside_something_else(self):
        """« Chèque de caution remis le 29/12/2025 », « contrat reçu le »: the day of a guarantee or of a paper, not the one of the payment."""
        for what in ("Location sono réveillon, chèque de caution de 500 EUR remis le 29/12/2025", "Elagage, devis accepté et chèque de caution remis le 20/12/2025", "Benne 8 m3, chèque de dépôt de garantie remis le 22/12/2025", "Séjour, chèque de garantie reçu le 10/12/2025",
                     "Elagage, paiement par chèque attendu, facture reçue le 30/12/2025", "Reportage du 10 janvier, règlement en espèces possible, contrat reçu le 18/12/2025"):
            with self.subTest(what):
                res = settled("Mme Irène Duval", "REMISE CHEQUE 3311" if "espèces" not in what else "VERSEMENT ESPECES", 480.0, what=what, price=480.0, billed="2025-12-29", day="2026-01-06")
                self.assertEqual(res.boxes, {"5KP": 780.0}, res.flags)
        for what in ("Elagage, réglé par chèque remis le 29/12/2025", "Elagage, payé en espèces le 29/12/2025"):
            with self.subTest(what):
                res = settled("Mme Irène Duval", "REMISE CHEQUE 3311" if "espèces" not in what else "VERSEMENT ESPECES", 480.0, what=what, price=480.0, billed="2025-12-29", day="2026-01-06")
                self.assertEqual(res.boxes, {"5KP": 300.0}, res.flags)


class SecondHand(Private):
    """Old things sold by somebody who lives from services are not turnover. Their work on such a thing is, and a craftsman also sells what he makes."""
    def test_work_on_an_old_thing(self):
        bikes, moves = trade("Réparation de vélos (prestations BIC)"), trade("Transporteur léger, petits déménagements")
        for label, kw in (("VIR M PONCET JO REPARATION CLIO VENDUE", CARS), ("VIR MME PONCET LAURE CONTROLE AVANT ACHAT VOITURE", CARS), ("VIR M PONCET JO REVISION VELO OCCASION", bikes), ("VIR MME PONCET LAURE LIVRAISON CANAPE LEBONCOIN", moves), ("VIR SARL AUTO PONCET LIVRAISON CLIO OCCASION", trade("Convoyeur de véhicules", "Convoyage", "BIC_SERVICES")),
                          ("VIR MME PONCET LAURE TRANSPORT ARMOIRE LEBONCOIN", moves), ("VIR M PONCET JO SERRURE VOITURE OCCASION", trade("Serrurier"))):
            with self.subTest(label):
                self.counts(label, 210.0, **kw)

    def test_a_thing_that_the_trade_makes_or_repairs(self):
        phones, iron = trade("Réparation de smartphones (prestations BIC)"), trade("Ferronnier d'art (prestations BIC)")
        for label, kw in (("VIR MME PONCET LAURE IPHONE 12 OCCASION", phones), ("VIR MME PONCET LAURE ACHAT TELEPHONE", phones), ("VIR M PONCET JO ACHAT TABLE ACIER", iron), ("VIR M PONCET JO ACHAT PC PORTABLE", trade("Dépannage informatique (prestations BIC)", "Dépannage")), ("VIR LEBONCOIN TABLE CHENE SUR MESURE", trade("Menuisier (prestations BIC)", "Pose")), ("VIR LEBONCOIN PC RECONDITIONNE", trade("Réparation informatique à domicile")),
                          ("VIR VINTED CEINTURE CUIR FAIT MAIN", trade("Sellier maroquinier, réparation")), ("VIR EBAY COMMERCE UK TABLEAU", trade("Artiste peintre (BNC)", "Atelier peinture", "BNC")), ("VIR LEBONCOIN BUFFET RESTAURE", trade("Restauration de meubles anciens")),
                          ("VIR VINTED AFFICHE ORIGINALE", trade("Illustratrice (BNC)", "Couverture", "BNC")), ("VIR LEBONCOIN TAILLE HAIE CLIENT", trade("Jardinier (prestations BIC)", "Taille"))):
            with self.subTest(label):
                self.counts(label, 300.0, **kw)

    def test_what_is_left_out(self):
        for label, kw in (("VIR LEBONCOIN VENTE VELO", WEB), ("VIR VINTED PAYOUT", WEB), ("VIR MANGOPAY SA VINTED VENTE", CLEANING), ("VIR M PONCET JO CANAPE LEBONCOIN", WEB), ("VIR MME PONCET LAURE IPHONE 12 OCCASION", WEB), ("VIR LEBONCOIN CANAPE", trade("Réparation de smartphones (prestations BIC)")), ("VIR MME PONCET LAURE SITE LEBONCOIN", WEB)):
            with self.subTest(label):
                self.left_out(label, 120.0, **kw)
        self.left_out("VIR M PONCET JO ACHAT CLIO", 1200.0, **CARS)
        for label, kw in (("LEBONCOIN PAIEMENT 88121", WOOD), ("VIR RAKUTEN FRANCE", trade("Relieur, restauration de livres (prestations BIC)", "Reliure"))):          # what he made, or what he had at home
            with self.subTest(label):
                self.left_out(label, 1200.0, asked=True, **kw)


class DeclaredToTheEuro(Private):
    """What a label leaves out with a doubt is a sale when the user has declared it: the invoices and this very amount give the total of the period."""
    LABELS = (("VIR SEPA AXA FRANCE SINISTRE 4412 M SOREL", trade("Tapissier d'ameublement")), ("VIR FRANCE TRAVAIL REGLEMENT DUPONT", trade("Coach professionnel (BNC)", "Bilan", "BNC")), ("VIR CPAM DU MORBIHAN 260225 PRESTATIONS", trade("Sophrologue", "Séance", "BNC")),
              ("VIR ME ROY NOTAIRE SUCCESSION LAM", trade("Ménage de fin de chantier")), ("VIR SEPA PAPA TRAVAUX", HANDY))

    def test_the_period_is_reached_with_it(self):
        for label, kw in self.LABELS:
            with self.subTest(label):
                self.left_out(label, 640.0, name="Maria Ferreira", **kw)
                for told in ([("T1", 1500.0), ("T2", 2140.0)], [("AN", 3640.0)], [("M4", 500.0), ("M5", 500.0), ("M6", 1140.0)]):
                    res = year(("2026-06-15", label, 640.0), name="Maria Ferreira", urssaf=told, **kw)
                    self.total(res, 3640.0)
                    self.assertFalse([a for a in res.aside if a["label"] == label])
                    self.assertTrue([f for f in res.flags if label in f and "à confirmer" in f], res.flags)

    def test_without_an_invoice(self):
        told = Document("urssaf.pdf", "urssaf_recap", Issuer(), urssaf=UrssafRecap(2026, False, [UrssafQuarter("T1", "BNC", 60.0), UrssafQuarter("T2", "BNC", 1292.4), UrssafQuarter("T3", "BNC", 310.0)]))
        self.total(statement(*WORK, ("2026-04-25", "VIR CPAM DU MORBIHAN 260225 PRESTATIONS", 1212.4), more=(told,)), 1662.4)

    def test_what_does_not_give_the_total(self):
        for label, kw in self.LABELS:
            for told in (1500.0, 1900.0, 2139.0):          # reached without it, or with something else
                with self.subTest(label, told=told):
                    self.total(year(("2026-06-15", label, 640.0), name="Maria Ferreira", urssaf=[("T1", 1500.0), ("T2", told)], **kw), 3000.0)
        two = [("2026-05-15", "VIR SEPA PAPA TRAVAUX", 640.0), ("2026-06-15", "VIR SEPA MAMAN TRAVAUX", 640.0)]          # nothing tells which one
        self.total(year(*two, urssaf=[("T1", 1500.0), ("T2", 2140.0)], **HANDY), 3000.0)
        self.total(year(*two, urssaf=[("T1", 1500.0), ("T2", 2780.0)], **HANDY), 4280.0)
        self.total(year(("2026-06-15", "VIR SEPA COMPTE JOINT", 640.0), urssaf=[("T1", 1500.0), ("T2", 2140.0)], **HANDY), 3000.0)


class PaidApart(Private):
    """What a client bills for itself is not kept from what it pays, and the lunch that it paid for the user is not the price of the work."""
    def dossier(self, client, bill, credits, header="Consultant (BNC)", more=()):
        docs = [inv(1, "2026-01-31", client, 1500.0, "Mission", B, header, "Adama KONE")]
        docs += [Document("achat.pdf", "expense", Issuer(client if issuer is None else issuer, "", ""), invoice=Invoice(n, day, "Adama KONE", [InvoiceLine(what, a, "UNKNOWN")], a, 0.0, a)) for issuer, n, day, what, a in bill]
        lines = [("2026-02-05", f"VIR {client.upper()} 2026-01", 1500.0), *credits]
        docs.append(Document("releve.pdf", "bank_statement", Issuer("Adama KONE", "", ""), bank=BankStatement(2026, [BankLine(*l) for l in sorted(lines)])))
        return compute(docs, 2026, vl=False)

    def test_what_a_client_bills_for_something_else(self):
        for what in ("Commission d'apport d'affaires, contact Benali", "Frais de gestion et assurance salle avril", "Frais de service vestiaire et badge", "Frais de gestion de compte avril", "Frais de gestion, adhésion 2026"):
            with self.subTest(what):
                self.total(self.dossier("SAS Orvelle", [(None, "OR-77", "2026-04-27", what, 45.0)], [("2026-04-20", "VIR SAS ORVELLE MISSION AVRIL", 900.0)]), 2400.0)
        for issuer, payer, what in (("Galerie du Port", "GALERIE DU PORT", "Commission sur ventes d'avril"), ("Malt Community SA", "MALT COMMUNITY", "Commission d'apport d'affaires avril")):
            with self.subTest(what):
                self.total(self.dossier("SAS Orvelle", [(issuer, "OR-77", "2026-04-27", what, 45.0)], [("2026-04-20", f"VIR {payer} VENTES AVRIL", 900.0)]), 2445.0)

    def test_a_bill_already_paid(self):
        """The planks were « payé comptant »: the client did not keep their price from what it owes."""
        for what, total in (("Planches chêne, payé comptant", 1200.0), ("Planches chêne, facture acquittée", 1200.0), ("Planches chêne", 1500.0), ("Planches chêne, à déduire de votre facture", 1500.0)):
            with self.subTest(what):
                docs = [inv(1, "2026-01-31", "SARL Bois Dormant", 1500.0, "Pose", S, "Menuisier", "Marc LEDUC"),
                        Document("achat.pdf", "expense", Issuer("SARL Bois Dormant", "", ""), invoice=Invoice("BD-7", "2026-02-01", "Marc LEDUC", [InvoiceLine(what, 300.0, "UNKNOWN")], 300.0, 0.0, 300.0)),
                        Document("releve.pdf", "bank_statement", Issuer("Marc LEDUC", "", ""), bank=BankStatement(2026, [BankLine("2026-02-10", "VIR SARL BOIS DORMANT 2026-01", 1200.0)]))]
                self.total(compute(docs, 2026, vl=False), total)

    def test_a_guarantee_by_cheque(self):
        """A guarantee left by cheque is not in the transfer; one that the invoice adds to the price is."""
        for what, total in (("Location barnum, caution de 200 EUR par chèque", 800.0), ("Location barnum, caution de 200 EUR en plus", 600.0)):
            with self.subTest(what):
                self.assertEqual(sum(settled("M. Aldo Conti", "VIR M CONTI ALDO BARNUM ET LIVRAISON", 500.0, header="Location de matériel de fête (prestations BIC)", what=what, price=300.0).boxes.values()), total)

    def test_expenses_given_back_to_a_client(self):
        for why in ("REMBOURSEMENT REPAS FORMATION", "REMB HOTEL FORMATION VANNES", "REMB PARKING MISSION", "REMBOURSEMENT COURSES PIQUE NIQUE FORMATION", "REMBOURSEMENT ESSENCE MISSION LYON", "REMB BILLETS TRAIN MISSION"):
            with self.subTest(why):
                self.total(self.dossier("SAS Orvelle", [], [("2026-03-01", f"VIR EMIS SAS ORVELLE {why}", -54.0)], header="Formateur (BNC)"), 1500.0)
        for why, header in (("REMBOURSEMENT FORMATION ANNULEE", "Formateur (BNC)"), ("REMBOURSEMENT 1 REPAS COMMANDE", "Traiteur"), ("REMB COURSE ANNULEE", "Chauffeur VTC")):
            with self.subTest(why):
                self.total(self.dossier("SAS Orvelle", [], [("2026-03-01", f"VIR EMIS SAS ORVELLE {why}", -54.0)], header=header), 1446.0)


class NothingIsDroppedInSilence(Private):
    def test_a_client_between_two_accounts(self):
        """« VIREMENT DEPUIS M GARNIER PAUL VERS COMPTE COURANT »: an online bank says where the money came from and where it went; a pocket has the name of a project."""
        for label in ("VIREMENT DEPUIS M PONCET PAUL SITE VERS COMPTE COURANT", "VIREMENT DEPUIS STUDIO PAVOT VERS COMPTE COURANT", "VIREMENT DEPUIS CABINET PONCET VERS COMPTE COURANT", "FROM PONCET PAUL TO MAIN ACCOUNT", "VIREMENT DEPUIS SARL PONCET VERS COMPTE PRINCIPAL", "From Paul Poncet to main account"):
            with self.subTest(label):
                self.counts(label, 450.0, **WEB)
        for label in ("VIREMENT DEPUIS VACANCES VERS COMPTE COURANT", "FROM SAVINGS TO MAIN ACCOUNT", "VIREMENT DEPUIS IMPOTS VERS COMPTE PRINCIPAL", "Depuis coffre Japon avec Paul vers compte courant", "VIREMENT DEPUIS MME FERREIRA MARIA VERS COMPTE COURANT", "FROM MARIA FERREIRA TO MAIN ACCOUNT"):
            with self.subTest(label):
                self.left_out(label, 450.0, name="Maria Ferreira", **WEB)

    def test_payroll_work_is_asked_about(self):
        """« PAIE MARS » is the wage of anybody, and what a payroll manager bills."""
        pays = trade("Gestionnaire de paie (BNC)", "Bulletins de paie", "BNC")
        for label in ("VIR SARL PONCET PAIE MARS", "VIR SARL PONCET SALAIRES MARS"):
            with self.subTest(label):
                self.left_out(label, 160.0, asked=True, **pays)
        self.left_out("VIR SARL PONCET SALAIRE MARS", 1600.0, asked=False, **pays)
        self.left_out("VIR SARL PONCET PAIE MARS", 1600.0, asked=False, **WEB)

    def test_a_craft_declared_as_a_liberal_trade_is_said(self):
        """The boxes follow the URSSAF, and a plumber who declares BNC is told that his papers say something else."""
        for header, told in (("Plombier (prestations de services)", True), ("Coiffeuse à domicile", True), ("Consultant (prestations de services)", False), ("Photographe", False)):
            with self.subTest(header):
                res = year(**trade(header, "Prestation", "BIC_SERVICES"), more=[Document("urssaf.pdf", "urssaf", Issuer(), urssaf=UrssafRecap(2026, None, [UrssafQuarter("T1", "BNC", 1500.0), UrssafQuarter("T2", "BNC", 1500.0)]))])
                self.assertEqual(res.boxes, {"5HQ": 3000.0})
                self.assertEqual(told, any("Les cases suivent le document URSSAF" in f for f in res.flags), res.flags)

    def test_a_card_that_a_designer_does_not_draw(self):
        cards = trade("Graphiste (BNC)", "Cartes de visite", "BNC")
        for label, out in (("VIR SEPA FERREIRA ALAIN CARTE GRISE", True), ("VIR SEPA FERREIRA ALAIN CARTE NAVIGO", True), ("VIR SEPA FERREIRA ALAIN CARTE", True), ("VIR SEPA MME PONCET ANNE CARTES", False), ("REMISE CARTE 0612", False)):
            with self.subTest(label):
                (self.left_out if out else self.counts)(label, 86.0, name="Laura Ferreira", **cards)

    def test_a_share_when_nobody_says_what_the_user_does(self):
        """Half of the gas is billed by a plumber and shared by flatmates: with no trade known, it is asked."""
        for label, amount in (("VIR SEPA MME PONCET EVA MOITIE DU GAZ", 390.0), ("VIR SEPA M PONCET PAUL PART DES FOURNITURES", 900.0), ("VIR SEPA M PONCET PAUL MOITIE ELECTRICITE", 250.0), ("VIR SEPA MME PONCET EVA MOITIE EAU CHAUDE", 390.0)):
            for answer in (SERVICES, None):
                with self.subTest(label, answer=answer):
                    res = statement(*WORK, ("2026-06-15", label, amount), activity=answer)
                    self.total(res, 450.0)
                    self.assertTrue(any(label in f for f in res.flags), res.flags + res.info)
        for label, amount in (("VIR SEPA MME PONCET EVA MOITIE ESSENCE", 30.0), ("VIR SEPA MME PONCET EVA PART CADEAU LEA", 25.0)):
            with self.subTest(label):
                res = statement(*WORK, ("2026-06-15", label, amount), activity=SERVICES)
                self.total(res, 450.0)
                self.assertFalse(any(label in f for f in res.flags), res.flags)


if __name__ == "__main__":
    unittest.main()
