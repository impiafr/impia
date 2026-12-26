"""Several accounts in one pile: one account read twice counts once, two accounts of the same person count both, and the payout of a platform
is money of clients unless the other file is the platform's own export. Seam: rules.compute. Every pair of files is given in both orders.
The boxes were worked out on paper first. Names, numbers and amounts are fictitious."""
import itertools
import time
import unittest
from pipeline import rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer

ME = Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "")
L, B = "Agence Lumen", "VIR STUDIO PAVOT"
TWICE, ONCE = "dans chacun", "compté une fois"


def inv(number, date, client, ht, vat=0.0):
    return Document(f"{number}.pdf", "invoice", ME, invoice=Invoice(number, date, client, [InvoiceLine("Prestation", ht, "BNC")], ht, vat, round(ht * (1 + vat / 100), 2)))


def bank(*lines, file="a.pdf", iss=ME):
    return Document(file, "bank_statement", iss, bank=BankStatement(2026, [BankLine(*l) for l in lines]))


def b(*lines, file="b.pdf"):
    return bank(*lines, file=file)


def every(label, amount, day, months=range(1, 13)):
    return [(f"2026-{m:02d}-{day:02d}", label.format(m=m), amount) for m in months]


F1, P1 = inv("F-1", "2026-03-01", L, 1000.0), ("2026-03-22", "VIR AGENCE LUMEN F-1", 1000.0)
FEES = every("FRAIS TENUE DE COMPTE", -3.0, 28)
EDF = ("2026-06-22", "PRLV EDF", -70.0)
PAID = ("2026-05-22", B, 500.0)


class Accounts(unittest.TestCase):
    def both_ways(self, amount, *docs, year=2026):
        """The box holds `amount` whatever the order of the files, with the same sentences. Returns the result."""
        said = []
        for some_order in itertools.permutations(docs):
            res = rules.compute(list(some_order), year, activity="Consultante (BNC)", vl=False)
            self.assertEqual({k: round(v, 2) for k, v in res.boxes.items()}, {"5HQ": amount}, res.flags + res.excluded)
            said.append((sorted(res.flags), sorted(res.info)))
        self.assertTrue(all(s == said[0] for s in said), said)
        return res

    def asked(self, res, *words):
        hits = [f for f in res.flags if all(w in f for w in words)]
        self.assertEqual(len(hits), 1, f"{words} in {res.flags}")
        return hits[0]

    def no_question(self, res):
        self.assertFalse([f for f in res.flags if any(w in f for w in ("deux comptes", "deux relevés", "même argent", "autre relevé", "deux fois"))], res.flags)


