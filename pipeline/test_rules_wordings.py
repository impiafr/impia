"""What a person writes next to a payment that has no invoice: the words of the family, of the house and of an outing, the words of the trade, and the ones that say neither.
Each wording comes with its neighbours and with the ones that must not move. Seam: rules.compute. All names are invented."""
import unittest
from pipeline.test_rules_credits import statement
from pipeline.test_rules_defaut import FAMILIES, FIRMS, LESSONS, monthly, year
from pipeline.test_rules_private import Private

MONTHS = "JANVIER FEVRIER MARS AVRIL MAI JUIN JUILLET AOUT SEPTEMBRE OCTOBRE NOVEMBRE DECEMBRE".split()
trade = lambda activity, label, category="BIC_SERVICES", clients=FAMILIES, price=500.0: dict(activity=activity, label=label, category=category, clients=clients, price=price)
SEWING, POTTERY, COACH, VANS = trade("Couture, retouches et sacs en tissu", "Retouches"), trade("Potière, vente de pièces en grès", "Bols en grès", "BIC_VENTES"), trade("Coach sportif à domicile", "Séance de sport", "BNC"), trade("Location de fourgons aménagés", "Location fourgon Renault Master, 3 jours")
GARDENS, ERRANDS, CREPES = trade("Jardinier, entretien de jardins", "Tonte et taille"), trade("Livraison de repas à vélo", "Courses du mois", clients=FIRMS), trade("Camion à crêpes, marchés et fêtes", "Crêpes et boissons", "BIC_VENTES")
each_month = lambda label, amount: [(f"2026-{m:02d}-04", label.format(name), amount) for m, name in enumerate(MONTHS, 1)]


class TheTradeIsWhatIsSaid(Private):
    """The papers or the answer of the person name the trade. The money does not: a rent paid each month is a flatmate's, not a tenant's."""
    def test_rents_when_nothing_says_letting(self):
        work = [("2026-03-06", "VIR INST MME DIOP AWA OURLETS", 60.0), ("2026-06-06", "VIR INST MME ROCHAS LISE RETOUCHE MANTEAU", 45.0)]
        for label in ("VIR SEPA M SOW OUMAR LOYER {}", "Virement recu M SOW OUMAR LOYER {}", "VIR INST M OUMAR SOW LOYER ET CHARGES", "Virement de Oumar Sow - loyer {}", "VIR SEPA M SOW OUMAR LOYER COLOC"):
            for activity in ("Ventes + prestations de services (activité mixte)", "Prestations de services (BIC prestations)", "Couture, retouches", None):
                with self.subTest(label, activity=activity):
                    res = statement(*work, *each_month(label, 380.0), activity=activity)
                    self.total(res, 105.0)
                    self.assertFalse([f for f in res.flags if "SOW" in f.upper()], res.flags)
                    self.assertTrue([i for i in res.info if "SOW" in i.upper() and "4 560,00 €" in i], res.info)

    def test_nothing_but_rents(self):
        """Nobody says what the user does and nothing else comes in: not counted, and asked."""
        for activity in (None, "Prestations de services (BIC prestations)"):
            res = statement(*each_month("VIR SEPA M SOW OUMAR LOYER {}", 380.0), activity=activity)
            self.total(res, 0.0)
            self.assertEqual(len([f for f in res.flags if "SOW" in f and "4 560,00 €" in f and "à vérifier" in f]), 1, res.flags)

    def test_who_lets(self):
        for activity in ("Location de studios meublés", "Location de gîte", "Chambres d'hôtes"):
            self.total(statement(*each_month("VIR SEPA M SOW OUMAR LOYER {}", 380.0), activity=activity), 4560.0)
        self.total(year(*each_month("VIR SEPA M SOW OUMAR LOYER {}", 380.0), **trade("Location meublée", "Loyer du studio")), 7560.0)


