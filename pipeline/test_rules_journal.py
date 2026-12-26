"""Sales of a platform or of a till, written by period: one document a month, several payments, and often the bill of the commission.
Seam: rules.compute. The boxes were worked out on paper first. Names, numbers and amounts are fictitious."""
import itertools
import time
from pipeline import rules
from pipeline.schema import InvoiceLine, Issuer
from pipeline.test_rules_money import FEES, MIXED, SHOP, Money, bank, inv

SALON = Issuer("Clara EXEMPLAIRE", "Coiffure à façon", "")
WEEKS = (6, 13, 20, 27)


def bill(number, date, issuer, amount, credit=False):
    d = inv(number, date, "Hugo FICTIF", -amount if credit else amount, iss=Issuer(issuer, "", ""), cat="UNKNOWN")
    d.doc_type = "expense"
    return d


def shop(months=range(1, 13), client="Clients Etsy (ventes en ligne)", payer="VIR SEPA ETSY IRELAND UC PAYOUT {n}", issuer="Etsy Ireland UC", rate=0.12, shift=0, gross=None, billed=True, number="ET-{m:02d}"):
    """One document a month, four payouts of unequal amounts, the bill of the commission. Returns (documents, payments, total before commission)."""
    docs, paid, total = [], [], 0.0
    for m in months:
        whole = gross or 400.0 + 37.5 * m
        net = round(whole * (1 - rate) - 0.37 * m, 2)
        docs.append(inv(number.format(m=m), f"2026-{m:02d}-28", client, whole, iss=SHOP, cat="BIC_VENTES"))
        docs += [bill(f"C-{m}", f"2026-{m:02d}-28", issuer, round(whole - net, 2))] if billed else []
        parts = [round(net * p, 2) for p in (0.17, 0.31, 0.22)]
        for day, part in zip(WEEKS, [*parts, round(net - sum(parts), 2)]):
            paid.append((f"2026-{m:02d}-{day + shift:02d}", payer.format(n=1000 * m + day), part))
        total += whole
    return docs, paid, round(total, 2)


class Journal(Money):
    def boxes(self, want, *docs, **kw):
        res = rules.compute(list(docs), 2026, vl=False, **kw)
        self.assertEqual({k: round(v, 2) for k, v in res.boxes.items()}, want, res.flags + res.excluded)
        return res

    def boxes_total(self, amount, *docs):
        res = rules.compute(list(docs), 2026, vl=False)
        self.assertAlmostEqual(sum(res.boxes.values()), amount, delta=0.5, msg=res.flags)
        return res


