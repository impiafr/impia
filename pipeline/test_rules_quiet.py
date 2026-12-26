"""Ordinary years: what the papers answer is not asked. Each case comes with its neighbours, and with the one where the papers do not answer and the question stays.
Seam: rules.compute. The boxes were worked out on paper first. Names, numbers and amounts are fictitious."""
import unittest
from pipeline import rules
from pipeline.schema import Issuer
from pipeline.test_rules_money import FEES, bank, inv, year_of
from pipeline.test_rules_payments import Payments, bought, declared, work
from pipeline.test_rules_defaut import FAMILIES, monthly, year
from pipeline.test_rules_private import CARS, Private, TRADES, WOOD

GARDENER = Issuer("Clara EXEMPLAIRE", "Entretien de jardins", "")


class TheLabelSaysWhichInvoice(Payments):
    """The month, the last figures of the numbers, how many cheques, the name of the firm: the transfer is matched, and nobody is asked about the invoice."""
    def paid(self, want, docs, *money, more=()):
        res = self.boxes(want, *docs, bank(*money, *FEES), *more)
        self.not_asked(res, "sans encaissement", "sans facture", "rapprochée")
        return res

    def test_the_month_that_it_names(self):
        """Same client, same price each month: June is not paid by « OCT », and July by « JUIN + JUILLET »."""
        months = {6: "juin", 7: "juillet", 10: "octobre"}
        docs = [work(f"26-{m}", f"2026-{m:02d}-28", "SCI Les Tilleuls", 240.0, label=f"Entretien, {name} 2026", iss=GARDENER) for m, name in months.items()]
        for joined, alone in (("JUIN + JUILLET", "OCT"), ("JUIN JUILLET", "OCTOBRE 2026"), ("JUIN/JUILLET 2026", "ENTRETIEN OCT.")):
            with self.subTest(joined):
                res = self.paid({"5KP": 720.0}, docs, ("2026-08-11", f"VIR SCI LES TILLEULS {joined}", 480.0), ("2026-11-05", f"VIR SCI LES TILLEULS {alone}", 240.0))
                self.assertEqual({r.date for r in res.receipts if "26-10" in r.source}, {"2026-11-05"})
        # the month of the transfer, not of the work: no other invoice has it, and the oldest one is paid as before
        self.paid({"5KP": 240.0}, docs[:1], ("2026-07-09", "VIR SCI LES TILLEULS JUILLET", 240.0))

    def test_the_end_of_each_number(self):
        docs = [work(f"2026-{k:03d}", f"2026-03-{10 + k}", "Cabinet d'avocats Pelloux", a, iss=GARDENER) for k, a in ((3, 55.0), (4, 294.0), (5, 70.0))]
        for label in ("VIR SELARL PELLOUX TRADUCTIONS 003 004 005", "VIR PELLOUX FACTURES 3, 4 ET 5", "VIR SELARL PELLOUX 3+4+5"):
            with self.subTest(label):
                self.paid({"5KP": 419.0}, docs, ("2026-04-23", label, 419.0))
        for label, amount in (("VIR SELARL PELLOUX TRADUCTIONS 003 004 005", 400.0), ("VIR SARL DUBREUIL 003 004 005", 419.0), ("VIR SELARL PELLOUX TRADUCTIONS", 419.0)):       # another amount, another payer, no number
            with self.subTest(label, amount=amount):
                res = self.boxes({"5KP": amount}, *docs, bank(("2026-04-23", label, amount), *FEES))
                self.told(res, "sans facture correspondante")

    def test_the_cheques_of_a_group(self):
        """« 9 x 95 € », paid by six cheques, then by three."""
        group = work("SK-02", "2026-02-10", "Élèves du cours du mardi (9 personnes)", 855.0, label="Trimestre, 9 x 95 €", iss=GARDENER)
        other = work("SK-01", "2026-02-02", "Association du Port", 360.0, iss=GARDENER)
        told = ("2026-02-20", "VIR ASSOCIATION DU PORT SK-01", 360.0)
        res = self.paid({"5KP": 1215.0}, [group, other], told, ("2026-02-17", "REMISE CHEQUES 2210047 6 CHQ", 570.0), ("2026-03-03", "REMISE CHEQUES 2210048 3 CHQ", 285.0))
        self.done(res, "SK-02", "570,00 €", "285,00 €")
        for slips in ((("6 CHQ", 570.0), ("3 CHQ", 280.0)), (("6 CHQ", 600.0), ("3 CHQ", 255.0)), (("", 570.0), ("", 285.0))):          # another sum, another price for each, no number of cheques
            with self.subTest(slips):
                res = self.boxes({"5KP": 360.0 + sum(a for _, a in slips)}, group, other, bank(told, *[(f"2026-03-{3 + k:02d}", f"REMISE CHEQUES 221004{k} {n}", a) for k, (n, a) in enumerate(slips)], *FEES))
                self.told(res, "sans facture correspondante")

    def test_one_cheque_glued_to_its_slip(self):
        for label in ("REMCHQ 0000417", "REMCHQ REF10044R01", "REMCHQ 0000417 1 CHQ"):
            with self.subTest(label):
                self.done(self.paid({"5KP": 1120.0}, [work("26-07", "2026-06-23", "Laura Bonnet et Mehdi Cherif", 1120.0)], ("2026-06-29", label, 1120.0)), "26-07", "chèque")

    def test_the_firm_in_other_words(self):
        """The name on the sign and the one on the account, or the abbreviations of a public office: the amount is the one of the only open invoice."""
        for client, label in (("Escape Game La Crypte", "Virement de la part de LA CRYPTE SASU seo local"), ("Collège Jeanne-Tussaud", "VIREMENT DE AGENT COMPTABLE CLG J TUSSAUD REFERENCE : MANDAT 412 DICOS"),
                              ("Lycée professionnel Edgar Vasseur", "VIR DRFIP LP E VASSEUR MANDAT 88"), ("Boulangerie Le Fournil d'Adèle", "VIR SEPA SARL FOURNIL ADELE"), ("Agence Kerjean, Lorient", "VIREMENT EN VOTRE FAVEUR AGENCE KERJEAN APPORT AFFAIRE P1")):
            with self.subTest(label):
                self.paid({"5KP": 380.0}, [work("2026-06", "2026-04-08", client, 380.0, label="Fiche et avis")], ("2026-04-20", label, 380.0))
        for client, label in (("Escape Game La Crypte", "VIR SAS GAME DISTRIBUTION"), ("Collège Jeanne-Tussaud", "VIR MME VASSEUR JEANNE"), ("Escape Game La Crypte", "VIR SASU LUMEN CONSEIL"),
                              ("Hôtel de la Plage", "VIR SARL TABAC PLAGE"), ("Centre hospitalier de Valbrune", "VIR TRESOR PUBLIC VALBRUNE")):      # a word that says nothing, or nobody
            with self.subTest(label):
                res = self.boxes({"5KP": 380.0}, work("2026-06", "2026-04-08", client, 380.0, label="Fiche et avis"), bank(("2026-04-20", label, 380.0), *FEES))
                self.told(res, "380,00 €", "à confirmer")


