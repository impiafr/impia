"""A payment and its papers: which invoices one transfer pays, what a client keeps back, what a month without a statement hides.
Seam: rules.compute. The boxes were worked out on paper first. Names, numbers and amounts are fictitious."""
import itertools
import time
import unittest
from pipeline import rules
from pipeline.schema import Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap
from pipeline.test_rules_money import FEES, ME, Money, bank, inv

TILER = Issuer("Clara EXEMPLAIRE", "Pose de carrelage", "")
PLUMBER = Issuer("Clara EXEMPLAIRE", "Plomberie et chauffage", "")


def work(number, date, client, ht, vat=0.0, cat="BIC_SERVICES", iss=TILER, label="Pose"):
    return inv(number, date, client, ht, vat, cat=cat, iss=iss, lines=[(label, ht)])


def goods_and_labour(number, date, client, goods, labour, vat=0.0, label=""):
    d = inv(number, date, client, goods + labour, vat, iss=PLUMBER)
    d.invoice.lines = [InvoiceLine("Radiateur en acier", goods, "BIC_VENTES"), InvoiceLine("Pose" + label, labour, "BIC_SERVICES")]
    return d


def declared(*lines, year=2026):
    return Document("urssaf.pdf", "urssaf_recap", TILER, urssaf=UrssafRecap(year, False, [UrssafQuarter(*l) for l in lines]))


def bought(number, date, issuer, ht, label, vat=20.0):
    """A bill that the user received."""
    ttc = round(ht * (1 + vat / 100), 2)
    return Document(f"achat-{number}.pdf", "expense", Issuer(issuer, "", ""), invoice=Invoice(number, date, "Clara EXEMPLAIRE", [InvoiceLine(label, ht, "UNKNOWN")], ht, vat, ttc))


def by_month(*lines, without=()):
    """One statement a month, each with its bank fees, less those that were never downloaded."""
    return [bank((f"2026-{m:02d}-01", "FRAIS TENUE DE COMPTE", -3.0), *[l for l in lines if l[0][5:7] == f"{m:02d}"], (f"2026-{m:02d}-28", "CB ESSENCE", -40.0), file=f"releve-{m:02d}.pdf")
            for m in range(1, 13) if m not in without]


class Payments(Money):
    def boxes(self, want, *docs, **kw):
        res = rules.compute(list(docs), 2026, vl=False, **kw)
        self.assertEqual({k: round(v, 2) for k, v in res.boxes.items()}, want, res.flags + res.excluded)
        return res

    def not_asked(self, res, *words):
        for w in words:
            self.assertFalse([f for f in res.flags if w in f], f"{w} in {res.flags}")


class AMonthWithoutAStatement(Payments):
    """The declaration of the quarter is reached to the euro with the invoices that look unpaid: they were paid in the month that nobody downloaded."""
    PAID = (work("26-1", "2026-07-03", "SAS Habitat Fictif", 1750.0), work("26-4", "2026-09-04", "M. Rémi Vidal", 620.0))
    MONEY = (("2026-07-15", "VIREMENT DE SAS HABITAT FICTIF REFERENCE : 26-1", 1750.0), ("2026-09-21", "VIREMENT DE M VIDAL REMI REFERENCE : 26-4", 620.0))
    OPEN = (work("26-2", "2026-07-10", "M. Ahmed Fertil", 1340.0), work("26-3", "2026-07-24", "Gîte de la Combe", 1860.0))

    def test_the_declaration_is_reached_with_them(self):
        for said, without in (((("T3", "BIC_SERVICES", 5570.0),), (8,)), ((("M7", "BIC_SERVICES", 1750.0), ("M8", "BIC_SERVICES", 3200.0), ("M9", "BIC_SERVICES", 620.0)), (8,)),
                              ((("AN", "BIC_SERVICES", 5570.0),), (8,)), ((("T3", "BIC_SERVICES", 5570.0),), (8, 11)), ((("T3", "UNKNOWN", 5570.0),), (8,))):
            with self.subTest(said):
                res = self.boxes({"5KP": 5570.0}, *self.PAID, *self.OPEN, declared(*said), *by_month(*self.MONEY, without=without))
                self.told(res, "26-2", "26-3", "3 200,00 €", "août", "comptée", "à vérifier")
                self.not_asked(res, "non comptée", "Écart")
                self.assertFalse([f for f in res.flags if "Aucun mouvement lu en août :" in f], "one question about August")

    def test_an_invoice_that_stays_unpaid(self):
        """Three invoices are open, and only one choice of them reaches the declaration."""
        third = work("26-5", "2026-07-28", "Boulangerie du Pont", 975.0)
        res = self.boxes({"5KP": 5570.0}, *self.PAID, *self.OPEN, third, declared(("T3", "BIC_SERVICES", 5570.0)), *by_month(*self.MONEY, without=(8,)))
        self.told(res, "26-2", "26-3", "comptée", "août")
        self.told(res, "1 facture de 2026", "26-5", "non comptée")

    def test_the_vat_and_the_categories_of_the_invoices(self):
        open_ = goods_and_labour("26-2", "2026-07-10", "M. Ahmed Fertil", 900.0, 600.5, vat=10.0)
        paid = goods_and_labour("26-1", "2026-07-03", "SAS Habitat Fictif", 400.0, 300.0, vat=10.0)
        res = self.boxes({"5KO": 1300.0, "5KP": 900.5}, paid, open_, declared(("T3", "BIC_VENTES", 1300.0), ("T3", "BIC_SERVICES", 901.0)),
                         *by_month(("2026-07-15", "VIREMENT DE SAS HABITAT FICTIF REFERENCE : 26-1", 770.0), without=(8,)))
        self.told(res, "26-2", "août", "comptée", "à vérifier")

    def test_an_invoice_of_december_paid_in_a_january_that_is_missing(self):
        last = work("25-9", "2025-12-18", "Gîte de la Combe", 480.0)
        paid = work("26-1", "2026-02-03", "SAS Habitat Fictif", 1750.0)
        res = self.boxes({"5KP": 2230.0}, last, paid, declared(("T1", "BIC_SERVICES", 2230.0)), *by_month(("2026-02-15", "VIREMENT DE SAS HABITAT FICTIF REFERENCE : 26-1", 1750.0), without=(1,)))
        self.told(res, "25-9", "janvier", "comptée")

    def test_nothing_proves_it(self):
        """The statements are all there, the declaration is not reached to the euro, or the missing month belongs to another quarter."""
        for said, without in ((5570.0, ()), (5400.0, (8,)), (5570.0, (4,)), (2370.0, (8,))):
            with self.subTest((said, without)):
                res = self.boxes({"5KP": 2370.0}, *self.PAID, *self.OPEN, declared(("T3", "BIC_SERVICES", said)), *by_month(*self.MONEY, without=without))
                self.told(res, "26-2", "26-3", "non comptée")
        res = self.boxes({"5KP": 2370.0}, *self.PAID, *self.OPEN, *by_month(*self.MONEY, without=(8,)))
        self.told(res, "26-2", "26-3", "non comptée", "août")

    def test_a_private_credit_does_not_hide_it(self):
        """The invoices reach the declaration alone: the 120 € of a friend are left out, and the invoice of August counts."""
        open_, friend = work("26-2", "2026-07-10", "M. Ahmed Fertil", 1340.0), ("2026-09-24", "VIR M LACAZE BENOIT", 120.0)
        res = self.boxes({"5KP": 3710.0}, *self.PAID, open_, declared(("T3", "BIC_SERVICES", 3710.0)), *by_month(*self.MONEY, friend, without=(8,)))
        self.told(res, "26-2", "comptée", "août", "à vérifier")
        self.told(res, "LACAZE", "non compté", "atteintes sans lui")
        self.not_asked(res, "Écart")
        # with the credit, or with neither: what the declaration says wins as before
        self.told(self.boxes({"5KP": 3830.0}, *self.PAID, open_, declared(("T3", "BIC_SERVICES", 3830.0)), *by_month(*self.MONEY, friend, without=(8,))), "26-2", "comptée", "août")
        self.told(self.boxes({"5KP": 2490.0}, *self.PAID, open_, declared(("T3", "BIC_SERVICES", 2490.0)), *by_month(*self.MONEY, friend, without=(8,))), "26-2", "non comptée")

    def test_an_invoice_written_long_before_or_after_the_missing_month(self):
        for day in ("2026-02-10", "2026-09-10"):
            res = self.boxes({"5KP": 2370.0}, *self.PAID, work("26-2", day, "M. Ahmed Fertil", 1340.0), declared(("T3", "BIC_SERVICES", 3710.0)), *by_month(*self.MONEY, without=(8,)))
            self.told(res, "26-2", "non comptée")

    def test_two_choices_reach_the_declaration(self):
        """1 000 + 500 or 900 + 600: what was declared counts whichever was paid, when the boxes are the same."""
        def year(goods):
            split = lambda number, client, ht: goods_and_labour(number, "2026-07-10", client, goods, ht - goods)
            return [goods_and_labour("26-1", "2026-07-03", "SAS Habitat Fictif", 750.0, 1000.0), split("26-2", "M. Ahmed Fertil", 1000.0), split("26-3", "Gîte de la Combe", 500.0),
                    goods_and_labour("26-5", "2026-07-10", "Boulangerie du Pont", 300.0, 600.0), goods_and_labour("26-6", "2026-07-10", "Mme Inès Royer", 300.0, 300.0),
                    declared(("T3", "UNKNOWN", 3250.0)), *by_month(self.MONEY[0], without=(8,))]
        res = self.boxes({"5KO": 1350.0, "5KP": 1900.0}, *year(300.0))
        self.told(res, "1 500,00 €", "comptées", "août", "atteinte à l'euro", "à vérifier")
        self.told(res, "2 factures de 2026", "non comptées")
        res = self.boxes({"5KO": 750.0, "5KP": 1000.0}, *year(100.0))
        self.told(res, "4 factures de 2026", "non comptées", "août")


