"""What the papers say of the money: gross, fee and net on the statement of a platform or of a gallery, a register of cash sales, one invoice paid by
two cheques, a cheque handed over in December. Seam: rules.compute. The boxes were worked out on paper first. Names, numbers and amounts are fictitious."""
import time
import unittest
from pipeline import rules
from pipeline.schema import InvoiceLine
from pipeline.test_rules_money import FEES, MIXED, bank, inv
from pipeline.test_rules_payments import PLUMBER, Payments, bought, goods_and_labour, work

MONTHS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
fr = lambda x: f"{x:,.2f}".replace(",", " ").replace(".", ",")


def paper(number, day, issuer, text, total, vat=0.0):
    """A bill of what somebody kept: its number, its day, what it says, its total."""
    return bought(number, day, issuer, round(total / (1 + vat / 100), 2), text, vat=vat)


class GrossFeeAndNet(Payments):
    """The paper says what was sold, what was kept and what was paid: the payout that it gives to the cent is worth what was sold."""
    SOLD = {1: 640.0, 2: 815.5, 3: 702.0}

    def year(self, text, issuer, label, rate=0.12, lag=0, total="fee", parts=1, sold=None, money=(), docs=()):
        """One paper a month, and the payouts `lag` months later. `total`: which of the three amounts was read as the total of the paper."""
        made, paid = [], []
        for m, gross in (sold or self.SOLD).items():
            fee = round(gross * rate, 2)
            net = round(gross - fee, 2)
            made.append(paper(f"P-{m}", f"2026-{m:02d}-28", issuer, text.format(m=MONTHS[m - 1], gross=fr(gross), fee=fr(fee), net=fr(net)), {"fee": fee, "net": net, "gross": gross}[total]))
            cut = [round(net * (0.3 + 0.1 * k), 2) for k in range(parts - 1)]
            paid += [(f"2026-{m + lag:02d}-{5 + 7 * k:02d}", label, a) for k, a in enumerate([*cut, round(net - sum(cut), 2)])]
        return [work("26-1", "2026-01-10", "SCI Les Tilleuls", 100.0), *made, *docs, bank(*paid, ("2026-01-15", "VIR SCI LES TILLEULS 26-1", 100.0), *money, *FEES)]

    def settled(self, res, fees="258,90 €"):
        self.not_asked(res, "plateforme", "sans facture correspondante", "non pris en compte", "sans encaissement")
        self.done(res, fees, "gardés", "avant commission")

    def nothing_kept(self, res):
        self.assertFalse([t for t in res.info + res.flags if "gardés" in t], res.info + res.flags)

    def test_whoever_writes_it(self):
        """The payer of the credits is the issuer of the papers: no list of names, and no word for the fee."""
        for text, issuer, label in (("Relevé vendeur {m} 2026 : ventes {gross} EUR, frais de vente et de paiement {fee} EUR, viré {net} EUR", "Friperis Limited", "Virement reçu de FRIPERIS PAYMENTS LTD - DP30711"),
                                    ("Remise de titres-restaurant {m} 2026 : {gross} EUR, frais de gestion {fee} EUR, net {net} EUR", "Pluxee France", "VIR PLUXEE FRANCE REMISE 55410"),
                                    ("Dépôt-vente {m} : {gross} € vendus, notre part {fee} €, reversé {net} €", "Galerie du Port", "VIR SEPA GALERIE DU PORT"),
                                    ("Décompte {m} : cachets {gross}, retenue agence {fee}, solde versé {net}", "Agence Sillage", "VIR AGENCE SILLAGE DECOMPTE"),
                                    ("Gross volume €{gross}, fees €{fee}, net paid €{net}", "Tutora Ltd", "TUTORA LTD PAYOUT"),
                                    ("Bordereau CESU {m} : valeur {gross} EUR ; commission {fee} EUR ; payé {net} EUR", "Up Coop", "VIR UP COOP REMBOURSEMENT TITRES")):
            for parts in (1, 3):
                with self.subTest(issuer, parts=parts):
                    self.settled(self.boxes({"5KP": 2257.5}, *self.year(text, issuer, label, parts=parts)))

    def test_with_the_fee_alone(self):
        """What the application reads on most papers: who, which month, how much. The words of a fee on sales are enough, whoever writes them; postage, a rent or a file fee are purchases."""
        for text, issuer in (("Frais de gestion {m} 2026", "Pluxee France"), ("Frais de vente et de paiement {m} 2026", "Friperis Limited"), ("Frais de mise en vente", "Brocante en ligne"), ("Service fees {m}", "Tutora Ltd"), ("Commission {m} 2026", "Agence Sillage")):
            with self.subTest(text):
                self.settled(self.boxes({"5KP": 2257.5}, *self.year(text, issuer, f"VIR {issuer.upper()}")))
        for text, issuer in (("Frais de port {m}", "Colis du Lac"), ("Location du local {m}", "Galerie du Port"), ("Frais de dossier {m}", "Outillage Morel")):
            with self.subTest(text):
                res = self.boxes({"5KP": 1998.6}, *self.year(text, issuer, f"VIR {issuer.upper()} FACTURE"))
                self.nothing_kept(res)
                self.told(res, "sans facture correspondante")

    SAYS = "Relevé {m} 2026 : ventes {gross} EUR, frais {fee} EUR, versé {net} EUR"

    def test_whichever_amount_was_read_as_the_total(self):
        """The reader may take the sales or the payout for the total of the paper; the fee may bear VAT; the payouts may come the month after."""
        for total in ("fee", "net", "gross"):
            for lag in (0, 1):
                with self.subTest(total, lag=lag):
                    self.settled(self.boxes({"5KP": 2257.5}, *self.year(self.SAYS, "Galerie du Port", "VIR GALERIE DU PORT", total=total, lag=lag)))
        docs = [work("26-1", "2026-01-10", "SCI Les Tilleuls", 100.0), bank(("2026-01-15", "VIR SCI LES TILLEULS 26-1", 100.0), ("2026-02-03", "VIR GALERIE DU PORT", 520.0), *FEES)]
        for text in ("Ventes 640,00 ; commission HT 100,00 ; TVA 20,00 ; reversé 520,00", "Ventes 640,00, reversé 520,00"):
            with self.subTest(text):
                self.settled(self.boxes({"5KP": 740.0}, *docs, paper("P-1", "2026-01-31", "Galerie du Port", text, 120.0, vat=20.0)), fees="120,00 €")

    def test_somebody_pays_for_them(self):
        """The site has its payouts sent by the company that holds the money: only the amount says whose they are."""
        self.settled(self.boxes({"5KP": 2257.5}, *self.year(self.SAYS, "Atelier des Créateurs SAS", "VIR MANGOPAY SA PAYOUT 88120")))

    def test_what_the_money_does_not_confirm(self):
        """Nothing is added when the net of the paper is not on the account, when the gross came in and the fee went out, or when the three amounts are a price, its VAT and their sum."""
        short = {1: 640.0, 2: 815.5}
        for m, gross in short.items():
            docs = self.year(self.SAYS, "Galerie du Port", "VIR GALERIE DU PORT", sold={m: gross})
            docs[-1].bank.lines[0].amount -= 40.0
            with self.subTest("another amount", month=m):
                self.told(self.boxes({"5KP": round(gross * 0.88 - 40.0 + 100.0, 2)}, *docs), "sans facture correspondante", "GALERIE DU PORT")
        gross_in = [("2026-02-03", "VIR GALERIE DU PORT", 640.0), ("2026-02-03", "PRLV GALERIE DU PORT", -76.8)]
        one = [work("26-1", "2026-01-10", "SCI Les Tilleuls", 100.0)]
        paid = ("2026-01-15", "VIR SCI LES TILLEULS 26-1", 100.0)
        with self.subTest("the fee went out"):
            self.nothing_kept(self.boxes({"5KP": 740.0}, *one, paper("P-1", "2026-01-31", "Galerie du Port", "Ventes 640,00 EUR, commission 76,80 EUR, net 563,20 EUR", 76.8), bank(paid, *gross_in, *FEES)))
        with self.subTest("a price and its VAT"):
            self.nothing_kept(self.boxes({"5KP": 100.0}, *one, paper("P-1", "2026-01-31", "Outillage Morel", "Total HT 100,00 EUR, TVA 20,00 EUR, TTC 120,00 EUR", 120.0, vat=20.0),
                                  bank(paid, ("2026-02-03", "VIR OUTILLAGE MOREL", 100.0), *FEES)))
        with self.subTest("a purchase with a discount, paid then given back"):
            self.nothing_kept(rules.compute([*one, paper("P-1", "2026-01-31", "Outillage Morel", "Prix 640,00 EUR, remise 76,80 EUR, net 563,20 EUR", 563.2),
                                      bank(paid, ("2026-02-01", "PRLV OUTILLAGE MOREL", -563.2), ("2026-02-20", "VIR OUTILLAGE MOREL AVOIR", 563.2), *FEES)], 2026, vl=False))

    def test_a_purchase_given_back(self):
        """A purchase also writes three amounts: with a discount, postage, two articles or a deposit, what the shop gives back is not a sale, and neither is a payout of the same amount."""
        for text, total in (("Chaise 640,50 EUR, remise 64,05 EUR, net à payer 576,45 EUR", 576.45), ("Chaise 576,45 EUR, frais de port 64,05 EUR, total 640,50 EUR", 640.5), ("Chaise 576,45 EUR, lampe 64,05 EUR, total 640,50 EUR", 640.5),
                            ("Chaise 640,50 EUR ; acompte 64,05 EUR ; solde 576,45 EUR", 576.45), ("Total HT 576,45 EUR, TVA 64,05 EUR, TTC 640,50 EUR", 640.5)):
            for label, box in (("VIR OUTILLAGE MOREL", 100.0), ("VIR SUMUP PAYMENTS PID1", 676.45)):
                with self.subTest(text, label=label):
                    self.nothing_kept(self.boxes({"5KP": box}, work("26-1", "2026-01-10", "SCI Les Tilleuls", 100.0), paper("A-1", "2026-03-10", "Outillage Morel", text, total),
                                                 bank(("2026-01-15", "VIR SCI LES TILLEULS 26-1", 100.0), ("2026-03-20", label, 576.45), *FEES)))

    def test_never_twice(self):
        """The month that the user invoiced, or wrote in their own journal, before the fee is not raised again; the two other months are."""
        docs = self.year(self.SAYS, "Galerie du Port", "VIR GALERIE DU PORT")
        for client in ("Galerie du Port", "Clients de la galerie"):
            with self.subTest(client):
                res = self.boxes({"5KP": 2257.5}, *docs, work("26-2", "2026-02-01", client, 815.5))
                self.done(res, "161,04 €", "gardés")

    def test_a_fee_beside_a_subscription(self):
        """The same amount every month pays for a shop window, whatever its bill says: the fees were kept from the payouts. Debits of the fees themselves mean the contrary."""
        rent = [(f"2026-{m:02d}-08", "PRLV SEPA SHOPIFY COMMERCE", -32.0) for m in range(1, 13)]
        for text in (self.SAYS, "Frais de transaction {m} 2026"):
            with self.subTest(text):
                self.done(self.boxes({"5KP": 2257.5}, *self.year(text, "Shopify International Ltd", "VIR SHOPIFY PAYMENTS", rate=0.02, money=rent)), "43,15 €", "gardés")
        gone = [(f"2026-{m:02d}-28", "PRLV SEPA SHOPIFY COMMERCE", -a) for m, a in ((1, 12.8), (2, 16.31), (3, 14.04))]
        self.nothing_kept(self.boxes({"5KP": 2214.35}, *self.year("Frais de transaction {m} 2026", "Shopify International Ltd", "VIR SHOPIFY PAYMENTS", rate=0.02, money=[*rent, *gone])))

    def test_the_paper_says_which_invoice_a_payout_is_not(self):
        """Stripe paid 671,88 EUR for 688,40 EUR of sales, says its bill: this is not the invoice of 690 EUR, which stays open. Without the bill, or for an invoice of 688,40 EUR, it is."""
        invoice = lambda price: work("26-13", "2026-10-04", "Mme Odette Vial", price)
        paid, bill = bank(("2026-12-18", "VIR STRIPE PAYMENTS EUROPE", 671.88), *FEES), paper("S-12", "2026-12-31", "Stripe Payments Europe", "Décembre 2026 : volume 688,40 EUR, frais 16,52 EUR, virements 671,88 EUR", 16.52)
        self.told(self.boxes({"5KP": 688.4}, invoice(690.0), paid, bill), "sans encaissement", "26-13")
        self.not_asked(self.boxes({"5KP": 688.4}, invoice(688.4), paid, bill), "sans encaissement")
        self.not_asked(self.boxes({"5KP": 690.0}, invoice(690.0), paid), "sans encaissement")

    def test_the_sales_of_december_paid_in_january(self):
        """Each month is paid at the start of the next: the bill of December raises nothing in 2026, and the payout of January 2026, whose bill is of 2025, keeps its question.
        The amounts of the paper say it; with the fee alone, it is the way that gives the same rate every month."""
        sold = dict(zip(range(1, 13), (640.0, 815.5, 302.0, 1100.0, 480.0, 950.0, 260.0, 710.0, 1320.0, 555.0, 890.0, 1745.0)))
        fee = {m: round(0.05 * a + 0.4, 2) for m, a in sold.items()}
        paid = [("2026-01-05", "VIR SUMUP PAYMENTS LIMITED", 380.0), *((f"{2026 + m // 12}-{m % 12 + 1:02d}-05", "VIR SUMUP PAYMENTS LIMITED", round(a - fee[m], 2)) for m, a in sold.items()), ("2026-01-15", "VIR SCI LES TILLEULS 26-1", 100.0), *FEES]
        want = round(380.0 + 100.0 + sum(sold.values()) - 1745.0, 2)
        for text in ("Relevé {m} 2026 : ventes {gross} EUR, frais {fee} EUR, versé {net} EUR", "Commissions carte {m} 2026", "Commissions carte"):
            for whole in (True, False):
                with self.subTest(text, whole=whole):
                    bills = [paper(f"S-{m}", f"2026-{m:02d}-28", "SumUp Payments Limited", text.format(m=MONTHS[m - 1], gross=fr(a), fee=fr(fee[m]), net=fr(a - fee[m])), fee[m]) for m, a in sold.items()]
                    res = self.boxes({"5KP": want}, work("26-1", "2026-01-10", "SCI Les Tilleuls", 100.0), *bills, bank(*(p for p in paid if whole or p[0] < "2027")))
                    self.told(res, "1 versement de plateforme", "380,00 €")
                    self.done(res, "gardés", "11 factures")

    def test_one_paper_for_the_year(self):
        """Written in December or in January, with the three amounts or with the fee alone; the fee of a year is compared with the year."""
        SOLD = {m: 300.0 + 17.5 * m for m in range(1, 13)}
        total, fee = sum(SOLD.values()), round(sum(round(0.04 * a, 2) for a in SOLD.values()), 2)
        paid = [(f"2026-{m:02d}-19", "VIR EDENRED FRANCE REMBOURSEMENT", round(a - round(0.04 * a, 2), 2)) for m, a in SOLD.items()]
        for text, how in ((f"Année 2026 : titres remis {fr(total)} EUR, frais de gestion {fr(fee)} EUR, remboursé {fr(total - fee)} EUR", "au centime"), ("Frais de gestion 2026", "sur l'année"), ("Récapitulatif annuel 2026, frais de service", "sur l'année")):
            for day in ("2026-12-31", "2027-01-08"):
                with self.subTest(text, day=day):
                    res = self.boxes({"5KP": round(total + 100.0, 2)}, work("26-1", "2026-01-10", "SCI Les Tilleuls", 100.0), paper("E-1", day, "Edenred France", text, fee), bank(*paid, ("2026-01-15", "VIR SCI LES TILLEULS 26-1", 100.0), *FEES))
                    self.settled(res, fees=rules._eur(fee))
                    self.done(res, how)

    def test_the_sentence_says_what_was_compared(self):
        for text, words in ((self.SAYS, "au centime"), ("Commission {m} 2026", "par mois")):
            with self.subTest(words):
                self.done(self.boxes({"5KP": 2257.5}, *self.year(text, "Galerie du Port", "VIR GALERIE DU PORT")), "gardés", words)
        quarter = paper("P-1", "2026-03-31", "Galerie du Port", "Commission du 1er trimestre 2026", 258.9)
        self.done(self.boxes({"5KP": 2257.5}, *[d for d in self.year("", "Galerie du Port", "VIR GALERIE DU PORT") if not d.invoice or d.invoice.number[0] != "P"], quarter), "gardés", "par trimestre")