FIRMS_ONLY = dict(clients=("Studio Pavot SARL", "Agence Lumen"))
QUARTERS = [("T1", "BNC", 1000.0), ("T2", "BNC", 1000.0), ("T3", "BNC", 1000.0)]


class PersonalMoneyThatNamesItself(Private):
    """The label, or another line of the statement, says what the money is: nothing is asked."""
    def test_a_salary_every_month(self):
        """The State writes the place between « PAIE » and the month; a client may become the employer."""
        for label in ("DRFIP OCCITANIE - PAIE UT3 {m:02d}2026", "VIR DDFIP DE L AIN PAIE COLLEGE {m:02d}/2026"):
            res = year(*[(f"2026-{m:02d}-03", label.format(m=m), 1790.12) for m in range(1, 13)], **TRADES[0])
            self.total(res, 3000.0)
            self.assertFalse([f for f in res.flags if "PAIE" in f], res.flags)
        hired = [(f"2026-{m:02d}-28", f"VIR SEPA RECU /DE AGENCE LUMEN /MOTIF SALAIRE {name} 2026 /REF PAIE2026{m:02d}", 1999.66) for m, name in ((9, "SEPT"), (10, "OCT"), (11, "NOV"), (12, "DEC"))]
        res = year(*hired, **FIRMS_ONLY)
        self.total(res, 3000.0)
        self.assertFalse([f for f in res.flags if "SALAIRE" in f], res.flags)
        for labels in (["VIR AGENCE LUMEN SALAIRE MARS"], ["VIR AGENCE LUMEN GESTION SALAIRES MARS", "VIR AGENCE LUMEN GESTION SALAIRES AVRIL", "VIR AGENCE LUMEN GESTION SALAIRES MAI"]):      # once, or the name of a work: asked
            res = year(*[(f"2026-0{4 + k}-02", label, 700.0) for k, label in enumerate(labels)], **FIRMS_ONLY)
            self.assertTrue([f for f in res.flags if "SALAIRE" in f], res.flags)

    def test_a_meal_shared(self):
        for label, amount in (("VIR INST Lou Peyrelongue resto chinois", 17.5), ("VIR INST RECU /DE CHLOE FERRARI /MOTIF RESTO SAMEDI", 18.0), ("Paiement de LEA FERRANDI : resto fado + tram", 38.6), ("LEO MARTIGNAC - Resto + Airbnb", 118.5)):
            for kw in (FIRMS_ONLY, TRADES[0], CARS):
                with self.subTest(label, trade=kw.get("activity")):
                    self.left_out(label, amount, asked=False, **kw)
        cook = dict(clients=FAMILIES, label="Repas pour dix", category="BIC_SERVICES", activity="Traiteur à domicile", price=80.0)
        self.total(year(("2026-06-15", "VIR M LUC GARNIER RESTO SAMEDI", 90.0), **cook), 570.0)
        self.assertTrue([f for f in year(("2026-06-15", "VIR M LUC GARNIER RESTO", 690.0), **TRADES[0]).flags if "RESTO" in f], "as much as the work: asked")

    def test_a_refund_of_what_was_bought(self):
        """The shop or the airline that the user paid before: the refund is not a sale, whoever they are."""
        for spent, back in (("CB MOBIPARTS LYON 04/06/26", "VIR SEPA MOBIPARTS LYON AVOIR RETOUR ECRAN DEFECTUEUX"), ("Paiement TAP Air Portugal", "Remboursement TAP Air Portugal"), ("FACTURE CARTE DU 040626 GARDEN OUTILS CARTE 4974", "VIR GARDEN OUTILS REMBOURSEMENT CDE 8841"),
                            ("PRLV SEPA SMARTBOX ECH/040626", "VIR SMARTBOX REMBT"), ("CB AMAZON EU 040626", "VIR AMAZON EU REMBOURSEMENT")):
            for kw in ({}, FIRMS_ONLY, WOOD):
                with self.subTest(back, trade=kw.get("activity")):
                    res = year(("2026-06-04", spent, -170.81), ("2026-06-15", back, 58.8), **kw)
                    self.assertFalse([f for f in res.flags if back in f], res.flags)
                    self.assertTrue([f for f in res.info if back in f], res.info)
        for spent, back, amount in (("CB MOBIPARTS LYON 04/06/26", "VIR SEPA MOBIPARTS LYON AVOIR RETOUR ECRAN DEFECTUEUX", 280.0), ("CB ESSENCE", "VIR GARDEN OUTILS REMBOURSEMENT CDE 8841", 58.8), ("CB AGENCE LUMEN", "VIR AGENCE LUMEN REMBOURSEMENT FRAIS", 58.8)):      # more than was paid, another shop, a client
            with self.subTest(back, amount=amount):
                res = year(("2026-06-04", spent, -170.81), ("2026-06-15", back, amount), **FIRMS_ONLY)
                self.assertTrue([f for f in res.flags if back in f], (res.flags, res.info))

    def test_a_tax_given_back_is_no_purchase(self):
        for spent, back in (("PRELEVEMENT DGFIP TVA CA12 ACPTE", "VIR SEPA DGFIP REMB IMPOT REVENUS"), ("PRLV URSSAF ILE DE FRANCE", "VIR URSSAF ILE DE FRANCE REMBOURSEMENT TROP PERCU")):
            with self.subTest(back):
                res = year(("2026-05-04", spent, -900.0), ("2026-06-15", back, 533.0), **FIRMS_ONLY)
                self.total(res, 3000.0)
                self.assertFalse([f for f in res.info if "achat" in f], res.info)

    def test_a_private_sale_a_kitty_a_welcome_bonus(self):
        for label, amount in (("VIR INST DEWAELE JULIE TABLE BASSE LBC", 45.0), ("VIR INST LUC GARNIER LBC VELO", 90.0), ("LEETCHI SA - Cagnotte Mariage Lea et Julien", 2340.0), ("VIR SEPA LE POT COMMUN CAGNOTTE NAISSANCE", 310.0),
                              ("VIR SEPA BOURSOBANK PRIME DE BIENVENUE", 80.0), ("VIR FORTUNEO OFFRE DE BIENVENUE", 100.0)):
            for kw in (FIRMS_ONLY, TRADES[1]):
                with self.subTest(label, trade=kw.get("activity")):
                    self.left_out(label, amount, asked=False, **kw)
        flea = dict(clients=FAMILIES, label="Lampe", category="BIC_VENTES", activity="Brocante, meubles anciens")
        self.counts("VIR INST DEWAELE JULIE TABLE BASSE LBC", 45.0, **flea)
        self.counts("VIR SEPA BIENVENUE CHEZ NOUS SARL", 80.0, **FIRMS_ONLY)

    def test_in_other_languages(self):
        for label, amount in (("Hausverwaltung Kehl Lindner - Rueckzahlung Mietkaution Hauptstr. 14", 1150.0), ("VIR SEPA CARMEN RUIZ DEVOLUCION FIANZA PISO", 500.0), ("VIR SEPA JOHN SMITH RENT DEPOSIT REFUND", 700.0), ("VIR SEPA RECU /DE SR OLIVEIRA MANUEL /MOTIF PRENDA MANA BEIJOS PAI", 120.0),
                              ("Techniker Krankenkasse - Beitragserstattung 2025", 94.2)):
            for kw in (FIRMS_ONLY, TRADES[0]):
                with self.subTest(label, trade=kw.get("activity")):
                    self.left_out(label, amount, asked=False, **kw)
        for label in ("VIR SEPA CARMEN RUIZ PRENDA", "VIR SEPA BESOS DISENO SL", "VIR DEPOSIT PHOTOS INC"):
            self.counts(label, 150.0)

    def test_a_relative(self):
        """The parents who help with the rent, and a grandmother when a client has the same name."""
        ines = dict(name="Ines Montagnon", **FIRMS_ONLY)
        self.left_out("VIR SEPA RECU /DE M OU MME MONTAGNON /MOTIF AIDE LOYER JANVIER /REF NOTPROVIDED", 300.0, asked=False, day="2026-01-15", **ines)
        self.left_out("VIR SEPA RECU /DE M OU MME MONTAGNON", 300.0, asked=True, **ines)
        for label in ("VIR RECU 6153390017 DE: PETIT JACQUELINE MOTIF: POUR TES 30 ANS MAMIE", "VIR SEPA PETIT JACQUELINE BISOUS DE MAMIE"):
            with self.subTest(label):
                self.left_out(label, 200.0, asked=False, name="Kevin Petit", clients=("Boulangerie Petit", "Agence Lumen"))
        self.counts("VIR SEPA BOULANGERIE PETIT 2026-02", 500.0, name="Kevin Petit", clients=("Boulangerie Petit", "Agence Lumen"))

    def test_a_public_aid_when_the_declarations_are_reached(self):
        label, teacher = "EVI REGION NOUVELLE AQUITAINE AIDE EQUIPEMENT DOSSIER 702372", "VIREMENT DE MGEN REFERENCE : PRESTATIONS"
        reached = [("T1", 1500.0), ("T2", 1500.0)]
        for credit, amount in ((label, 800.0), (teacher, 21.6)):
            res = year(("2026-06-15", credit, amount), urssaf=reached, **FIRMS_ONLY)
            self.total(res, 3000.0)
            self.assertFalse([f for f in res.flags if credit in f], res.flags)
        self.assertTrue([f for f in year(("2026-06-15", label, 800.0), **FIRMS_ONLY).flags if label in f], "nothing says what was declared")
        company = year(("2026-06-15", "VIR SEPA NOVEMBRE CONSEIL SARL", 800.0), urssaf=reached, **FIRMS_ONLY)
        self.assertTrue([f for f in company.flags if "NOVEMBRE CONSEIL" in f], "a company is asked about, whatever was declared")