class APartOfAnInvoice(Payments):
    """A client who pays less than their only open invoice pays a part of it, in the boxes of that invoice."""

    def test_a_deposit_that_names_the_client(self):
        for client, label in (("Mlle Inès Royer", "VIR MLLE ROYER INES BOUQUET MARIAGE 1/2"), ("M. Ahmed Fertil", "VIR INST AHMED FERTIL acompte salle de bain"), ("SCI Les Tilleuls", "VIREMENT DE SCI LES TILLEULS"),
                              ("Gîte de la Combe", "VIR SEPA RECU /DE GITE DE LA COMBE /MOTIF TRAVAUX")):
            with self.subTest(label):
                res = self.boxes({"5KO": 200.0, "5KP": 200.0}, goods_and_labour("26-4", "2026-04-02", client, 425.0, 425.0), bank(("2026-04-07", label, 400.0), *FEES))
                self.told(res, "26-4", "850,00 €", "400,00 €", "à vérifier")
                self.not_asked(res, "non comptée", "sans facture")

    def test_several_parts(self):
        parts = [(f"2026-{m:02d}-05", f"VIR SCI LES TILLEULS ECHEANCE {m - 3}", 100.0) for m in (4, 5, 6, 7)]
        res = self.boxes({"5KO": 200.0, "5KP": 200.0}, goods_and_labour("26-4", "2026-04-02", "SCI Les Tilleuls", 300.0, 300.0), bank(*parts, *FEES))
        self.told(res, "26-4", "600,00 €", "400,00 €", "à vérifier")

    def test_the_rest_from_somebody_else(self):
        """The mother of the bride, a cheque: the exact rest, to confirm."""
        docs = [goods_and_labour("26-4", "2026-04-02", "Mlle Inès Royer", 690.0, 160.0), work("26-5", "2026-04-04", "SCI Les Tilleuls", 610.0, iss=PLUMBER)]
        first = ("2026-04-07", "VIR MLLE ROYER INES CHAUFFAGE 1/2", 400.0), ("2026-04-15", "VIR SCI LES TILLEULS 26-5", 610.0)
        for label in ("VIR MME LEFORT MARTINE", "VIR LEFORT", "REMISE CHEQUE 0000871"):
            with self.subTest(label):
                res = self.boxes({"5KO": 690.0, "5KP": 770.0}, *docs, bank(*first, ("2026-05-19", label, 450.0), *FEES))
                self.told(res, "26-4", label, "450,00 €", "à confirmer")
                self.not_asked(res, "Montant encaissé retenu", "sans facture")

    def test_a_deposit_of_the_year_before_written_on_the_invoice(self):
        last = goods_and_labour("25-31", "2025-12-18", "Mlle Élodie Rambert", 950.0, 250.0, label=" (acompte de 400 EUR reçu le 12/12/2025)")
        res = self.boxes({"5KO": 633.33, "5KP": 166.67}, last, bank(("2026-02-10", "VIR MLLE RAMBERT ELODIE SOLDE TRAVAUX", 800.0), *FEES))
        self.quiet(res)
        self.done(res, "25-31", "400,00 €", "2025")
        for said in ("acompte reçu le 12/12/2025 : 400,00 €", "acompte 400 € du 12/12/2025 déduit", "déjà réglé : 400 € le 12/12/2025", "acompte versé en décembre 2025 : 400 €", "arrhes 400 € reçues le 12/12/2025", "acompte 12/12/2025 400 €"):
            with self.subTest(said):
                last = goods_and_labour("25-31", "2025-12-18", "Mlle Élodie Rambert", 950.0, 250.0, label=f" ({said})")
                self.quiet(self.boxes({"5KO": 633.33, "5KP": 166.67}, last, bank(("2026-02-10", "VIR MLLE RAMBERT ELODIE SOLDE TRAVAUX", 800.0), *FEES)))
        for said in ("acompte de 300 EUR reçu le 12/12/2025", "acompte de 400 EUR", "garantie 2025, 400 €"):            # another amount, no year, no deposit
            with self.subTest(said):
                last = goods_and_labour("25-31", "2025-12-18", "Mlle Élodie Rambert", 950.0, 250.0, label=f" ({said})")
                self.told(self.boxes({"5KO": 633.33, "5KP": 166.67}, last, bank(("2026-02-10", "VIR MLLE RAMBERT ELODIE SOLDE TRAVAUX", 800.0), *FEES)), "25-31", "à vérifier")
        this = goods_and_labour("26-1", "2026-01-18", "Mlle Élodie Rambert", 950.0, 250.0, label=" (acompte de 400 EUR reçu le 12/01/2026)")
        self.told(self.boxes({"5KO": 633.33, "5KP": 166.67}, this, bank(("2026-02-10", "VIR MLLE RAMBERT ELODIE SOLDE TRAVAUX", 800.0), *FEES)), "26-1", "à vérifier")

    def test_what_is_not_a_part_of_it(self):
        """Two invoices are open, the label quotes another one, half of the name only, a private reason, or more than what is due."""
        one, two = goods_and_labour("F-4", "2026-04-02", "M. Paul Garnier", 425.0, 425.0), goods_and_labour("F-5", "2026-04-03", "M. Paul Garnier", 700.0, 200.0)
        for docs, label, amount in (([one, two], "VIR M PAUL GARNIER", 400.0), ([one], "VIR M PAUL GARNIER FACTURE F-9", 400.0), ([one], "VIR GARNIER ALICE ET HUGO", 400.0), ([one], "VIR M PAUL GARNIER REMBOURSEMENT RESTAURANT", 40.0), ([one], "VIR M PAUL GARNIER CADEAU LEA", 40.0),
                                    ([one], "VIR M PAUL GARNIER", 1100.0)):
            with self.subTest(label=label, docs=len(docs)):
                res = rules.compute([*docs, bank(("2026-04-20", label, amount), *FEES)], 2026, vl=False)
                self.told(res, "F-4", "non comptée")
        self.told(rules.compute([one, bank(("2026-01-20", "VIR M PAUL GARNIER", 400.0), *FEES)], 2026, vl=False), "F-4", "non comptée")

    def test_private_money_of_a_client_is_no_part_of_it(self):
        """She owes an invoice, and helps every month: her help does not pay it."""
        curtains = goods_and_labour("F-4", "2026-03-02", "Mme Edwige Morel", 500.0, 400.0)
        for reason in ("AIDE MENSUELLE", "COMPTE COMMUN", "POUR TES VACANCES", "ARGENT DE POCHE"):
            with self.subTest(reason):
                res = rules.compute([curtains, bank(*[(f"2026-{m:02d}-05", f"VIR MME MOREL EDWIGE {reason}", 100.0) for m in range(4, 8)], *FEES)], 2026, vl=False)
                self.assertFalse(res.boxes, res.flags)
                self.told(res, "F-4", "non comptée")
                self.not_asked(res, "MOREL")
        res = self.boxes({"5KO": 111.11, "5KP": 88.89}, curtains, bank(("2026-04-05", "VIR MME MOREL EDWIGE ACOMPTE", 100.0), ("2026-05-05", "VIR MME MOREL EDWIGE POUR LES TRAVAUX", 100.0), *FEES))
        self.told(res, "F-4", "200,00 €", "à vérifier")

    def test_the_bank_drops_the_legal_form(self):
        """A training paid by a fund and by the client, who is a « SARL » on the invoice only."""
        docs = [work("F2026-003", "2026-03-13", "Garage Thierry Lambert SARL", 1300.0)]
        money = ("2026-04-10", "VIR RECU 9610008562S DE: GARAGE THIERRY LAMBERT MOTIF: RESTE A CHARGE", 400.0), ("2026-05-05", "VIR RECU 9612401190S DE: OPCO TERTIA MOTIF: F2026-003", 900.0)
        self.quiet(self.boxes({"5KP": 1300.0}, *docs, bank(*money, *FEES)))
        res = self.boxes({"5KP": 400.0}, work("26-1", "2026-03-13", "SCI Aubin", 1300.0), bank(("2026-04-10", "VIR MME AUBIN", 400.0), *FEES))
        self.told(res, "26-1", "non comptée")

    def test_a_rest_that_two_invoices_wait_for(self):
        """Nobody can tell whose rest it is: the money counts, without a name on it."""
        docs = [work("F-4", "2026-04-02", "M. Paul Garnier", 850.0), work("F-5", "2026-04-03", "Mme Inès Royer", 650.0)]
        res = self.boxes({"5KP": 1050.0}, *docs, bank(("2026-04-07", "VIR M PAUL GARNIER 1/2", 400.0), ("2026-04-08", "VIR MME INES ROYER 1/2", 200.0), ("2026-05-19", "REMISE CHEQUE 0000871", 450.0), *FEES))
        self.assertFalse([f for f in res.flags if "0000871" in f and "F-4" in f and "F-5" not in f], res.flags)


