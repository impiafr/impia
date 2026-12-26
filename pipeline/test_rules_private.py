"""Money that is not turnover: the family, the other accounts of the user, public bodies, private sales, winnings, deposits to give back, and series.
Each wording comes with its neighbours and with the ones that must still count. Seam: rules.compute. All names are invented."""
import unittest
from pipeline import rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap
from pipeline.test_rules_credits import statement
from pipeline.test_rules_defaut import Base, FAMILIES, FIRMS, LESSONS, NAME, inv, monthly, year

WORK = [("2026-01-09", "VIR MME DELORME ODILE SEANCE JANVIER", 60.0), ("2026-05-22", "VIR INST AICHA DORVAL", 80.0), ("2026-08-17", "VIR CABINET LORMEL", 310.0)]      # 450 €


class Private(Base):
    def left_out(self, label, amount=300.0, /, asked=None, day="2026-06-15", **kw):
        """Not in the box, with invoices (`kw` of year) or without, and said. `asked`: by a question, or only as information."""
        res = year((day, label, amount), **kw) if "clients" in kw else statement(*WORK, (day, label, amount), **kw)
        self.total(res, 3000.0 if "clients" in kw else 450.0)
        self.assertTrue(any(a["label"] == label for a in res.aside), (label, res.flags))
        if asked is not None:
            self.assertEqual(bool([f for f in res.flags if label in f]), asked, (label, res.flags, res.info))
        return res

    def counts(self, label, amount=300.0, /, day="2026-06-15", part=None, **kw):
        res = year((day, label, amount), **kw) if "clients" in kw else statement(*WORK, (day, label, amount), **kw)
        self.total(res, (3000.0 if "clients" in kw else 450.0) + (amount if part is None else part))
        return res


class TheFamilyName(Private):
    """The last name of the user in a wording: not a sale, unless an invoice, the trade or a company says so."""
    def test_wherever_the_bank_writes_it(self):
        for label in ("Virement de la part de VASYL KOVALENKO", "VIR SEPA KOVALENKO VASYL", "VIR M KOVALENKO VASYL", "VIR SEPA RECU /DE KOVALENKO VASYL /MOTIF /REF NOTPROVIDED", "VIREMENT EN VOTRE FAVEUR DE KOVALENKO ANNA", "VIR RECU 4410 DE: M KOVALENKO VASYL MOTIF: VIREMENT",
                      "VIR INST NDIAYE OUSMANE POUR KOVALENKO", "VIR MME BONDAR NATALIYA CADEAU KOVALENKO", "VIR JEAN PIERRE KOVALENKO"):
            for name in ("Olena Kovalenko", "Olena KOVALENKO", "MME KOVALENKO OLENA", "OLENA KOVALENKO", "Olena Kovalenko - Entrepreneur individuel"):
                with self.subTest(label, name=name):
                    self.left_out(label, name=name)
            self.left_out(label, name="Olena Kovalenko", **LESSONS)

    def test_what_still_counts(self):
        for label, name in (("VIR KOVALENKO CONSTRUCTION SARL", "Olena Kovalenko"), ("VIR KOVALENKO PLOMBERIE", "Olena Kovalenko"), ("VIR CABINET ROCHE HONORAIRES KOVALENKO", "Olena Kovalenko"), ("VIR STUDIO DU PORT KOVALENKO", "Olena Kovalenko"), ("VIR SEPA RECU /DE EDITIONS DU PHARE /MOTIF KOVALENKO", "Olena Kovalenko"),
                            ("VIR M KOVALENKO VASYL FACTURE 12", "Olena Kovalenko"), ("VIR RECU DE: MME DURAND LEA POUR: OLENA KOVALENKO", "Olena Kovalenko"),
                            ("VIR SEPA THOMAS LEROUX", "Julie Thomas"), ("VIR SEPA MARTIN DELORME", "Paul Martin"), ("VIR SEPA PETIT BATEAU", "Camille Petit"), ("VIR MME DURAND OLENA", "Olena Kovalenko")):
            with self.subTest(label):
                self.counts(label, name=name)
                self.counts(label, name=name, **LESSONS)
        self.counts("VIR SEPA MARTIN DELORME", name="M PAUL MARTIN")
        self.counts("VIR MME DURAND CLAIRE", name="MME CLAIRE VASSEUR")            # in capitals, a common first name tells which word is the last name

    def test_the_other_holder_of_a_joint_account(self):
        joint = Document("joint.pdf", "bank_statement", Issuer("M EXEMPLAIRE OU MME FERREIRA", "", ""), bank=BankStatement(2026, [BankLine("2026-06-15", "VIR MME FERREIRA LUCINDA", 150.0), BankLine("2026-06-16", "PRLV TELECOM", -20.0)]))
        self.total(year(more=[joint], **LESSONS), 3000.0)
        for name in ("M DIALLO IBRAHIMA OU MME VASSEUR LEA", "M DA COSTA ANTONIO"):
            with self.subTest(name):
                self.left_out("VIR MME DIALLO AWA" if "DIALLO" in name else "VIR MME DA COSTA AWA", name=name)

    def test_a_relative_who_is_a_client_too(self):
        """An uncle orders once: his invoice and what names the work count, the rest is his money. A payment that has the amount of an open invoice is that invoice."""
        uncle = dict(name="Adama Ouédraogo", clients=("M. Salif Ouédraogo", "Studio Pavot SARL"), label="Buffet", category="BIC_VENTES", activity="Camion pizza, buffets")
        for label in ("VIR M SALIF OUEDRAOGO", "VIR M SALIF OUEDRAOGO PRET FOUR CAMION", "VIR SEPA OUEDRAOGO SALIF", "VIR M SALIF OUEDRAOGO JE TE PRETE JUSQU A MARS"):
            with self.subTest(label):
                self.left_out(label, 800.0, asked=True, **uncle)
        for label in ("VIR M SALIF OUEDRAOGO BUFFET BAPTEME", "VIR M SALIF OUEDRAOGO ACOMPTE", "VIR M SALIF OUEDRAOGO FACT 2026-09"):
            with self.subTest(label):
                self.counts(label, 800.0, **uncle)
        res = year(("2026-07-20", "VIR M SALIF OUEDRAOGO", 640.0), more=[inv(7, "2026-07-02", "M. Salif Ouédraogo", 640.0, "Buffet", "BIC_VENTES", uncle["activity"], uncle["name"])], **uncle)
        self.total(res, 3640.0)