class Platforms(Journal):
    def test_the_period_counts_before_commission_when_the_bill_settles_it(self):
        for client, payer, issuer, rate in (("Clients Etsy (ventes en ligne)", "VIR SEPA ETSY IRELAND UC PAYOUT {n}", "Etsy Ireland UC", 0.12), ("Passagers via Bolt", "Bolt Operations OU Bolt payout {n}", "Bolt Operations OÜ", 0.2),
                                            ("Acheteurs Amazon.fr", "VIR RECU DE: AMAZON PAYMENTS EUROPE S.C.A. AMZN{n}", "Amazon Services Europe Sàrl", 0.34), ("Clientes Treatwell", "VIR TREATWELL FR REF {n}", "Treatwell France", 0.25)):
            with self.subTest(client):
                docs, paid, total = shop(client=client, payer=payer, issuer=issuer, rate=rate)
                res = self.counts(total, *docs, bank(*paid, *FEES), box="5KO")
                self.assertFalse([f for f in res.flags if "plateforme" in f or "encaissement" in f or "confirmer" in f or "rapproch" in f], res.flags)
                self.done(res, "12 documents", "avant commission")

    def test_a_document_made_out_to_the_platform_itself(self):
        for client, payer, issuer in (("Etsy", "VIR SEPA ETSY IRELAND UC PAYOUT {n}", "Etsy Ireland UC"), ("Bolt", "Bolt Operations OU Bolt payout {n}", "Bolt Operations OÜ")):
            for billed in (True, False):
                docs, paid, total = shop(client=client, payer=payer, issuer=issuer, billed=billed)
                res = self.counts(total, *docs, bank(*paid, *FEES), box="5KO")
                self.assertFalse([f for f in res.flags if "sans encaissement" in f or "sans facture" in f], res.flags)

    def test_the_order_of_the_files_changes_nothing(self):
        docs, paid, total = shop()
        for pile in ([*docs[::-1], bank(*paid, *FEES)], [bank(*paid[::-1], *FEES), *docs]):
            self.counts(total, *pile, box="5KO")

    def test_a_platform_named_on_the_lines_only(self):
        docs, paid, total = shop(client="Clients de la boutique en ligne", payer="SHOPIFY via Stripe - SHOPIFY* {n}", issuer="Shopify International Ltd", rate=0.02)
        self.counts(total, *docs, bank(*paid, *FEES), box="5KO")

    def test_payouts_that_come_after_the_period(self):
        """Fortnights closed on a Friday, paid on the Monday, one bill for two of them; the first payout is of last year and has no document."""
        ends = ["2026-01-16", "2026-01-30", "2026-02-13", "2026-02-27", "2026-03-13", "2026-03-27"]
        sales = [inv(f"26-{k:02d}", d, "Acheteurs Amazon.fr", 1000.0 + 91.3 * k, iss=SHOP, cat="BIC_VENTES") for k, d in enumerate(ends, 2)]
        net = [round(s.invoice.total_ht * 0.664 - 2.13, 2) for s in sales]
        due = [bill(f"LU-{m}", d, "Amazon Services Europe Sàrl", round(sum(s.invoice.total_ht for s in sales[2 * m:2 * m + 2]) - sum(net[2 * m:2 * m + 2]), 2)) for m, d in enumerate(("2026-01-31", "2026-02-28", "2026-03-31"))]
        paid = [("2026-01-05", 912.33), *zip(("2026-01-19", "2026-02-02", "2026-02-16", "2026-03-02", "2026-03-16", "2026-03-30"), net)]
        res = self.counts(round(sum(s.invoice.total_ht for s in sales) + 912.33, 2), *sales, *due, bank(*[(d, "VIR DE: AMAZON PAYMENTS EUROPE S.C.A.", a) for d, a in paid], *FEES), box="5KO")
        self.told(res, "1 versement de plateforme (Amazon)", "912,33 €")
        by_day = {r.date: r.amount_ht for r in res.receipts}
        self.assertAlmostEqual(by_day["2026-01-19"], sales[0].invoice.total_ht, places=2)

    def test_two_platforms_and_clients_billed_directly(self):
        a, paid_a, total_a = shop(range(1, 7))
        b, paid_b, total_b = shop(range(1, 7), "Clients PayPal", "PAYPAL EUROPE SARL - Virement PayPal {n}", "PayPal (Europe) S.à r.l.", 0.03, shift=1, gross=210.0, number="PP-{m:02d}")
        direct = inv("F-1", "2026-03-01", "Agence Lumen", 300.0, iss=SHOP, cat="BIC_VENTES")
        res = self.counts(round(total_a + total_b + 300.0, 2), *a, *b, direct, bank(*paid_a, *paid_b, ("2026-03-15", "VIR AGENCE LUMEN F-1", 300.0), *FEES), box="5KO")
        self.assertFalse([f for f in res.flags if "plateforme" in f or "encaissement" in f], res.flags)

    def test_with_vat(self):
        sales = [inv(f"SHOP-{m}", f"2026-{m:02d}-28", "Clients Shopify", 1000.0, vat=20.0, iss=SHOP, cat="BIC_VENTES") for m in range(1, 5)]
        paid = [(f"2026-{m:02d}-{d:02d}", "SHOPIFY PAYOUT", a) for m in range(1, 5) for d, a in ((8, 520.0), (18, 655.0))]
        res = self.counts(4000.0, *sales, *[bill(f"S-{m}", f"2026-{m:02d}-28", "Shopify International Ltd", 25.0) for m in range(1, 5)], bank(*paid, *FEES), box="5KO")
        self.assertFalse([f for f in res.flags if "plateforme" in f], res.flags)

    def test_goods_and_services_each_in_their_box(self):
        lines = [("Réparations", 300.0, "BIC_SERVICES"), ("Pièces vendues", 100.0, "BIC_VENTES")]
        sales = [inv(f"E-{m}", f"2026-{m:02d}-28", "Clients Etsy", 400.0, iss=MIXED, lines=[]) for m in range(1, 5)]
        for s in sales:
            s.invoice.lines = [InvoiceLine(*l) for l in lines]
        paid = [(f"2026-{m:02d}-{d:02d}", "ETSY PAYOUT", a) for m in range(1, 5) for d, a in ((8, 151.0), (18, 204.0))]
        self.boxes({"5KO": 400.0, "5KP": 1200.0}, *sales, *[bill(f"S-{m}", f"2026-{m:02d}-28", "Etsy Ireland UC", 45.0) for m in range(1, 5)], bank(*paid, *FEES))

    def test_without_the_bill_the_gross_is_kept_and_asked_once(self):
        docs, paid, total = shop(billed=False)
        res = self.counts(total, *docs, bank(*paid, *FEES), box="5KO")
        self.told(res, "Etsy", "commission", "à confirmer")
        self.assertFalse([f for f in res.flags if "sans encaissement" in f or "sans facture" in f], res.flags)

    def test_a_bill_that_does_not_give_the_payouts_is_asked(self):
        docs, paid, total = shop(range(1, 7))
        for d in docs:
            if d.doc_type == "expense":
                d.invoice.total_ht = d.invoice.total_ttc = d.invoice.total_ht - 9.0
        self.told(self.counts(total, *docs, bank(*paid, *FEES), box="5KO"), "Etsy", "à confirmer")

    def test_payouts_that_come_the_year_after(self):
        """The payouts of the last days of December are in January 2027: they count there (URSSAF, day of the payout)."""
        docs, paid, _ = shop((11, 12), gross=1000.0)
        late = [("2027-01-04", *l[1:]) if l[0] == "2026-12-27" else l for l in paid]
        december = [l[2] for l in paid if l[0][5:7] == "12"]
        want = round(1000.0 + 1000.0 * sum(december[:3]) / sum(december), 2)
        self.counts(want, *docs, bank(*late, *FEES), box="5KO")
        res = self.boxes_total(want, *docs, bank(*[l for l in late if l[0] < "2027"], *FEES))      # and the statement of January is not in the pile yet
        self.told(res, "Etsy", "à confirmer")

    def test_a_year_in_one_document(self):
        docs, paid, total = shop(rate=0.1)
        fee = round(total - sum(l[2] for l in paid), 2)
        annual = inv("ETSY-2026", "2026-12-31", "Clients Etsy", total, iss=SHOP, cat="BIC_VENTES")
        self.counts(total, annual, bill("C", "2026-12-31", "Etsy Ireland UC", fee), bank(*paid, *FEES), box="5KO")
        self.told(self.counts(total, annual, bank(*paid, *FEES), box="5KO"), "Etsy", "à confirmer")

    def test_payouts_without_any_document_stay_as_they_were(self):
        docs, paid, _ = shop()
        net = round(sum(l[2] for l in paid), 2)
        self.told(self.counts(net, bank(*paid, *FEES, iss=SHOP), box="5KO"), "versements de plateforme (Etsy)", "trop basse")
        for d in docs:                     # documents of 2025: these payouts are not theirs
            d.invoice.date = "2025" + d.invoice.date[4:]
        self.told(self.counts(net, *docs, bank(*paid, *FEES), box="5KO"), "versements de plateforme (Etsy)", "trop basse")

    def test_a_document_that_holds_less_than_the_payouts_explains_nothing(self):
        docs, paid, _ = shop(range(1, 5), billed=False)
        for d in docs:
            d.invoice.total_ht = d.invoice.total_ttc = d.invoice.lines[0].amount_ht = 100.0
        self.told(self.counts(round(sum(l[2] for l in paid), 2), *docs, bank(*paid, *FEES), box="5KO"), "versements de plateforme (Etsy)")

    def test_never_counted_twice(self):
        """Whatever month is missing, on either side: never the net and the period."""
        docs, paid, total = shop(range(1, 9))
        for gone in range(1, 9):
            left = [d for d in docs if d.invoice.date[5:7] != f"{gone:02d}"]
            net = sum(l[2] for l in paid if l[0][5:7] == f"{gone:02d}")
            self.counts(round(total - (400.0 + 37.5 * gone) + net, 2), *left, bank(*paid, *FEES), box="5KO")
            res = self.counts(round(total - (400.0 + 37.5 * gone), 2), *docs, bank(*[l for l in paid if l[0][5:7] != f"{gone:02d}"], *FEES), box="5KO")
            self.told(res, "1 facture de 2026 sans encaissement", f"ET-{gone:02d}")