class TwoAccounts(Accounts):
    """The same client, day and amount on two accounts: two payments, both counted, one question."""

    def test_each_account_has_its_own_movements(self):
        res = self.both_ways(2000.0, F1, bank(P1, PAID, *FEES), b(PAID, EDF))
        said = self.asked(res, TWICE, "STUDIO PAVOT", "22/05/2026", "500,00 €", "a.pdf", "b.pdf", "à vérifier")
        self.assertIn("500,00 € de trop", said)
        self.assertEqual(len([f for f in res.flags if "STUDIO PAVOT" in f]), 1, res.flags)
        self.assertFalse([f for f in res.info if "plusieurs relevés" in f], res.info)

    def test_statements_alone(self):
        res = self.both_ways(1600.0, bank(("2026-02-22", "VIR PME ATLAS", 600.0), ("2026-03-22", "VIR AGENCE LUMEN", 500.0), *FEES), b(("2026-03-22", "VIR AGENCE LUMEN", 500.0), ("2026-05-22", "PRLV EDF", -70.0)))
        self.asked(res, TWICE, "AGENCE LUMEN")

    def test_the_two_banks_do_not_word_it_the_same_way(self):
        for wording in ("VIREMENT SEPA RECU DE STUDIO PAVOT", "Studio Pavot", "VIR INST STUDIO PAVOT MERCI"):
            self.asked(self.both_ways(2000.0, F1, bank(P1, PAID, *FEES), b(("2026-05-22", wording, 500.0), EDF)), TWICE, "500,00 €")

    def test_the_same_fee_the_same_day_at_the_same_bank_proves_nothing(self):
        one, two = bank(P1, PAID, ("2026-04-02", "CB PAPETERIE", -12.0), *FEES), b(PAID, EDF, ("2026-04-09", "VIR LOYER", -600.0), *FEES)
        self.asked(self.both_ways(2000.0, F1, one, two), TWICE)

    def test_several_payments_are_one_question(self):
        twice = every(B, 500.0, 10, range(2, 6))
        res = self.both_ways(5000.0, F1, bank(P1, *twice, *FEES, *every("PRLV ASSURANCE", -20.0, 4)), b(*twice, *every("CB COURSES", -45.0, 15)))
        self.assertIn("2 000,00 € de trop", self.asked(res, TWICE))

    def test_two_accounts_that_only_receive(self):
        self.asked(self.both_ways(1900.0, bank(("2026-03-02", "VIR PME ATLAS", 600.0), PAID, ("2026-04-30", "VIR PME ATLAS", 100.0)), b(("2026-04-02", "VIR STARTUP KIWI", 200.0), PAID)), TWICE)

    def test_two_days_apart_on_two_accounts(self):
        self.asked(self.both_ways(2000.0, F1, bank(P1, PAID, *FEES), b(("2026-05-24", B, 500.0), EDF)), TWICE, "22/05/2026", "24/05/2026")

    def test_two_invoices_explain_the_two_payments(self):
        docs = [inv("F-2", "2026-05-01", "Studio Pavot", 500.0), inv("F-3", "2026-05-02", "Studio Pavot", 500.0)]
        self.no_question(self.both_ways(1000.0, *docs, bank(PAID, *FEES), b(PAID, EDF)))
        self.no_question(self.both_ways(1000.0, *docs, bank(("2026-05-22", B + " F-2", 500.0), *FEES), b(("2026-05-22", B + " F-3", 500.0), EDF)))

    def test_one_invoice_for_two_payments(self):
        res = self.both_ways(1000.0, inv("F-2", "2026-05-01", "Studio Pavot", 500.0), bank(PAID, *FEES), b(PAID, EDF))
        self.asked(res, TWICE, "500,00 € de trop")
        self.assertFalse([f for f in res.flags if "sans facture correspondante" in f], res.flags)

    def test_vat_is_taken_out_of_what_may_be_too_much(self):
        res = self.both_ways(2000.0, inv("F-2", "2026-05-01", "Studio Pavot", 1000.0, vat=20.0), bank(("2026-05-22", B, 1200.0), *FEES), b(("2026-05-22", B, 1200.0), EDF))
        self.asked(res, TWICE, "1 200,00 €", "1 000,00 € de trop")

    def test_one_of_the_accounts_is_also_given_as_a_csv(self):
        res = self.both_ways(1000.0, bank(PAID, ("2026-04-02", "CB PAPETERIE", -12.0), *FEES), bank(("2026-05-22", "Studio Pavot", 500.0), ("2026-04-02", "Papeterie", -12.0), *FEES, file="a.csv"), b(PAID, EDF, ("2026-04-09", "VIR LOYER", -600.0)))
        self.asked(res, TWICE, "500,00 € de trop")

    def test_nothing_to_ask_about_money_that_does_not_count(self):
        for label in ("INTERETS CREDITEURS", "VIR SALAIRE PME ATLAS", "VIR CLARA EXEMPLAIRE", "VIR CAF ALLOCATIONS"):
            self.no_question(self.both_ways(1000.0, F1, bank(P1, ("2026-05-22", label, 500.0), *FEES), b(("2026-05-22", label, 500.0), EDF)))

    def test_nothing_to_ask_about_another_year(self):
        line = ("2025-12-10", B, 500.0)
        self.no_question(self.both_ways(1000.0, F1, bank(("2025-12-02", "FRAIS", -3.0), line, P1, *FEES), b(line, ("2025-12-20", "PRLV EDF", -70.0), EDF)))

    def test_two_clients_the_same_day(self):
        res = self.both_ways(2000.0, F1, bank(P1, PAID, *FEES), b(("2026-05-22", "VIR STARTUP KIWI", 500.0), EDF))
        self.assertFalse([f for f in res.flags if TWICE in f or ONCE in f], res.flags)

    def test_what_the_files_do_not_settle_is_asked(self):
        """The second file holds nothing of its own in May, but the first one does: a file that is not whole, or another account."""
        res = self.both_ways(1300.0, bank(("2026-05-02", "CB PAPETERIE", -12.0), ("2026-05-12", "PRLV EDF", -70.0), PAID, ("2026-05-28", "CB COURSES", -30.0)), b(("2026-02-02", "VIR PME ATLAS", 800.0), ("2026-02-05", "CB CAFE", -3.0), PAID))
        self.asked(res, ONCE, "STUDIO PAVOT", "500,00 €", "deux comptes", "à vérifier")

    def test_every_payment_in_both_files_and_nothing_spent_in_common(self):
        for n in (4, 12):
            same = every(B, 500.0, 10, range(1, n + 1))
            for own in ([("2026-02-03", "CB PAPETERIE", -12.0)], FEES):
                res = self.both_ways(500.0 * n, bank(*same, *own), b(*same, ("2026-02-22", "PRLV EDF", -70.0)))
                self.asked(res, "comptés une fois", "a.pdf", "b.pdf", "deux comptes", "il manque 6 000,00 €" if n == 12 else "il manque 2 000,00 €", "à vérifier")

    def test_a_debit_in_common_says_one_account(self):
        res = self.both_ways(1530.0, F1, bank(P1, PAID, EDF, *FEES), b(PAID, EDF, ("2026-05-24", "VIR ZED", 30.0)))
        self.asked(res, ONCE, "STUDIO PAVOT", "à vérifier")

    def test_what_is_missing_is_without_vat(self):
        """A register holds one receipt of its own: the credit both hold counts once, and the sentence says what it is worth in the box."""
        res = self.both_ways(515.0, inv("F-1", "2026-03-01", L, 500.0, vat=20.0), bank(("2026-03-09", "VIR AGENCE LUMEN", 600.0), ("2026-03-25", "PRLV EDF", -70.0)), b(("2026-03-09", "Agence Lumen", 600.0), ("2026-03-12", "Mme Aubin", 18.0)))
        self.asked(res, ONCE, "(600,00 €)", "il manque 500,00 €")

    def test_the_only_thing_two_files_share_and_a_second_invoice(self):
        two = [inv(n, "2026-05-01", "Studio Pavot", 500.0) for n in ("F-1", "F-2")]
        for label in (B + " F-2", B):
            res = self.both_ways(500.0, *two, bank(PAID), b(("2026-05-22", label, 500.0), EDF, ("2026-05-25", "CB COURSES", -20.0)))
            self.assertFalse([f for f in res.flags if "sans encaissement trouvé" in f], res.flags)
            self.asked(res, "facture F-1" if "F-2" in label else "facture F-", "deux comptes", "il manque 500,00 €")
        self.no_question(self.both_ways(500.0, two[0], bank(PAID), b(PAID, EDF, ("2026-05-25", "CB COURSES", -20.0))))

    def test_consecutive_statements_that_share_a_day_but_not_what_it_holds(self):
        res = self.both_ways(500.0, bank(("2026-05-02", "CB PAPETERIE", -12.0), PAID, ("2026-05-22", "CB COURSES", -30.0)), b(PAID, ("2026-05-22", "PRLV EDF", -70.0), EDF))
        self.asked(res, ONCE, "500,00 €", "à vérifier")