class AShopThatKeepsMoreThanItsCommission(Payments):
    """« ventes 480,00, commission 168,00, séance photo 90,00, net versé 222,00 »: 222 € on the account, 480 € of turnover, whatever the shop keeps."""
    SHOP, PAID = "La Grange des Créateurs", "VIR LA GRANGE DES CREATEURS"
    SAYS = "Décompte dépôt-vente juin : ventes 480,00 EUR, commission 35 % 168,00 EUR, séance photo 90,00 EUR, net versé 222,00 EUR"

    def sold(self, amount, text=SAYS, total=168.0, net=222.0, more=(), said="avant commission"):
        paper_of = text if not isinstance(text, str) else paper("D-6", "2026-06-30", self.SHOP, text, total)
        res = self.boxes({"5KP": 100.0 + amount}, work("26-1", "2026-01-10", "SCI Les Tilleuls", 100.0), paper_of, *more, bank(("2026-07-05", self.PAID, net), ("2026-01-15", "VIR SCI LES TILLEULS 26-1", 100.0), *FEES))
        self.assertTrue([t for t in res.info + res.flags if said in t], res.info + res.flags)

    def test_whatever_it_keeps_and_whichever_total_was_read(self):
        for text in (self.SAYS, "Décompte juin 2026 : ventes brutes 480,00 EUR, commission 168,00 EUR, participation photo 90,00 EUR, reversé 222,00 EUR", "Relevé juin : vendu 480,00 - commission 168,00 - transport 90,00 - versé 222,00",
                     "Bijoux vendus 480,00 € / notre commission 168,00 € / location du stand 90,00 € / virement 222,00 €", "Ventes 480,00 EUR ; commission 168,00 EUR ; frais de port 60,00 EUR ; vitrine 30,00 EUR ; solde 222,00 EUR",
                     "Ventes boutique 300,00 EUR, ventes en ligne 180,00 EUR, commission 168,00 EUR, photo 90,00 EUR, net 222,00 EUR"):
            for total in (168.0, 258.0, 222.0, 480.0):
                with self.subTest(text, total=total):
                    self.sold(480.0, text, total)

    def test_the_photos_have_their_own_bill(self):
        self.sold(480.0, more=[paper("PH-3", "2026-06-12", self.SHOP, "Séance photo produits", 90.0)])

    def test_one_line_for_each_amount(self):
        bill = bought("D-6", "2026-06-30", self.SHOP, 222.0, "x", vat=0.0)
        bill.invoice.lines = [InvoiceLine("Ventes de juin", 480.0, ""), InvoiceLine("Commission 35 %", -168.0, ""), InvoiceLine("Séance photo", -90.0, "")]
        self.sold(480.0, bill)

    def test_what_went_back_to_the_buyers_is_not_sold(self):
        self.sold(460.0, "Ventes 480,00 EUR, retours clientes 20,00 EUR, commission 168,00 EUR, photo 90,00 EUR, net 202,00 EUR", net=202.0)

    def test_what_the_paper_does_not_settle(self):
        """The sales since January, or a payment that is not the one of the paper: the commission alone is added, as for any bill of fees."""
        self.sold(390.0, "Décompte juin : ventes depuis janvier 2 400,00 EUR, commission 168,00 EUR, net versé 222,00 EUR")
        self.sold(398.0, net=230.0)