class WhatThePapersAnswer(Payments):
    """Another paper of the pile answers the question that a movement or an invoice raises."""
    def test_the_advance_of_the_urssaf(self):
        """The « avance immédiate » pays the whole invoice of a private client."""
        docs = [work("26-04", "2026-02-20", "Mme Colette Arnoux", 200.0, iss=GARDENER), work("26-05", "2026-02-28", "Syndic Lavandou Gestion", 310.0, iss=GARDENER)]
        advance = ("2026-02-26", "VIR SEPA RECU /DE URSSAF PACA /MOTIF AVANCE IMMEDIATE TIERS PRESTATION /REF AICI2320408", 200.0)
        res = self.boxes({"5KP": 510.0}, *docs, bank(advance, ("2026-03-12", "VIR SYNDIC LAVANDOU GESTION 26-05", 310.0), *FEES))
        self.not_asked(res, "AVANCE IMMEDIATE", "sans encaissement")
        res = self.boxes({"5KP": 510.0}, docs[1], bank(advance, ("2026-03-12", "VIR SYNDIC LAVANDOU GESTION 26-05", 310.0), *FEES))
        self.told(res, "AVANCE IMMEDIATE", "200,00 €")          # no invoice explains it

    def test_the_card_terminal_in_january(self):
        """Its paper of January gives the payouts of the month to the cent: these cards were taken in January."""
        osteo = Issuer("Clara EXEMPLAIRE", "Ostéopathe", "")
        note = work("H-1", "2026-02-06", "Rugby Club Fictif", 390.0, cat="BNC", iss=osteo, label="Consultation d'ostéopathie")
        paper = bought("SU-2601", "2026-01-31", "SumUp Limited", 27.3, "Commissions janvier 2026 : encaissements par carte 1 560,00 EUR, commission 1,75 % 27,30 EUR, net vire 1 532,70 EUR", vat=0.0)
        money = [("2026-01-12", "VIR SEPA SUMUP PID 842138 PAYOUT", 412.65), ("2026-01-19", "VIR SEPA SUMUP PID 842145 PAYOUT", 589.5), ("2026-01-26", "VIR SEPA SUMUP PID 842152 PAYOUT", 530.55), ("2026-02-24", "VIR RUGBY CLUB FICTIF H-1", 390.0)]
        res = self.boxes({"5HQ": 1950.0}, note, paper, bank(*money, *FEES))
        self.not_asked(res, "31/12/2025")
        for other in ((), (bought("SU-2601", "2026-01-31", "SumUp Limited", 27.3, "Commissions janvier 2026 : encaissements par carte 1 660,00 EUR, commission 27,30 EUR, net vire 1 632,70 EUR", vat=0.0),)):       # no paper, or one that is about more money
            self.assertTrue([f for f in rules.compute([note, *other, bank(*money, *FEES)], 2026, vl=False).flags if "31/12/2025" in f])

    def test_the_health_insurance_pays_a_nurse(self):
        nurse = Issuer("Clara EXEMPLAIRE", "Infirmière libérale", "")
        home = work("EK-01", "2026-01-31", "EHPAD Résidence Fictive", 660.0, cat="BNC", iss=nurse, label="Vacations infirmières")
        care = [("2026-02-03", "VIREMENT EN VOTRE FAVEUR CPAM DU FINISTERE ACTES LOT 612 030126", 1250.0), ("2026-02-10", "VIREMENT EN VOTRE FAVEUR HARMONIE MUTUELLE TIERS PAYANT 0004471820", 210.0), ("2026-02-11", "VIREMENT EN VOTRE FAVEUR VIAMEDIS TP 26-0418873", 90.0)]
        res = self.boxes({"5HQ": 2210.0}, home, bank(("2026-02-15", "VIR EHPAD RESIDENCE FICTIVE EK-01", 660.0), *care, *FEES))
        self.not_asked(res, "CPAM", "MUTUELLE", "VIAMEDIS")
        self.done(res, "3 versements", "1 550,00 €", "CPAM DU FINISTERE")
        res = self.boxes({"5HQ": 2305.0}, home, bank(("2026-02-15", "VIR EHPAD RESIDENCE FICTIVE EK-01", 660.0), *care, ("2026-02-20", "VIR MME LE GOFF JEANNE", 95.0), *FEES))
        self.told(res, "MME LE GOFF JEANNE", "95,00 €", "à confirmer")          # a patient without an invoice is

    def test_an_invoice_replaced_by_another(self):
        """A draft with the same number, or the same work billed again the next day with another number: only one of the two was paid."""
        for first, second, label in ((work("26-04", "2026-03-06", "Éditions Bris de Lame", 1480.0), work("26-04", "2026-03-09", "Éditions Bris de Lame", 1560.0), "VIR EDITIONS BRIS DE LAME 26-04"),
                                     (work("26-06", "2026-06-15", "Radio Drôme Libre", 1560.0), work("26-07", "2026-06-16", "Association Radio Drôme Libre", 1560.0), "Virement de ASSO RADIO DROME LIBRE (26-07)")):
            with self.subTest(label):
                first.source_file = "brouillon.pdf"
                res = self.boxes({"5KP": 1560.0}, first, second, bank(("2026-07-06", label, 1560.0), *FEES))
                self.not_asked(res, "sans encaissement")
                self.done(res, first.invoice.number, "remplacée", "non comptée")
        for second in (work("26-07", "2026-07-15", "Radio Drôme Libre", 1560.0), work("26-07", "2026-06-16", "Studio Pavot", 1560.0), work("26-07", "2026-06-16", "Radio Drôme Libre", 1560.0, label="Dépose")):      # a month later, another client, another work
            with self.subTest(second.invoice.client, date=second.invoice.date):
                res = self.boxes({"5KP": 1560.0}, work("26-06", "2026-06-15", "Radio Drôme Libre", 1560.0), second, bank(("2026-07-20", f"VIR {second.invoice.client} 26-07", 1560.0), *FEES))
                self.told(res, "26-06", "sans encaissement")

    def test_an_unpaid_invoice_when_the_declarations_are_reached(self):
        docs = [work("26-1", "2026-01-16", "SAS Habitat Fictif", 1750.0), work("26-2", "2026-04-22", "Camille Jégo et Rémi Tanguy", 608.0), work("26-3", "2026-10-02", "M. Rémi Vidal", 620.0)]
        money = [("2026-02-01", "VIR SAS HABITAT FICTIF 26-1", 1750.0), ("2026-10-15", "VIR M VIDAL REMI 26-3", 620.0)]
        res = self.boxes({"5KP": 2370.0}, *docs, bank(*money, *FEES), declared(("T1", "BIC_SERVICES", 1750.0), ("T4", "BIC_SERVICES", 620.0)))
        self.not_asked(res, "26-2")
        self.done(res, "26-2", "608,00 €", "non comptée", "Urssaf")
        for said in ((), (declared(("T1", "BIC_SERVICES", 1750.0)),), (declared(("T1", "BIC_SERVICES", 1750.0), ("T2", "BIC_SERVICES", 608.0), ("T4", "BIC_SERVICES", 620.0)),)):          # nothing, half a year, or this invoice declared
            res = rules.compute([*docs, bank(*money, *FEES), *said], 2026, vl=False)
            self.assertTrue([f for f in res.flags if "26-2" in f or "608,00" in f], res.flags)

    def test_a_part_paid_before_or_after_the_year(self):
        """The balance of a job of last year, and the first payments of a job of December: the rest counts in another year."""
        old, new, plain = work("25-19", "2025-11-24", "M. et Mme Brémond", 6000.0), work("26-12", "2026-11-23", "Mme Geneviève Caillaud", 4200.0), work("26-05", "2026-04-02", "Studio Pavot", 900.0)
        money = [("2026-01-14", "VIR M OU MME BREMOND SOLDE FACT 25-19", 1800.0), ("2026-11-25", "VIR MME CAILLAUD GENEVIEVE ACOMPTE 30 PCT 26-12", 1260.0), ("2026-12-17", "VIR MME CAILLAUD GENEVIEVE 2E VERSEMENT 26-12", 1680.0), ("2026-04-20", "VIR STUDIO PAVOT 26-05", 900.0)]
        res = self.boxes({"5KP": 5640.0}, old, new, plain, bank(*money, *FEES))
        self.not_asked(res, "25-19", "26-12")
        self.done(res, "25-19", "26-12", "1 800,00 €", "2 940,00 €")
        late = [*money[:3], ("2026-04-20", "VIR STUDIO PAVOT 26-05", 700.0)]
        self.told(self.boxes({"5KP": 5440.0}, old, new, plain, bank(*late, *FEES)), "26-05", "Si le reste")          # in April, with eight months to pay the rest
        self.told(self.boxes({"5KP": 1260.0}, new, bank(money[1], FEES[0])), "26-12", "Si le reste")          # nothing read after November