class OneAccount(Accounts):
    """What must stay as it was: the same money read twice counts once, without a question."""
    YEAR = [*every("VIR AGENCE LUMEN F-{m}", 500.0, 10), *every("PRLV EDF", -70.0, 5), *every("CB COURSES", -45.0, 17), *FEES]

    def once(self, amount, *docs):
        res = self.both_ways(amount, *docs)
        self.no_question(res)
        self.assertTrue([f for f in res.info if "plusieurs relevés" in f], res.info)

    def test_the_same_file_twice(self):
        self.once(6000.0, bank(*self.YEAR), b(*self.YEAR))
        self.once(500.0, bank(PAID), b(PAID))

    def test_a_month_next_to_the_year(self):
        self.once(6000.0, bank(*self.YEAR), b(*[l for l in self.YEAR if l[0][:7] == "2026-05"]))
        self.once(1000.0, bank(PAID), b(PAID, ("2026-06-25", B, 500.0), EDF))

    def test_two_exports_that_overlap(self):
        self.once(6000.0, bank(*[l for l in self.YEAR if l[0] < "2026-07-15"]), b(*[l for l in self.YEAR if l[0] > "2026-04-12"]))
        self.once(6000.0, bank(*[l for l in self.YEAR if l[0] < "2026-07-11"]), b(*[l for l in self.YEAR if l[0] > "2026-07-04"]))

    def test_a_pdf_and_a_csv_worded_differently(self):
        names = {"VIR": "Agence Lumen", "PRL": "Electricite", "CB ": "Supermarche", "FRA": "Tenue de compte"}
        self.once(6000.0, bank(*self.YEAR), b(*[(d, names[l[:3]], a) for d, l, a in self.YEAR], file="export.csv"))

    def test_a_pdf_with_two_lines_misread(self):
        read = [l for l in self.YEAR if l[:2] != ("2026-03-05", "PRLV EDF")] + [("2026-08-17", "CB COURSES", -450.0)]
        self.once(6000.0, bank(*self.YEAR), b(*[l for l in read if l != ("2026-08-17", "CB COURSES", -45.0)]))

    def test_a_short_month_with_one_amount_misread(self):
        self.once(500.0, bank(("2026-05-02", "PRLV EDF", -70.0), PAID, ("2026-05-25", "CB COURSES", -45.0)), b(("2026-05-02", "PRLV EDF", -10.0), PAID, ("2026-05-25", "CB COURSES", -45.0)))

    def test_an_export_of_the_credits_only(self):
        credits = [l for l in self.YEAR if l[2] > 0]
        self.once(6000.0, bank(*self.YEAR), b(*credits, file="credits.csv"))
        self.once(6000.0, bank(*[l for l in self.YEAR if l[0][:7] == "2026-05"]), b(*credits, file="credits.csv"))

    def test_monthly_statements_that_touch(self):
        self.once(1300.0, bank(("2026-05-02", "VIR PME ATLAS", 800.0), PAID), b(PAID, EDF))
        self.no_question(self.both_ways(1000.0, bank(("2026-05-02", "PRLV EDF", -70.0), PAID), b(("2026-05-23", B, 500.0), EDF)))

    def test_a_register_with_cash_beside_the_statement(self):
        book = bank(("2026-02-20", "Agence Lumen", 1500.0), ("2026-04-02", "Mme Aubin, espèces", 60.0), ("2026-05-22", "Studio Pavot", 900.0), file="livre.csv")
        self.once(2460.0, book, b(("2026-02-20", "VIR AGENCE LUMEN", 1500.0), ("2026-05-22", "VIR STUDIO PAVOT", 900.0), ("2026-03-05", "VIR SALAIRE PME ATLAS", 1200.0), *FEES))

    def test_a_register_that_says_how_each_client_paid(self):
        book = bank(("2026-02-20", "Agence Lumen, virement", 1500.0), ("2026-04-02", "Mme Aubin, espèces", 60.0), ("2026-05-22", "Chèque Studio Pavot", 900.0), file="livre.csv")
        self.once(2460.0, book, b(("2026-02-20", "VIR AGENCE LUMEN", 1500.0), ("2026-03-05", "VIR SALAIRE PME ATLAS", 1200.0), ("2026-05-22", "REMISE CHEQUE STUDIO PAVOT", 900.0), EDF))

    def test_the_same_invoice_paid_in_both_files(self):
        """Nobody pays one invoice twice in full: a card detailed in one export and summed in the other changes nothing."""
        res = self.both_ways(1000.0, F1, bank(P1, ("2026-03-02", "PRLV EDF", -70.0), ("2026-03-03", "CB COURSES", -40.0), ("2026-03-12", "CB SNCF", -30.0)), b(P1, ("2026-03-02", "PRLV EDF", -70.0), ("2026-03-27", "RELEVE CARTE", -70.0)))
        self.no_question(res)

    def test_a_month_and_the_year_by_value_date(self):
        later = [("2026-03-23", P1[1], 1000.0), ("2026-03-29", FEES[0][1], -3.0)]
        self.both_ways(1000.0, F1, bank(P1, ("2026-03-28", FEES[0][1], -3.0)), b(*later))

    def test_value_dates_one_day_later(self):
        for days, cut in ((1, 300), (2, 300), (3, 300), (1, 18)):
            later = [(d[:8] + f"{int(d[8:]) + days:02d}", l[:cut], a) for d, l, a in self.YEAR]
            self.once(6000.0, bank(*self.YEAR), b(*later, file="export.csv"))

    def test_value_dates_of_a_price_paid_in_two_days_running(self):
        year = [*self.YEAR, ("2026-05-20", B, 250.0), ("2026-05-21", B, 250.0)]
        later = [(d[:8] + f"{int(d[8:]) + 1:02d}", l, a) for d, l, a in year]
        self.once(6500.0, bank(*year), b(*later, file="export.csv"))

    def test_two_lines_by_value_date_prove_nothing(self):
        self.asked(self.both_ways(500.0, bank(PAID, ("2026-05-25", "CB COURSES", -45.0), *FEES), b(("2026-05-23", B, 500.0), ("2026-05-26", "CB COURSES", -45.0))), "deux relevés", "500,00 €", "à vérifier")

    def test_a_label_cut_by_one_of_the_exports(self):
        gift = ("2026-04-10", "VIR SEPA MME ODILE PRIGENT CADEAU ANNIVERSAIRE", 900.0)
        for cut in (32, 28):
            self.once(6000.0, bank(gift, *self.YEAR), b(*[(d, l[:cut], a) for d, l, a in (gift, *self.YEAR)], file="export.csv"))