class InvoicesThroughAPlatform(Journal):
    PRICES = (96.0, 74.0, 118.0, 185.0, 62.0, 150.0, 88.0, 136.0, 208.0, 84.0, 46.0, 127.0)
    PAID = ((0,), (1,), (2,), (3,), (4, 5), (6,), (7,), (8,), (9, 10), (11,))

    def year(self, skip=()):
        day = lambda k: f"2026-{k // 2 + 1:02d}-{3 + 14 * (k % 2):02d}"
        sales = [inv(f"V-{k:03d}", day(k), f"Mme {n}", p, iss=SHOP, cat="BIC_VENTES") for k, (p, n) in enumerate(zip(self.PRICES, ("Aubin", "Clair", "Noble", "Pré", "Vigne", "Roche", "Aulne", "Hêtre", "Saule", "Orme", "Buis", "Tilleul")))]
        gross = [sum(self.PRICES[k] for k in g) for g in self.PAID]
        return sales, [(day(g[-1])[:8] + f"{int(day(g[-1])[8:]) + 6:02d}", "Virement de STRIPE PAYMENTS EUROPE LTD", round(a * 0.985 - 0.25 * len(g), 2)) for g, a in zip(self.PAID, gross)]

    def test_one_payout_for_several_invoices_in_turn(self):
        sales, paid = self.year()
        res = self.counts(sum(self.PRICES), *sales, bank(*paid, *FEES), box="5KO")
        self.assertFalse([f for f in res.flags if "plateforme" in f or "sans encaissement" in f or "prorata" in f], res.flags)

    def test_a_payout_that_fits_nothing_leaves_everything_as_it_was(self):
        sales, paid = self.year()
        paid[4] = (*paid[4][:2], 40.0)
        res = self.counts(round(sum(r.amount_ht for r in self.counts_any(*sales, bank(*paid, *FEES)).receipts), 2), *sales, bank(*paid, *FEES), box="5KO")
        self.told(res, "versement", "plateforme", "sans facture correspondante")

    def test_a_sale_taken_back_by_the_platform_is_asked(self):
        """« PRLV STRIPE » of the price of a sale it paid, and the fee of the dispute; a subscription, or a bill of that amount, is not."""
        sales, paid = self.year()
        taken = ("2026-06-10", "PRLV STRIPE PAYMENTS EUROPE LTD", -228.0)
        res = self.counts(sum(self.PRICES), *sales, bank(*paid, taken, *FEES), box="5KO")
        self.told(res, "228,00 €", "V-008", "baisse de 208,00 €", "à vérifier")
        for more, lines in (((), [("2026-06-10", "PRLV STRIPE PAYMENTS EUROPE LTD", -20.0)]), ((bill("S-1", "2026-06-09", "Stripe Payments Europe Ltd", 228.0),), [taken]), ((), [("2026-06-10", "CB AMAZON PAYMENTS LIVRES", -228.0)])):
            self.assertFalse([f for f in self.counts(sum(self.PRICES), *sales, *more, bank(*paid, *lines, *FEES), box="5KO").flags if "Argent" in f])

    def counts_any(self, *docs):
        return rules.compute(list(docs), 2026, vl=False)