class WhatThePayerBilled(Payments):
    """Who pays keeps back what they billed: the invoice is worth its whole amount, the bill in the pile says why less came in."""

    def test_a_gallery_that_keeps_its_commission(self):
        for client, label in (("Galerie du Port, Vichy", "VIREMENT EN VOTRE FAVEUR GALERIE DU PORT DEPOT VENTE DV-{}"), ("Galerie du Port", "VIR SEPA GALERIE DU PORT"), ("SARL Le Marché aux Herbes", "VIR LE MARCHE AUX HERBES vente trimestre {}")):
            with self.subTest(label):
                sold = [(1, "2026-03-31", 280.0, 70.0, "2026-04-15"), (2, "2026-06-30", 460.0, 115.0, "2026-07-15"), (3, "2026-09-30", 635.0, 158.75, "2026-10-14")]
                docs = [d for n, day, price, fee, _ in sold for d in (work(f"DV-{n}", day, client, price, label="Pièces vendues en dépôt"), bought(f"OT-{n}", day, client.split(",")[0], fee, "Commission 30 % sur dépôt-vente, retenue sur le versement"))]
                res = self.boxes({"5KP": 1375.0}, *docs, bank(*[(day, label.format(n), price - round(1.2 * fee, 2)) for n, _, price, fee, day in sold], *FEES))
                self.quiet(res)
                self.done(res, "DV-1", "DV-3", "412,50 €", "commission")

    def test_a_platform_that_bills_each_mission(self):
        for client, label, issuer in (("Verdoyance SAS (via Malt)", "Malt Community - Virement entrant - Mission Verdoyance M-48201", "Malt Community SA"), ("Verdoyance SAS", "VIR MALT COMMUNITY SA", "Malt Community SA"),
                                      ("Mme Inès Royer", "VIR SEPA STRIPE PAYMENTS EUROPE", "Stripe Payments Europe Ltd")):
            with self.subTest(label):
                docs = [work("26-3", "2026-03-12", client, 2000.0), bought("MC-1", "2026-03-30", issuer, 200.0, "Commission de service, mission M-48201"),
                        work("26-8", "2026-07-24", client, 1500.0), bought("MC-2", "2026-08-10", issuer, 150.0, "Commission de service, mission M-51877")]
                res = self.boxes({"5KP": 3500.0}, *docs, bank(("2026-03-30", label, 1760.0), ("2026-08-10", label, 1320.0), *FEES))
                self.quiet(res)
                self.done(res, "26-3", "26-8", "420,00 €", "commission")

    def test_the_sentence_counts_the_invoices(self):
        """One invoice, two bills of commission."""
        docs = [work("26-1", "2026-03-02", "Galerie du Port", 1000.0), bought("GP-1", "2026-03-10", "Galerie du Port", 100.0, "Commission de vente", vat=0.0), bought("GP-2", "2026-03-10", "Galerie du Port", 50.0, "Commission sur encadrement", vat=0.0)]
        self.done(self.boxes({"5KP": 1000.0}, *docs, bank(("2026-03-25", "VIR GALERIE DU PORT 26-1", 850.0), *FEES)), "1 facture payée moins la commission de Galerie du Port, 150,00 €")

    def test_a_client_who_deducts_their_own_bill(self):
        """A printer, a landlord, two bills at once, a user who charges VAT: counted in full, one point to check."""
        for what, vat, bills, came in (("a printer", 0.0, [(180.0, "Tirage de cartes")], 584.0), ("a rent", 0.0, [(100.0, "Location du local, octobre")], 680.0), ("two bills", 0.0, [(100.0, "Encres"), (80.0, "Papier")], 584.0), ("the user charges VAT", 20.0, [(180.0, "Tirage")], 744.0)):
            for label in ("VIR IMPRIMERIE DELVAUX FACTURE F-13 DEDUCTION FAITE", "VIR IMPRIMERIE DELVAUX"):
                with self.subTest(what, label=label):
                    docs = [bought(f"D-{n}", "2026-10-20", "Imprimerie Delvaux et Fils", ht, text) for n, (ht, text) in enumerate(bills)]
                    res = self.boxes({"5KP": 800.0}, work("F-13", "2026-10-29", "Imprimerie Delvaux", 800.0, vat), *docs, bank(("2026-11-19", label, came), *FEES))
                    self.told(res, "F-13", "D-0", "800,00 €", "en entier", "à vérifier")
                    self.not_asked(res, "Montant encaissé retenu", "non pris en compte")

    def test_what_the_bill_does_not_explain(self):
        """Already paid by a debit, from somebody else, of another amount, or used by an earlier invoice: only the money received counts."""
        sold, short, paid = work("F-13", "2026-10-29", "Imprimerie Delvaux", 800.0), bought("D-1", "2026-10-20", "Imprimerie Delvaux et Fils", 180.0, "Tirage de cartes"), ("2026-11-19", "VIR IMPRIMERIE DELVAUX FACTURE F-13", 584.0)
        for what, docs, money in (("paid by a debit", [sold, short], [paid, ("2026-11-02", "VIR SEPA EMIS IMPRIMERIE DELVAUX D-1", -216.0)]),
                                  ("somebody else", [sold, bought("D-1", "2026-10-20", "Papeterie du Lac", 180.0, "Papier")], [paid]),
                                  ("another amount", [sold, bought("D-1", "2026-10-20", "Imprimerie Delvaux et Fils", 190.0, "Tirage de cartes")], [paid])):
            with self.subTest(what):
                res = self.boxes({"5KP": 584.0}, *docs, bank(*money, *FEES))
                self.told(res, "F-13", "800,00 €", "584,00 €", "Montant encaissé retenu")
        res = self.boxes({"5KP": 1384.0}, sold, work("F-14", "2026-11-29", "Imprimerie Delvaux", 800.0), short, bank(paid, ("2026-12-10", "VIR IMPRIMERIE DELVAUX FACTURE F-14", 584.0), *FEES))
        self.told(res, "F-14", "584,00 €", "Montant encaissé retenu")

    def test_a_payment_in_full_is_not_touched(self):
        res = self.boxes({"5KP": 800.0}, work("F-13", "2026-10-29", "Imprimerie Delvaux", 800.0), bought("D-1", "2026-10-20", "Imprimerie Delvaux et Fils", 180.0, "Tirage de cartes"),
                         bank(("2026-11-19", "VIR IMPRIMERIE DELVAUX FACTURE F-13", 800.0), *FEES))
        self.not_asked(res, "F-13")

    def test_the_payment_of_another_year(self):
        """The deposit came in 2025: only what was settled in 2026 counts, the bill with it."""
        res = self.boxes({"5KP": 500.0}, work("F-13", "2025-10-29", "Imprimerie Delvaux", 800.0), bought("D-1", "2026-01-20", "Imprimerie Delvaux et Fils", 100.0, "Tirage de cartes"),
                         bank(("2025-11-19", "VIR IMPRIMERIE DELVAUX FACTURE F-13", 300.0), ("2026-02-02", "VIR IMPRIMERIE DELVAUX FACTURE F-13", 380.0), *FEES))
        self.told(res, "F-13", "en entier")