class PayoutsOfPlatforms(Accounts):
    """A payout is money of clients, unless the money left the platform's own export of the sales."""
    OUT = ("2026-05-02", "VIR VERS COMPTE PERSO", -1000.0)
    IN = ("2026-05-04", "VIR STRIPE PAYMENTS", 1000.0)

    def test_the_same_amount_that_left_a_bank_account_proves_nothing(self):
        first = inv("F-1", "2026-03-20", L, 2000.0)
        for label in ("VIR VERS COMPTE PERSO", "Vers compte perso", "VIREMENT EMIS CLARA EXEMPLAIRE", "VIR INTERNE", "VIREMENT VERS LIVRET A"):
            for payout in ("VIR STRIPE PAYMENTS", "VIR SEPA PAYPAL EUROPE", "SUMUP PAYOUT", "VIR MALT TRANSFERT"):
                res = self.both_ways(3000.0, first, bank(("2026-03-22", "VIR AGENCE LUMEN F-1", 2000.0), ("2026-05-02", label, -1000.0), *FEES), b(("2026-05-04", payout, 1000.0), EDF))
                self.asked(res, "plateforme", "1 000,00 €", "à vérifier")
                self.assertFalse([f for f in res.info + res.excluded if "entre vos comptes" in f], res.info)

    def test_a_payout_that_pays_its_invoice(self):
        self.no_question(self.both_ways(2015.0, F1, inv("F-2", "2026-05-01", "Startup Kiwi", 1015.0), bank(P1, self.OUT, *FEES), b(("2026-05-04", "VIR STRIPE F-2", 1000.0), EDF)))

    def test_the_platform_s_own_export(self):
        sales = [("2026-05-02", "Client Un", 400.0), ("2026-05-08", "Client Deux", 600.0)]
        fee = ("2026-05-08", "Commission", -30.0)
        for file, more, out in (("stripe.csv", (), ""), ("export.csv", (), "STRIPE PAYOUT"), ("export.csv", (fee,), "Virement vers votre compte bancaire"), ("Ventes Stripe mai.csv", (fee,), "Virement")):
            res = self.both_ways(1000.0, bank(*sales, *more, ("2026-05-11", out, -970.0), file=file), b(("2026-05-13", "VIR STRIPE PAYMENTS", 970.0), *FEES))
            self.assertTrue([f for f in res.info if "entre vos comptes" in f and "970,00 €" in f], res.info)
            self.no_question(res)

    def test_a_payout_whose_label_says_little(self):
        for out in ("Virement bancaire", "Retrait", "Payout"):
            sales = [("2026-05-01", "Client Un", 300.0), ("2026-05-02", "Client Deux", 300.0), ("2026-05-03", out, -590.0)]
            self.no_question(self.both_ways(1600.0, F1, bank(P1, *FEES, ("2026-05-05", "VIR PAYPAL EUROPE", 590.0)), b(*sales, ("2026-05-02", "Commission PayPal", -10.0), file="paypal.csv")))
            self.asked(self.both_ways(2190.0, F1, bank(P1, *FEES, ("2026-05-05", "VIR PAYPAL EUROPE", 590.0)), b(*sales, file="mai.csv")), "« mai.csv »", "comptés deux fois")
        res = self.both_ways(1590.0, F1, bank(P1, *FEES, ("2026-05-05", "VIR PAYPAL EUROPE", 590.0)), b(("2026-05-03", "RETRAIT DAB LYON", -590.0), EDF))
        self.assertFalse([f for f in res.flags if "deux fois" in f], res.flags)

    def test_card_payments_in_an_export_do_not_make_it_a_bank(self):
        sales = bank(("2026-05-02", "Client Un, CB", 400.0), ("2026-05-08", "Client Deux, carte 1234", 600.0), ("2026-05-08", "Commission", -17.5), ("2026-05-11", "Versement", -982.5), file="ventes.csv")
        self.no_question(self.both_ways(1000.0, sales, b(("2026-05-13", "VIR SUMUP PAYMENTS", 982.5), *FEES)))

    def test_an_export_without_a_name_is_known_by_its_payouts(self):
        sales = bank(*every("Commande {m}", 400.0, 5), *every("Virement", -390.0, 9), file="export.csv")
        self.no_question(self.both_ways(4800.0, sales, b(*every("VIR STRIPE PAYMENTS", 390.0, 11), *FEES)))

    def test_a_file_that_could_be_the_export_is_asked_about_once(self):
        res = self.both_ways(1970.0, bank(("2026-05-02", "Client Un", 400.0), ("2026-05-08", "Client Deux", 600.0), ("2026-05-11", "Virement", -970.0), file="mai.csv"), b(("2026-05-13", "VIR STRIPE PAYMENTS", 970.0), *FEES))
        self.asked(res, "« mai.csv »", "970,00 €", "comptés deux fois", "à vérifier")
        self.assertFalse([f for f in res.flags if "la même somme est sortie" in f], res.flags)

    def test_the_export_of_another_platform_proves_nothing(self):
        paypal = bank(("2026-05-02", "Client Un", 1000.0), ("2026-05-02", "Commission", -30.0), ("2026-05-11", "PAYPAL PAYOUT", -970.0), file="paypal.csv")
        res = self.both_ways(1970.0, paypal, b(("2026-05-13", "VIR STRIPE PAYMENTS", 970.0), *FEES))
        self.asked(res, "Stripe", "970,00 €", "à vérifier")

    def test_a_transfer_between_two_accounts_of_the_user(self):
        for out, back in (("VIR VERS COMPTE PERSO", "VIREMENT DEPUIS COMPTE PRO"), ("VIR SEPA MME C EXEMPLAIRE", "VIREMENT DEPUIS COMPTE PRO"), ("VIR CLARA EXEMPLAIRE", "VIR CLARA EXEMPLAIRE"), ("VIREMENT", "VIR INTERNE")):
            res = self.both_ways(1000.0, F1, bank(P1, ("2026-05-02", out, -800.0), *FEES), b(("2026-05-04", back, 800.0), EDF))
            self.no_question(res)
            self.assertTrue([f for f in res.info if "entre vos comptes" in f and "800,00 €" in f], res.info)

    def test_a_transfer_and_a_payout_of_the_same_amount(self):
        res = self.both_ways(2000.0, F1, bank(P1, self.OUT, *FEES), b(("2026-05-03", "VIREMENT DEPUIS COMPTE PRO", 1000.0), self.IN, EDF))
        self.assertTrue([f for f in res.excluded if "DEPUIS COMPTE PRO" in f], res.excluded)