class Tills(Journal):
    CARDS = ("REMISE CARTES {n} COMMERCANT 5528104", "REMCB{n} CTR 0417720 SALON", "CREDIT CARTE BANCAIRE {n} REMISE 34249")

    def till(self, months=range(1, 13), card=CARDS[0], client="Clientèle du salon", short=0.0):
        docs, paid = [], []
        for m in months:
            cards, cash, goods = [410.0 + 3.5 * m, 380.0 + m, 295.5 + 2 * m], 200.0 + 10 * m, 30.0 + m
            total = sum(cards) + cash + short
            docs.append(inv(f"JC-{m:02d}", f"2026-{m:02d}-28", client, total, iss=MIXED))
            docs[-1].invoice.lines = [InvoiceLine("Coupes, carte et espèces", total - goods, "BIC_SERVICES"), InvoiceLine("Huiles et peignes vendus", goods, "BIC_VENTES")]
            days = [f"2026-{m:02d}-08", f"2026-{m:02d}-18", f"2026-{m + 1:02d}-02" if m < 12 else "2026-12-29"]      # the last one is cashed after the month
            paid += [(d, card.format(n=f"{d[8:]}{d[5:7]}"), c) for d, c in zip(days, cards)] + [(f"2026-{m:02d}-27", "VERSEMENT ESPECES", cash)]
        goods = sum(30.0 + m for m in months)
        return docs, paid, round(sum(d.invoice.total_ht for d in docs) - goods, 2), goods

    def test_the_till_gives_the_boxes(self):
        for card in self.CARDS[:2]:
            with self.subTest(card):
                docs, paid, work, goods = self.till(card=card)
                res = self.boxes({"5KO": goods, "5KP": work}, *docs, bank(*paid, *FEES))
                self.assertFalse([f for f in res.flags if "encaissement" in f or "sans facture" in f or "rapproch" in f], res.flags)

    def test_a_deposit_that_the_till_does_not_hold_is_the_only_one_asked(self):
        docs, paid, work, goods = self.till()
        res = self.boxes({"5KO": goods, "5KP": work + 900.0}, *docs, bank(*paid, ("2026-08-20", "VERSEMENT ESPECES", 900.0), *FEES))
        self.told(res, "sans facture correspondante", "900,00 €", "20/08/2026")

    def test_cash_that_was_not_deposited(self):
        docs, paid, work, goods = self.till(short=120.0)
        res = self.boxes({"5KO": goods, "5KP": work}, *docs, bank(*paid, *FEES))
        self.told(res, "1 440,00 €", "espèces", "à vérifier")

    def test_more_on_the_statements_than_in_the_till(self):
        docs, paid, work, goods = self.till(short=-50.0)
        res = self.boxes_total(work + goods + 600.0, *docs, bank(*paid, *FEES))
        self.assertGreater(res.boxes["5KO"], goods - 1)
        self.told(res, "600,00 €", "à vérifier")

    def test_the_commission_of_the_terminal_is_not_a_refund(self):
        docs, paid, work, goods = self.till()
        res = self.boxes({"5KO": goods, "5KP": work}, *docs, bank(*paid, *[(f"2026-{m:02d}-02", f"COMMISSIONS CARTES MOIS {m} COMMERCANT 5528104", -14.0 - m) for m in range(2, 12)], *FEES))
        self.assertFalse([f for f in res.flags if "Argent" in f], res.flags)

    def test_a_cheque_of_the_till_that_the_bank_took_back(self):
        """It was sold, and never received: said once, and not taken for cash kept in the till."""
        till = [inv(f"C-{m}", f"2026-{m:02d}-28", "Clientèle du salon", 1000.0 + m, iss=SALON, cat="BIC_SERVICES") for m in range(1, 7)]
        paid = [x for m in range(1, 7) for x in ((f"2026-{m:02d}-10", "REMISE CARTES 0601 COMMERCANT 5528104", 600.0 + m), (f"2026-{m:02d}-20", f"REMISE CHEQUE 77800{m}", 400.0))]
        res = self.counts(5621.0, *till, bank(*paid, ("2026-03-25", "CHEQUE IMPAYE 778003", -400.0), *FEES), box="5KP")
        self.told(res, "778003", "non compté", "à vérifier")
        self.assertFalse([f for f in res.flags if "caisse" in f], res.flags)

    def test_money_that_does_not_come_from_the_till_stays_apart(self):
        docs, paid, work, goods = self.till()
        res = self.boxes({"5KO": goods, "5KP": work + 700.0}, *docs, inv("F-9", "2026-04-02", "Agence Lumen", 700.0, iss=MIXED, cat="BIC_SERVICES"), bank(*paid, ("2026-04-12", "VIR AGENCE LUMEN F-9", 700.0), *FEES))
        self.assertFalse([f for f in res.flags if "encaissement" in f], res.flags)