class ARegisterAndTheRest(Payments):
    """What the papers of a till hold: only the kind of money that they name, and never the cheque that pays the invoice of somebody else."""
    CASH = {"06": 340.0, "07": 410.0, "08": 620.0, "09": 580.0, "10": 360.0, "12": 690.0}          # no market in November
    KINDS = {"espèces": "VERSEMENT ESPECES AGENCE", "chèques": "REMISE CHEQUE 0021745", "carte": "REMISE CB 0417720"}

    def papers(self, client="Clients du marché", label="Ventes au comptant, {m} 2026", number="R-{m}", sold=None):
        return [work(number.format(m=m), f"2026-{m}-26", client, a, label=label.format(m=MONTHS[int(m) - 1])) for m, a in (sold or self.CASH).items()]

    def paid(self, kind="espèces", less=0.0, **others):
        return [(f"2026-{m}-27", self.KINDS[kind], a - less) for m, a in self.CASH.items()]

    INVOICE, CHEQUE = work("F-03", "2026-11-20", "Institut Lune de Miel", 270.0), ("2026-12-07", "REMISE DE CHEQUES NUMERO 0021745", 270.0)

    def settled(self, res, *words):
        self.not_asked(res, "Ventes de caisse", "sans encaissement", "sans facture", "rapproché", *words)
        self.done(res, "Ventes de caisse", "3 000,00 €")

    def test_the_cheque_pays_the_invoice(self):
        """The same month, a cheque of the amount of an invoice to somebody: the invoice comes before the register, whatever the register says of itself."""
        for client, label in (("Clients au comptant (espèces)", "Ventes, {m} 2026"), ("Clients du marché", "Ventes en espèces, {m} 2026"), ("Clientèle", "Ventes au comptoir, {m} 2026")):
            for late in (False, True):
                with self.subTest(client, late=late):
                    extra = [("2026-11-13", "VERSEMENT ESPECES AGENCE", 900.0)] if late else []
                    res = self.boxes({"5KP": 3270.0 + 900.0 * late}, *self.papers(client, label), self.INVOICE, bank(*self.paid(), self.CHEQUE, *extra, *FEES))
                    self.not_asked(res, "Ventes de caisse", "sans encaissement")
                    (self.told(res, "sans facture correspondante", "900,00 €") if late else self.not_asked(res, "sans facture"))

    def test_only_the_kind_that_it_names(self):
        """« Encaissements en espèces »: the cards of the same months are other sales. The same with the cheques, and with the cards."""
        for kind in self.KINDS:
            for other in self.KINDS:
                if other != kind:
                    with self.subTest(kind, other=other):
                        more = [(f"2026-{m}-{d}", self.KINDS[other], a) for m in self.CASH for d, a in (("08", 171.5), ("19", 233.25))]
                        res = self.boxes({"5KP": round(3000.0 + 6 * 404.75, 2)}, *self.papers(label=f"Ventes encaissées ({kind}), {{m}} 2026"), bank(*self.paid(kind), *more, *FEES))
                        self.done(res, "Ventes de caisse", "3 000,00 €")
                        self.not_asked(res, "Ventes de caisse", "rapproché")
                        self.told(res, "sans facture correspondante", "2 428,50 €")

    def test_a_register_of_every_kind(self):
        """It names them all, or none: the cards, the cash and the cheques of the month are its own, as before."""
        for label in ("Ventes (carte, chèques, espèces), {m} 2026", "Ventes au comptoir, {m} 2026"):
            with self.subTest(label):
                paid = [x for m, a in self.CASH.items() for x in ((f"2026-{m}-10", self.KINDS["carte"], a - 200.0), (f"2026-{m}-18", self.KINDS["chèques"], 90.0), (f"2026-{m}-25", self.KINDS["espèces"], 110.0))]
                self.settled(self.boxes({"5KP": 3000.0}, *self.papers(label=label), bank(*paid, *FEES)))

    def test_one_month_that_differs(self):
        """Only that month is asked. More on the account than in the register: the statement is counted. Less: the cash stayed in the till, and the register is counted, but for the last month, that may be deposited later."""
        for m in self.CASH:
            for more in (100.0, -100.0, 270.0):
                with self.subTest(m, more=more):
                    paid = [(d, l, a + more * (d[5:7] == m)) for d, l, a in self.paid()]
                    counted = 3000.0 + (more if more > 0 or m == "12" else 0)
                    res = self.boxes({"5KP": counted}, *self.papers("Clients au comptant (espèces)"), bank(*paid, *FEES))
                    self.not_asked(res, "sans facture", "sans encaissement", "rapproché")
                    said = self.told(res, f"Ventes de caisse (R-{m})", f"{rules._eur(self.CASH[m])} sur vos documents", rules._eur(abs(more)))
                    self.assertIn(f"soit {rules._eur(more)} de plus" if more > 0 else "elles comptent aussi" if m == "12" else "comptés, comme des espèces non déposées", said)
                    self.done(res, "Ventes de caisse", rules._eur(3000.0 - self.CASH[m]))

    def test_the_fee_is_taken_from_the_cards_only(self):
        """A register of cards and cash, the cards paid net by a terminal: each deposit of cash counts as it came, and the fee is added to the payouts, in the month of each."""
        fee = {m: round((a - 110.0) * 0.0175, 2) for m, a in self.CASH.items()}
        paid = [x for m, a in self.CASH.items() for x in ((f"2026-{m}-20", "VIR SUMUP PAYMENTS LIMITED", round(a - 110.0 - fee[m], 2)), (f"2026-{m}-27", "VERSEMENT ESPECES AGENCE", 110.0))]
        res = self.boxes({"5KP": 3000.0}, *self.papers("Clientèle du salon", "Ventes (carte, espèces), {m} 2026"), *[bought(f"S-{m}", f"2026-{m}-28", "SumUp Payments Limited", f, "Commissions carte", vat=0.0) for m, f in fee.items()], bank(*paid, *FEES))
        worth = lambda word: round(sum(r.amount_ht for r in res.receipts for q in r.proof if word in q["text"]), 2)
        self.assertEqual((worth("ESPECES"), worth("SUMUP")), (660.0, 2340.0))

    def test_the_sentence_is_what_the_box_does(self):
        """The cash that stayed in the till counts, and is asked. The cheque of the invoice is in neither of the two sums."""
        res = self.boxes({"5KP": 3270.0}, *self.papers("Clients au comptant (espèces)"), self.INVOICE, bank(*self.paid(less=50.0), self.CHEQUE, *FEES))
        self.told(res, "Ventes de caisse", "3 000,00 € sur vos documents", "2 700,00 €", "300,00 € d'écart")