class AFewCents(Payments):
    """A client who rounds to the euro has paid the invoice; one euro more is another payment."""

    def test_the_rounding_of_a_client(self):
        sold = work("F-13", "2026-10-29", "Imprimerie Delvaux", 800.0)
        for came in (799.6, 800.0, 800.4):
            with self.subTest(came):
                self.quiet(self.boxes({"5KP": 800.0}, sold, bank(("2026-11-19", "VIR IMPRIMERIE DELVAUX", came), *FEES)))
        self.told(self.boxes({"5KP": 801.0}, sold, bank(("2026-11-19", "VIR IMPRIMERIE DELVAUX", 801.0), *FEES)), "801,00 €", "à confirmer")


class APayoutThatNamesTheClient(Payments):
    """The platform writes whose invoice it pays: that one, before the commission, even when another price is as near."""

    def test_the_client_in_the_label(self):
        for client, label in (("Verdoyance SAS (via Malt)", "Malt Community - Virement entrant - Mission Verdoyance M-48201"), ("Verdoyance - mission Malt", "VIR MALT COMMUNITY VERDOYANCE"), ("Verdoyance c/o Malt", "MALT VERDOYANCE"), ("Verdoyance, projet Malt", "VIR MALT COMMUNITY VERDOYANCE"), ("Verdoyance SAS", "VIR MALT COMMUNITY SA VERDOYANCE"), ("Mme Inès Royer", "VIR SEPA PAYPAL ROYER INES"),
                              ("Verdoyance", "VIR SEPA RECU /DE STRIPE PAYMENTS /MOTIF VERDOYANCE")):
            for order in (1, -1):
                with self.subTest(label, order=order):
                    docs = [work("26-2", "2026-03-01", "Agence Lumen", 1900.0), work("26-3", "2026-03-12", client, 2000.0)][::order]
                    res = self.boxes({"5KP": 2000.0}, *docs, bank(("2026-03-30", label, 1760.0), *FEES))
                    self.told(res, "26-3", "240,00 €", "commission", "à confirmer")
                    self.told(res, "26-2", "non comptée")

    def test_a_platform_that_writes_no_name(self):
        """« (via Malt) » on the invoice says how the client pays: the only price that fits."""
        res = self.boxes({"5KP": 2000.0}, work("26-3", "2026-03-12", "Verdoyance SAS (via Malt)", 2000.0), bank(("2026-03-30", "VIR MALT COMMUNITY SA", 1760.0), *FEES))
        self.told(res, "26-3", "240,00 €", "commission", "à confirmer")
        res = self.boxes({"5KP": 1760.0}, work("26-2", "2026-03-01", "Agence Lumen", 1900.0), work("26-3", "2026-03-12", "Verdoyance SAS (via Malt)", 2000.0), bank(("2026-03-30", "VIR MALT COMMUNITY SA", 1760.0), *FEES))
        self.told(res, "26-2", "26-3", "non comptées")

    def test_a_client_called_like_a_platform_pays_alone(self):
        res = self.boxes({"5KP": 1760.0}, work("26-3", "2026-03-12", "Brasserie du Malt", 2000.0), bank(("2026-03-30", "VIR BRASSERIE DU MALT", 1760.0), *FEES))
        self.not_asked(res, "commission")