class Together(Journal):
    """Cumulated sums, for each platform or till: the documents count once, before commission, and take the payments of their months."""
    ETSY = "VIR SEPA ETSY IRELAND UC"

    def monthly(self, client, amounts, number="M-{m}", cat="BIC_VENTES", iss=SHOP):
        return [inv(number.format(m=m), f"2026-{m:02d}-28", client, a, iss=iss, cat=cat) for m, a in enumerate(amounts, 1)]

    def quiet_sales(self, res):
        self.assertFalse([f for f in res.flags if any(w in f for w in ("Ventes", "encaissement", "sans facture", "plateforme"))], res.flags)

    def test_two_services_pay_one_shop(self):
        paid = [(f"2026-{m:02d}-{d}", l, a) for m in range(1, 5) for d, l, a in ((10, "VIR SHOPIFY PAYMENTS", 400.0), (20, "VIR SHOPIFY PAYMENTS", 290.0), (22, "VIR PAYPAL EUROPE SARL", 291.0))]
        docs = self.monthly("Clients Shopify", [1000.0] * 4)
        res = self.counts(4000.0, *docs, bank(*paid, *FEES), box="5KO")
        self.told(res, "Shopify et Paypal", "76,00 €", "à confirmer")
        self.assertFalse([f for f in res.flags if "sans facture" in f], res.flags)
        bills = [bill(f"{n}-{m}", f"2026-{m:02d}-28", n, a) for m in range(1, 5) for n, a in (("Shopify International Ltd", 10.0), ("PayPal Europe", 9.0))]
        self.quiet_sales(self.counts(4000.0, *docs, *bills, bank(*paid, *FEES), box="5KO"))

    def test_another_marketplace_brings_its_own_sales(self):
        """Uber writes its months, Bolt does not: what Bolt pays is not the commission of Uber. Nor is PayPal what Etsy kept."""
        for client, payer, share, other in (("Passagers via Uber", "VIR UBER BV", 750.0, "VIR BOLT OPERATIONS OU"), ("Clients Etsy", self.ETSY, 880.0, "VIR PAYPAL EUROPE SARL")):
            paid = [(f"2026-{m:02d}-{d}", l, a) for m in range(1, 5) for d, l, a in ((10, payer, share / 2), (20, payer, share / 2), (22, other, 90.0))]
            self.counts(4360.0, *self.monthly(client, [1000.0] * 4), bank(*paid, *FEES), box="5KO")

    def test_payouts_that_straddle_the_months(self):
        ends = ("2026-01-31", "2026-02-28", "2026-03-31")
        docs = [x for k, (a, d) in enumerate(zip((1190.0, 1190.0, 1300.0), ends)) for x in (inv(f"ET-{k}", d, "Clients Etsy", a, iss=SHOP, cat="BIC_VENTES"), bill(f"C{k}", d, "Etsy Ireland UC", a / 10))]
        paid = zip(("2026-01-15", "2026-01-29", "2026-02-12", "2026-02-26", "2026-03-12", "2026-03-26", "2026-04-09"), (423.0, 468.0, 540.0, 531.0, 540.0, 477.0, 333.0))
        self.quiet_sales(self.counts(3680.0, *docs, bank(*[(d, self.ETSY, a) for d, a in paid], *FEES), box="5KO"))

    def test_uber_eats_is_uber(self):
        for label in ("VIR UBER EATS FRANCE", "VIR UBER BV"):
            res = self.counts(3000.0, *self.monthly("Clients Uber Eats", [1000.0] * 3), bank(*[(f"2026-{m:02d}-{d}", label, 350.0) for m in (1, 2, 3) for d in (12, 26)], *FEES), box="5KO")
            self.assertFalse([f for f in res.flags if "sans" in f and "facture" in f], res.flags)

    def test_a_named_client_is_not_a_till(self):
        for client in ("Comptoir du Pavot", "Voyageurs du Pavot", "Caisse des Ecoles", "Studio Pavot"):
            with self.subTest(client):
                docs = [inv("F-1", "2026-03-02", client, 900.0), inv("F-2", "2026-03-02", "Mme Aubin", 300.0)]
                res = self.counts(300.0, *docs, bank(("2026-03-20", "REMISE CHEQUE 771201", 300.0), *FEES))
                self.told(res, "1 facture de 2026 sans encaissement trouvé", "F-1")

    def test_a_cheque_that_pays_an_invoice_is_not_the_till_s(self):
        till, f7 = self.monthly("Clientèle", [2000.0, 2000.0]), inv("F-7", "2026-01-12", "Mairie de Valbrune", 640.0, iss=SHOP, cat="BIC_VENTES")
        paid = [(f"2026-{m:02d}-{d}", l, a) for m in (1, 2) for d, l, a in ((12, "REMISE CB 0417720", 700.0), (26, "REMISE CB 0417720", 700.0), (27, "VERSEMENT ESPECES", 290.0))]
        res = self.counts(4640.0, *till, f7, bank(*paid, ("2026-01-20", "REMISE CHEQUE 7701", 640.0), *FEES), box="5KO")
        self.told(res, "620,00 €", "espèces")
        self.assertFalse([f for f in res.flags if "sans encaissement" in f], res.flags)

    def test_two_documents_a_month(self):
        shop_, work = self.monthly("Clientèle boutique", [1000.0] * 2, "V-{m}", iss=MIXED), self.monthly("Clientèle ateliers", [300.0] * 2, "A-{m}", "BIC_SERVICES", MIXED)
        self.quiet_sales(self.boxes({"5KO": 2000.0, "5KP": 600.0}, *shop_, *work, bank(*[(f"2026-{m:02d}-{d}", "REMISE CB 0417720", 650.0) for m in (1, 2) for d in (12, 26)], *FEES)))
        fr, de = self.monthly("Acheteurs Amazon.fr", [1000.0] * 2, "FR-{m}"), self.monthly("Acheteurs Amazon.de", [100.0] * 2, "DE-{m}")
        self.counts(2200.0, *fr, *de, bank(*[(f"2026-{m:02d}-{d}", "VIR AMAZON PAYMENTS EUROPE", a) for m in (1, 2) for d, a in ((10, 420.0), (12, 42.0), (24, 420.0), (25, 42.0))], *FEES), box="5KO")

    def test_a_recap_of_the_year_next_to_its_months(self):
        docs, paid, total = shop()
        res = self.counts(total, *docs, inv("ETSY-2026", "2026-12-31", "Clients Etsy", total, iss=SHOP, cat="BIC_VENTES"), bank(*paid, *FEES), box="5KO")
        self.assertTrue([f for f in res.info if "ETSY-2026" in f and "non comptée" in f], res.info)

    def test_the_end_of_last_december(self):
        """One payout of four of December 2025 came in January 2026: a quarter of that document counts."""
        for n in (3, 6, 12):
            for billed in (False, True):
                docs = [inv(f"ET-{m}", f"2026-{m:02d}-28" if m else "2025-12-28", "Clients Etsy", 1000.0, iss=SHOP, cat="BIC_VENTES") for m in range(n + 1)]
                docs += [bill(f"C-{m}", d.invoice.date, "Etsy Ireland UC", 120.0) for m, d in enumerate(docs)] if billed else []
                paid = [("2026-01-02", self.ETSY, 220.0)] + [(f"2026-{m:02d}-{d}", self.ETSY, 220.0) for m in range(1, n + 1) for d in ("06", "13", "20", "27")]
                with self.subTest(n=n, billed=billed):
                    self.told(self.counts(1000.0 * n + 250.0, *docs, bank(*paid, *FEES), box="5KO"), "sauf ET-0", "pas sur ces relevés", rules._eur(30.0 if billed else 30.0 + 120 * n), "à confirmer")

    def test_the_wordings_of_a_till(self):
        for card, cash, kept in (("VIR WORLDLINE 0417720", "VERSEMENT ESPECES", 0.0), ("FACTURETTES CB 0417720", "VERSEMENT ESPECES", 0.0), ("CARTE BANCAIRE REMISE 0417720", "DEPOT GAB 0612", 0.0), ("REMISE CB 0417720", "VRST GAB 1234", 0.0), ("REMISE CB 0417720", "VRST GAB 1234", 310.0)):
            docs = self.monthly("Clientèle", [2000.0, 2000.0], iss=MIXED)
            for d in docs:
                d.invoice.lines = [InvoiceLine("Fleurs", 1700.0, "BIC_VENTES"), InvoiceLine("Ateliers", 300.0, "BIC_SERVICES")]
            with self.subTest(card=card, cash=cash, kept=kept):
                res = self.boxes({"5KO": 3400.0, "5KP": 600.0}, *docs, bank(*[(f"2026-{m:02d}-{d}", l, a) for m in (1, 2) for d, l, a in ((12, card, 700.0), (26, card, 700.0), (27, cash, 600.0 - kept))], *FEES))
                self.told(res, "620,00 €", "espèces") if kept else self.quiet_sales(res)

    def test_a_till_whose_documents_name_nobody_the_code_knows(self):
        """« Ticket Z », « Client de passage », no name: the sums of several periods, to the cent, tell."""
        for client in ("Client comptoir", "Client de passage", "Ticket Z", ""):
            docs = self.monthly(client, [2010.4, 1987.3, 2140.9], iss=MIXED)
            for d in docs:
                d.invoice.lines = [InvoiceLine("Fleurs", d.invoice.total_ht - 300.0, "BIC_VENTES"), InvoiceLine("Ateliers", 300.0, "BIC_SERVICES")]
            paid = [(f"2026-{m:02d}-{day}", "REMISE CB 0417720", a) for m, a in enumerate((2010.4, 1987.3, 2140.9), 1) for day, a in ((12, 1000.0), (26, round(a - 1000.0, 2)))]
            with self.subTest(client):
                self.quiet_sales(self.boxes({"5KO": 5238.6, "5KP": 900.0}, *docs, bank(*paid, *FEES)))

    def test_a_credit_note_inside_the_period(self):
        docs = [inv("ET-1", "2026-01-28", "Clients Etsy", 1000.0, iss=SHOP, cat="BIC_VENTES"), bill("C1", "2026-01-28", "Etsy Ireland UC", 120.0), inv("AV-1", "2026-01-20", "Clients Etsy", -60.0, iss=SHOP, cat="BIC_VENTES", credit=True)]
        res = self.counts(940.0, *docs, bank(("2026-01-12", self.ETSY, 500.0), ("2026-01-29", self.ETSY, 320.0), *FEES), box="5KO")
        self.assertFalse([f for f in res.flags if "AV-1" in f or "ET-1" in f], res.flags)
        docs[1] = bill("C1", "2026-01-28", "Etsy Ireland UC", 90.0)              # nothing proves it any more: asked, and never said to be done already
        res = self.counts(1000.0, *docs, bank(("2026-01-12", self.ETSY, 500.0), ("2026-01-29", self.ETSY, 320.0), *FEES), box="5KO")
        self.told(res, "AV-1", "à vérifier")
        self.assertFalse([f for f in res.flags if "déjà fait" in f], res.flags)