class SeveralChequesForOneInvoice(Payments):
    """A client pays a repair in a few equal cheques, that name nobody: together they are the invoice, whose lines give the boxes."""

    def repair(self, number="FD-105", day="2026-04-03", client="Mme Danièle Prud'homme", parts=164.0, work_=220.0):
        doc = work(number, day, client, parts + work_, iss=MIXED)
        doc.invoice.lines = [InvoiceLine("Kit distribution et pompe à eau", parts, "BIC_VENTES"), InvoiceLine("Main-d'œuvre distribution", work_, "BIC_SERVICES")]
        return doc

    def cheques(self, *amounts, days=("2026-04-09", "2026-05-11", "2026-06-10", "2026-07-08"), label="REMISE CHEQUE N 083114{n}"):
        return [(d, label.format(n=n), a) for n, (d, a) in enumerate(zip(days, amounts))]

    def test_equal_parts(self):
        """Two, three or four, to the cent, in any order of the files; the cheque of somebody else in between changes nothing."""
        other = work("FD-106", "2026-04-20", "M. Joël Barbotin", 95.0, iss=MIXED)
        for parts, work_, amounts in ((164.0, 220.0, (192.0, 192.0)), (164.0, 220.0, (128.0,) * 3), (60.0, 40.0, (33.33, 33.34, 33.33)), (164.0, 220.0, (96.0,) * 4)):
            for label in ("REMISE CHEQUE N 083114{n}", "REM CHQ 000{n}871"):
                with self.subTest(amounts, label=label):
                    docs = [self.repair(parts=parts, work_=work_), other, bank(*self.cheques(*amounts, label=label), ("2026-05-02", "REMISE CHEQUE N 0831199", 95.0), *FEES)]
                    for some in (docs, docs[::-1]):
                        res = self.boxes({"5KO": parts, "5KP": work_ + 95.0}, *some)
                        self.not_asked(res, "FD-105", "sans facture", "083114", "871")
                        self.done(res, "FD-105", "chèques")

    def test_what_the_cheques_do_not_say(self):
        """Two invoices of this price, three cheques where two are enough, unequal ones, cheques of before the invoice or half a year later, a sum that is not to the cent: asked as before."""
        for what, docs, amounts, days in (("two invoices", [self.repair(), self.repair("FD-107", "2026-04-05", "M. Cédric Naudet", 384.0, 0.0)], (192.0, 192.0), None),
                                          ("one too many", [self.repair()], (192.0, 192.0, 192.0), None), ("unequal", [self.repair()], (150.0, 234.0), None), ("before", [self.repair()], (192.0, 192.0), ("2026-03-02", "2026-05-11")),
                                          ("long after", [self.repair()], (192.0, 192.0), ("2026-04-09", "2026-11-11")), ("another sum", [self.repair()], (192.0, 190.0), None)):
            with self.subTest(what):
                res = rules.compute([*docs, bank(*self.cheques(*amounts, **({"days": days} if days else {})), *FEES)], 2026, vl=False)
                self.assertEqual(round(sum(res.boxes.values()), 2), sum(amounts))
                self.told(res, "sans encaissement trouvé", "FD-105")
                self.told(res, "sans facture correspondante")

    def test_cash_and_transfers_are_not_the_parts_of_an_invoice(self):
        for label in ("VERSEMENT ESPECES", "VIR INST DUBREUIL"):
            with self.subTest(label):
                self.told(rules.compute([self.repair(), bank(*self.cheques(192.0, 192.0, label=label), *FEES)], 2026, vl=False), "sans encaissement trouvé", "FD-105")

    def test_one_cheque_pays_one_invoice_first(self):
        """An invoice of the amount of one of the cheques takes it."""
        res = rules.compute([self.repair(), work("FD-108", "2026-04-04", "EARL Pasquier", 192.0, iss=MIXED), bank(*self.cheques(192.0, 192.0), *FEES)], 2026, vl=False)
        self.assertEqual(res.boxes, {"5KP": 384.0})
        self.told(res, "sans encaissement trouvé", "FD-105")