class SeveralChequesInOneDeposit(Payments):
    """The bank writes one amount for the whole deposit: the only invoices left open that add up to it."""
    OPEN = (goods_and_labour("26-09", "2026-03-18", "Boulangerie du Pont", 145.0, 260.0, vat=20.0), goods_and_labour("26-10", "2026-03-27", "M. Ibrahima Sorel", 38.0, 95.0, vat=10.0),
            work("26-11", "2026-04-02", "Mme Inès Royer", 1200.0, 10.0, iss=PLUMBER), work("26-12", "2026-04-05", "SCI Les Tilleuls", 77.0, 10.0, iss=PLUMBER))

    def test_two_three_or_four(self):
        for n, labels in ((2, ("REMISE CHEQUES BORDEREAU 5102485", "REM CHQ 5102485", "REMISE DE 2 CHEQUES", "REMISE CHEQUES BORD 0098112 2 CHQ", "REM CHQ BORD 889 NBRE CHQ 002", "DEPOT DE CHEQUES", "VERSEMENT CHEQUES 0098112")),
                          (3, ("REMISE CHEQUES", "REMISE DE CHEQUES N 7780021 (3 CHQ)")), (4, ("REMISE CHEQUES", "REMISE 4 CHEQUES"))):
            paid = self.OPEN[:n]
            goods, labour = (sum(l.amount_ht for d in paid for l in d.invoice.lines if l.category == c) for c in ("BIC_VENTES", "BIC_SERVICES"))
            for label in labels:
                with self.subTest(label, n=n):
                    res = self.boxes({"5KO": goods, "5KP": labour}, *paid, bank(("2026-04-15", label, round(sum(d.invoice.total_ttc for d in paid), 2)), *FEES))
                    self.quiet(res)
                    self.done(res, label, f"règle {n} factures", "26-09, 26-10")

    def test_one_choice_among_the_open_invoices(self):
        res = self.boxes({"5KO": 183.0, "5KP": 355.0}, *self.OPEN, bank(("2026-04-15", "REMISE CHEQUES BORDEREAU 5102485", 632.3), *FEES))
        self.done(res, "26-09, 26-10", "632,30 €")
        self.told(res, "26-11, 26-12", "non comptées")

    def test_several_choices(self):
        """100 + 50 or 90 + 60: the money counts once, one question."""
        docs = [work(f"26-{n}", "2026-04-01", c, a, iss=PLUMBER) for n, c, a in ((1, "Mme Inès Royer", 100.0), (2, "M. Paul Garnier", 50.0), (3, "Gîte de la Combe", 90.0), (4, "SCI Les Tilleuls", 60.0))]
        res = self.boxes({"5KP": 150.0}, *docs, bank(("2026-04-15", "REMISE CHEQUES BORDEREAU 5102485", 150.0), *FEES))
        self.told(res, "REMISE CHEQUES BORDEREAU 5102485", "même total", "à confirmer")
        self.not_asked(res, "sans facture")

    def test_the_same_price_many_times(self):
        """Three sessions out of five, whichever they are: the box does not change."""
        docs = [work(f"26-{n}", f"2026-04-0{n}", f"Mme Inès Royer{c}", 60.0, cat="BNC", iss=ME) for n, c in enumerate("abcde", 1)]
        self.done(self.boxes({"5HQ": 180.0}, *docs, bank(("2026-04-15", "REMISE CHEQUES BORDEREAU 5102485", 180.0), *FEES)), "règle 3 factures")

    def test_the_balance_of_one_and_the_whole_of_the_other(self):
        """A deposit was paid by transfer, and the balance by cheque, with the cheque of somebody else."""
        docs = [goods_and_labour("26-7", "2026-04-02", "M. Loïc Kervella", 900.0, 300.0), goods_and_labour("26-8", "2026-04-10", "Mme Dina Sorel", 150.0, 150.0)]
        for first in ("VIR INST M KERVELLA LOIC 26-7 ACOMPTE", "VIR INST M KERVELLA LOIC ACOMPTE"):
            for label in ("REMISE DE 2 CHEQUES N 5521778", "REMISE CHEQUES BORDEREAU 5521778"):
                with self.subTest(first, label=label):
                    res = self.boxes({"5KO": 1050.0, "5KP": 450.0}, *docs, bank(("2026-04-08", first, 400.0), ("2026-05-11", label, 1100.0), *FEES))
                    self.not_asked(res, "26-7", "26-8", "sans facture")
                    self.done(res, label, "règle 2 factures", "restait")
        for what, money in (("before the deposit", (("2026-04-28", "VIR INST M KERVELLA LOIC 26-7 ACOMPTE", 400.0), ("2026-04-14", "REMISE DE 2 CHEQUES", 1100.0))), ("three cheques", (("2026-04-08", "VIR INST M KERVELLA LOIC 26-7 ACOMPTE", 400.0), ("2026-05-11", "REMISE DE 3 CHEQUES", 1100.0))),
                            ("half a year later", (("2026-04-08", "VIR INST M KERVELLA LOIC 26-7 ACOMPTE", 400.0), ("2026-11-11", "REMISE DE 2 CHEQUES", 1100.0)))):
            with self.subTest(what):
                self.told(rules.compute([*docs, bank(*money, *FEES)], 2026, vl=False), "sans facture correspondante", "CHEQUES")

    def test_what_is_no_group(self):
        """One cheque, another number of cheques, a transfer, an invoice written after the deposit or long before: the money counts and is asked about."""
        two, three = self.OPEN[:2], self.OPEN[1:]
        late, old = work("26-10", "2026-04-20", "M. Ibrahima Sorel", 133.0, 10.0, iss=PLUMBER), work("26-10", "2025-10-20", "M. Ibrahima Sorel", 133.0, 10.0, iss=PLUMBER)
        for docs, label, amount in ((two, "REMISE CHEQUES BORD 0098112 1 CHQ", 632.3), (two, "REMISE CHEQUE 0098112 NBRE CHQ 001", 632.3), (three, "REMISE DE 2 CHEQUES", 1551.0), (two, "VIR SEPA MARCHAND LEA", 632.3),
                                    ([two[0], late], "REMISE CHEQUES", 632.3), ([two[0], old], "REMISE CHEQUES", 632.3)):
            with self.subTest(label, docs=[d.invoice.number for d in docs]):
                res = rules.compute([*docs, bank(("2026-04-15", label, amount), *FEES)], 2026, vl=False)
                self.told(res, "sans facture correspondante", label)

    def test_one_invoice_of_this_amount_goes_first(self):
        one = work("26-13", "2026-04-07", "Mme Solène Azur", 574.82, 10.0, iss=PLUMBER)
        res = rules.compute([*self.OPEN[:2], one, bank(("2026-04-15", "REMISE CHEQUES BORDEREAU 5102485", 632.3), *FEES)], 2026, vl=False)
        self.assertEqual({k: round(v, 2) for k, v in res.boxes.items()}, {"5KP": 574.82}, res.flags)
        res = rules.compute([*self.OPEN[:2], one, bank(("2026-04-15", "REMISE DE 2 CHEQUES", 632.3), *FEES)], 2026, vl=False)
        self.assertEqual({k: round(v, 2) for k, v in res.boxes.items()}, {"5KO": 183.0, "5KP": 355.0}, res.flags)

    def test_a_big_pile_stays_fast(self):
        docs = [work(f"26-{n}", f"2026-{1 + n // 10:02d}-{1 + n % 10:02d}", f"Client Numéro{chr(97 + n % 26)}{chr(97 + n // 26)}", 40.0 + 7.3 * n) for n in range(110)]
        money = [(f"2026-{1 + n // 10:02d}-{12 + n % 10:02d}", f"REMISE CHEQUES {n:06d}", 311.17 + 13.37 * n) for n in range(110)]
        start = time.process_time()
        rules.compute([*docs, bank(*money, *FEES)], 2026, vl=False)
        self.assertLess(time.process_time() - start, 4.0)