WOOD = dict(clients=("Mme Alix Verveine", "Hôtel du Mail", "M. Bastien Leroux"), label="Étagère sur mesure", category="BIC_SERVICES", activity="Menuiserie, agencement et pose")
PARTY = dict(clients=("Mme Awa Diop", "Studio Pavot SARL", "Mme Rosa Teixeira"), label="Location de vaisselle", category="BIC_SERVICES", activity="Location de vaisselle et décoration de fêtes")
CARS = dict(clients=("M. Joël Barbotin", "Ambulances du Val"), label="Vidange et plaquettes", category="BIC_SERVICES", activity="Mécanique automobile à domicile")
WRITER = {}                                      # the default of `year`: companies order articles
TRADES = [dict(clients=FAMILIES, label=label, category=category, activity=activity) for label, category, activity in (("Cours de guitare", "BNC", "Cours de guitare"), ("Coupe", "BIC_SERVICES", "Coiffure à domicile"), ("Bijoux", "BIC_VENTES", "Vente de bijoux"), ("Ménage", "BIC_SERVICES", "Ménage à domicile"))]


class Rents(Private):
    """The rent of a flat is not a sale for who sells something else, even when the tenant ordered once."""
    def test_the_tenant_who_is_a_client(self):
        for label in ("VIR SEPA M LEROUX BASTIEN LOYER {}", "VIR LEROUX BASTIEN LOYER APPT", "VIR INST M BASTIEN LEROUX - LOYER + CHARGES", "Virement de Bastien Leroux Loyers", "VIR SEPA RECU /DE M LEROUX BASTIEN /MOTIF LOYER STUDIO /REF NOTPROVIDED"):
            with self.subTest(label):
                res = year(*[(f"2026-{m:02d}-05", label.format(name), 620.0) for m, name in enumerate(("JANVIER", "FEVRIER", "MARS", "AVRIL", "MAI", "JUIN"), 1)], **WOOD)
                self.total(res, 3000.0)
                self.assertFalse([f for f in res.flags if "LOYER" in f.upper()], res.flags)
                self.assertTrue([f for f in res.info if "3 720,00 €" in f], res.info)
        self.left_out("VIR SEPA M LEROUX BASTIEN LOYER JUIN", 620.0, asked=True, **WOOD)

    def test_who_lives_from_rents(self):
        host = dict(clients=("M. Bastien Leroux", "Mme Alix Verveine"), label="Location du gîte", category="BIC_SERVICES", activity="Location de gîte meublé")
        self.counts("VIR SEPA M LEROUX BASTIEN LOYER JUIN", 620.0, **host)
        self.counts("VIR SEPA M LEROUX BASTIEN ETAGERE", 620.0, **WOOD)
        self.counts("VIR SEPA M LEROUX BASTIEN", 620.0, **WOOD)

    def test_a_rent_and_an_order_in_one_transfer(self):
        """« LOYER MAI + ETAGERE » from who pays 620 € each month: the rest is the order."""
        rents = lambda *without: [(f"2026-{m:02d}-05", f"VIR SEPA M LEROUX BASTIEN LOYER {m:02d}/2026", 620.0) for m in range(1, 13) if m not in without]
        order = inv(26, "2026-04-20", "M. Bastien Leroux", 160.0, "Étagère", "BIC_SERVICES", WOOD["activity"])
        for label in ("VIR SEPA M LEROUX BASTIEN LOYER MAI + ETAGERE", "VIR SEPA M LEROUX BASTIEN ETAGERE ET LOYER MAI", "VIR M LEROUX BASTIEN LOYER + FACT 2026-26"):
            with self.subTest(label):
                res = year(*rents(5), ("2026-05-05", label, 780.0), more=[order], **WOOD)
                self.total(res, 3160.0)
                self.assertTrue([p for r in res.receipts for p in r.proof if label in p["text"] and "780,00 €" in p["text"]])
                self.assertTrue([f for f in res.info if label in f and "620,00 €" in f], res.info)
        self.total(year(*rents(5), ("2026-05-05", "VIR SEPA M LEROUX BASTIEN LOYER MAI + CHARGES", 655.0), **WOOD), 3000.0)