class GivenBack(Journal):
    def test_a_subscription_is_not_a_sale_given_back(self):
        sale, paid = inv("C-1", "2026-01-04", "Mme Aubin", 20.0, iss=SHOP, cat="BIC_VENTES"), ("2026-01-11", "VIR SHOPIFY PAYMENTS", 19.4)
        for taken in ([36.0] * 12, [33.4, 41.1, 36.2, 44.8]):
            lines = [(f"2026-{m:02d}-25", "PRLV SEPA SHOPIFY INTERNATIONAL LTD", -a) for m, a in enumerate(taken, 1)]
            self.assertFalse([f for f in self.counts(20.0, sale, bank(paid, *lines, *FEES), box="5KO").flags if "Argent" in f])

    def test_received_then_given_back(self):
        """A credit without an invoice, and its amount sent back to the same person: neither counts, whatever the words."""
        sales = [inv(f"F-{m}", f"2026-{m:02d}-05", "Garage Lumen", 1000.0 + m) for m in range(1, 5)]
        paid = [(f"2026-{m:02d}-20", f"VIR GARAGE LUMEN F-{m}", 1000.0 + m) for m in range(1, 5)]
        for came, back in (("VIR GARAGE LUMEN AVANCE", "VIR EMIS GARAGE LUMEN COMME CONVENU"), ("VIR GARAGE LUMEN", "VIR SEPA GARAGE LUMEN"), ("VIR STUDIO PAVOT ACOMPTE", "VIR VERS STUDIO PAVOT ANNULATION")):
            with self.subTest(came):
                res = self.counts(4010.0, *sales, bank(*paid, ("2026-08-25", came, 500.0), ("2026-11-10", back, -500.0), *FEES))
                flag = self.told(res, "25/08/2026", "10/11/2026", "500,00 €", "à vérifier")
                self.assertEqual(len([f for f in res.flags if "500,00" in f]), 1, res.flags)

    def test_what_is_not_given_back(self):
        sales = [inv(f"F-{m}", f"2026-{m:02d}-05", "Garage Lumen", 1000.0 + m) for m in range(1, 5)]
        paid = [(f"2026-{m:02d}-20", f"VIR GARAGE LUMEN F-{m}", 1000.0 + m) for m in range(1, 5)]
        for came, back in ((("2026-08-25", "VIR GARAGE LUMEN AVANCE", 500.0), ("2026-08-10", "VIR EMIS GARAGE LUMEN", -500.0)),          # sent before
                           (("2026-08-25", "VIR GARAGE LUMEN AVANCE", 500.0), ("2026-11-10", "VIR EMIS STUDIO PAVOT", -500.0)),         # somebody else
                           (("2026-08-25", "VIR GARAGE LUMEN AVANCE", 500.0), ("2026-11-10", "VIR EMIS GARAGE LUMEN FACTURE 8841", -500.0)),   # its own bill
                           (("2026-08-25", "REMISE CHEQUE 7701", 500.0), ("2026-11-10", "CHEQUE 7702", -500.0))):
            with self.subTest(back[1]):
                self.counts(4510.0, *sales, bank(*paid, came, back, *FEES))
        both = [l for m in range(5, 9) for l in ((f"2026-{m:02d}-03", "VIR GARAGE LUMEN", 500.0), (f"2026-{m:02d}-25", "VIR EMIS GARAGE LUMEN", -500.0))]
        self.counts(6010.0, *sales, bank(*paid, *both, *FEES))                    # every month: a rent, a supplier