class WordsOfTheHouseFirst(Private):
    """A word that is private whatever the trade wins over a word that stands on one invoice."""
    def test_a_share_of_the_house(self):
        one = dict(COACH, label="Préparation course relais")
        for label in ("VIR MME LACAN MARGAUX MOITIE LOYER ET COURSES", "VIR SEPA MME LACAN MARGAUX PART LOYER ET COURSES", "VIR INST MARGAUX LACAN ma part du loyer + courses", "VIR MME LACAN MARGAUX COURSES ET LOYER MOITIE", "Virement de Margaux Lacan - participation loyer et courses"):
            for kw in (one, dict(COACH, label="Séance course à pied"), ERRANDS):
                with self.subTest(label, trade=kw["activity"]):
                    res = year(*each_month(label, 560.0), **kw)
                    self.total(res, 3000.0)
                    self.assertFalse([f for f in res.flags if "LACAN" in f.upper()], res.flags)

    def test_the_work_beside_a_private_word(self):
        for label, kw in (("VIR SEPA MME BERTIN CATHERINE HEURES MAMAN", trade("Auxiliaire de vie", "Aide à domicile")), ("VIR SEPA MME BERTIN CATHERINE SOIN VISAGE CADEAU MAMAN", trade("Esthéticienne", "Soin du visage")), ("VIR MME BERTIN CATHERINE SEANCE COACHING MAMAN", COACH),
                          ("VIR MME BERTIN CATHERINE COURSE RELAIS", dict(COACH, label="Préparation course relais")), ("VIR MME BERTIN CATHERINE TONTE CHEZ MAMAN", GARDENS)):
            with self.subTest(label):
                self.counts(label, 65.0, **kw)


class TheirOwnPot(Private):
    """The Lydia or PayPal account of the user, emptied to the bank: nobody pays there. One transfer beside invoices is left out and asked."""
    def test_a_pot_moved_to_the_bank(self):
        for label in ("VIR INST LYDIA SOLUTIONS TRANSFERT DEPUIS LYDIA", "VIR LYDIA SOLUTIONS TRANSFERT", "VIR SEPA RECU /DE LYDIA SOLUTIONS /MOTIF VIREMENT LYDIA /REF NOTPROVIDED", "VIR SUMERIA TRANSFERT", "PAYPAL EUROPE S.A.R.L. VIREMENT 1034412298",
                      "VIR SEPA RECU /DE PAYPAL EUROPE SARL ET CIE SCA /MOTIF VIREMENT PAYPAL /REF 1039447120583", "VIREMENT PAYLIB"):
            for kw in (LESSONS, SEWING, POTTERY):
                with self.subTest(label, trade=kw["activity"]):
                    self.left_out(label, 212.4, asked=True, **kw)

    def test_beside_the_account_for_the_work(self):
        """« LYDIA PRO » pays what the clients paid: the other transfer from Lydia is not that."""
        lines = [(f"2026-{m:02d}-08", f"VIR LYDIA SOLUTIONS LYDIA PRO VERSEMENT {MONTHS[m - 1]}", 100.0 + m) for m in range(1, 7)]
        res = statement(*lines, ("2026-08-12", "VIR LYDIA SOLUTIONS TRANSFERT", 130.0), activity="Soins esthétiques et onglerie")
        self.total(res, 621.0)
        self.assertTrue([f for f in res.flags if "VIR LYDIA SOLUTIONS TRANSFERT" in f and "130,00 €" in f and "à vérifier" in f], res.flags)

    def test_what_still_counts(self):
        for label in ("VIR LYDIA SOLUTIONS REMI V COURS ANGLAIS", "VIR LYDIA SOLUTIONS LYDIA PRO VERSEMENT MARS", "VIR SEPA LYDIA MME DURAND CLAIRE COURS", "VIR PAYPAL EUROPE FACTURE 2026-09"):
            self.counts(label, 180.0, **LESSONS)
        for label in ("VIR LYDIA SOLUTIONS TRANSFERT", "PAYPAL EUROPE S.A.R.L. VIREMENT 1034412298"):      # no invoice: it may hold what the clients paid
            self.counts(label, 186.4)
        self.total(year(*monthly("PAYPAL EUROPE SARL VIREMENT PAYPAL", 210.0), **POTTERY), 5520.0)                       # it comes back: a way to sell