class Deposits(Private):
    """A deposit to give back is not turnover, whoever pays it."""
    def test_a_deposit_alone(self):
        for label in ("VIR MME DIOP AWA CAUTION", "Virement reçu - AWA DIOP - caution", "VIR INST MME DIOP AWA DEPOT DE GARANTIE", "VIR M GARNIER PAUL CAUTION VAISSELLE", "VIR SEPA RECU /DE MME DIOP AWA /MOTIF CAUTION A RENDRE /REF NOTPROVIDED"):
            self.left_out(label, asked=False, **PARTY)
        for label in ("VIR SEPA KILOUTOU RESTITUTION CAUTION KL-0099174", "VIR LOXAM RETOUR CAUTION", "VIR SEPA AGENCE DE L ERDRE CAUTION STUDIO", "VIR M LEROUX BASTIEN DEPOT DE GARANTIE APPT", "VIR FONCIA REMB DEPOT GARANTIE"):
            for kw in (WOOD, PARTY, WRITER | {"clients": ("Studio Pavot SARL",)}, {}):
                with self.subTest(label, kw=kw):
                    self.left_out(label, asked=False, **kw)

    def test_a_deposit_beside_the_price(self):
        for label, amount in (("Virement reçu - AWA DIOP - location bapteme 210 + caution 300", 510.0), ("VIR MME DIOP AWA CAUTION 300 ET LOCATION 210", 510.0), ("VIR MME DIOP AWA VAISSELLE CAUTION 150 EUR COMPRISE", 360.0), ("VIR MME DIOP AWA NAPPES + CAUTION DE 90,00 EUROS", 300.0)):
            order = inv(26, "2026-06-10", "Mme Awa Diop", 210.0, "Location, baptême", "BIC_SERVICES", PARTY["activity"])
            with self.subTest(label):
                res = year(("2026-06-15", label, amount), more=[order], **PARTY)
                self.total(res, 3210.0)
                self.assertFalse([f for f in res.flags if label in f], res.flags)
                self.assertTrue([f for f in res.info if label in f and "caution" in f.replace(label, "")], res.info)
                self.counts(label, amount, part=210.0, **PARTY)

    def test_the_invoice_says_the_deposit(self):
        for line in ("Location vaisselle 40 couverts (caution de 200 EUR en plus, rendue au retour)", "Vaisselle, caution : 200 € non comprise", "Location de vaisselle - dépôt de garantie 200,00 €"):
            order = inv(26, "2026-06-10", "Mme Rosa Teixeira", 115.0, line, "BIC_SERVICES", PARTY["activity"])
            for label in ("Virement reçu - ROSA TEIXEIRA - vaisselle plus caution", "VIR MME TEIXEIRA ROSA"):
                with self.subTest(line, label=label):
                    res = year(("2026-06-15", label, 315.0), ("2026-06-21", "Virement émis - ROSA TEIXEIRA - caution vaisselle", -200.0), more=[order], **PARTY)
                    self.total(res, 3115.0)
                    self.assertFalse([f for f in res.flags if label in f], res.flags)

    def test_a_deposit_given_back_takes_nothing_off_a_sale(self):
        for back in ("Virement émis - AWA DIOP - retour caution", "VIR EMIS MME DIOP AWA REMBOURSEMENT CAUTION"):
            res = year(("2026-06-15", "VIR MME DIOP AWA CAUTION", 300.0), ("2026-06-25", back, -300.0), **PARTY)
            self.total(res, 3000.0)
            self.assertFalse([f for f in res.flags if "CAUTION" in f.upper()], res.flags)
        self.total(year(("2026-06-25", "VIR EMIS MME DIOP AWA RETOUR CAUTION", -500.0), **PARTY), 3000.0)
        for back in ("VIR EMIS MME AWA DIOP RESTITUTION CAUTION LOCATION VAISSELLE", "VIR EMIS MME DIOP AWA REMB CAUTION LOCATION", "VIR EMIS DIOP AWA RETOUR GARANTIE LOCATIVE VAISSELLE"):          # it names the work as well
            with self.subTest(back):
                self.total(year(("2026-06-25", back, -300.0), **PARTY), 3000.0)
        for credit in ("VIR MME DIOP AWA LOCATION ET CAUTION", "Virement reçu - AWA DIOP - vaisselle plus caution"):      # nothing says how much, and the transfer that gives it back does
            res = year(("2026-06-15", credit, 510.0), ("2026-06-25", "VIR EMIS MME DIOP AWA RETOUR CAUTION", -300.0), **PARTY)
            self.total(res, 3210.0)
            self.assertTrue([f for f in res.info if credit in f and "300,00 €" in f], res.info)

    def test_what_still_counts(self):
        self.counts("VIR MME DIOP AWA VAISSELLE PRECAUTION", 90.0, **PARTY)
        self.counts("VIR MME DIOP AWA LOCATION ET CAUTION", 510.0, **PARTY)          # nothing says how much of it is given back: counted, and asked
        self.assertTrue([f for f in year(("2026-06-15", "VIR MME DIOP AWA LOCATION ET CAUTION", 510.0), **PARTY).flags if "CAUTION" in f])