class WhatWasLeftOnEachInvoice(Payments):
    """One transfer names two invoices that their clients paid in part: it pays what was left of each, not a share in proportion."""

    def test_an_aid_on_two_repairs(self):
        for third in ("VIR SEPA CA DU VAL FICTIF COUP DE POUCE VELO 26-04 26-07", "VIR SEPA OPCO TERTIA 26-04 26-07", "VIR MUTUELLE FICTIVE TIERS PAYANT 26-04 ET 26-07"):
            for blin in ("VIR INST EDOUARD BLIN revision", "VIR EDOUARD BLIN 26-04"):
                for day in ("2026-04-13", "2026-08-13"):
                    with self.subTest(third, blin=blin, day=day):
                        docs = [goods_and_labour("26-04", "2026-04-10", "M. Édouard Blin", 37.0, 85.0), goods_and_labour("26-07", "2026-05-28", "Mme Rachida Amrani", 24.5, 70.0)]
                        money = (day, blin, 72.0), ("2026-06-02", "VIR SEPA MME AMRANI RACHIDA FACT 26-07", 44.5), ("2026-07-21", third, 100.0)
                        res = self.boxes({"5KO": 61.5, "5KP": 155.0}, *docs, bank(*money, *FEES))
                        self.not_asked(res, "26-04", "26-07", "sans facture")
                        self.done(res, "règle 2 factures (26-04, 26-07)", "restait")

    def test_the_balance_of_one_and_the_whole_of_the_other(self):
        docs = [goods_and_labour("F-1", "2026-04-10", "SCI Les Tilleuls", 600.0, 400.0), work("F-2", "2026-05-28", "SCI Les Tilleuls", 500.0, iss=PLUMBER)]
        for first in ("VIR SCI LES TILLEULS F-1 ACOMPTE", "VIR SCI LES TILLEULS ACOMPTE"):
            res = self.boxes({"5KO": 600.0, "5KP": 900.0}, *docs, bank(("2026-04-15", first, 300.0), ("2026-06-10", "VIR SCI LES TILLEULS SOLDE F-1 ET F-2", 1200.0), *FEES))
            self.not_asked(res, "F-1", "F-2")

    def test_short_numbers_said_together(self):
        """« FACT 21 ET 22 »: the second one has no word before it."""
        docs = [goods_and_labour("21", "2026-05-20", "SCI Les Tilleuls", 1000.0, 200.0), work("22", "2026-06-20", "SCI Les Tilleuls", 500.0, iss=PLUMBER)]
        for said in ("FACT 21 ET 22", "FACTURES 21, 22", "FACT N 21 + 22", "FACTURES 21 & 22 SOLDE", "FACT 22 ET 21", "FACTURES N° 021 ET 022 MERCI"):
            with self.subTest(said):
                res = self.boxes({"5KO": 1000.0, "5KP": 700.0}, *docs, bank(("2026-05-25", "VIR SCI LES TILLEULS ACPTE FACT 21", 600.0), ("2026-07-05", f"VIR SCI LES TILLEULS {said}", 1100.0), *FEES))
                self.not_asked(res, "21", "22")
        other = work("6", "2026-05-20", "SCI Les Tilleuls", 300.0, iss=PLUMBER)
        for said in ("FACT 22 ET 6 PORTES", "FACT 22, 6 RUE DU PORT", "FACT 22 6/7"):              # six doors, an address, a day
            with self.subTest(said):
                self.told(self.boxes({"5KP": 500.0}, other, docs[1], bank(("2026-07-05", f"VIR SCI LES TILLEULS {said}", 500.0), *FEES)), "1 facture de 2026", "300,00 €", "non comptée")

    def test_the_deposit_of_another_year(self):
        docs = [work("F-1", "2025-12-10", "SCI Les Tilleuls", 1000.0), work("F-2", "2026-01-28", "SCI Les Tilleuls", 500.0)]
        self.boxes({"5KP": 1200.0}, *docs, bank(("2025-12-15", "VIR SCI LES TILLEULS F-1 ACOMPTE", 300.0), ("2026-02-10", "VIR SCI LES TILLEULS SOLDE F-1 ET F-2", 1200.0), *FEES))

    def test_nothing_says_the_parts(self):
        docs = [goods_and_labour("F-1", "2026-04-10", "M. Édouard Blin", 60.0, 60.0), work("F-2", "2026-05-28", "Mme Rachida Amrani", 80.0, iss=PLUMBER)]
        res = self.boxes({"5KO": 30.0, "5KP": 70.0}, *docs, bank(("2026-07-21", "VIR OPCO TERTIA F-1 F-2", 100.0), *FEES))
        self.told(res, "règle 2 factures", "réparti au prorata", "À confirmer")


class WhoPaysGoesFirst(Payments):
    """A transfer that names the client in other words, or a cheque of the amount, pays the invoice; a payout only takes what nothing else explains."""

    def test_a_payout_does_not_take_the_invoice_of_somebody_who_paid(self):
        for client, label in (("Pension Quatre Pattes", "VIR SEPA EURL QUATRE PATTES FACT TOILETTAGE AOUT"), ("Mme Lacoste, pour Jules", "VIR MME LACOSTE VIRGINIE"), ("Commune de Kerlouan-sur-Mer", "VIR COMMUNE DE KERLOUAN"),
                              ("Élevage du Moulin", "REM CHQ N 00455319"), ("Élevage du Moulin", "VIR LR726 TOILETTAGE")):
            for payout in ("2026-09-04", "2026-12-11"):
                for order in (1, -1):
                    with self.subTest(label, payout=payout, order=order):
                        docs = [work("LR7-26", "2026-08-31", client, 450.0), work("LR6-26", "2026-02-10", "Mme Inès Royer", 90.0)]
                        money = [("2026-09-10", label, 450.0), ("2026-02-20", "VIR MME ROYER INES LR6-26", 90.0), (payout, "VIR PAYPAL EUROPE ZETTLE PPZ1657723", 429.35)]
                        res = self.boxes({"5KP": 969.35}, *docs, bank(*sorted(money)[::order], *FEES))
                        self.not_asked(res, "LR7-26", "crédit")
                        self.told(res, "1 versement de plateforme", "429,35 €")

    def test_a_payout_takes_what_nothing_else_explains(self):
        res = self.boxes({"5KP": 450.0}, work("LR7-26", "2026-08-31", "Pension Quatre Pattes", 450.0), bank(("2026-09-04", "VIR PAYPAL EUROPE ZETTLE PPZ1657723", 429.35), *FEES))
        self.told(res, "LR7-26", "20,65 €", "commission", "à confirmer")