class TheThingThenTheOccasion(Private):
    """« THEIERE CADEAU » is a sale: something is named before the word of the present. « CADEAU », « CADEAU NOEL », « CADEAU EMMA » is a present."""
    HAIR, WASH = trade("Coiffure à domicile", "Coupe"), trade("Lavage, rénovation et polissage automobile à domicile", "Préparation esthétique")
    SOLD = [(POTTERY, "THEIERE CADEAU"), (POTTERY, "BOLS CADEAU NOEL"), (POTTERY, "VASE POUR ANNIVERSAIRE MAMAN"), (SEWING, "TROUSSE + SAC CADEAU"), (SEWING, "SAC ANNIVERSAIRE"), (SEWING, "RETOUCHE ROBE BAPTEME"), (HAIR, "PERMANENTE MAMAN"), (HAIR, "CHIGNON MARIAGE"),
            (HAIR, "COUPE CADEAU PAPA"), (WASH, "CAMPING CAR"), (WASH, "ENTRETIEN CERAMIQUE"), (WASH, "POLISSAGE BMW")]
    PRESENTS = "CADEAU EMMA", "CADEAU POUR EMMA", "PART CADEAU PAPY", "CADEAU DE MAMIE", "ANNIVERSAIRE EMMA", "PARTICIPATION CADEAU NOEL", "POUR TON CADEAU"
    ALONE = "CADEAU", "CADEAU NOEL", "CADEAU ANNIVERSAIRE", "CADEAU MARIAGE LEA ET TOM"            # a client of a shop, with a title, writes it as well (test_rules_labels): counted there, and asked

    def test_a_sale(self):
        for kw, words in self.SOLD:
            for payer in ("VIR INST RECU BRUNEL MATHIAS {}", "VIR SEPA MME BRUNEL SOLENE {}", "Brunel Mathias - {}", "VIREMENT DE M BRUNEL MATHIAS REFERENCE : {}"):
                with self.subTest(payer.format(words), trade=kw["activity"]):
                    self.counts(payer.format(words), 65.0, **kw)

    def test_a_present(self):
        for words in (*self.PRESENTS, *self.ALONE):
            for payer in ("VIR INST RECU BRUNEL MATHIAS {}", "VIR SEPA MME BRUNEL SOLENE {}"):
                for kw in (SEWING, self.HAIR, LESSONS, *[POTTERY] * (words in self.PRESENTS)):
                    with self.subTest(payer.format(words), trade=kw["activity"]):
                        self.left_out(payer.format(words), 65.0, **kw)

    def test_a_voucher_is_a_sale(self):
        for kw, words in ((self.HAIR, "BON CADEAU"), (POTTERY, "CARTE CADEAU ATELIER"), (LESSONS, "BON CADEAU COURS")):
            with self.subTest(words):
                self.counts(f"VIR INST MME BRUNEL SOLENE {words}", 65.0, **kw)


class TheFamilyBeforeTheOuting(Private):
    """« PLACE DE CONCERT PAPA » for somebody who plays, « CINEMA AVEC MAMIE »: a relative is named next to the outing."""
    def test_a_relative_and_an_outing(self):
        music = trade("Musicienne, concerts et cours", "Concert", "BNC")
        for words in ("PLACE DE CONCERT PAPA", "PLACES CONCERT MAMAN", "RESTO PAPA", "BILLETS THEATRE MAMIE", "WEEK END PAPI"):
            for kw in (music, POTTERY, GARDENS):
                with self.subTest(words, trade=kw["activity"]):
                    self.left_out(f"VIREMENT INSTANTANE DE LUCIE BOURDON {words}", 52.0, asked=None if kw is music else False, **kw)
            with self.subTest(words):
                self.left_out(f"VIREMENT INSTANTANE DE LUCIE BOURDON {words}", 52.0, asked=False, activity=None)

    def test_the_work_beside_the_outing(self):
        for kw, words in ((trade("Musicienne, concerts et cours", "Concert", "BNC"), "CONCERT 14 JUILLET"), (trade("Musicienne, concerts et cours", "Concert", "BNC"), "CONCERT MARIAGE"), (trade("Location de gîte", "Nuitées"), "WEEK END 12 AVRIL"),
                          (trade("Guide de randonnée", "Sortie en montagne"), "RANDONNEE GROUPE")):
            with self.subTest(words):
                self.counts(f"VIREMENT INSTANTANE DE LUCIE BOURDON {words}", 52.0, **kw)