class NotIncome(Private):
    """Winnings, an inheritance, the sale of one's own car, an insurance payout, a pension: nobody's turnover, unless they sell exactly that."""
    def everywhere(self, label, amount, asked=False, trades=(WOOD, PARTY, CARS, *TRADES)):
        for kw in trades:
            with self.subTest(label, trade=kw["activity"]):
                self.left_out(label, amount, asked=asked, **kw)
                self.left_out(label, amount, asked=asked, activity=kw["activity"])

    def test_winnings(self):
        for label in ("Virement reçu - FDJ UNITED - GAIN LOTO", "VIR SEPA FDJ GAIN 123", "VIR LA FRANCAISE DES JEUX", "VIR SEPA PMU GAIN", "VIR WINAMAX", "VIREMENT BETCLIC RETRAIT", "VIR SEPA RECU /DE CASINO DE DEAUVILLE /MOTIF GAIN CASINO"):
            self.everywhere(label, 500.0)
        for label in ("VIR SEPA BAR PMU LE BALTO", "VIR SARL CASINO SHOPPING", "VIR COMITE DES FETES LOTO DU 12"):
            self.counts(label, 160.0, **TRADES[3])

    def test_an_inheritance(self):
        for label in ("VIR OFFICE NOTARIAL MAITRE GOBERT SUCCESSION LACHAUME", "VIR ETUDE GOBERT NOTAIRES HERITAGE", "VIR SCP GOBERT NOTAIRE SOULTE", "VIR SEPA NOTAIRES DU PORT DONATION"):
            self.everywhere(label, 18000.0)
        self.counts("VIR OFFICE NOTARIAL MAITRE GOBERT RELECTURE", 400.0, clients=("Studio Pavot SARL",))
        self.counts("VIR ETUDE GOBERT NOTAIRES", 160.0, **TRADES[3])

    def test_an_inheritance_that_the_family_shares(self):
        for label in ("VIR MME DUPONT ODILE SOULTE", "VIR M DURAND PAUL DONATION", "VIR MME DUPONT ODILE SUCCESSION MAMAN"):
            self.everywhere(label, 1800.0)

    def test_the_sale_of_ones_own_things(self):
        for label, amount in (("VIR INST M MOREL JULIEN ACHAT CLIO", 3400.0), ("VIR SEPA MOREL JULIEN VENTE REMORQUE", 900.0), ("VIR M MOREL JULIEN ACHAT DE LA MOTO", 2400.0), ("Virement de Julien Morel - achat voiture", 5200.0), ("VIR MME MOREL SOLDE VENTE PEUGEOT 206", 1500.0), ("VIR INST M MOREL JULIEN SCOOTER LEBONCOIN", 700.0)):
            self.everywhere(label, amount, trades=(WOOD, PARTY, CARS, *TRADES))
        for label, amount in (("EVI INST MME RIBEIRO SANDRA BUFFET LEBONCOIN", 220.0), ("VIR INST MME RIBEIRO SANDRA LIT ENFANT LEBONCOIN", 80.0), ("VIR M MOREL JULIEN ACHAT CANAPE", 650.0), ("VIR M MOREL JULIEN VENTE FRIGO", 120.0)):
            self.everywhere(label, amount, trades=(PARTY, CARS, TRADES[0], TRADES[1], TRADES[3]))

    def test_who_sells_exactly_that(self):
        second_hand = dict(clients=FAMILIES, label="Véhicule d'occasion", category="BIC_VENTES", activity="Achat et vente de véhicules d'occasion", price=2000.0)
        self.total(year(("2026-06-15", "VIR INST M MOREL JULIEN ACHAT CLIO", 1800.0), **second_hand), 13800.0)
        dealer = dict(clients=FAMILIES, label="Meubles chinés", category="BIC_VENTES", activity="Brocante, vente de meubles anciens")
        for label in ("VIR MME RIBEIRO SANDRA BUFFET LEBONCOIN", "VIR M MOREL JULIEN ACHAT ARMOIRE"):
            self.counts(label, 220.0, **dealer)
        self.counts("VIR M BARBOTIN JOEL PLAQUETTES CLIO", 193.0, **CARS)
        self.counts("VIR M BARBOTIN JOEL REPARATION SCOOTER", 193.0, **CARS)
        self.counts("VIR MME RIBEIRO SANDRA BUFFET CHENE", 480.0, **WOOD)

    def test_a_word_alone_leaves_a_question(self):
        for label in ("Virement de Autocaz 13 Référence : Clio", "VIR INST MME JOLY FLAVIE 206"):
            self.assertTrue([f for f in self.counts(label, 1800.0, **CARS).flags if label in f])

    def test_an_insurance_payout(self):
        for label in ("VIR SEPA MACIF SINISTRE 26 118842", "VIR AXA FRANCE IARD INDEMNISATION SINISTRE", "VIR MAAF ASSURANCES INDEMNITE SINISTRE 4471", "VIR GROUPAMA REGLEMENT SINISTRE DEGATS DES EAUX"):
            self.everywhere(label, 640.0, trades=(PARTY, *TRADES))
        plumber = dict(clients=FAMILIES, label="Réparation de fuite", category="BIC_SERVICES", activity="Plomberie, dépannage")
        self.left_out("VIR SEPA MACIF SINISTRE 26 118842", 640.0, asked=True, **plumber)

    def test_a_pension(self):
        for label in ("VIREMENT DE SERVICE DES RETRAITES DE L ETAT PENSION", "VIR SEPA CNRACL PENSION 04/2026", "VIR IRCANTEC RETRAITE", "VIR SEPA CARSAT NORD PENSION", "VIR MALAKOFF HUMANIS AGIRC ARRCO RETRAITE", "VIR AG2R LA MONDIALE RETRAITE COMPLEMENTAIRE", "VIR SRE PENSION CIVILE", "VIR SEPA MSA PENSION INVALIDITE"):
            self.everywhere(label, 1842.36)
        self.left_out("VIREMENT DE SERVICE DES RETRAITES DE L ETAT PENSION", 1842.36, asked=False)
        self.counts("VIR MAISON DE RETRAITE LES GLYCINES", 160.0, **TRADES[0])

    def test_the_other_parent(self):
        for label in ("EVI M GUERIN STEPHANE PENSION ALIM LEA ET TOM 01/26", "VIR RECU 3763434532S DE: M ROCHER PHILIPPE MOTIF: PENSION LEA ET HUGO OCTOBRE", "VIR GUERIN STEPHANE PENSION ALIMENTAIRE", "VIR M GUERIN PENSION ENFANTS", "VIR SEPA M GUERIN STEPHANE CONTRIBUTION EDUCATION LEA"):
            self.everywhere(label, 320.0)
        for label in ("EVI INST M GUERIN STEPHANE MOITIE COLO LEA", "VIR M GUERIN STEPHANE MOITIE ORTHODONTISTE", "VIR INST GUERIN STEPHANE PART GARDE ALTERNEE CANTINE", "VIR M GUERIN STEPHANE 1/2 CANTINE TOM"):
            self.everywhere(label, 85.0)

    def test_who_keeps_animals(self):
        for activity in ("Pet-sitting, garde de chats", "Pension canine", "Écurie, pension de chevaux", "Garde d'animaux à domicile"):
            kept = dict(clients=FAMILIES, label="Garde d'une semaine", category="BIC_SERVICES", activity=activity)
            self.counts("VIR M GUERIN STEPHANE PENSION REX JUILLET", 320.0, **kept)
        self.counts("VIR SEPA PENSION LES GLYCINES", 160.0, **TRADES[0])


class Bodies(Private):
    """CAF, CPAM, a mutual insurance: « prestations » is what they call an allowance, and they pay for care only the trades that have an agreement."""
    def test_an_allowance_called_a_service(self):
        for label in ("VIR SEPA RECU /DE CAF DU VAR /MOTIF 0098112 PRESTATIONS /REF 0098112", "VIR CAF DU VAR PRESTATIONS 03/2026", "Virement reçu - CAF SEINE ST DENIS - prestations", "VIR MSA PROVENCE PRESTATION", "VIR SEPA RECU /DE CPAM DU VAR /MOTIF 262810093344 /REF PRESTATIONS"):
            for activity in (None, "Prestations de services (BIC prestations)"):
                self.left_out(label, 384.02, asked=True, activity=activity)          # nothing says what the user does
            self.left_out(label, 84.02, asked=False, **TRADES[0])
        for label, trade in (("VIR CAF DU VAR ATELIER PARENTS", "Ateliers parents-enfants"), ("VIR MUTUELLE DU PHARE PRESTATIONS REDACTION", "Rédaction web (BNC)")):
            self.counts(label, 640.0, activity=trade)

    def test_care_paid_back(self):
        for label in ("VIR CPAM DU HAUT RHIN 555699754", "VIR SEPA CPAM RHONE 201872", "VIR MSA ALSACE 33"):
            for activity in ("Diététicienne nutritionniste", "Ostéopathe", "Ergothérapeute", "Psychomotricienne"):
                with self.subTest(label, activity=activity):
                    self.left_out(label, 26.5, asked=True, activity=activity)
                    self.left_out(label, 26.5, asked=True, clients=FAMILIES, label="Consultation", activity=activity)
            for activity in ("Infirmière libérale", "Masseur-kinésithérapeute", "Sage-femme", "Orthophoniste", "Médecin remplaçant", "Psychologue"):
                self.counts(label, 480.0, activity=activity)
        self.counts("VIR CPAM DU HAUT RHIN TIERS PAYANT 5556", 480.0, activity="Ostéopathe")

    def test_a_mutual_insurance_as_each_bank_writes_it(self):
        for label in ("VIREMENT DE MGEN SANTE REMBOURSEMENT", "VIR SEPA MGEN REMBT SANTE", "EVI CAF TOURAINE AF ET ASF", "EVI CPAM INDRE ET LOIRE 26072 PREST", "VIR HARMONIE MUTUELLE SOINS REMB 04/26"):
            for kw in (WRITER | {"clients": ("Studio Pavot SARL", "Agence Lumen")}, TRADES[1], TRADES[2]):
                self.left_out(label, 41.2, asked=False, **kw)