if __name__ == "__main__":
    unittest.main()


class OrdinaryWords(Private):
    """The words of the private lists that a client also writes: the credit counts, and stays asked."""
    def test_what_is_bought_is_not_what_it_is_for(self):
        """« ACHAT CANAPE » is a sofa, « ACHAT HOUSSE CANAPE » a cover; « VENTE 205 » may be the number of a sale."""
        sewing = dict(clients=FAMILIES, label="Retouche", category="BIC_SERVICES", activity="Couture et retouches")
        for label, kw in (("VIR MME AUBIN LEA ACHAT HOUSSE CANAPE", sewing), ("VIR MME AUBIN LEA VENTE COUSSINS CANAPE", sewing), ("VIR M BARBOTIN JOEL ACHAT PNEUS CLIO", CARS), ("VIR MME AUBIN LEA VENTE N 205", TRADES[2]), ("VIR M LUC GARNIER ACHAT 300", TRADES[2]),
                          ("VIR SAS GARAGE DU PORT VENTE VEHICULES", {"clients": ("Studio Pavot SARL",)})):
            with self.subTest(label):
                self.assertTrue([f for f in self.counts(label, 150.0, **kw).flags if label in f])
        for label, amount in (("VIR M MOREL JULIEN ACHAT CANAPE", 650.0), ("VIR M MOREL JULIEN ACHAT DE LA PEUGEOT 206", 1500.0), ("VIR M MOREL JULIEN VENTE DE VOTRE VELO", 180.0), ("VIR M MOREL JULIEN 2 CHAISES LEBONCOIN", 40.0)):
            with self.subTest(label):
                self.left_out(label, amount, asked=False, **sewing)

    def test_who_sells_goods_may_sell_a_table(self):
        pots = dict(clients=FAMILIES, label="Bol en grès", category="BIC_VENTES", activity="Céramique d'art")
        clothes = dict(clients=FAMILIES, label="Robe", category="BIC_VENTES", activity="Achat et revente de vêtements")
        for label, kw in (("VIR MME AUBIN LEA ACHAT TABLE BASSE CERAMIQUE", pots), ("VIR MME AUBIN LEA VENTE POUSSETTE", clothes)):
            with self.subTest(label):
                self.assertTrue([f for f in self.counts(label, 150.0, **kw).flags if label in f])

    def test_a_thing_of_the_trade_is_asked(self):
        """A decorator buys tables for the clients; a gardener who sells a mower sells their own."""
        for label, activity in (("VIR MME AUBIN LEA ACHAT MEUBLES", "Décoratrice d'intérieur"), ("VIR MME AUBIN LEA ACHAT TABLE ET CHAISES", "Architecte d'intérieur")):
            with self.subTest(label):
                self.assertTrue([f for f in self.counts(label, 150.0, clients=FAMILIES, label="Projet", category="BIC_SERVICES", activity=activity).flags if label in f])
        self.left_out("VIR MME AUBIN LEA ACHAT TONDEUSE", 150.0, asked=False, clients=FAMILIES, label="Projet", category="BIC_SERVICES", activity="Entretien de jardins")

    def test_an_outing_that_is_the_work(self):
        coach, photos, pets, garden = (dict(clients=FAMILIES, label=label, category=category, activity=activity) for label, category, activity in (("Séance", "BNC", "Coach sportif"), ("Reportage", "BIC_SERVICES", "Photographe"),
                                       ("Garde de chat", "BIC_SERVICES", "Garde d'animaux à domicile"), ("Tonte", "BIC_SERVICES", "Entretien de jardins")))
        for label, kw in (("VIR MME AUBIN LEA SKI", coach), ("VIR MME AUBIN LEA RANDO", coach), ("VIR M LUC GARNIER PISCINE", coach), ("VIR M LUC GARNIER CONCERT", photos), ("VIR MME AUBIN LEA WEEK END MARIAGE", photos), ("VIR MME AUBIN LEA VACANCES", pets),
                          ("VIR MME AUBIN LEA WEEKEND", pets), ("VIR MME AUBIN PISCINE ET HAIE", garden)):
            with self.subTest(label):
                self.assertTrue([f for f in self.counts(label, 150.0, **kw).flags if label in f])
        for label, kw in (("VIR MME AUBIN LEA PART SKI", garden), ("VIR M LUC GARNIER RESTO ET CINE", photos), ("VIR M LUC GARNIER WEEK END ET ESSENCE", garden), ("VIR MME AUBIN LEA RACLETTE", coach)):
            with self.subTest(label):
                self.left_out(label, 45.0, asked=False, **kw)


class NothingIsKept(unittest.TestCase):
    def test_no_label_stays_in_memory(self):
        """A cache of the module would hold the bank labels of one user after the answer."""
        self.assertEqual([name for name, it in vars(rules).items() if hasattr(it, "cache_info")], [])