class AThingThatTheTradeDoesNotSell(Private):
    """A sofa, a bicycle, a pushchair: somebody buys an old thing. Who only works for people sold it as a person; next to goods of their own it may be one of them, and it is asked."""
    def test_who_works(self):
        for words in ("ACHAT TONDEUSE", "CANAPE LEBONCOIN", "VELO ENFANT", "POUSSETTE", "LIT BEBE LBC"):
            for kw in (LESSONS, GARDENS, COACH):
                with self.subTest(words, trade=kw["activity"]):
                    self.left_out(f"VIR INST MME BRUNEL SOLENE {words}", 90.0, asked=False, **kw)

    def test_who_sells_goods(self):
        """Counted or not, the question names it."""
        for words in ("CANAPE", "VELO ENFANT", "POUSSETTE"):
            with self.subTest(words):
                label = f"VIR INST MME BRUNEL SOLENE {words}"
                res = year(("2026-06-15", label, 90.0), **POTTERY)
                self.assertTrue([f for f in res.flags if label in f and ("à vérifier" in f or "à confirmer" in f)], res.flags)


class WhatNothingExplains(Private):
    """A person and a word that is neither of the house nor of the trade. Next to five invoices it is left out and asked; without a paper it counts, and the sentence names it first."""
    def test_beside_invoices(self):
        for words in ("SUITE MESSAGE", "CODE PORTAIL", "COLIS RECU"):
            with self.subTest(words):
                self.left_out(f"VIR INST MME BRUNEL SOLENE {words}", 45.0, asked=True, **SEWING)

    def test_without_a_paper(self):
        label = "VIR INST MME BRUNEL SOLENE SUITE MESSAGE"
        res = self.counts(label, 45.0, activity="Couture, retouches")
        self.assertEqual(len([f for f in res.flags if "et d'abord" in f and label in f.split("et d'abord")[1]]), 1, res.flags)


class SecondHandSites(Private):
    """Vinted pays for the clothes of the house, unless the trade is one whose goods are sold there. BlaBlaCar shares the cost of a journey."""
    SITES = "VIR VINTED UAB MANGOPAY VINTED WALLET", "VIREMENT DE VINTED UAB", "VIR SEPA RECU /DE MANGOPAY SA /MOTIF VINTED VENTES /REF 88120", "VIR LEBONCOIN PAIEMENT SECURISE", "VIR SEPA MOMOX SE"
    CLIENTS = [("2026-05-06", "VIR OGEC ST PAUL CREPES KERMESSE", 385.0), ("2026-07-21", "VIR COMITE DES FETES CREPES 14 JUILLET", 620.0), ("2026-09-18", "VIR MME LACAN LISE CREPES MARIAGE", 740.0)]

    def test_a_trade_that_sells_nothing_there(self):
        for label in self.SITES:
            for kw in (CREPES, LESSONS, GARDENS, trade("Maraîcher, vente de légumes", "Paniers de légumes", "BIC_VENTES")):
                with self.subTest(label, trade=kw["activity"]):
                    self.left_out(label, 28.0, asked=False, **kw)
            for activity in ("Camion à crêpes", "Professeur de guitare", "Food truck"):
                with self.subTest(label, activity=activity):
                    self.left_out(label, 28.0, asked=False, activity=activity)

    def test_the_trade_that_the_clients_write(self):
        for label in self.SITES:
            with self.subTest(label):
                res = statement(*self.CLIENTS, ("2026-03-05", label, 17.5), ("2026-11-24", label, 43.2), activity="Vente de marchandises")
                self.total(res, 1745.0)
                self.assertTrue([i for i in res.info if label in i and "60,70 €" in i], res.info)

    def test_a_trade_that_sells_there(self):
        for label in self.SITES[:4]:
            for activity in ("Vente de vêtements vintage et de seconde main", "Brocante", "Vente de disques vinyles d'occasion", "Couture, sacs en tissu", "Potière, vente de pièces en grès", "Vente de bijoux fantaisie", "Vente en ligne", "Vente de jouets en bois", "Réparation et vente de vélos d'occasion", "Achat et revente de véhicules"):
                with self.subTest(label, activity=activity):
                    self.counts(label, 28.0, activity=activity)
                    self.counts(label, 28.0, **trade(activity, "Lot de pièces", "BIC_VENTES"))
        for activity in (None, "Vente de marchandises"):                       # nobody says what is sold
            res = statement(("2026-03-05", self.SITES[0], 17.5), ("2026-04-05", "VIR MME LACAN LISE", 45.0), activity=activity)
            self.total(res, 62.5)

    def test_shared_journeys(self):
        for label in ("VIR DE BLABLACAR TRAJET LYON DIJON", "Virement de BLABLACAR - Toulouse Bordeaux 14/03", "VIR SEPA RECU /DE COMUTO SA /MOTIF BLABLACAR /REF 77120", "VIR BLABLACAR", "VIREMENT DE COMUTO SA"):
            for kw in (LESSONS, POTTERY, trade("Chauffeur VTC", "Trajet gare"), dict(activity="Chauffeur VTC"), dict(activity=None), dict(activity="Transport de personnes, taxi")):
                with self.subTest(label, trade=kw["activity"]):
                    self.left_out(label, 33.5, asked=False, **kw)