class TheInvoiceSaysWhenItWasPaid(Payments):
    """A cheque counts the day it is handed over (BOI-BNC-BASE-20-10-10 § 20), and the invoice says which day: no question about the first days of January."""

    def note(self, said, day="2026-12-30", number="N029", ht=152.0, paid_date=""):
        doc = inv(number, day, "Mme Clémence Aubry", ht, lines=[(f"Forfait 4 consultations de suivi{said}", ht)])
        doc.invoice.paid_date = paid_date
        return doc

    KNOWN = (inv("N001", "2026-05-04", "M. Driss Amrani", 65.0), ("2026-05-12", "VIR M AMRANI DRISS N001", 65.0))

    def test_handed_over_in_december(self):
        """In words or in the field of the reader, a cheque or cash, one cheque or a deposit of two."""
        for said, paid_date in ((" ; réglé par chèque remis le 30/12/2026", ""), (" ; chèque n° 0045 reçu le 30 décembre 2026", ""), (" (payé le 30.12.2026)", ""), (", réglé le jour même", ""), (" (réglé ce jour)", ""), ("", "2026-12-30")):
            for label in ("REM CHQ REF11182A01", "VERSEMENT ESPECES AGENCE"):
                with self.subTest(said, label=label):
                    res = self.boxes({"5HQ": 217.0}, self.KNOWN[0], self.note(said, paid_date=paid_date), bank(self.KNOWN[1], ("2027-01-06", label, 152.0), *FEES))
                    self.not_asked(res, "Un chèque compte le jour", "sans encaissement", *["2027"] * ("CHQ" in label))          # cash of the same amount is confirmed, as all year
                    self.done(res, "N029", "30/12/2026", "06/01/2027", "2026")
        said = " ; réglé par chèque remis le 30/12/2026"
        res = self.boxes({"5HQ": 282.0}, self.KNOWN[0], self.note(said), self.note(said, number="N031", ht=65.0), bank(self.KNOWN[1], ("2027-01-06", "REMISE 2 CHEQUES", 217.0), *FEES))
        self.done(res, "N029", "N031", "30/12/2026")

    def test_cash_that_the_invoice_names(self):
        """« Réglée en espèces ce jour » and a deposit of this amount: the paper names the payment, it is not a guess. Without the word, or next to another invoice of this price, it is."""
        for said, others, asks in ((" (réglée en espèces ce jour)", (), False), (", payée en liquide", (), False), ("", (), True), (", réglée par virement", (), True), (" (réglée en espèces ce jour)", (self.note("", "2026-04-20", "N005", 60.0),), True)):
            with self.subTest(said, others=len(others)):
                res = self.boxes({"5HQ": 125.0}, self.KNOWN[0], self.note(said, "2026-04-24", "N004", 60.0), *others, bank(self.KNOWN[1], ("2026-05-19", "VERSEMENT ESPECES AGENCE VOIRON", 60.0), *FEES))
                (self.told(res, "rapproché", "19/05/2026", "à confirmer") if asks else self.not_asked(res, "rapproché", "N004"))
                if not asks:
                    self.done(res, "N004", "espèces", "19/05/2026")

    def test_handed_over_the_year_before(self):
        """The other New Year: it was counted in 2025."""
        res = self.boxes({"5HQ": 65.0}, self.KNOWN[0], self.note(" ; réglé par chèque remis le 28/12/2025", "2025-12-28"), bank(("2026-01-05", "REM CHQ REF11182A01", 152.0), self.KNOWN[1], *FEES))
        self.not_asked(res, "Un chèque compte le jour", "N029")
        self.done(res, "N029", "28/12/2025", "2025")

    # Not a payment, or not the day of the whole payment.
    NOT_THAT_DAY = (", non encore réglé à ce jour", ", n'a pas été réglé ce jour", ", réglé à ce jour", ", sera réglé le 30/12/2026", ", doit être payé le 30/12/2026", ", attestation remise le 30/12/2026", ", devis reçu le 30/12/2026",
                    ", payé en deux fois le 30/12/2026 et le 03/02/2027", ", réglé 100 EUR le 30/12/2026 et 52 EUR le 03/02/2027", ", dont 50 EUR réglés le 30/12/2026")

    def test_words_that_give_no_day(self):
        """Not paid yet, to be paid, something else handed over, a part of the price: the cheque of January is asked about, as before."""
        for said in self.NOT_THAT_DAY:
            with self.subTest(said):
                self.told(self.boxes({"5HQ": 65.0}, self.KNOWN[0], self.note(said), bank(self.KNOWN[1], ("2027-01-06", "REM CHQ REF11182A01", 152.0), *FEES)), "Un chèque compte le jour", "06/01/2027")

    def test_without_a_statement(self):
        """The day of the invoice counts when nothing else gives one; a due date in January, or the day when a paper was handed over, does not take it out of the year."""
        for said, box in ((", réglé le 04/01/2027", {}), (", chèque reçu le 04/01/2027", {}), (", sera réglé le 04/01/2027", {"5HQ": 152.0}), (", attestation remise le 04/01/2027", {"5HQ": 152.0}), (", dont 50 EUR réglés le 04/01/2027", {"5HQ": 152.0})):
            with self.subTest(said):
                self.boxes(box, self.note(said))

    def test_what_still_asks_or_stays_out(self):
        """A transfer counts the day it comes in, whatever the invoice says; a due date is not a payment; the date written on a cheque is not the day of its reception; the invoice of somebody else says nothing."""
        for said, label, asks in ((" ; réglé par virement le 30/12/2026", "VIR INST MME AUBRY CLEMENCE", False), (" ; réglé le 30/12/2026", "VIR INST MME AUBRY CLEMENCE", False), (" ; à régler le 30/12/2026", "REM CHQ REF11182A01", True),
                                  (" ; chèque du 30/12/2026", "REM CHQ REF11182A01", True), (" ; réglé par virement le 30/12/2026", "REM CHQ REF11182A01", True), ("", "REM CHQ REF11182A01", True)):
            with self.subTest(said, label=label):
                res = self.boxes({"5HQ": 65.0}, self.KNOWN[0], self.note(said), bank(self.KNOWN[1], ("2027-01-06", label, 152.0), *FEES))
                (self.told(res, "Un chèque compte le jour", "06/01/2027") if asks else self.not_asked(res, "Un chèque compte le jour"))
        two = [self.note(" ; réglé par chèque remis le 30/12/2026"), self.note("", number="N031", ht=65.0)]
        self.told(self.boxes({"5HQ": 65.0}, self.KNOWN[0], *two, bank(self.KNOWN[1], ("2027-01-06", "REMISE 2 CHEQUES", 217.0), *FEES)), "Un chèque compte le jour", "06/01/2027")

    def test_without_the_statement_of_january(self):
        """Nothing shows the cheque yet: the question says which day the invoice gives."""
        res = self.boxes({"5HQ": 65.0}, self.KNOWN[0], self.note(" ; réglé par chèque remis le 30/12/2026"), bank(self.KNOWN[1], *FEES))
        self.told(res, "N029", "30/12/2026", "à vérifier")