class OwnAccounts(Private):
    """The money that the user moves from a wallet or from a pocket of their bank."""
    def test_a_wallet_names_nobody(self):
        for label in ("VIR SEPA RECU /DE LYDIA SOLUTIONS /MOTIF VIREMENT LYDIA THI LAN", "VIR LYDIA SOLUTIONS THI LAN CARPENTIER", "VIR SEPA SUMERIA CARPENTIER THI LAN", "VIR SEPA RECU /DE WISE EUROPE SA /MOTIF CARPENTIER T L",
                      "VIR SEPA RECU /DE LYDIA SOLUTIONS /MOTIF M CARPENTIER THI LAN /REF NOTPROVIDED"):
            with self.subTest(label):
                self.left_out(label, 140.0, name="Thi Lan Carpentier")
                self.left_out(label, 140.0, name="Thi Lan Carpentier", **TRADES[1])
        self.counts("VIR SEPA RECU /DE LYDIA SOLUTIONS /MOTIF VIREMENT LYDIA /REF NOTPROVIDED", 186.4, name="Thi Lan Carpentier")          # it may hold what clients paid
        self.counts("VIR INST LAN FANG PORTRAIT", 140.0, name="Thi Lan Carpentier")

    def test_a_wallet_whose_statement_is_there(self):
        wallet = Document("lydia.pdf", "bank_statement", Issuer("Thi Lan Carpentier", "", ""), bank=BankStatement(2026, [BankLine("2026-06-01", "Sarah M. - coupe", 45.0), BankLine("2026-06-08", "Aminata K. - couleur", 95.0), BankLine("2026-06-12", "Virement vers mon compte bancaire", -140.0)]))
        res = year(("2026-06-15", "VIR SEPA RECU /DE LYDIA SOLUTIONS /MOTIF VIREMENT LYDIA THI LAN", 140.0), more=[wallet], name="Thi Lan Carpentier", **TRADES[1])
        self.total(res, 3140.0)

    def test_a_pocket(self):
        for label in ("De la pocket EUR Vacances", "Du coffre Impôts", "De ma pocket EUR Cadeaux", "Depuis le coffre Vacances", "Du coffre", "De la tirelire Noël"):
            self.left_out(label, 480.0, asked=False)
            self.left_out(label, 480.0, asked=False, **TRADES[0])
        for label in ("VIR SARL DU COFFRE A JOUETS", "VIR SEPA RECU DE POCKET EDITIONS", "Du coffre à jouets SARL", "VIR COFFRE FORT SERVICES"):
            self.counts(label, 480.0)