class TheTradeThatThePayersName(Private):
    """No paper names the trade: what three payers name, and a third of them, does."""
    PEOPLE = "ROCHAS LISE", "DIOP AWA", "LACAN MARGAUX", "SOW OUMAR", "BERTIN CATHERINE"

    def year(self, reasons, *more):
        return statement(*((f"2026-{2 * k + 1:02d}-04", f"VIR SEPA MME {who} {why}", 90.0 + 10 * k) for k, (who, why) in enumerate(zip(self.PEOPLE, reasons))), *more)

    def test_what_they_name_is_the_work(self):
        lessons = [(f"2026-{m:02d}-11", f"VIR MME BERRODIER YOGA {MONTHS[m - 1]}", 42.0) for m in range(1, 13)]
        self.total(self.year(("YOGA JANVIER", "ACOMPTE STAGE YOGA", "YOGA TRIMESTRE", "COURS DE YOGA", "YOGA RENTREE"), *lessons), 550.0 + 504.0)
        self.total(self.year(("DJ MARIAGE SAMEDI", "DJ BAPTEME NOLAN", "SOIREE DJ 30 ANS", "NOCES D OR DJ APRES MIDI", "FETE DES VOISINS MUSIQUE")), 550.0)

    def test_friends_who_share_an_outing(self):
        """Three of ten who write « PADEL » play with the user; and a ticket is a ticket, for a musician too."""
        clients = [(f"2026-{m:02d}-20", f"VIR SEPA MME {who} OURLETS", 45.0) for m, who in enumerate(("KONE FATOU", "ZERBIB CAROLE", "HAMON LEA", "PICOT ANNE", "VASSEUR INES", "TERRAL EMMA", "FAURE CELINE"), 1)]
        res = self.year(("PADEL MARDI", "PADEL", "RESA PADEL"), *clients)
        self.total(res, 7 * 45.0)
        self.total(self.year(("DJ MARIAGE", "DJ BAPTEME", "SOIREE DJ"), ("2026-10-02", "VIR INST M BOUCHEZ KEVIN CONCERT ZENITH MA PLACE", 47.5)), 300.0)