class ABillTakenOutOfAPayment(Payments):
    """The client pays an invoice less a bill of their own. When the bill names the invoice, or the transfer names the bill, the papers have answered: the invoice counts in full, and nothing is asked."""
    SAYS = ("Pack mandataire de mars ; réglé par déduction sur votre facture {n}", "Location de la salle, à déduire de votre facture {n}", "Participation vitrine, déduite de notre règlement de votre facture {n}")

    def months(self, text, label, number="JPM-0{m}-2026", bill="PXH-44{m}", ms=(3, 4, 5), vat=0.0):
        docs, paid = [], []
        for m in ms:
            n, b = number.format(m=m), bill.format(m=m)
            docs += [work(n, f"2026-{m:02d}-05", "Proxihome Réseau SAS", 1000.0 + 10 * m), bought(b, f"2026-{m:02d}-12", "Proxihome Réseau", 60.0 + m, text.format(n=n), vat=vat)]
            paid.append((f"2026-{m:02d}-15", label.format(n=n, b=b), round(1000.0 + 10 * m - (60.0 + m) * (1 + vat / 100), 2)))
        return [*docs, bank(*paid, *FEES)]

    def test_the_papers_name_each_other(self):
        for text in self.SAYS:
            for label in ("VIR PROXIHOME RESEAU SAS COM {n} MOINS PACK", "VIR PROXIHOME RESEAU SAS"):
                with self.subTest(text, label=label):
                    res = self.boxes({"5KP": 3120.0}, *self.months(text, label, vat=20.0))
                    self.not_asked(res, "JPM", "retiré", "Montant encaissé retenu")
                    self.done(res, "JPM-03-2026", "JPM-05-2026", "PXH-443", "Proxihome Réseau", "en entier", "230,40 €")
        self.assertEqual(len([t for t in res.info if "retiré" in t]), 1, res.info)

    def test_the_transfer_names_the_two_numbers(self):
        res = self.boxes({"5KP": 3120.0}, *self.months("Refacturation de matériel", "VIR PROXIHOME RESEAU {n} MOINS {b}"))
        self.not_asked(res, "JPM", "retiré")
        self.done(res, "JPM-04-2026", "PXH-444", "en entier")

    def test_nothing_names_the_other(self):
        """The amounts say so, not the papers: one point to check, as before. So does a bill that names another invoice."""
        for text in ("Refacturation de matériel", "Réglé par déduction sur votre facture JPM-09-2026"):
            with self.subTest(text):
                res = self.boxes({"5KP": 1030.0}, *self.months(text, "VIR PROXIHOME RESEAU SAS {n}", ms=(3,)))
                self.told(res, "JPM-03-2026", "PXH-443", "en entier", "à vérifier")