class MoneyThatChangedAccounts(Accounts):
    """The user's own money seen in both of their accounts, and what only looks like it."""

    def test_income_sent_on_the_same_day_is_still_income(self):
        for label, n in itertools.product(("REMISE CHEQUE", B, "VIR SEPA RECU"), (1, 2, 3)):
            days = [(f"2026-{m:02d}-05", 300.0 + m) for m in range(2, 2 + n)]
            account = bank(P1, *[l for day, a in days for l in ((day, label, a), (day, "VIR VERS LIVRET A", -a))])
            with self.subTest(label, n=n):
                res = self.both_ways(1000.0 + sum(a for _, a in days), F1, account, b(*[(day, "VIR CLARA EXEMPLAIRE", a) for day, a in days], file="livret.pdf"))
                self.no_question(res)
        account = bank(P1, ("2026-02-05", B, 302.0), ("2026-02-05", "VIR VERS COMPTE PERSO", -302.0))
        self.no_question(self.both_ways(1302.0, F1, account, b(("2026-02-05", "VIR DEPUIS COMPTE PRO", 302.0), ("2026-12-31", "INTERETS 2026", 31.2))))
        same = [("2026-02-05", "VIR SEPA RECU", 302.0), ("2026-02-05", "VIR VERS LIVRET A", -302.0), P1]      # one account, two exports
        self.both_ways(1000.0, F1, bank(*same), b(("2026-02-05", "VIR CLARA EXEMPLAIRE", 302.0), *same[1:]))

    def test_savings_that_the_debit_names_are_not_asked_about(self):
        out = ("VIR VERS LIVRET A", "VIR VERS COMPTE PERSO")
        for (label, other), came in itertools.product(zip(out, (("2026-12-31", "INTERETS 2026", 31.2), EDF)), ("VERSEMENT", "VIREMENT RECU")):
            self.no_question(self.both_ways(1000.0, F1, bank(P1, ("2026-05-28", label, -200.0), *FEES), b(("2026-05-29", came, 200.0), other)))
        # a file with direct debits is not the savings account that the debit names: perhaps a client
        self.asked(self.both_ways(1000.0, F1, bank(P1, ("2026-05-28", out[0], -200.0), *FEES), b(("2026-05-29", "VIREMENT RECU", 200.0), EDF)), "Si un client l'a payé, 200,00 €")
        # an invoice of this amount, or a week between the two: perhaps a client
        self.asked(self.both_ways(1000.0, F1, inv("F-2", "2026-04-01", "Studio Pavot", 200.0), bank(P1, ("2026-05-28", out[0], -200.0), *FEES), b(("2026-05-29", "VERSEMENT", 200.0), EDF)), "Si un client l'a payé, 200,00 €")
        res = self.both_ways(1000.0, F1, bank(P1, *[(f"2026-0{m}-10", out[0], -200.0) for m in (4, 5)], *FEES), b(*[(f"2026-0{m}-15", "VERSEMENT", 200.0) for m in (4, 5)], EDF))
        self.asked(res, "Si un client les a payés, 400,00 €")

    def test_the_same_savings_in_monthly_statements(self):
        res = self.both_ways(1000.0, F1, bank(P1, ("2026-03-28", "VIR VERS LIVRET A", -200.0), file="compte-03.pdf"), bank(("2026-04-12", "CB CARREFOUR", -20.0), ("2026-04-26", "VIR VERS LIVRET A", -300.0), file="compte-04.pdf"),
                             b(("2026-03-29", "VERSEMENT", 200.0), file="livret-03.pdf"), b(("2026-04-27", "VERSEMENT", 300.0), file="livret-04.pdf"))
        self.assertFalse([f for f in res.flags if "VERSEMENT" in f], res.flags)
        self.both_ways(1200.0, F1, bank(P1, ("2026-03-30", "VIR VERS LIVRET A", -200.0)), b(("2026-04-02", "VIREMENT RECU", 200.0), ("2026-04-22", "PRLV EDF", -70.0)))      # two months of one account

    def test_the_holder_was_not_read(self):
        who = Issuer("")
        one = bank(("2026-02-10", "VIR SEPA AGENCE LUMEN F-1", 500.0), ("2026-04-15", "VIR SEPA EMIS CLARA EXEMPLAIRE", -5936.0), *FEES, iss=who)
        for label in ("VIR SEPA CLARA EXEMPLAIRE", "VIR SEPA RECU /DE EXEMPLAIRE CLARA /MOTIF VIREMENT"):
            self.asked(self.both_ways(6436.0, one, bank(("2026-04-16", label, 5936.0), EDF, file="b.pdf", iss=who)), "5 936,00 €", "sortie d'un autre relevé", "à vérifier")
        for label in ("VIR SEPA CLARA PAVOT", "VIR SEPA EXEMPLAIRE CONSEIL"):
            self.no_question(self.both_ways(6436.0, one, bank(("2026-04-16", label, 5936.0), EDF, file="b.pdf", iss=who)))

    def test_money_sent_to_a_platform_and_back(self):
        """What the user sends to PayPal is theirs in the export of PayPal; the same amount from nobody in another account may be a client."""
        one = lambda label: bank(P1, ("2026-05-03", label, -60.0), *FEES)
        for label in ("PRLV PAYPAL EUROPE", "CB PAYPAL ACHAT"):
            for came in ("Paiement recu", "VERSEMENT ESPECES", "REMISE CB"):
                self.both_ways(1060.0, F1, one(label), b(("2026-05-03", came, 60.0), ("2026-05-09", "Paiement Fnac", -60.0), file="paypal.csv"))
            res = self.both_ways(1000.0, F1, one(label), b(("2026-05-03", "Dépôt de fonds", 60.0), ("2026-05-03", "Paiement Fnac", -60.0), file="paypal.csv"))
            self.assertFalse([f for f in res.flags if "60,00" in f], res.flags)

    def test_a_sumup_account_with_a_card_keeps_the_sales(self):
        sales = b(*every("Vente CB {m}", 400.0, 5), *every("Frais SumUp", -7.0, 5), ("2026-05-08", "CB CARREFOUR", -20.0), *every("Virement", -393.0, 9), file="compte.csv")
        res = self.both_ways(4800.0, sales, bank(*every("VIR SUMUP PAYMENTS", 393.0, 11), *FEES))
        self.assertTrue([f for f in res.info if "entre vos comptes" in f], res.info)

    def test_the_bank_pays_a_purchase_made_with_paypal(self):
        one = bank(P1, ("2026-05-03", "PRLV PAYPAL EUROPE", -60.0), *FEES)
        res = self.both_ways(1000.0, F1, one, b(("2026-05-03", "Virement bancaire", 60.0), ("2026-05-03", "Paiement Fnac", -60.0), file="paypal.csv"))
        self.no_question(res)
        self.assertFalse([f for f in res.flags if "60,00" in f], res.flags)
        self.both_ways(1060.0, F1, one, b(("2026-05-03", "Paiement de Mme Aubin", 60.0), ("2026-05-09", "Paiement Fnac", -60.0), file="paypal.csv"))
        self.both_ways(1060.0, F1, one, b(("2026-05-03", "VIR SEPA MME AUBIN", 60.0), EDF))