class WhatStaysAsItWas(Journal):
    def test_a_client_called_like_a_platform_that_pays_each_invoice(self):
        """Uber France, Stripe: clients like others when each payment is the amount of an invoice. An invoice left unpaid stays out."""
        for client, label in (("Uber France", "VIR SEPA UBER FRANCE"), ("Etsy France SAS", "VIR ETSY FRANCE SAS"), ("Stripe", "VIR STRIPE")):
            sales = [inv(f"F-{m}", f"2026-{m:02d}-05", client, 1000.0 + 10 * m) for m in range(1, 9)]
            paid = [(f"2026-{m + 1:02d}-20", label, 1000.0 + 10 * m) for m in range(1, 9)]
            with self.subTest(client):
                self.quiet(self.counts(8360.0, *sales, bank(*paid, *FEES)))
                res = self.counts(7320.0, *sales, bank(*paid[:3], *paid[4:], *FEES))
                self.told(res, "1 facture de 2026 sans encaissement trouvé", "F-4")
                self.assertFalse([f for f in res.flags if "avant commission" in f], res.flags)

    def test_a_client_whose_name_holds_a_collective_word(self):
        """« Hotel des Voyageurs », « Caisse des Ecoles » are one client: a deposit and a balance pay the invoice, and nothing is asked."""
        for client in ("Hotel des Voyageurs", "Caisse des Ecoles", "Comptoir Lumen", "Voyageurs Lumen"):
            with self.subTest(client):
                docs = [inv("F-1", "2026-03-02", client, 500.0), inv("F-2", "2026-06-02", client, 350.0)]
                paid = [("2026-03-05", f"VIR {client.upper()} ACOMPTE", 200.0), ("2026-04-05", f"VIR {client.upper()} SOLDE", 300.0), ("2026-06-20", f"VIR {client.upper()}", 350.0), ("2026-07-01", "REMISE CHEQUE 7014949", 252.0)]
                res = self.boxes_total(1102.0, *docs, bank(*paid, *FEES))
                self.assertFalse([f for f in res.flags if "F-1" in f or "F-2" in f or "Ventes" in f], res.flags)

    def test_an_invoice_paid_in_parts(self):
        f1 = inv("F-1", "2026-03-01", "Agence Lumen", 1000.0)
        for lines in itertools.permutations((("2026-03-10", "VIR AGENCE LUMEN F-1 ACOMPTE", 400.0), ("2026-04-10", "VIR AGENCE LUMEN SOLDE F-1", 600.0))):
            self.quiet(self.counts(1000.0, f1, bank(*lines, *FEES)))
        self.told(self.counts(1000.0, f1, bank(("2026-03-10", "REMISE CHEQUE 1", 400.0), ("2026-04-10", "REMISE CHEQUE 2", 600.0), *FEES)), "F-1", "sans encaissement")
        self.told(self.counts(400.0, f1, bank(("2026-03-10", "VIR AGENCE LUMEN F-1", 400.0), *FEES)), "F-1", "Montant encaissé retenu", "à vérifier")

    def test_unpaid_invoices_of_one_client_next_to_payouts(self):
        """Agence Lumen has not paid; what Stripe or the terminal pays is somebody else's."""
        sales = [inv(f"F-{m}", f"2026-{m:02d}-28", "Agence Lumen", 500.0) for m in range(1, 7)]
        for label in ("VIR STRIPE PAYMENTS", "REMISE CARTES 1"):
            res = self.counts(12 * 210.0, *sales, bank(*[(f"2026-{m:02d}-{d}", label, 210.0) for m in range(1, 7) for d in (10, 20)], *FEES))
            self.told(res, "6 factures de 2026 sans encaissement trouvé")

    def test_the_brewery_is_not_the_platform(self):
        sales = [inv(f"F-{m}", f"2026-{m:02d}-28", "Brasserie du Malt", 500.0) for m in range(1, 4)]
        self.told(self.counts(1350.0, *sales, bank(*[(f"2026-{m:02d}-{d}", "MALT COMMUNITY SA", a) for m in range(1, 4) for d, a in ((10, 210.0), (20, 240.0))], *FEES)), "3 factures de 2026 sans encaissement")

    def test_three_thousand_payouts(self):
        paid = [(f"2026-{1 + k % 12:02d}-{1 + k % 28:02d}", "ETSY PAYOUT", 10.0 + k * 3701 % 9700 / 100) for k in range(3000)]
        sales = [inv(f"E-{m}", f"2026-{m:02d}-28", "Clients Etsy", 17000.0 + m, iss=SHOP, cat="BIC_VENTES") for m in range(1, 13)]
        start = time.process_time()
        self.told(self.counts(sum(s.invoice.total_ht for s in sales), *sales, bank(*paid), box="5KO"), "Etsy", "à confirmer")
        self.assertLess(time.process_time() - start, 5)