class OneRateForAllThePayouts(Payments):
    """A card terminal or a payment site keeps the same rate each time: 65,00 € less 1,75 % is 63,86 €, to the cent. Several prices would fit one payout; the rate tells which."""
    SOLD = ((1, 65.0, 0.0), (1, 50.0, 62.0), (2, 90.0, 0.0), (2, 75.0, 0.0), (3, 55.0, 84.0), (3, 60.0, 0.0), (4, 35.0, 58.0), (5, 70.0, 89.0), (9, 90.0, 412.0))      # month, labour, parts

    def year(self, label, rate, fixed=0.0, sold=SOLD, money=(), unpaid=()):
        docs, paid = [], []
        for k, (m, labour, parts) in enumerate(sold):
            d = goods_and_labour(f"26-{k + 1:02d}", f"2026-{m:02d}-{3 + k}", f"Mme Martin{'abcdefghi'[k]}", parts, labour)
            d.invoice.lines = [l for l in d.invoice.lines if l.amount_ht]
            docs.append(d)
            if k not in unpaid:
                paid.append((f"2026-{m:02d}-{6 + k:02d}", label, round((labour + parts) * (1 - rate) - fixed + 1e-9, 2)))
        return [*docs, bank(*paid, *money, *FEES)]

    def test_the_rate_finds_the_invoice(self):
        for label, rate, fixed in (("VIR SEPA SUMUP PAYMENTS LTD PAYOUT PID441802", 0.0175, 0.0), ("STRIPE PAYMENTS EUROPE STRIPE G4K2", 0.015, 0.25), ("VIR PAYPAL EUROPE 1023", 0.029, 0.35), ("VIR ZETTLE BY PAYPAL", 0.0275, 0.0)):
            with self.subTest(label):
                res = self.boxes({"5KP": 590.0, "5KO": 705.0}, *self.year(label, rate, fixed))
                self.not_asked(res, "commission", "sans facture", "sans encaissement", "sans catégorie")
                self.done(res, "9 factures payées par", "avant commission")

    def test_what_has_no_invoice_or_no_payment(self):
        """A payout without an invoice is not given to one of nearly the same price, and an invoice that nobody paid stays open. It pays a plumber: for his work."""
        res = self.boxes({"5KP": 590.0 + 100.0, "5KO": 705.0}, *self.year("VIR SUMUP PAYOUT", 0.0175, money=(("2026-11-12", "VIR SUMUP PAYOUT", 100.0),)))
        self.told(res, "100,00 €")
        res = self.boxes({"5KP": 590.0 - 60.0, "5KO": 705.0}, *self.year("VIR SUMUP PAYOUT", 0.0175, unpaid=(5,)))
        self.told(res, "26-06", "sans encaissement trouvé")

    def test_the_bill_of_the_terminal_is_shared_once(self):
        """The fees of the quarter are those of its payouts: the payout without an invoice only bears what is left, also after a fee of less than one euro."""
        sold = ((4, 45.0, 0.0), (4, 65.0, 0.0), (5, 0.0, 90.0), (5, 20.0, 0.0))
        res = self.boxes({"5KP": 130.0 + 120.0, "5KO": 90.0}, *self.year("VIR SUMUP PAYOUT", 0.0175, sold=sold, money=(("2026-06-12", "VIR SUMUP PAYOUT", 117.9),)),
                         bought("SU-T2", "2026-06-30", "SumUp Payments Ltd", 5.95, "Frais de transaction carte 1,75 %, trimestre 2", vat=0.0))
        self.done(res, "117,90 € reçus", "2,10 € gardés")

    def test_two_payouts_prove_no_rate(self):
        """Two that fit are a coincidence, and so is a rate that explains a few payouts among many: the amounts are asked about, as before."""
        docs = self.year("VIR SUMUP PAYOUT", 0.0175, sold=((1, 65.0, 0.0), (1, 60.0, 0.0), (1, 67.0, 0.0)), unpaid=(1,))
        self.assertTrue([f for f in rules.compute(docs, 2026, vl=False).flags if "26-0" in f])
        other = [(f"2026-{m:02d}-{d}", "VIR SUMUP PAYOUT", a) for (m, d), a in zip(((m, d) for m in (6, 7, 8) for d in (11, 14, 17, 21)), (61.2, 58.4, 83.1, 71.3, 64.9, 55.5, 79.9, 86.2, 92.4, 57.7, 68.8, 73.3))]
        res = rules.compute(self.year("VIR SUMUP PAYOUT", 0.0175, sold=self.SOLD[:4], money=other), 2026, vl=False)
        self.assertTrue([f for f in res.flags if "sans facture" in f or "sans encaissement" in f], res.info)

    def test_many_payouts_stay_fast(self):
        sold = [work(f"S-{k}", f"2026-{1 + k // 40:02d}-05", f"Client {k}", 20.0 + k % 97, iss=PLUMBER) for k in range(400)]
        paid = [(f"2026-{1 + k // 40:02d}-{8 + k % 20:02d}", "VIR SUMUP PAYOUT", round((20.0 + k % 97) * 0.9825 + 1e-9, 2)) for k in range(400)]
        start = time.process_time()
        res = rules.compute([*sold, bank(*paid, *FEES)], 2026, vl=False)
        self.assertLess(time.process_time() - start, 3)
        self.assertEqual(round(sum(res.boxes.values()), 2), sum(20.0 + k % 97 for k in range(400)))