class FeesThatThePlatformBilled(Payments):
    """Payouts without an invoice, and the bills of what the platform kept: the turnover is their sum."""
    SOLD = {"01": (200.0, 300.0), "02": (400.0,), "03": (250.0, 150.0, 100.0)}

    def year(self, label, issuer, text, rate=0.05, day="28", vat=0.0, months=("01", "02", "03"), bills=None, money=(), docs=(), ht=None):
        payouts = [(f"2026-{m}-{7 * k + 6:02d}", label, round(a * (1 - rate), 2)) for m, sold in self.SOLD.items() for k, a in enumerate(sold)]
        made = [bought(f"C-{m}", f"2026-{m}-{day}", issuer, round(sum(self.SOLD[m]) * rate / (1 + vat / 100), 2), text.format({"01": "janvier", "02": "février", "03": "mars"}[m]), vat=vat) for m in months]
        invoice = work("26-1", "2026-01-10", "SCI Les Tilleuls", 100.0)
        return [invoice, *(made if bills is None else bills), *docs, bank(*payouts, ("2026-01-15", "VIR SCI LES TILLEULS 26-1", 100.0), *money, *FEES)]

    def test_one_bill_a_month(self):
        for label, issuer, text, rate, vat in (("VIR PAYPAL EUROPE ZETTLE PPZ1657", "PayPal (Europe) - Zettle", "Frais Zettle {} 2026 : 4 versements", 0.0175, 0.0), ("VIR SUMUP PAYMENTS LIMITED PAYOUT 130426", "SumUp Payments Limited", "Commissions carte {} 2026", 0.0175, 0.0),
                                               ("VIR STRIPE TECHNOLOGY EUROPE", "Stripe Payments Europe Ltd", "Stripe processing fees", 0.03, 0.0), ("VIR ETSY IRELAND UC", "Etsy Ireland UC", "Frais de transaction et de mise en vente", 0.1, 20.0),
                                               ("VIR UBER BV", "Uber B.V.", "Commission sur courses, {}", 0.25, 0.0), ("VIR PLANITY", "Planity SAS", "Commission nouveaux clients {}", 0.2, 20.0), ("VIR SEPA AIRBNB PAYMENTS LUXEMBOURG", "Airbnb Ireland UC", "Frais de service hôte {}", 0.15, 0.0),
                                               ("VIR GALERIE DU PORT VENTES", "Galerie du Port", "Commission 30 % sur dépôt-vente, {}", 0.36, 20.0)):
            with self.subTest(label):
                res = self.boxes({"5KP": 1500.0}, *self.year(label, issuer, text, rate, vat=vat))
                self.not_asked(res, "de plateforme", "non pris en compte")
                self.done(res, rules._eur(1400 * rate), "avant commission", "3 factures")

    def test_the_day_of_the_bill(self):
        """The first day of the next month, one bill for each payout, one for the year."""
        label, issuer = "VIR SUMUP PAYMENTS LIMITED", "SumUp Payments Limited"
        next_month = [bought(f"C-{n}", f"2026-0{n + 1}-01", issuer, 0.02 * sum(sold), "Commissions carte") for n, sold in enumerate(self.SOLD.values(), 1)]
        each = [bought(f"C-{m}-{k}", f"2026-{m}-{7 * k + 6:02d}", issuer, 0.02 * a, "Commission sur versement") for m, sold in self.SOLD.items() for k, a in enumerate(sold)]
        one = [bought("C-1", "2026-12-31", issuer, 28.0, "Commissions 2026, récapitulatif annuel")]
        for what, bills in (("next month", next_month), ("each payout", each), ("the year", one)):
            for some in (bills, bills[::-1]):
                with self.subTest(what):
                    for b in bills:
                        b.invoice.total_ttc, b.invoice.vat_rate = b.invoice.total_ht, 0.0
                    self.not_asked(self.boxes({"5KP": 1500.0}, *self.year(label, issuer, "", 0.02, bills=some)), "de plateforme")

    def test_the_month_that_the_bill_names(self):
        """In English, over several months, or written long after: the other payouts keep their question."""
        label, issuer = "VIR STRIPE PAYMENTS", "Stripe Payments Europe Ltd"
        for text, day, fee, total, left in (("Processing fees, January 2026", "2026-02-01", 10.0, 1482.0, "4 versements"), ("Frais de janvier à février 2026", "2026-12-31", 18.0, 1490.0, "3 versements"),
                                            ("Commissions 2026", "2026-12-31", 28.0, 1500.0, ""), ("Commissions 2026", "2026-02-28", 8.0, 1480.0, "5 versements")):
            with self.subTest(text, day=day):
                res = self.boxes({"5KP": total}, *self.year(label, issuer, "", 0.02, bills=[bought("C-1", day, issuer, fee, text, vat=0.0)]))
                (self.told(res, left, "de plateforme") if left else self.not_asked(res, "de plateforme"))

    def test_the_payout_that_follows_its_bill(self):
        """A shop that sells for the user writes its commission, then pays: two days later, or the month after."""
        for text in ("Commission dépôt-vente 25 %", "Commission dépôt-vente, {}"):
            for days in (("30", "30", "29"), ("28", "28", "28")):
                for gap in (0, 1):
                    with self.subTest(text, days=days, gap=gap):
                        bills = [bought(f"CV-{m}", f"2026-{m:02d}-28", "La Vitrine d'Ambre", 100.0, text.format(said), vat=0.0) for m, said in ((3, "janvier à mars"), (6, "avril à juin"), (9, "juillet à septembre"))]
                        paid = [(f"2026-{m + gap:02d}-{d}", "VIR LA VITRINE D AMBRE", 300.0) for m, d in zip((3, 6, 9), days)]
                        for some in (bills, bills[::-1]):
                            res = self.boxes({"5KP": 1200.0}, *some, bank(*paid, *FEES), activity="Prestations de services (BIC prestations)")
                            self.not_asked(res, "non pris en compte")
                            self.done(res, "300,00 € gardés", "3 factures de frais")
                            self.told(res, "Pas de factures", "900,00 €", "300,00 € de frais")

    def test_the_user_charges_vat(self):
        docs = self.year("VIR SUMUP PAYMENTS LIMITED", "SumUp Payments Limited", "Commissions carte {} 2026", 0.02)
        docs[0] = work("26-1", "2026-01-10", "SCI Les Tilleuls", 83.33, 20.0)
        self.assertAlmostEqual(rules.compute(docs, 2026, vl=False).boxes["5KP"], 1250.0, delta=0.05)          # 1 500 € with VAT, one rounding for each payout

    def test_a_month_without_its_bill(self):
        """What the bills cover is settled, the question is about the other payouts."""
        res = self.boxes({"5KP": 1492.0}, *self.year("VIR SUMUP PAYMENTS LIMITED", "SumUp Payments Limited", "Commissions carte {} 2026", 0.02, months=("01", "03")))
        self.told(res, "1 versement de plateforme", "392,00 €", "avant commission")

    def test_what_was_not_kept_back(self):
        """Paid by a debit, a subscription, a terminal, another platform, a fee out of proportion: the payouts count as they came."""
        label, issuer, text = "VIR SUMUP PAYMENTS LIMITED", "SumUp Payments Limited", "Commissions carte {} 2026"
        debits = [("2026-02-02", "PRLV SUMUP PAYMENTS LIMITED FRAIS", -10.0), ("2026-03-02", "PRLV SUMUP PAYMENTS LIMITED FRAIS", -8.0), ("2026-04-02", "PRLV SUMUP PAYMENTS LIMITED FRAIS", -10.0)]
        for what, docs in (("debits", self.year(label, issuer, text, 0.02, money=debits)), ("one debit for the three bills", self.year(label, issuer, text, 0.02, money=[("2026-04-02", "PRLV SUMUP PAYMENTS LIMITED FRAIS T1", -28.0)])),
                           ("a subscription", self.year(label, issuer, "Abonnement SumUp, frais de {}", 0.02)), ("a terminal", self.year(label, issuer, "Terminal Air, frais de port", 0.02)),
                           ("another platform", self.year(label, "Etsy Ireland UC", text, 0.02)), ("out of proportion", self.year(label, issuer, text, 0.02, bills=[bought("C-1", "2026-02-28", issuer, 900.0, "Commissions carte février 2026")]))):
            with self.subTest(what):
                self.told(self.boxes({"5KP": 1472.0}, *docs), "6 versements de plateforme", "1 372,00 €", "avant commission")

    def test_never_twice_with_an_invoice(self):
        """The payout of February pays an invoice, that gives the gross: the bill of February adds nothing to it. In March, only the share of the other payouts."""
        docs = self.year("VIR SUMUP PAYMENTS LIMITED", "SumUp Payments Limited", "Commissions carte {} 2026", 0.02, docs=[work("26-2", "2026-02-01", "Mme Inès Royer", 400.0), work("26-3", "2026-03-01", "M. Paul Garnier", 250.0)])
        res = self.boxes({"5KP": 1500.0}, *docs)
        self.not_asked(res, "de plateforme")

    def test_the_bills_of_a_platform_are_never_a_question(self):
        """The journal of the sales gives the gross, and names « Clients SumUp »: the bills of SumUp are what the user bought."""
        docs = self.year("VIR SUMUP PAYMENTS LIMITED", "SumUp Payments Limited", "Commissions carte {} 2026", 0.02,
                         docs=[work(f"J-{m}", f"2026-{m}-28", "Clients SumUp", sum(sold), label="Ventes par carte") for m, sold in self.SOLD.items()])
        for some in (docs, docs[::-1]):
            res = self.boxes({"5KP": 1500.0}, *some)
            self.not_asked(res, "non pris en compte")
            self.done(res, "3 achats", "achat-C-01.pdf, achat-C-02.pdf, achat-C-03.pdf")

    def test_never_twice_with_a_journal(self):
        docs = self.year("VIR SUMUP PAYMENTS LIMITED", "SumUp Payments Limited", "Commissions carte {} 2026", 0.02,
                         docs=[work(f"J-{m}", f"2026-{m}-28", "Clients SumUp", sum(sold), label="Ventes par carte") for m, sold in self.SOLD.items()])
        self.not_asked(self.boxes({"5KP": 1500.0}, *docs), "de plateforme")