class Friends(Private):
    """What several people pay together, and what a relative writes in their language."""
    def test_an_outing(self):
        for label, amount in (("Mélanie T. - ciné hier soir", 11.5), ("Reçu de Joris - raclette", 14.0), ("Reçu de Joris - foot 5", 8.0), ("Reçu de Joris - place concert", 32.0), ("VIR INST LE GUEN YANN GITE RANDO", 90.0), ("VIR M LE GUEN YANN CAMPING CARNAC", 72.0),
                              ("VIREMENT INSTANTANE DE MLE INES CHABROL PART WEEKEND NOIRMOUTIER", 62.0), ("Paiement de LEA FERRANDI : airbnb lisbonne", 171.0), ("VIR INST HUGO TERRAL BILLETS AVION", 120.0), ("VIR MME CHABROL INES APERO VENDREDI", 12.0), ("VIR WERO INES CHABROL BOWLING", 18.0),
                              ("VIR SEPA M PAOLO MARCHETTI PART VACANCES SARDAIGNE", 140.0), ("VIR INST INES CHABROL TRICOUNT SKI", 88.0), ("VIR INST LUC GARNIER 1/2 PEAGE", 14.0), ("VIR M LUC GARNIER BRUNCH DIMANCHE", 22.0)):
            for kw in ({"clients": ("Studio Pavot SARL", "Agence Lumen")}, CARS, TRADES[1]):
                with self.subTest(label, trade=kw.get("activity")):
                    self.left_out(label, amount, asked=False, **kw)

    def test_who_lives_from_it(self):
        cook, host, coach, band = (dict(clients=FAMILIES, label=label, category=category, activity=activity, price=80.0) for label, category, activity in (("Repas pour dix", "BIC_SERVICES", "Traiteur à domicile"), ("Séjour", "BIC_SERVICES", "Gîte et chambres d'hôtes"),
                                   ("Séance", "BNC", "Coach sportif, préparation physique"), ("Concert", "BNC", "Musicien, concerts")))
        for label, kw in (("VIR M LUC GARNIER RACLETTE", cook), ("VIR MME CHABROL INES BRUNCH DIMANCHE", cook), ("VIR INST LE GUEN YANN GITE RANDO", host), ("VIR M LE GUEN YANN WEEKEND MAI", host), ("VIR M LUC GARNIER FOOT 5", coach), ("VIR M LUC GARNIER CONCERT 12 MAI", band)):
            with self.subTest(label):
                self.total(year(("2026-06-15", label, 90.0), **kw), 570.0)
        for label in ("VIR EDITIONS DE LA RANDONNEE", "VIR MAISON DU SKI", "VIR LES AMIS DU CONCERT", "VIR JOURNAL DES VACANCES", "VIR LE COIN DES COURSES", "VIR CENTRAL BOWLING", "VIR GRAND OCEAN CAMPING", "VIR PALACE CINEMA", "VIR TOKYO SUSHI", "VIR SEPA CLUB DE FOOT ST MARTIN", "VIR ASSO RANDO PASSION", "VIR SEPA CAMPING DU LAC", "VIR SARL GITE DES PINS", "VIR BOWLING DU PORT", "VIR COMITE DES FETES CONCERT 20 JUIN", "VIR SEPA RECU /DE ASSO LES NUITS DU LAC /MOTIF CONCERT 20 JUIN", "VIR LE CAMPING BLEU"):
            for kw in (TRADES[0], TRADES[3], WRITER | {"clients": ("Studio Pavot SARL", "Agence Lumen")}):
                with self.subTest(label, trade=kw.get("activity")):
                    self.counts(label, 290.0, **kw)

    def test_the_same_share_by_another_friend(self):
        """Three friends pay 171 € within a few days, and the third one writes only where they went."""
        trip = [("2026-05-24", "Paiement de LEA FERRANDI : airbnb lisbonne", 171.0), ("2026-05-24", "Paiement de MARIAMA SOW : ma part airbnb", 171.0), ("2026-05-26", "Paiement de JADE KOWALCZYK : Lisbonne", 171.0)]
        res = year(*trip)
        self.total(res, 3000.0)
        self.assertFalse([f for f in res.flags if "JADE" in f], res.flags)
        braids = [(f"2026-05-{d}", f"VIR INST {who} TRESSES VACANCES", 120.0) for d, who in ((20, "MME NGO BIYONG ESTHER"), (24, "MME SAVARY INES"), (28, "MME AUBIN LEA"))]
        self.total(year(*braids, **TRADES[1]), 3360.0)          # three clients at the price of the work
        for other in (("2026-05-26", "Paiement de JADE KOWALCZYK : Lisbonne", 260.0), ("2026-09-26", "Paiement de JADE KOWALCZYK : Lisbonne", 171.0), ("2026-05-26", "Paiement de JADE KOWALCZYK : Traduction", 171.0)):
            self.assertTrue([f for f in year(*trip[:2], other).flags if "JADE" in f])

    def test_in_their_language(self):
        for label in ("Virement de la part de NATALIYA BONDAR od cioci na szkole Marka", "VIR SEPA NOWAK PIOTR OD TATY", "VIR SEPA NOWAK EWA PREZENT SWIETA", "VIR SEPA MARIA SANTOS PARA OS MENINOS", "VIR SEPA MARIA SANTOS PARABENS FILHO", "VIR SEPA CARMEN RUIZ REGALO CUMPLEANOS",
                      "VIR SEPA CARMEN RUIZ PARA LOS NINOS", "VIR SEPA GIULIA CONTI REGALO DI NATALE", "VIR SEPA POPESCU ION PENTRU COPII", "VIR SEPA HANS WEBER GESCHENK GEBURTSTAG", "VIR SEPA JOHN SMITH HAPPY BIRTHDAY", "VIR SEPA JOHN SMITH POCKET MONEY",
                      "VIR SEPA RECU /DE KERDONCUFF ANNICK /MOTIF POUR LES CADEAUX DES PETITS", "VIR SEPA MEHMET KAYA COCUKLAR ICIN"):
            for kw in ({}, {"clients": ("Studio Pavot SARL", "Agence Lumen")}, TRADES[1]):
                with self.subTest(label, kw=kw.get("activity")):
                    self.left_out(label, 150.0, **kw)
        for label, name in (("VIR SEPA GIULIA CONTI AUGURI", "Marta Conti"), ("VIR AMINA HADDAD AID MOUBARAK", "Leïla Haddad")):
            self.left_out(label, 150.0, asked=False, name=name, **TRADES[1])
        for label in ("VIR SEPA MARIA SANTOS TRADUCTION PARA OS MENINOS", "VIR M CADOU PIERRE", "VIR SEPA RENT A CAR", "VIR SEPA CARMEN RUIZ"):
            self.counts(label, 150.0, activity="Traduction")
        for label, amount in (("VIR SEPA HANS WEBER MIETE MARZ", 380.0), ("VIR SEPA CARMEN RUIZ ALQUILER", 380.0), ("VIR SEPA NOWAK EWA CZYNSZ", 380.0), ("VIR SEPA JOHN SMITH ROOM RENT", 380.0)):
            self.total(year(*monthly(label, amount), **TRADES[1]), 3000.0)
        for label in ("VIR SEPA EASY RENT", "VIR SEPA YILMAZ BAYRAM", "VIR PIZZERIA DE LA MAMA", "VIR SEPA CARMEN RUIZ PRENDA", "VIR SEPA REMESA 4471 RUIZ", "VIR LUXURY GIFT BOX"):
            self.counts(label, 150.0)
        for client, label in (("El Regalo", "VIR EL REGALO 2026-02"), ("Weihnachten Studio", "VIR DAS WEIHNACHTEN STUDIO")):
            self.counts(label, 500.0, clients=(client, "Agence Lumen"))