class AnOutingThatSoundsLikeWork(Private):
    """« SEANCE CINE » for a coach, « COUPE DU MONDE » for a hairdresser, « ENTREE PISCINE »: two words that go together say more than the one that the trade shares."""
    WORK = [("2026-02-09", "VIR SEPA CABINET ARCHI LORMEL", 320.0), ("2026-05-22", "VIR INST MME DORVAL AICHA", 310.0)]

    def test_the_outing_wins_over_the_shared_word(self):
        for activity, label in (("Coach sportif", "VIR INST ENZO BAPTISTA SEANCE CINE DUNE"), ("Coiffure à domicile", "VIR INST LAURENCE PENNEC COUPE DU MONDE PRONOS"), ("Entretien de jardins", "VIR INST SCHNEIDER JEAN LUC ENTREE PISCINE + FRITES"),
                                ("Prothésiste ongulaire", "Virement de CHLOE MARCON location Annecy")):
            with self.subTest(label):
                self.total(statement(*self.WORK, ("2026-07-19", label, 14.0), activity=activity), 630.0)

    def test_the_work_itself(self):
        for activity, label in (("Coach sportif", "VIR INST ENZO BAPTISTA SEANCE MARDI"), ("Coiffure à domicile", "VIR INST LAURENCE PENNEC COUPE + BRUSHING"), ("Entretien de jardins", "VIR INST SCHNEIDER JEAN LUC TOUR DE PISCINE TAILLE HAIE"),
                                ("Location de vélos", "Virement de CHLOE MARCON location Annecy"), ("Prothésiste ongulaire", "VIR MARTIN LOCATION")):
            with self.subTest(label):
                self.total(statement(*self.WORK, ("2026-07-19", label, 74.0), activity=activity), 704.0)

    def test_a_card_that_nobody_draws(self):
        """« CARTE GRISE » for a graphic designer, and the « PART » of « Cours particuliers »."""
        for activity, label in (("Graphiste, identité visuelle", "VIR INST M ACHARD SIMON CARTE GRISE"), ("Graphiste, identité visuelle", "VIR INST M ACHARD SIMON CARTE NAVIGO"), (None, "VIR INST M ACHARD SIMON CARTE NAVIGO"),
                                ("Cours particuliers de maths", "VIR INST M ACHARD SIMON PART MENAGE"), (None, "VIR INST M ACHARD SIMON GUITARE YAMAHA LBC"), ("Coiffure à domicile", "VIR GAIN TOMBOLA")):
            with self.subTest(label, activity=activity):
                self.total(statement(*self.WORK, ("2026-07-19", label, 74.0), activity=activity), 630.0)
        self.total(statement(*self.WORK, ("2026-07-19", "VIR INST M ACHARD SIMON CARTE DE VISITE", 74.0), activity="Graphiste, identité visuelle"), 704.0)

    def test_old_clothes_are_the_first_to_check(self):
        """Counted, since no paper says what the user sells: named first beside other clients, never when nothing else comes in."""
        clothes = [(f"2026-{m:02d}-14", "VIR MANGOPAY SA VINTED PAIEMENT", 30.0 + m) for m in (2, 5, 9)]
        first = lambda res: next((f for f in res.flags if "et d'abord" in f), "").partition("et d'abord")[2]
        self.assertIn("VINTED", first(statement(*self.WORK, *clothes)))
        self.assertEqual("", first(statement(*clothes, activity="Vente de vêtements")))

    def test_a_voucher_for_somebody_close(self):
        """Of the payer: « pour mon copain » says whom the client offers it to."""
        self.total(statement(*self.WORK, ("2026-12-18", "VIR INST DE MLLE BRIAND CLOE - bon cadeau tatouage pour mon copain", 120.0)), 750.0)
        self.total(statement(*self.WORK, ("2026-12-18", "VIR INST DE MLLE BRIAND CLOE - polycopies que tu m'as imprimes", 9.0)), 630.0)