class TwoInvoicesUnderOneNumber(Payments):
    """Two series that start again at 1 (the sessions and the shop, the garage and the counter): what the client paid tells that there are two."""
    PAIRS = ((("Séance de suivi", 50.0, "BNC"), ("Tisane digestion, huile", 34.5, "BIC_VENTES"), "Mme Géraldine Poirier", "MME POIRIER GERALDINE", {"5HQ": 50.0, "5KO": 34.5}),
             (("Révision des 20 000 km", 210.0, "BIC_SERVICES"), ("Casque intégral", 149.9, "BIC_VENTES"), "M. Rémi Vidal", "M VIDAL REMI", {"5KP": 210.0, "5KO": 149.9}),
             (("Cours de poterie", 60.0, "BIC_SERVICES"), ("Vase émaillé", 60.0, "BIC_VENTES"), "Atelier des Halles", "ATELIER DES HALLES", {"5KP": 60.0, "5KO": 60.0}))

    def pair(self, a, b, client, days=("2026-05-19", "2026-05-19")):
        return [work("2026-006", day, client, ht, cat=cat, label=label, iss=Issuer("Clara EXEMPLAIRE", "", "")) for (label, ht, cat), day in zip((a, b), days)]

    def test_one_payment_of_the_sum(self):
        for a, b, client, name, want in self.PAIRS:
            for label in (f"VIR SEPA RECU /DE {name} /MOTIF REGLEMENT", f"VIR {name} 2026-006", "REMISE CHEQUE 0004471"):
                for order in (1, -1):
                    with self.subTest(client, label=label, order=order):
                        res = self.boxes(want, *self.pair(a, b, client)[::order], bank(("2026-05-22", label, a[1] + b[1]), *FEES))
                        self.done(res, "2026-006", "deux factures", rules._eur(a[1]), rules._eur(b[1]))
                        self.not_asked(res, "2026-006", "sans facture", "Deux montants", "copies")

    def test_one_payment_for_each(self):
        for a, b, client, name, want in self.PAIRS[:2]:
            for number in ("", " 2026-006"):
                with self.subTest(client, number=number):
                    res = self.boxes(want, *self.pair(a, b, client), bank(("2026-05-22", f"VIR {name}{number}", a[1]), ("2026-05-29", f"VIR {name}{number}", b[1]), *FEES))
                    self.done(res, "2026-006", "deux factures")
                    self.not_asked(res, "2026-006", "sans facture")

    def test_each_of_them_dropped_twice(self):
        a, b, client, name, want = self.PAIRS[0]
        self.boxes(want, *self.pair(a, b, client), *self.pair(a, b, client), bank(("2026-05-22", f"VIR {name}", 84.5), *FEES))

    def test_a_corrected_version_stays_one_invoice(self):
        """The same work with another price, or a payment that says nothing about the second paper."""
        a, b, client, name, _ = self.PAIRS[0]
        corrected = ("Séance de suivi, tarif corrigé", 34.5, "BNC")
        for what, docs, money, want in (("the same work", (a, corrected), (84.5,), 50.0), ("only one is paid", (a, b), (50.0,), 50.0), ("somebody else pays the sum", (a, b), None, 50.0), ("no statement", (a, b), (), 50.0)):
            with self.subTest(what):
                lines = [("2026-05-22", "VIR M PAUL GARNIER", 84.5)] if money is None else [("2026-05-22", f"VIR {name}", x) for x in money]
                res = rules.compute([*self.pair(*docs, client), *([bank(*lines, *FEES)] if lines else [])], 2026, vl=False)
                self.told(res, "Deux montants différents", "2026-006", "à vérifier")

    def test_the_sum_pays_another_invoice(self):
        """« 84,50 » is the price of 2026-007, for the same client."""
        a, b, client, name, _ = self.PAIRS[0]
        res = rules.compute([*self.pair(a, b, client), work("2026-007", "2026-05-20", client, 84.5, cat="BNC"), bank(("2026-05-22", f"VIR {name} 2026-007", 84.5), *FEES)], 2026, vl=False)
        self.told(res, "Deux montants différents", "2026-006")


class BillsFromSomebodyElse(Payments):
    """What the user bought is information, whoever sold it."""
    SOLD = (("2026-03-06", "VIR SCI LES TILLEULS SOLDE TRAVAUX", 640.0), ("2026-05-12", "VIR M PAUL GARNIER FACTURE", 310.0))

    def test_a_pile_without_any_invoice_of_the_user(self):
        for issuer, label in (("Fripes en Balles SARL", "Balles de vêtements"), ("Outillage du Centre", "Perceuse"), ("Orange", "Forfait mobile")):
            for n in (1, 2):
                with self.subTest(issuer, n=n):
                    bills = [bought(f"26-01{k}", f"2026-0{k + 1}-11", issuer, 120.0 * k, label) for k in range(1, n + 1)]
                    res = self.boxes({"5KP": 950.0}, *bills, bank(*self.SOLD, *FEES), activity="Pose de carrelage")
                    self.not_asked(res, "non pris en compte", "achat-26-01")
                    self.done(res, "achat-26-011.pdf", "achat")

    def test_bills_made_out_to_two_people(self):
        """Nobody can tell which one is the user: one of them may be a client."""
        bills = [bought("26-011", "2026-02-11", "Fripes en Balles SARL", 120.0, "Balles"), bought("26-012", "2026-03-11", "Fripes en Balles SARL", 240.0, "Balles")]
        bills[1].invoice.client = "M. Rémi Vidal"
        self.told(rules.compute([*bills, bank(*self.SOLD, *FEES)], 2026, activity="Pose de carrelage", vl=False), "non pris en compte", "achat-26-012.pdf", "à vérifier")

    def test_the_seller_is_also_a_client(self):
        """« Garage du Pont » has its tiles laid, and repairs the van: a debit of this price, that names it, shows who paid whom."""
        sale, repair = work("F-1", "2026-03-02", "Garage du Pont", 800.0), bought("GP-88", "2026-04-10", "Garage du Pont", 250.0, "Vidange et freins")
        came = ("2026-03-20", "VIR GARAGE DU PONT F-1", 800.0)
        for label in ("CB GARAGE DU PONT 1104", "PRLV SEPA GARAGE DU PONT", "VIR EMIS FACTURE GP-88"):
            with self.subTest(label):
                res = self.boxes({"5KP": 800.0}, sale, repair, bank(came, ("2026-04-12", label, -300.0), *FEES))
                self.not_asked(res, "non pris en compte", "GP-88")
                self.done(res, "achat-GP-88.pdf", "achat")
        for what, money in (("nothing went out", ()), ("another price", (("2026-04-12", "CB GARAGE DU PONT 1104", -80.0),)), ("somebody else", (("2026-04-12", "CB SUPERMARCHE", -300.0),))):
            with self.subTest(what):
                self.told(self.boxes({"5KP": 800.0}, sale, repair, bank(came, *money, *FEES)), "achat-GP-88.pdf", "non pris en compte", "à vérifier")


if __name__ == "__main__":
    unittest.main()