class OtherFamilies(Private):
    """The same money in ten other families, trades and banks."""
    def test_what_is_not_the_work(self):
        plumber, artist = dict(clients=FAMILIES, label="Dépannage", category="BIC_SERVICES", activity="Plombier"), dict(activity="Graphiste")
        for label, amount in (("VIR M DUCHENE LOIC ALIM CPTE COMMUN", 650.0), ("VIR SEPA RECU /DE DUCHENE LOIC /MOTIF CHARGES COMMUNES /REF NOTPROVIDED", 800.0), ("VIR DUCHENE LOIC PART CREDIT IMMO", 540.0), ("VIR SEPA MME LEBLOND ANAIS VIREMENT COMPTE JOINT", 520.0),
                              ("VIR SAVARY INES PART INTERNET ET EDF", 27.4), ("VIR INST SAVARY INES PART BOX", 22.0), ("VIR INST SAVARY INES FACTURE EDF", 38.0), ("VIR SAVARY INES COLOC", 430.0),
                              ("VIR SEPA MME DUCHENE NOELLE ETRENNES POUR LES PETITS", 100.0), ("VIR MME DUCHENE NOELLE BELLE MAMAN", 300.0), ("VIR INST ROCHAS YVETTE GROS BISOUS DE MAMIE", 50.0), ("VIR INST ROCHAS YVETTE POUR TON ANNIVERSAIRE BISOUS", 50.0),
                              ("VIR M PICOT ARNAUD MOITIE CANTINE SEPTEMBRE", 95.0), ("VIR M PICOT ARNAUD 1/2 FOURNITURES SCOLAIRES", 95.0), ("VIR LEETCHI CAGNOTTE CREMAILLERE HUGO", 312.0),
                              ("VIR DRFIP BOURSE ENSEIGNEMENT SUP", 454.6), ("VIR ERASMUS UNIVERSITE LYON 2 MOBILITE", 600.0), ("VIR ACTION LOGEMENT AVANCE LOCA PASS", 200.0), ("VIR SEPA ECOLE VALBRUNE GRATIFICATION STAGE JUILLET", 613.0),
                              ("VIR NATIXIS INTEREPARGNE DEBLOCAGE PEE", 900.0), ("VIR CSE NORDIS CHEQUES VACANCES", 480.0), ("VIR CNAV RETRAITE PERSONNELLE", 1120.4), ("VIR CPAM DU RHONE PENSION INVALIDITE", 411.2), ("VIR SCP BLIN NOTAIRES SUCCESSION MME ROCHAS", 9000.0)):
            for kw in ({}, artist, plumber):
                with self.subTest(label, trade=kw.get("activity")):
                    self.left_out(label, amount, **kw)
        for label, amount in (("VIR M PICOT ARNAUD PENSION ENFANTS", 280.0), ("VIR M PICOT ARNAUD PART COLONIE JULES", 340.0), ("VIR INST MARCHAND LUCAS LOCATION VOITURE SICILE", 186.0), ("VIR INST MARCHAND LUCAS BILLETS TRAIN", 186.0),
                              ("VIR INST MARCHAND LUCAS TRICOUNT LISBONNE", 45.0), ("VIR INST MARCHAND LUCAS ESSENCE ET PEAGE", 45.0)):
            for kw in (artist, plumber):           # nobody knows the trade: it may be a host, a driver
                with self.subTest(label, trade=kw.get("activity")):
                    self.left_out(label, amount, **kw)

    def test_what_is_the_work(self):
        for label, amount, trade in (("VIR M DUCHENE HENRI", 250.0, "Plombier"), ("VIR INST SAVARY INES", 250.0, "Photographe"), ("VIR M DUCHENE HENRI TRAVAUX CHAMBRE ENFANTS", 700.0, "Peintre, travaux"), ("VIR M DUCHENE HENRI TRAJET ROISSY VACANCES", 65.0, "Chauffeur VTC"),
                                     ("VIR MME DUCHENE NOELLE COURS DES ENFANTS", 60.0, "Cours particuliers"), ("VIR MME DUCHENE NOELLE GARDE DES ENFANTS", 60.0, "Garde d'enfants, ménage"), ("VIR M ROCHAS PAUL BOUQUET ANNIVERSAIRE MAMAN", 68.0, "Fleuriste"), ("VIR M ROCHAS PAUL SKI ENFANTS", 168.0, "Moniteur de ski"),
                                     ("VIR M ROCHAS PAUL VOYAGE SICILE", 368.0, "Guide, voyages accompagnés"), ("VIR M ROCHAS PAUL CONCERT MARIAGE", 268.0, "Musicien"), ("VIR MME LEBLOND ANAIS POT DE DEPART SOPHIE", 268.0, "Traiteur"), ("VIR HOTEL DES VOYAGEURS", 380.0, "Plombier"), ("VIR CSE NORDIS ARBRE DE NOEL", 380.0, "Clown"), ("VIR CSE NORDIS SUBVENTION SPECTACLE", 380.0, "Clown"),
                                     ("VIR SARL VACANCES ET LOISIRS", 250.0, "Graphiste"), ("VIR ERASMUS STUDENT NETWORK", 250.0, "Graphiste"), ("VIR MME BEAUPERE LEA", 250.0, "Graphiste")):
            with self.subTest(label, trade=trade):
                self.counts(label, amount, activity=trade)


class Birthdays(Private):
    """« COLLIER ANNIVERSAIRE » names what was bought. « ANNIVERSAIRE JULES » names nobody but a child."""
    def test_what_was_bought(self):
        for label in ("VIR M ROCHAS PAUL COLLIER ANNIVERSAIRE", "VIR SEPA MME ROCHAS ANNIE BRUSHING ANNIVERSAIRE", "VIR SEPA RECU /DE ROCHAS ANNIE /MOTIF BALLONS ANNIVERSAIRE JULES /REF NOTPROVIDED"):
            for kw in ({}, TRADES[1], TRADES[2]):
                with self.subTest(label, trade=kw.get("activity")):
                    self.counts(label, 90.0, **kw)
        for label in ("VIR M ROCHAS PAUL ANNIVERSAIRE", "VIR M ROCHAS PAUL BON ANNIVERSAIRE", "VIR MME ROCHAS ANNIE POUR TON ANNIVERSAIRE", "VIR MME ROCHAS ANNIE CADEAU ANNIVERSAIRE JULES", "VIR MME ROCHAS ANNIE ANNIVERSAIRE LEA", "VIR MME ROCHAS ANNIE RESTO ANNIVERSAIRE", "VIR SEPA RECU /DE ROCHAS ANNIE /MOTIF ANNIVERSAIRE /REF NOTPROVIDED"):
            for kw in ({}, TRADES[1], TRADES[2]):
                with self.subTest(label, trade=kw.get("activity")):
                    self.left_out(label, 90.0, **kw)


class WordsOfTheWork(Private):
    """Nobody says what the user does and there is no invoice: what several clients write is the work, and wins over a word of the family."""
    def test_what_clients_write(self):
        cuts = [(f"2026-{m:02d}-10", f"VIR INST RECU /DE {who} /MOTIF {why} /REF NOTPROVIDED", 35.0) for m, (who, why) in enumerate((("MME GUILLERM HUGUETTE", "COUPE BRUSHING"), ("M STEPHANE COLIN", "Coupe"), ("MME AUBIN LEA", "COUPE ET COULEUR"), ("MME DORVAL AICHA", "COULEUR"), ("M GARNIER PAUL", "Coupe enfants")), 1)]
        for label in ("VIR INST RECU /DE M STEPHANE COLIN /MOTIF Coupe papa et les 2 garcons /REF NOTPROVIDED", "VIR MME AUBIN LEA COUPE MAMAN", "VIR MME AUBIN LEA CADEAU COUPE"):
            self.total(statement(*cuts, ("2026-06-10", label, 52.0)), 227.0)
        for label in ("VIR M STEPHANE COLIN PAPA", "VIR MAMAN", "VIR MME AUBIN LEA CADEAU"):
            self.total(statement(*cuts, ("2026-06-10", label, 52.0)), 175.0)
        self.total(statement(cuts[0], ("2026-06-10", "VIR INST M STEPHANE COLIN COUPE PAPA", 52.0)), 35.0)          # one client is not enough