class NumbersOfSomebodyElse(Private):
    """« DL-2026-05 »: the invoices of another trade, paid on the joint account. The quarters declared without most of them settle the last one, which no declaration covers yet."""
    ROOFS = [("2026-01-21", "VIR SCI BELLEVUE {}02 REPARATION TOITURE", 1480.0), ("2026-03-31", "VIR M AUCOUTURIER GUY SOLDE COUVERTURE {}05", 3150.0), ("2026-05-12", "VIR COMMUNE DE BRESSOL {}09 GOUTTIERES EGLISE", 1960.0)]
    QUARTERS = [("T1", 1500.0), ("T2", 1500.0)]
    LAST = ("VIR SCI BELLEVUE {}19 VELUX", "VIR SARL HABITAT DU PHARE {}19", "VIR M ROUX ANTONIN {}19 DEMOUSSAGE TOIT", "VIREMENT DE GARAGE LUMEN REFERENCE : {}21")

    def test_one_decision_for_the_series(self):
        for number in ("DL-2026-", "DL2026-", "DL 2026-", "D-26-", "TOIT-", "DL26/"):
            for label in self.LAST:
                with self.subTest(label, number=number):
                    label = label.format(number)
                    res = year(*[(d, l.format(number), a) for d, l, a in self.ROOFS], ("2026-12-09", label, 940.0), urssaf=self.QUARTERS, **POTTERY)
                    self.total(res, 3000.0)
                    self.assertTrue([f for f in res.flags + res.info if label in f or "et 1 autre" in f], (res.flags, res.info))

    def test_what_still_counts(self):
        """The number that the user writes, an invoice word alone, one number that is not of the series, and a series that was declared."""
        for last in ("VIR SCI BELLEVUE FACTURE 2026-19", "VIR SCI BELLEVUE F-2026-19", "VIR SCI BELLEVUE BOLS GRES", "VIR SCI BELLEVUE AB-2026-19"):
            with self.subTest(last):
                self.total(year(*[(d, l.format("DL-2026-"), a) for d, l, a in self.ROOFS], ("2026-12-09", last, 940.0), urssaf=self.QUARTERS, **POTTERY), 3940.0)
        orders = [("2026-01-21", "VIR SARL HABITAT DU PHARE BC-2026-02", 480.0), ("2026-02-21", "VIR SCI BELLEVUE BC-2026-05", 150.0), ("2026-05-12", "VIR SARL HABITAT DU PHARE BC-2026-09", 360.0), ("2026-12-09", "VIR M ROUX ANTONIN BC-2026-19", 90.0)]
        self.total(year(*orders, urssaf=[("T1", 2130.0), ("T2", 1860.0)], **POTTERY), 4080.0)


class AVehicle(Private):
    """A number plate next to « achat » is the sale of a vehicle, for who lets vans as well. A plate alone may be the car that was mended or let."""
    def test_a_plate(self):
        for label in ("achat fourgon Master AB-114-KD", "VIR INST M MOREL JULIEN ACHAT FOURGON MASTER AB 114 KD", "VIR SEPA MOREL JULIEN VENTE CAMION AB114KD", "VIR M MOREL JULIEN ACHAT RENAULT MASTER AB-114-KD", "VIR M MOREL JULIEN CESSION VEHICULE 4471 XB 35"):
            with self.subTest(label):
                self.left_out(label, 3400.0, asked=True, **VANS)
                self.left_out(label, 3400.0, **GARDENS)

    def test_what_still_counts(self):
        sells = trade("Achat et vente de véhicules d'occasion", "Véhicule d'occasion", "BIC_VENTES", price=2000.0)
        self.total(year(("2026-06-15", "VIR M MOREL JULIEN ACHAT FOURGON MASTER AB-114-KD", 3400.0), **sells), 15400.0)
        for label in ("VIR M MOREL JULIEN LOCATION FOURGON AB-114-KD", "VIR M MOREL JULIEN FOURGON MASTER WEEK END", "VIR M MOREL JULIEN SOLDE LOCATION MASTER AB 114 KD"):
            self.counts(label, 340.0, **VANS)
        for label in ("VIR M MOREL JULIEN VIDANGE CLIO AB-114-KD", "VIR M MOREL JULIEN AB-114-KD PLAQUETTES"):
            self.counts(label, 140.0, **trade("Mécanique automobile à domicile", "Vidange et plaquettes"))


if __name__ == "__main__":
    unittest.main()