class TheMissionOfAPlatform(Payments):
    """Malt pays each mission less 12 %, and names the invoice, the client, or both: the invoice counts before the fee, said once for the year."""

    def test_the_fee_of_malt(self):
        sold = (("2026-002", "2026-01-30", "Bleu Garance SAS (via Malt)", 2400.0), ("2026-005", "2026-03-31", "Domitys Mobilier SARL (via Malt)", 1600.0), ("2026-012", "2026-09-11", "Domitys Mobilier SARL (via Malt)", 1200.0), ("2026-015", "2026-11-06", "Bleu Garance SAS (via Malt)", 1600.0))
        for label in ("MALT COMMUNITY - Virement SEPA reçu - PAYOUT {n} {c}", "VIR MALT COMMUNITY SA {n}", "VIR MALT COMMUNITY SA MISSION {c}"):
            for billed in (True, False):
                with self.subTest(label, billed=billed):
                    docs, paid = [], []
                    for k, (n, day, client, a) in enumerate(sold):
                        docs += [work(n, day, client, a), *[bought(f"MC-{k}", day, "Malt Community SA", 0.1 * a, f"Commission de service, facture {n}")] * billed]
                        paid.append((f"{day[:5]}{int(day[5:7]) + (day[8:] > '25'):02d}-{20 - k}", label.format(n=n, c=client.upper()[:12]), 0.88 * a))
                    res = self.boxes({"5KP": 6800.0}, *docs, bank(*paid, *FEES))
                    self.not_asked(res, "sans facture", "sans encaissement", "non pris en compte", "Montant encaissé retenu")
                    if billed:
                        self.not_asked(res, "commission")
                        self.done(res, "4 factures payées moins la commission de Malt Community SA", "816,00 €")


if __name__ == "__main__":
    unittest.main()