class Zero(Private):
    """A period declared at 0 is a declaration like another, once a later one was made; and a series is one thing."""
    def quiet(self, *credits, urssaf, **kw):
        """Invoices paid in January, February, March and August."""
        august = inv(9, "2026-08-01", FIRMS[0], 500.0, "Rédaction d'articles", "BNC", "Rédaction web (BNC)", NAME)
        return year(*credits, ("2026-08-12", f"VIR {FIRMS[0].upper()} 2026-09", 500.0), numbers=range(1, 4), more=[august], urssaf=urssaf, **kw)

    def test_a_quarter_at_zero(self):
        for label, amount in (("VIR MME VERVEINE ALIX", 300.0), ("VIR SEPA TILLEUL ROSE", 45.0), ("VIR SARL LES GLYCINES", 800.0), ("VIR SEPA CAISSE DES NOTAIRES", 1200.0)):
            with self.subTest(label):
                res = self.quiet(("2026-05-10", label, amount), urssaf=[("T1", 1500.0), ("T2", 0.0), ("T3", 500.0)])
                self.total(res, 2000.0)
                self.assertEqual(len(self.asked(res, label, "atteintes sans lui")), 1, res.flags)
        res = self.quiet(("2026-05-10", "VIR SARL LES GLYCINES", 800.0), urssaf=[("T1", 0.0), ("T2", 0.0), ("T3", 500.0)])
        self.total(res, 2000.0)                  # the first quarter was cashed and declared at 0: that is another question, the second one still says 0

    def test_a_month_at_zero(self):
        months = [("M1", 500.0), ("M2", 500.0), ("M3", 500.0), ("M4", 0.0), ("M5", 0.0), ("M6", 0.0), ("M7", 0.0), ("M8", 500.0), ("M9", 0.0)]
        for day, counted in (("2026-05-10", 0), ("2026-07-10", 0), ("2026-09-10", 260.0), ("2026-11-10", 260.0)):          # September may not be declared yet
            self.total(self.quiet((day, "VIR MME VERVEINE ALIX", 260.0), urssaf=months), 2000.0 + counted)

    def test_what_a_zero_does_not_prove(self):
        self.total(self.quiet(("2026-05-10", "VIR MME VERVEINE ALIX", 300.0), urssaf=[("T1", 1500.0), ("T2", 0.0)]), 2300.0)
        self.total(self.quiet(("2026-05-10", "VIR SARL LES GLYCINES FACTURE 2026-07", 300.0), urssaf=[("T1", 1500.0), ("T2", 0.0), ("T3", 500.0)]), 2300.0)          # it names an invoice
        res = year(("2026-05-10", "VIR MME VERVEINE ALIX", 300.0), numbers=range(1, 8), urssaf=[("T1", 1500.0), ("T2", 0.0), ("T3", 500.0)])
        self.assertTrue(self.asked(res, "VERVEINE"), res.flags)          # invoices were paid in the second quarter: its 0 is wrong

    def test_a_series_is_one_thing(self):
        """What the declarations leave out nine times is left out three times more, before the last quarter is declared."""
        for label in ("VIR MME VERVEINE ALIX", "VIR SEPA TILLEUL ROSE", "VIR SARL LES GLYCINES"):
            for amount in (300.0, 47.5):
                with self.subTest(label, amount=amount):
                    res = self.quiet(*monthly(label, amount), urssaf=[("T1", 1500.0), ("T2", 0.0), ("T3", 500.0)])
                    self.total(res, 2000.0)
                    self.assertEqual(len(self.asked(res, label)), 1, res.flags)
        months = [(f"2026-{m:02d}-03", f"VIR SARL LES GLYCINES {name}", 300.0 + (m > 6) * 6.3) for m, name in enumerate(("JANVIER", "FEVRIER", "MARS", "AVRIL", "MAI", "JUIN", "JUILLET", "AOUT", "SEPTEMBRE", "OCTOBRE", "NOVEMBRE", "DECEMBRE"), 1)]
        self.total(self.quiet(*months, urssaf=[("T1", 1500.0), ("T2", 0.0), ("T3", 500.0)]), 2000.0)

    def test_a_series_is_said_once(self):
        """A pension is one, whether its quarter was declared or not."""
        res = self.quiet(*monthly("VIR SEPA M PICOT ARNAUD PENSION ALIMENTAIRE", 280.0), urssaf=[("T1", 1500.0), ("T2", 0.0), ("T3", 500.0)])
        self.total(res, 2000.0)
        self.assertEqual([("12 fois" in f, "pension" in f) for f in res.info + res.flags if "PICOT" in f], [(True, True)])

    def test_what_is_not_a_series(self):
        quarters = [("T1", 1500.0), ("T2", 0.0), ("T3", 500.0)]
        self.total(self.quiet(("2026-05-10", "VIR MME VERVEINE ALIX", 300.0), ("2026-11-10", "VIR MME VERVEINE ALIX", 340.0), urssaf=quarters), 2340.0)          # once is not a series
        self.total(self.quiet(*monthly("VIR MME VERVEINE ALIX", 300.0, range(1, 10)), ("2026-11-10", "VIR MME VERVEINE ALIX TRADUCTION", 300.0), urssaf=quarters), 2300.0)      # another reason
        self.total(self.quiet(*monthly("VIR MME VERVEINE ALIX", 300.0, range(1, 10)), ("2026-11-10", "VIR MME VERVEINE ALIX", 1900.0), urssaf=quarters), 3900.0)          # another price
        declared = [("T1", 2400.0), ("T2", 900.0), ("T3", 1400.0)]
        self.total(self.quiet(*monthly("VIR MME VERVEINE ALIX", 300.0), urssaf=declared), 5600.0)          # declared: they are clients, in the last quarter too


if __name__ == "__main__":
    unittest.main()