class ExportsAndExcerpts(Accounts):
    def test_an_export_cut_into_months_is_the_same_export(self):
        sales = lambda m, fee: [(f"2026-0{m}-05", f"Commande {m}", 100.0 * m), *([(f"2026-0{m}-05", "Frais PayPal", -2.0 * m)] if fee else []), (f"2026-0{m}-26", "Virement vers compte bancaire" if fee else "Payout", -98.0 * m)]
        for months, fee, service in (((1, 2, 3), True, "PAYPAL EUROPE"), ((1, 2), False, "STRIPE TECHNOLOGY"), ((1,), True, "PAYPAL EUROPE")):
            paid = bank(*[(f"2026-0{m}-27", f"VIR SEPA {service}", 98.0 * m) for m in months], *FEES)
            self.no_question(self.both_ways(100.0 * sum(months), paid, *[b(*sales(m, fee), file=f"ventes-{m}.csv") for m in months]))
        # one month, no fee, no name: still a question
        self.asked(self.both_ways(198.0, bank(("2026-01-27", "VIR SEPA STRIPE TECHNOLOGY", 98.0), *FEES), b(*sales(1, False), file="ventes-1.csv")), "comptés deux fois")

    def test_an_excerpt_says_nothing_about_another_account(self):
        """The first quarter given again beside the year: the payment of 11 March on the other account is not a copy of the one of the 13th."""
        pro = [("2026-01-05", "PRLV LOYER", -500.0), ("2026-02-01", "VIR PME ATLAS", 80.0), ("2026-03-13", "VIR INST AGENCE LUMEN", 60.0), ("2026-07-12", "VIR MME LEA AUBIN", 60.0)]
        perso = bank(("2026-02-05", "PRLV SFR", -20.0), ("2026-03-11", "VIR INST AGENCE LUMEN", 60.0), ("2026-12-05", "FRAIS", -7.0), file="perso.pdf")
        self.both_ways(260.0, bank(*pro), perso)
        for part in (pro[:3], pro[1:3], pro[2:]):
            with self.subTest(part):
                res = self.both_ways(260.0, bank(*pro), perso, bank(*part, file="a-extrait.pdf"))
                self.assertFalse([f for f in res.flags if "compté une fois" in f], res.flags)
        self.both_ways(260.0, bank(*pro), perso, bank(*pro[:3], file="a-extrait.pdf"), bank(*pro[:3], file="a-extrait-2.pdf"))
        self.both_ways(200.0, bank(*pro), bank(*pro[:3], file="a-extrait.pdf"))

    def test_two_other_clients_with_the_same_price_do_not_make_one_account(self):
        one = bank(("2026-02-02", B, 500.0), ("2026-02-10", "VIR AGENCE LUMEN", 500.0), ("2026-02-15", "CB COURSES", -13.0))
        for day, amount, words in (("2026-02-03", 2000.0, (TWICE,)), ("2026-02-08", 2000.0, (TWICE,)), ("2026-01-31", 1500.0, (ONCE, "deux comptes"))):
            self.asked(self.both_ways(amount, one, b((day, "VIR STARTUP KIWI", 500.0), ("2026-02-10", "VIR AGENCE LUMEN", 500.0), ("2026-02-16", "CB SNCF", -23.0))), *words, "AGENCE LUMEN", "à vérifier")

    def test_one_day_apart_at_the_edge_of_an_excerpt(self):
        """The year by operation date, the month by value date: one payment, and the question names it."""
        year = bank(("2026-01-05", "CB COURSES", -20.0), ("2026-04-25", B, 300.0), ("2026-04-28", "FRAIS", -3.0), ("2026-09-05", "CB COURSES", -21.0))
        res = self.both_ways(300.0, inv("F-1", "2026-04-02", "Studio Pavot", 300.0), year, b(("2026-04-26", B, 300.0), ("2026-04-29", "FRAIS", -3.0)))
        self.asked(res, "compté une fois", f"« {B} »", "300,00 €")
        self.no_question(self.both_ways(600.0, bank(("2026-04-05", "PRLV EDF", -70.0), ("2026-04-30", B, 300.0)), b(("2026-05-01", B, 300.0), ("2026-05-22", "PRLV EDF", -70.0))))      # April and May


class ManyMovements(Accounts):
    def test_two_large_accounts_are_quick(self):
        days = [f"2026-{m:02d}-{d:02d}" for m in range(1, 13) for d in range(1, 26)]
        one, two = ([(days[k % 300], f"{name} {k}", -float(k % 97 + 1)) for k in range(3000)] for name in ("CB COURSES", "PRLV DIVERS"))
        start = time.process_time()
        rules.compute([bank(PAID, *one), b(PAID, *two)], 2026, vl=False)
        self.assertLess(time.process_time() - start, 3)


if __name__ == "__main__":
    unittest.main()
