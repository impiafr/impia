"""Which money counts: every transfer once, on the right invoice, and a sentence for what the documents cannot settle.
Seam: rules.compute. The boxes were worked out on paper first. Names, numbers and amounts are fictitious."""
import copy
import itertools
import time
import unittest
from pipeline import rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap

ME = Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "")
SHOP = Issuer("Hugo FICTIF", "Vente de bijoux en ligne (BIC ventes)", "")
MIXED = Issuer("Tom MODELE", "Réparateur vélos : vente pièces + main-d'œuvre", "")
EVERY_DOSSIER = ("Case 5HY", "Aucun document URSSAF", "Versement libératoire")      # said whatever the money looks like


def inv(number, date, client, ht, vat=0.0, ttc=None, credit=False, lines=None, iss=ME, cat="BNC", **kw):
    lines = [InvoiceLine("Prestation", ht, cat)] if lines is None else [InvoiceLine(label, amount, cat) for label, amount in lines]
    ttc = round(ht * (1 + vat / 100), 2) if ttc is None else ttc
    return Document(f"{number}.pdf", "credit_note" if credit else "invoice", iss, invoice=Invoice(number, date, client, lines, ht, vat, ttc, credit), **kw)


def bank(*lines, file="releve.pdf", iss=Issuer(), year=2026, kind="bank_statement"):
    return Document(file, kind, iss, bank=BankStatement(year, [BankLine(*l) for l in lines]))


def urssaf(*quarters, iss=ME):
    return Document("urssaf.pdf", "urssaf_recap", iss, urssaf=UrssafRecap(2026, False, [UrssafQuarter(q, "BNC", a) for q, a in quarters]))


def monthly(ht=1000.0, vat=0.0, months=range(1, 13), day=3):
    return [inv(f"2026-{m:03d}", f"2026-{m:02d}-{day:02d}", "Agence Lumen", ht, vat) for m in months]


def year_of(label, amount, months=range(1, 13), day=20):
    return [(f"2026-{m:02d}-{day:02d}", label.format(m=m), amount) for m in months]


FEES = [("2026-01-02", "FRAIS TENUE DE COMPTE", -3.0), ("2026-12-28", "FRAIS TENUE DE COMPTE", -3.0)]      # a statement of the whole year


class Money(unittest.TestCase):
    def counts(self, amount, *docs, box="5HQ", year=2026, **kw):
        """The box holds `amount`, or no box at all for 0. Returns the result, for what the sentences say."""
        res = rules.compute(list(docs), year, vl=False, **kw)
        self.assertEqual({k: round(v, 2) for k, v in res.boxes.items()}, {box: amount} if amount else {}, res.flags + res.excluded)
        return res

    def told(self, res, *words):
        """Exactly one point to check carries all these words."""
        hits = [f for f in res.flags if all(w in f for w in words)]
        self.assertEqual(len(hits), 1, f"{words} in {res.flags}")
        return hits[0]

    def done(self, res, *words):
        """Said among what was done, and not among what is left to check."""
        self.assertTrue([f for f in res.info if all(w in f for w in words)], f"{words} in {res.info}")
        self.assertFalse([f for f in res.flags if all(w in f for w in words)], res.flags)

    def quiet(self, res):
        """An ordinary dossier: nothing about the money to check."""
        self.assertEqual([f for f in res.flags if not f.startswith(EVERY_DOSSIER)], [])


class OneTransferPaysOneInvoice(Money):
    """Two invoices of the same amount to the same client: a transfer naming one of them never pays the other."""

    def test_a_retainer_with_one_month_unpaid(self):
        paid = [l for l in year_of("VIR SEPA AGENCE LUMEN FACTURE 2026-{m:03d}", 1000.0) if l[0][5:7] != "03"]
        res = self.counts(11000.0, *monthly(), bank(*paid))
        self.told(res, "1 facture de 2026", "1 000,00 €", "non comptée", "2026-003")

    def test_last_year_s_invoice_in_the_pile_takes_nothing(self):
        paid = year_of("VIR SEPA AGENCE LUMEN FACTURE 2026-{m:03d}", 1000.0)
        res = self.counts(12000.0, inv("2025-012", "2025-12-03", "Agence Lumen", 1000.0), *monthly(), bank(*paid))
        self.assertTrue([e for e in res.excluded if e.startswith("2025-012")], "listed, but not an alarm: it was paid in 2025")
        self.quiet(res)

    def test_the_order_of_the_files_changes_nothing(self):
        docs = [inv("F-1", "2026-01-05", "Agence Lumen", 850.0), inv("F-2", "2026-02-05", "Agence Lumen", 850.0), inv("F-3", "2026-03-05", "Agence Lumen", 850.0),
                bank(("2026-01-20", "VIR AGENCE LUMEN F-1", 850.0), ("2026-03-20", "VIR AGENCE LUMEN F-3", 850.0))]
        for some_order in itertools.permutations(docs):
            self.counts(1700.0, *some_order)

    def test_two_retainers_and_one_number(self):
        self.counts(1800.0, inv("F-1", "2026-02-05", "Agence Lumen", 900.0), inv("F-2", "2026-03-05", "Agence Lumen", 900.0),
                    bank(("2026-02-20", "VIR AGENCE LUMEN F-2", 900.0), ("2026-03-20", "VIR AGENCE LUMEN", 900.0)))

    def test_a_number_copied_on_every_transfer(self):
        paid = bank(*[(f"2026-0{m}-20", "VIR AGENCE LUMEN F-1", 900.0) for m in (1, 2, 3)], *FEES)
        self.quiet(self.counts(2700.0, *[inv(f"F-{m}", f"2026-0{m}-05", "Agence Lumen", 900.0) for m in (3, 2, 1)], paid))

    def test_an_invoice_cancelled_by_a_credit_note_and_made_again(self):
        res = self.counts(1000.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), inv("AV-1", "2026-03-06", "Studio Nord", 1000.0, credit=True),
                          inv("F-2", "2026-03-06", "Studio Nord", 1000.0), bank(("2026-03-20", "VIR STUDIO NORD F-2", 1000.0), *FEES))
        self.quiet(res)

    def test_a_name_cut_by_the_bank_beside_a_word_of_doubt(self):
        """The amount of the invoice, to the cent, and the name less its last letters, or the last name of the client."""
        for client, label in (("Comite des fetes de Royer", "COMITE DES FETES DE ROYE INDEMNITE ATELIER"), ("Mme Lea Aubin", "VIR M HUGO AUBIN ANNIVERSAIRE"), ("Mme Lea Aubin", "VIR MME AUBIN GATEAU ANNIVERSAIRE")):
            with self.subTest(label):
                res = self.counts(810.0, inv("17", "2026-07-28", client, 810.0), bank(("2026-08-27", label, 810.0), *FEES, iss=ME))
                self.told(res, "17", f"« {label} »", "à confirmer")
                self.counts(0, inv("17", "2026-07-28", client, 810.0), bank(("2026-08-27", label, 800.0), *FEES, iss=ME))
                self.counts(0, inv("17", "2026-09-28", client, 810.0), bank(("2026-08-27", label, 810.0), *FEES, iss=ME))
        for client, label in (("Comite des fetes de Royer", "COMITE DES FETES DE LAVAL INDEMNITE ATELIER"), ("Mme Lea Aubin", "VIR AUBIN IMMOBILIER INDEMNITE"), ("Mme Odette Exemplaire", "VIR M LUC EXEMPLAIRE CADEAU")):
            with self.subTest(label):
                self.counts(0, inv("17", "2026-07-28", client, 810.0), bank(("2026-08-27", label, 810.0), *FEES, iss=ME))

    def test_a_word_of_doubt_is_said_even_when_the_invoice_has_the_same_word(self):
        cake = inv("F-1", "2026-03-01", "Mme Lea Aubin", 180.0)
        cake.invoice.lines[0].label = "Gâteau d'anniversaire"
        res = self.counts(180.0, cake, bank(("2026-03-20", "VIR M HUGO AUBIN GATEAU ANNIVERSAIRE", 180.0), *FEES))
        self.told(res, "F-1", "GATEAU", "à confirmer")

    def test_an_older_invoice_is_left_to_the_credit_that_nothing_else_explains(self):
        """Three invoices of 300 €, three credits: the named transfer pays the invoice of the day before, not the one of January."""
        due = [inv("4", "2026-01-05", "M. Hugo Quentin", 300.0), inv("15", "2026-04-14", "M. Hugo Quentin", 300.0), inv("37", "2026-09-07", "Mme Yann Quentin", 300.0)]
        paid = [("2026-01-13", "VIR SEPA URSSAF CESU PLUS", 300.0), ("2026-04-15", "VIR INST DE M HUGO QUENTIN REGLEMENT", 300.0), ("2026-09-13", "VIR INST DE MME YANN QUENTIN FACT N 37", 300.0)]
        for some_order in itertools.permutations(due):
            res = self.counts(900.0, *some_order, bank(*paid, *FEES, iss=ME))
            self.told(res, "4 et « VIR SEPA URSSAF CESU PLUS »", "à confirmer")
            self.assertEqual(sorted(r.source for r in res.receipts), ["facture 15 · virement 2026-04-15", "facture 37 · virement 2026-09-13", "facture 4 · virement 2026-01-13"])
        self.counts(300.0, *due[:2], bank(paid[1], *FEES, iss=ME))                     # one payment is one payment
        self.told(self.counts(300.0, *due[:2], bank(("2026-01-02", *paid[0][1:]), paid[1], *FEES, iss=ME)), "URSSAF CESU PLUS", "non compté")      # older than every invoice

    def test_three_invoices_shift_by_one(self):
        due = [inv(f"F-{m}", f"2026-0{m}-05", "M. Hugo Quentin", 300.0) for m in (1, 2, 3)]
        paid = [("2026-01-15", "VIR SEPA URSSAF CESU PLUS", 300.0), ("2026-02-10", "VIR M HUGO QUENTIN", 300.0), ("2026-03-10", "VIR M HUGO QUENTIN", 300.0)]
        res = self.counts(900.0, *due, bank(*paid, *FEES, iss=ME))
        self.assertEqual(sorted(r.source for r in res.receipts), [f"facture F-{m} · virement {d}" for m, (d, *_) in enumerate(paid, 1)])

    def test_a_client_who_pays_a_month_late_keeps_the_order_of_the_invoices(self):
        """Nothing is left unexplained: the oldest invoice is paid first, and the last one is still owed."""
        due = [inv(f"F-{m}", f"2026-0{m}-05", "Agence Lumen", 300.0) for m in (1, 2, 3, 4)]
        res = self.counts(900.0, *due, bank(*[(f"2026-0{m}-10", "VIR AGENCE LUMEN", 300.0) for m in (2, 3, 4)], *FEES, iss=ME))
        self.told(res, "sans encaissement trouvé", "F-4")

    def test_a_present_does_not_move_the_payment_of_a_client(self):
        due = [inv("F-1", "2026-01-05", "M. Hugo Quentin", 300.0), inv("F-2", "2026-04-14", "M. Hugo Quentin", 300.0)]
        self.counts(300.0, *due, bank(("2026-01-13", "VIR MME ODETTE CARMIN CADEAU", 300.0), ("2026-04-15", "VIR M HUGO QUENTIN", 300.0), *FEES, iss=ME))

    def test_a_payout_older_than_the_invoice_left_open(self):
        due = [inv("32", "2026-03-04", "ABC", 3100.0), inv("FA-22", "2026-04-04", "ABC", 3100.0), inv("FA-23", "2026-04-06", "SARL Boulangerie Vasseur", 3100.0)]
        paid = [("2026-04-02", "PayPal Europe", 3009.75), ("2026-04-08", "ABC", 3100.0), ("2026-04-10", "SARL BOULANGERIE VASSEUR", 3100.0)]
        for some_order in itertools.permutations(due):
            self.told(self.counts(9300.0, *some_order, bank(*paid, *FEES, iss=ME)), "32", "90,25 €", "à confirmer")
        self.counts(6109.75, *due[:2], bank(("2026-03-02", *paid[0][1:]), paid[1], *FEES, iss=ME))                 # older than every invoice
        self.counts(9119.5, *due[:2], bank(("2026-03-28", *paid[0][1:]), *paid[:2], *FEES, iss=ME))       # two payouts for one invoice: nothing tells which

    def test_a_trade_word_is_not_a_client(self):
        docs = [inv("F-1", "2026-03-05", "Agence Lumen", 500.0, iss=MIXED, cat="BIC_SERVICES"), inv("F-2", "2026-03-05", "Agence Nord", 500.0, iss=MIXED, cat="BIC_VENTES"),
                bank(("2026-03-20", "VIR SEPA AGENCE NORD", 500.0))]
        for some_order in itertools.permutations(docs):
            res = self.counts(500.0, *some_order, box="5KO")
            self.assertIn("F-1", self.told(res, "non comptée"))

    def test_one_transfer_for_invoices_that_it_does_not_all_name(self):
        docs = [inv("7", "2026-05-03", "Studio Nord", 2400.0), inv("8", "2026-05-09", "Studio Nord", 400.0), inv("9", "2026-05-10", "Agence Lumen", 400.0)]
        for label in ("VIR STUDIO NORD", "VIR STUDIO NORD REF 7 8", "VIR STUDIO NORD FACTURES 7 ET 8"):
            res = self.counts(3200.0, *docs, bank(("2026-05-27", label, 2800.0), ("2026-05-28", "VIR AGENCE LUMEN", 400.0), *FEES))
            self.quiet(res)
            self.done(res, "règle 2 factures (7, 8)", "réparti par facture")
        res = self.counts(2900.0, *docs, bank(("2026-05-27", "VIR STUDIO NORD", 2500.0), ("2026-05-28", "VIR AGENCE LUMEN", 400.0), *FEES))
        self.told(res, "2 factures de 2026", "7, 8", "à vérifier")
        both = [("2026-05-27", "VIR STUDIO NORD FACTURES 7 ET 8", 2800.0), ("2026-09-03", "VIR STUDIO NORD", 2400.0)]      # the second one pays the 6, not the 7
        self.quiet(self.counts(5200.0, *docs[:2], inv("6", "2026-08-21", "Studio Nord", 2400.0), bank(*both, *FEES)))

    def test_a_grouped_transfer_is_exact_and_used_once(self):
        half = lambda n, day: inv(f"F-{n}", f"2026-{day}", "Studio Nord", 500.0)
        pair = ("2026-05-27", "VIR STUDIO NORD", 1000.0)
        self.quiet(self.counts(2000.0, half(1, "05-01"), half(2, "05-02"), half(3, "05-03"), half(4, "05-04"), bank(pair, ("2026-05-29", "VIR STUDIO NORD", 1000.0), *FEES)))
        self.told(self.counts(1000.0, half(1, "05-01"), half(2, "06-02"), bank(pair, *FEES)), "F-1, F-2", "sans encaissement trouvé")      # invoiced after the transfer
        spent = [inv("F-1", "2026-05-01", "Studio Nord", 1000.0), half(2, "05-02"), half(3, "05-03"), bank(pair, *FEES)]
        self.told(self.counts(1000.0, *spent), "F-2, F-3", "sans encaissement trouvé")
        for a, b in ((half(1, "05-01"), inv("AV-2", "2026-05-02", "Studio Nord", 500.0, credit=True)), (inv("F-1", "2026-05-01", "", 500.0), inv("F-2", "2026-05-01", "", 500.0))):
            self.told(self.counts(1000.0, a, b, bank(pair, *FEES)), "VIR STUDIO NORD", "sans facture correspondante")      # a credit note, or nobody's name, adds up to nothing

    def test_a_grouped_transfer_is_not_taken_by_a_third_invoice(self):
        self.counts(600.0, inv("2026/011", "2026-01-05", "Agence Lumen", 600.0), inv("2026/014", "2026-02-05", "Agence Lumen", 200.0),
                    inv("2026/015", "2026-02-06", "Agence Lumen", 400.0), bank(("2026-02-20", "VIR AGENCE LUMEN 2026/014 2026/015", 600.0)))

    def test_a_salary_carrying_the_invoice_number_is_not_the_payment(self):
        self.counts(400.0, inv("01/2026", "2026-01-05", "Studio Nord", 400.0),
                    bank(("2026-01-10", "VIR EMPLOYEUR FICTIF SALAIRE 01/2026", 1850.0), ("2026-01-20", "VIR STUDIO NORD FACT 01/2026", 400.0)))

    def test_a_platform_payout_naming_one_invoice_is_not_offered_to_another(self):
        res = self.counts(1000.0, inv("F-1", "2026-03-01", "Studio Nord", 1000.0), inv("F-2", "2026-03-02", "Studio Sud", 1000.0), bank(("2026-03-08", "STRIPE PAYOUT F-2", 985.0)))
        self.told(res, "F-1", "non comptée")

    def test_more_than_the_invoice_is_said(self):
        self.told(self.counts(1300.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), bank(("2026-03-20", "VIR STUDIO NORD F-1", 1300.0))), "F-1", "plus que la facture", "à vérifier")

    def test_a_deposit_and_a_balance_of_which_one_carries_the_number(self):
        invoice = inv("F-1", "2026-03-05", "Studio Nord", 1000.0)
        for first, second in (("VIR STUDIO NORD ACOMPTE", "VIR STUDIO NORD SOLDE F-1"), ("VIR STUDIO NORD F-1", "VIR STUDIO NORD"), ("VIR STUDIO NORD", "VIR STUDIO NORD")):
            res = self.counts(1000.0, invoice, bank(("2026-03-01", first, 300.0), ("2026-04-20", second, 700.0), *FEES))
            self.quiet(res)
            self.done(res, "F-1", "en plusieurs fois")
        three = bank(("2026-03-10", "VIR STUDIO NORD", 200.0), ("2026-04-10", "VIR STUDIO NORD", 300.0), ("2026-05-10", "VIR STUDIO NORD", 500.0), *FEES)
        self.quiet(self.counts(1000.0, invoice, three))
        other = bank(("2026-03-10", "VIR STUDIO NORD", 200.0), ("2026-04-10", "VIR GALERIE DU PORT", 800.0), *FEES)
        self.told(self.counts(1000.0, invoice, other), "le reste de F-1", "GALERIE DU PORT", "800,00 €", "à confirmer")

    def test_a_credit_note_deducted_from_a_payment(self):
        first, second, note = inv("F-1", "2026-03-05", "Studio Nord", 1000.0), inv("F-2", "2026-04-06", "Studio Nord", 500.0), inv("AV-1", "2026-04-05", "Studio Nord", 200.0, credit=True)
        for label in ("VIR STUDIO NORD F-2 MOINS AV-1", "VIR STUDIO NORD F-2", "VIR STUDIO NORD"):
            res = self.counts(1300.0, first, second, note, bank(("2026-03-20", "VIR STUDIO NORD F-1", 1000.0), ("2026-04-20", label, 300.0), *FEES))
            self.quiet(res)
            self.done(res, "AV-1", "F-2", "déduit")

    def test_a_refund_without_a_credit_note_is_said(self):
        res = self.counts(1000.0, inv("F-1", "2026-03-05", "Agence Lumen", 1000.0),
                          bank(("2026-03-20", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-03-25", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-04-02", "VIR SEPA AGENCE LUMEN RBT DOUBLE PAIEMENT F-1", -1000.0)))
        self.told(res, "RBT DOUBLE PAIEMENT", "1 000,00 €", "à vérifier")


class WhoALabelNames(Money):
    """The amount and a piece of a name are not enough when the label says that the money is the user's own, or when the piece belongs to another word."""

    def test_the_first_name_of_the_user_is_not_a_client(self):
        docs = [inv("F-1", "2026-03-01", "Mme Clara Bonnefoy", 300.0), inv("F-2", "2026-04-01", "Agence Lumen", 500.0)]
        for label in ("VIR INST DE MME CLARA EXEMPLAIRE", "VIR MME CLARA EXEMPLAIRE EPARGNE", "VIR SEPA CLARA EXEMPLAIRE LIVRET A", "VIR SEPA CLARA EXEMPLAIRE"):
            res = self.counts(500.0, *docs, bank(("2026-03-20", label, 300.0), ("2026-04-20", "VIR SEPA AGENCE LUMEN F-2", 500.0), *FEES))
            self.assertIn("F-1", self.told(res, "non comptée"))
        for label in ("VIR MME BONNEFOY", "VIR CLARA BONNEFOY", "VIR CLARA EXEMPLAIRE F-1"):
            self.quiet(self.counts(800.0, *docs, bank(("2026-03-20", label, 300.0), ("2026-04-20", "VIR SEPA AGENCE LUMEN F-2", 500.0), *FEES)))

    def test_a_name_inside_another_word(self):
        for client, label in (("M. Rémi Perrin", "REMISE CHEQUE 5479530"), ("M. Marc Rochet", "VIR SEPA SUPERMARCHE VALBRUNE"), ("Mme Rose Aubin", "VIR LAROSERAIE")):
            res = self.counts(300.0, inv("F-1", "2026-03-01", client, 910.0), inv("F-2", "2026-03-01", "Agence Lumen", 300.0), bank(("2026-03-20", label, 300.0), *FEES))
            (self.done if "CHEQUE" in label else self.told)(res, "1 facture rapprochée", "F-2", label)

    def test_a_label_cut_or_without_spaces_still_names_the_client(self):
        for client, label in (("Mme Sophie Bonnefoy", "VIR SEPA MME BONNEF"), ("Agence Clairlumen", "VIRAGENCECLAIRLUMEN"), ("H&M", "VIR H&M"), ("3M", "VIR 3M FRANCE")):
            self.quiet(self.counts(300.0, inv("F-1", "2026-03-01", client, 300.0), bank(("2026-03-20", label, 300.0), *FEES)))

    def test_a_number_cut_by_an_export(self):
        """32 characters a label: « FACTURE 41 » becomes « FACTURE 4 », the invoice of somebody else."""
        docs = [inv("4", "2026-02-01", "Les Petits Cadeaux", 2370.0), inv("41", "2026-03-01", "Mme Claire Vasseur", 1110.0)]
        whole = [("2026-02-25", "VIR LES PETITS CADEAUX", 2370.0), ("2026-03-21", "VIR MME CLAIRE VASSEUR FACTURE 41", 1110.0)]
        cut = [whole[0], ("2026-03-21", "VIR MME CLAIRE VASSEUR FACTURE 4", 1110.0)]
        for files in ([whole], [cut], [whole, cut], [cut, whole]):
            self.quiet(self.counts(3480.0, *docs, *[bank(*ls, *FEES, file=f"{k}.pdf") for k, ls in enumerate(files)]))

    def test_one_payment_for_a_sale_or_a_repair_of_the_same_price(self):
        docs = [inv("F-1", "2026-05-05", "Agence Lumen", 220.0, lines=[("Vélo", 220.0)], iss=MIXED, cat="BIC_VENTES"), inv("F-2", "2026-05-10", "Agence Lumen", 220.0, lines=[("Révision", 220.0)], iss=MIXED, cat="BIC_SERVICES")]
        for some in (docs, docs[::-1]):
            res = self.counts(220.0, *some, bank(("2026-05-20", "VIR SEPA AGENCE LUMEN", 220.0), *FEES), box="5KO")       # the oldest one, as a debt is paid
            self.told(res, "F-1", "F-2", "220,00 €", "5KO", "5KP", "un seul paiement", "à vérifier")
            for label, box in (("VIR SEPA AGENCE LUMEN REVISION", "5KP"), ("VIR SEPA AGENCE LUMEN VELO", "5KO")):
                res = self.counts(220.0, *some, bank(("2026-05-20", label, 220.0), *FEES), box=box)
                self.assertFalse([f for f in res.flags if "un seul paiement" in f])
        both = bank(("2026-05-20", "VIR SEPA AGENCE LUMEN", 220.0), ("2026-05-28", "VIR SEPA AGENCE LUMEN", 220.0), *FEES)
        self.assertFalse([f for f in rules.compute([*docs, both], 2026, vl=False).flags if "un seul paiement" in f])


class EveryClueCounts(Money):
    """Found by taking out the conditions of the matching one at a time: no other test noticed."""

    def test_a_credit_that_only_looks_like_the_payment_is_said(self):
        nord, later = inv("F-1", "2026-03-10", "Studio Nord", 500.0), inv("F-2", "2026-03-11", "Studio Nord", 800.0)
        for what, amount, others, line in (
                ("another client, the sum of two invoices", 1300.0, [later], ("2026-03-20", "VIR AGENCE LUMEN", 1300.0)),
                ("less a deposit that nobody paid", 680.0, [later, inv("A-1", "2026-03-01", "Studio Nord", 120.0, lines=[("Acompte", 120.0)])], ("2026-03-20", "VIR STUDIO NORD", 680.0)),
                ("a cheque cashed before the invoice", 500.0, [], ("2026-02-01", "REMISE CHEQUE 1234567", 500.0)),
                ("a payout far below the invoice", 40.0, [], ("2026-03-20", "VIR STRIPE", 40.0)),
                ("a payout older than the invoice", 490.0, [], ("2026-03-01", "VIR STRIPE", 490.0)),
                ("the amount of a payout, without a platform", 490.0, [], ("2026-03-20", "VIR DIVERS", 490.0)),
                ("a payout the size of a credit note", 195.0, [inv("AV-1", "2026-03-11", "Agence Lumen", 200.0, credit=True)], ("2026-03-20", "VIR STRIPE", 195.0))):
            with self.subTest(what):
                res = self.counts(amount, nord, *others, bank(line, *FEES))
                self.told(res, "sans facture correspondante", "Stripe" if "STRIPE" in line[1] else line[1])
                self.told(res, "de 2026 sans encaissement trouvé", "F-1")
        for what, paid, amount, other, line in (          # a part of the invoice of who pays
                ("another client, the amount of the invoice", "F-2", 500.0, inv("F-2", "2026-03-10", "Agence Lumen", 800.0), ("2026-03-20", "VIR AGENCE LUMEN", 500.0)),
                ("the credit note of another client", "F-1", 300.0, inv("AV-1", "2026-03-11", "Agence Lumen", 200.0, credit=True), ("2026-03-20", "VIR STUDIO NORD", 300.0)),
                ("the amount of a credit note", "F-1", 200.0, inv("AV-1", "2026-03-11", "Studio Nord", 200.0, credit=True), ("2026-03-20", "VIR STUDIO NORD", 200.0))):
            with self.subTest(what):
                self.told(self.counts(amount, nord, other, bank(line, *FEES)), paid, rules._eur(amount), "Si le reste", "à vérifier")

    def test_a_transfer_pays_once(self):
        paid = inv("F-1", "2026-02-01", "Studio Nord", 200.0)
        self.told(self.counts(395.0, paid, bank(("2026-02-10", "VIR STUDIO NORD F-1", 200.0), ("2026-02-20", "VIR STRIPE", 195.0), *FEES)), "Stripe", "sans facture correspondante")
        two = [inv("F-1", "2026-02-01", "Studio Nord", 1000.0), inv("F-2", "2026-02-02", "Studio Nord", 900.0)]
        res = self.counts(1300.0, *two, bank(("2026-02-10", "VIR STUDIO NORD F-1", 400.0), ("2026-02-11", "VIR STUDIO NORD F-2", 300.0), ("2026-02-20", "VIR STUDIO NORD", 600.0), *FEES))
        self.told(res, "F-2", "900,00 €", "300,00 €", "à vérifier")
        res = self.counts(200.0, paid, inv("F-2", "2026-02-01", "Agence Lumen", 195.0), bank(("2026-02-20", "VIR STRIPE", 195.0), *FEES))
        self.told(res, "F-2", "sans encaissement trouvé")

    def test_a_number_of_a_few_digits(self):
        for number, label, amount, pays in (
                ("12", "VIR FACTURE 12", 70.0, True), ("12", "VIR N°12", 70.0, True), ("12", "VIR 12", 100.0, True), ("12", "VIR 12", 70.0, False), ("12", "VIR 12/03", 70.0, False),
                ("12", "VIR FACTURE 121", 70.0, False), ("202601", "VIR 202601", 70.0, True), ("202601", "VIR 2026012", 70.0, False)):
            with self.subTest(number=number, label=label):
                res = self.counts(amount, inv(number, "2026-02-01", "Zed", 100.0), bank(("2026-02-20", label, amount), *FEES))
                self.assertEqual([f for f in res.flags if "sans encaissement trouvé" in f] == [], pays, res.flags)

    def test_a_salary_that_bears_the_number_of_an_invoice(self):
        self.told(self.counts(0, inv("01/2026", "2026-01-05", "Studio Nord", 500.0), bank(("2026-01-30", "VIR SALAIRE 01/2026", 1800.0), *FEES)), "01/2026", "sans encaissement trouvé")

    def test_only_what_just_left_another_account_is_a_transfer_to_oneself(self):
        left, came = ("2026-03-20", "VIR VERS COMPTE PERSO", -500.0), lambda day: (day, "VIR RECU", 500.0)
        self.counts(0, bank(left, *FEES), bank(came("2026-03-21"), file="perso.pdf"))
        self.counts(500.0, bank(left, came("2026-03-21"), *FEES, iss=ME))
        for day in ("2026-03-10", "2026-04-30"):
            self.counts(500.0, bank(left, *FEES, iss=ME), bank(came(day), file="perso.pdf"))

    def test_the_user_s_own_money_never_pays_an_invoice(self):
        self.told(self.counts(0, inv("F-1", "2026-02-01", "Studio Nord", 500.0), bank(("2026-02-20", "VIR EXEMPLAIRE CLARA", 500.0), *FEES)), "F-1", "sans encaissement trouvé")

    def test_two_invoices_that_share_a_number_or_have_none(self):
        paid = bank(("2026-02-10", "VIR STUDIO NORD", 500.0), ("2026-02-11", "VIR AGENCE LUMEN", 500.0), *FEES)
        self.quiet(self.counts(1000.0, *[inv("1", "2026-02-01", who, 500.0) for who in ("Studio Nord", "Agence Lumen")], paid))
        self.counts(1000.0, *[inv("", "2026-02-01", "Studio Nord", 500.0)] * 2)

    def test_two_credit_notes_paid_back_together(self):
        back = [inv(n, "2026-02-01", "Studio Nord", a, credit=True) for n, a in (("AV-1", 100.0), ("AV-2", 300.0))]
        self.counts(600.0, *back, inv("F-9", "2026-01-15", "Studio Nord", 1000.0), bank(("2026-01-20", "VIR F-9", 1000.0), ("2026-02-20", "VIR SORTANT AV-1 AV-2", -400.0), *FEES))

    def test_a_retainer_is_not_a_doubt(self):
        self.assertFalse([f for f in self.counts(12000.0, *monthly()).flags if "même montant" in f])
        paid = bank(*year_of("VIR SEPA AGENCE LUMEN FACTURE 2026-{m:03d}", 1000.0), *FEES)
        self.quiet(self.counts(12000.0, *monthly(), paid, bank(*FEES, file="vide.pdf")))          # nor is a second account without a receipt


class UnpaidAndMissingStatements(Money):
    """An invoice without a payment stays out, but never silently: a statement may be missing, or the client paid in cash."""

    def test_three_statements_for_twelve_invoices(self):
        statements = [bank((f"2026-{m:02d}-20", f"VIR SEPA RECU /DE AGENCE LUMEN /MOTIF FACTURE 2026-{m:03d}", 1000.0), file=f"{m}.pdf") for m in (1, 2, 3)]
        said = self.told(self.counts(3000.0, *monthly(), *statements), "9 factures de 2026", "9 000,00 €", "non comptées")
        self.assertIn("2026-004", said)
        self.assertIn("d'avril à décembre", said)

    def test_statements_alone(self):
        months = [bank((f"2026-{m:02d}-20", "VIR SEPA RECU /DE AGENCE LUMEN", 1000.0), file=f"{m}.pdf", iss=ME) for m in (1, 2, 3)]
        self.told(self.counts(3000.0, *months), "Aucun mouvement lu", "d'avril à décembre")
        self.told(self.counts(9000.0, *[bank(l, file=f"{l[0]}.pdf", iss=ME) for l in year_of("VIR SEPA STUDIO NORD", 1000.0) if l[0][5:7] not in ("04", "06", "07")]),
                  "Aucun mouvement lu", "en avril et de juin à juillet")

    def test_the_statement_of_another_account(self):
        res = self.counts(0, *monthly(), bank(("2026-02-03", "CB CARREFOUR 02/02", -84.2), ("2026-03-05", "PRLV EDF", -61.0), ("2026-06-01", "VIR SEPA LOYER", -700.0)))
        self.told(res, "12 factures de 2026", "12 000,00 €", "autre compte")

    def test_a_statement_of_another_year(self):
        res = self.counts(0, *monthly(months=range(1, 7)), bank(("2025-11-20", "VIR SEPA RECU /DE AGENCE LUMEN /MOTIF FACTURE 2025-011", 800.0), year=2025))
        self.told(res, "6 factures de 2026", "6 000,00 €", "de janvier à décembre")

    def test_two_invoices_paid_in_cash(self):
        docs = [inv(f"F-{i}", f"2026-0{i}-05", c, 400.0) for i, c in enumerate(["Mme Aubin", "Mme Brun", "M Clair", "Mme Duval", "M Estève"], 1)]
        statement = bank(("2026-01-12", "VIR SEPA MME AUBIN F-1", 400.0), ("2026-03-12", "VIR SEPA M CLAIR F-3", 400.0), ("2026-05-12", "VIR SEPA M ESTEVE F-5", 400.0), *FEES)
        said = self.told(self.counts(1200.0, *docs, statement), "2 factures de 2026", "800,00 €", "F-2, F-4", "espèces")
        self.assertNotIn("Aucun mouvement", said, "the statement covers the year")

    def test_an_invoice_without_a_readable_date_is_not_lost(self):
        self.told(self.counts(500.0, inv("F-1", "2026-03-05", "Studio Nord", 500.0), inv("F-2", "mi-mars", "Studio Sud", 700.0), bank(("2026-03-20", "VIR STUDIO NORD F-1", 500.0), *FEES)),
                  "F-2", "700,00 €", "non comptée")

    def test_the_list_of_what_is_left_out_does_not_speak_of_a_declaration(self):
        res = self.counts(500.0, inv("F-1", "2026-03-05", "Studio Nord", 500.0), inv("F-2", "2026-04-05", "Studio Sud", 700.0), bank(("2026-03-20", "VIR STUDIO NORD F-1", 500.0)))
        self.assertEqual([e for e in res.excluded if "F-2" in e], ["F-2 (05/04/2026) : aucun encaissement trouvé sur le relevé 2026 -> non comptée en 2026"])

    def test_a_cheque_of_the_amount_is_the_payment_and_this_is_said_once(self):
        for label, say in (("REMISE CHEQUE 0001234", self.done), ("VIR SARL LE BISTROT", self.told)):          # nobody's name, then another name than the invoice
            res = self.counts(400.0, inv("F-1", "2026-03-05", "Mme Aubin", 400.0), bank(("2026-03-20", label, 400.0), *FEES))
            say(res, "F-1", label, "d'un")
            self.assertFalse([f for f in res.flags if "non comptée" in f or "sans facture correspondante" in f], res.flags)

    def test_three_cheques_in_one_deposit(self):
        res = self.counts(950.0, inv("F-1", "2026-03-05", "Mme Aubin", 400.0), inv("F-2", "2026-03-06", "Mme Brun", 300.0), inv("F-3", "2026-03-07", "M Clair", 250.0),
                          bank(("2026-03-20", "REMISE CHEQUES 3 CHQ", 950.0), *FEES))
        self.done(res, "règle 3 factures (F-1, F-2, F-3)", "950,00 €")
        self.quiet(res)

    def test_a_credit_note_without_a_refund(self):
        for refund in ([], [("2026-04-12", "CHEQUE 0004521", -200.0)]):
            res = self.counts(1000.0, inv("F-1", "2026-03-05", "Mme Aubin", 1000.0), inv("AV-1", "2026-04-05", "Mme Aubin", 200.0, credit=True),
                              bank(("2026-03-20", "VIR MME AUBIN F-1", 1000.0), *refund, *FEES))
            self.told(res, "AV-1", "200,00 €", "remboursement", "à vérifier")
            self.assertFalse([f for f in res.flags if "facture de 2026" in f], "a credit note is not an unpaid invoice")

    def test_a_business_started_in_june(self):
        lines = [("2026-06-02", "COTISATION CARTE", -4.0), *year_of("VIR STUDIO NORD F-{m}", 480.0, range(6, 13), 15), ("2026-12-28", "COTISATION CARTE", -4.0)]
        invoices = [inv(f"F-{m}", f"2026-{m:02d}-01", "Studio Nord", 480.0) for m in range(6, 13)]
        for docs in ([bank(*lines, iss=ME)], invoices + [bank(*lines)]):
            self.told(self.counts(3360.0, *docs), "Aucun mouvement lu", "de janvier à mai", "normal si votre activité a commencé après")
        self.quiet(self.counts(3360.0, *invoices, bank(*lines), urssaf(("T2", 480.0), ("T3", 1440.0), ("T4", 1440.0))))      # URSSAF says the same amount

    def test_a_complete_year_says_nothing(self):
        paid = year_of("VIR SEPA AGENCE LUMEN FACTURE 2026-{m:03d}", 1000.0)
        self.quiet(self.counts(12000.0, *monthly(), bank(*paid)))
        self.quiet(self.counts(12000.0, *monthly(), *[bank(l, (l[0][:8] + "28", "CB SNCF", -45.0), file=f"{l[0]}.pdf") for l in paid]))
        self.quiet(self.counts(12000.0, *monthly(), bank(*paid), urssaf(*[(f"T{q}", 3000.0) for q in (1, 2, 3, 4)])))


class LabelWords(Money):
    """One word in a bank label is not enough to lose a client, nor to declare an allowance."""

    def test_unemployment_benefit_is_not_turnover(self):
        for label in ("VIR SEPA FRANCE TRAVAIL", "VIR FRANCE TRAVAIL ALLOCATION", "VIR FRANCETRAVAIL ARE", "POLE EMPLOI"):
            res = self.counts(3600.0, bank(*year_of(label, 1100.0, day=2), *year_of("VIR SEPA AGENCE LUMEN", 900.0, (2, 5, 8, 11), 15), iss=ME))
            self.assertEqual(sum(label in e for e in res.excluded), 12)
        self.counts(2000.0, inv("F-1", "2026-08-05", "Agence Lumen", 1000.0), inv("F-2", "2026-10-05", "Agence Lumen", 1000.0),
                    bank(("2026-01-31", "VIR SEPA EMPLOYEUR FICTIF SAS PAIE JANVIER", 1850.0), *year_of("VIR SEPA FRANCE TRAVAIL", 1100.0, (4, 5, 6), 2),
                         ("2026-08-20", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-10-20", "VIR AGENCE LUMEN F-2", 1000.0)))

    def test_benefits_pensions_refunds_and_interest_are_not_turnover(self):
        for label in ("VIR MSA", "VIR DRFIP REMB", "VIR AGIRC ARRCO", "VIR CARSAT PENSION", "VIR MUTUELLE REMB SOINS", "INTERETS CREDITEURS", "VIR ASSURANCE INDEMNISATION",
                      "VIR DGFIP REMB IMPOT", "VIR SEPA CAF DES HAUTS", "VIR DE MAMAN", "VIR CADEAU ANNIV", "VIREMENT INTERNE EPARGNE", "SALAIRE MARS", "PRÊT FAMILIAL"):
            self.counts(900.0, bank(("2026-03-02", label, 500.0), ("2026-03-15", "VIR SEPA AGENCE LUMEN", 900.0), iss=ME))

    def test_a_payer_that_may_be_a_client_is_left_out_and_said_once(self):
        care = bank(*year_of("VIR SEPA CPAM DES HAUTS DE SEINE", 1900.0, day=8), *year_of("REMISE CHEQUES", 450.0, day=18), iss=ME)
        self.told(self.counts(5400.0, care), "12 crédits", "22 800,00 €", "CPAM", "non comptés", "tiers payant", "à vérifier")
        self.told(self.counts(300.0, bank(("2026-02-08", "VIR SEPA AMAZON EU SARL", 700.0), ("2026-03-04", "VIR SEPA BOUTIQUE ROSE", 300.0), iss=SHOP), box="5KO"), "AMAZON", "700,00 €", "non compté", "plateforme")
        self.counts(1500.0, bank(("2026-03-04", "VIR FRANCE TRAVAIL AIF FACT 12", 1500.0), iss=ME))          # this aid is paid to who trains, never to the person
        self.told(self.counts(1000.0, inv("F-1", "2026-02-05", "Agence Lumen", 1000.0),
                              bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-03-20", "VIR SEPA AGENCE LUMEN REMBOURSEMENT FRAIS DEPLACEMENT", 180.0))),
                  "REMBOURSEMENT FRAIS", "180,00 €", "non compté")

    def test_family_and_tax_refunds_stay_out_without_an_alarm(self):
        lines = [("2026-02-20", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-03-02", "VIR DE MAMAN", 50.0), ("2026-04-02", "VIR DGFIP REMB IMPOT", 212.0), ("2026-05-02", "VIR CAF ALLOCATION", 300.0),
                 ("2026-06-02", "VIREMENT INTERNE EPARGNE", 400.0), ("2026-07-02", "REMBOURSEMENT AMAZON COMMANDE", 35.0), ("2026-08-02", "VIR SEPA URSSAF REMBOURSEMENT", 80.0)]
        res = self.counts(1000.0, inv("F-1", "2026-02-05", "Agence Lumen", 1000.0), bank(*lines, *FEES))
        self.assertEqual(len(res.excluded), 6)
        self.quiet(res)

    def test_a_company_whose_name_holds_a_family_word_is_said(self):
        self.told(self.counts(1800.0, bank(("2026-03-04", "VIR SARL MAMAN LOUVE FACTURE 12", 1800.0), iss=ME)), "1 crédit compté", "1 800,00 €", "à vérifier")

    def test_gift_vouchers_and_ready_to_wear_are_sales(self):
        lines = [("2026-03-05", "VIR SEPA MME AUBIN BON CADEAU SEANCE", 80.0), ("2026-05-05", "VIR SEPA M CLAIR CARTE CADEAU 3 SEANCES", 210.0),
                 ("2026-06-05", "VIR SEPA PRET A PORTER LILAS", 950.0), ("2026-07-05", "VIR SEPA MME BRUN", 60.0)]
        self.counts(1300.0, bank(*lines, iss=ME))

    def test_a_public_body_paying_the_exact_amount_of_an_invoice_is_its_payment(self):
        res = self.counts(3500.0, inv("F-1", "2026-02-05", "Agence Lumen", 1000.0), inv("F-2", "2026-05-05", "Mairie de Bourg-Fictif", 2500.0),
                          bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-06-12", "VIR SEPA DGFIP FINANCES PUBLIQUES", 2500.0), *FEES))
        self.told(res, "F-2", "DGFIP", "même montant", "à confirmer")
        lessons = [inv(f"2026-{m:02d}", f"2026-{m:02d}-28", "Mme Aubin", 400.0) for m in range(1, 11)]
        res = self.counts(4000.0, *lessons, bank(*year_of("VIR SEPA URSSAF AVANCE IMMEDIATE", 400.0, range(2, 12), 6), *FEES))
        self.quiet(res)                          # the label says what it is, and each amount is the one of an invoice

    def test_an_invoiced_client_wins_over_the_words(self):
        self.quiet(self.counts(800.0, inv("F-1", "2026-02-05", "MSA Ile de France", 800.0), bank(("2026-02-20", "VIR MSA ILE DE FRANCE", 800.0), *FEES)))

    def test_card_refunds_and_debits_sent_back_are_not_sales(self):
        sale = ("2026-03-04", "VIR SEPA STUDIO NORD", 300.0)
        for label in ("AVOIR CARTE BOUTIQUE ALPHA 15/12", "REMB CB BOUTIQUE ALPHA", "ANNULATION CB STATION", "REJET PRLV TELECOM ALPHA", "PRLV REJETE ASSURANCE ALPHA", "EXTOURNE FRAIS",
                      "Top-up by *1234", "Recharge par *1234", "From EUR Vacances pocket", "VIR SEPA RETOUR IMPAYE", "ANNULATION PRLV TELECOM ALPHA", "ANNULATION DU PRELEVEMENT ALPHA",
                      "RETOUR VIREMENT LEONIE CARMIN", "VIR DEPUIS LDDS", "VIR PEL", "VIR COMPTE A COMPTE", "VIREMENT DEPUIS COMPTE JOINT", "VIR INST DE MOI MEME", "VIR MAMIE NOEL", "VIR EMPLOYEUR ALPHA PAIE 01/2026", "VIREMENT PAIE"):
            with self.subTest(label):
                res = self.counts(300.0, bank(("2026-02-08", label, 80.0), sale, *FEES, iss=ME))
                self.assertFalse([f for f in res.flags if label in f], res.flags)
                self.assertTrue([e for e in res.excluded if label in e], res.excluded)
        for label in ("CB BOUTIQUE ALPHA", "PRLV SEPA ENERGIE ALPHA", "RETRAIT DAB", "VIR M FICTIF APPORT", "VIR ANNIVERSAIRE LEONIE", "VIR LIVRET D'ACCUEIL HOTEL DU PORT",      # a wrong sign, or a client
                      "VIR CABINET PAIE CONSEIL", "VIR MSA AIDE MENAGERE MME AUBIN"):
            with self.subTest(label):
                self.told(self.counts(300.0, bank(("2026-02-08", label, 80.0), sale, *FEES, iss=ME)), label, "80,00 €", "non compté", "à vérifier")
        for label in ("FACTURE IMPAYEE MME AUBIN", "VIR STUDIO NORD ANNULATION STAGE", "REMISE CB 12/03", "VIREMENT CARTES", "REMISE CARTE BANCAIRE", "EXPERTISE SINISTRE MME AUBIN", "COMPTE JOINT AUBIN FACT 12", "VIR BOUTIQUE PELICAN", "COMMISSION APPORT D'AFFAIRES", "VIR M COURANT", "VERSEMENT COMPTE"):
            with self.subTest(label):
                self.counts(380.0, bank(("2026-02-08", label, 80.0), sale, *FEES, iss=ME))

    def test_a_word_of_the_private_life_on_an_invoice_is_said(self):
        self.told(self.counts(380.0, bank(("2026-02-08", "FACTURE PAIE CONSEIL", 80.0), ("2026-03-04", "VIR SEPA STUDIO NORD", 300.0), *FEES, iss=ME)), "2 crédits comptés", "380,00 €", "à vérifier")

    def test_a_register_that_tells_what_was_sold_wins_over_the_words(self):
        lines = [("2026-02-08", "VIR SEPA HOTEL DU PORT", "Hôtel du Port, livret d'accueil", 600.0), ("2026-04-10", "VIR SEPA GALERIE NORD", "Galerie Nord, cadeau d'entreprise", 850.0)]
        docs = [bank(*[(d, a, x) for d, a, _, x in lines], *FEES, iss=ME), bank(*[(d, b, x) for d, _, b, x in lines], file="livre.csv")]
        for some_order in itertools.permutations(docs):
            self.counts(1450.0, *some_order)

    def test_only_balance_lines_are_dropped(self):
        for label in ("SOLDE", "SOLDE AU 31/01/2026", "SOLDE CREDITEUR AU 31.01.2026", "SOLDE DEBITEUR AU 31 JANVIER 2026", "Ancien solde créditeur au 31/12/2025", "Nouveau solde au 31/01/2026",
                      "Solde précédent", "SOLDE INITIAL", "Solde final : ", "SOLDE INTERMEDIAIRE", "SOLDE EN EUROS", "SOLDE OPERATIONS COURANTES", "Solde de fin de période", "Solde en fin de période",
                      "SOLDE DU COMPTE", "SOLDE DISPONIBLE", "SOLDE THEORIQUE", "TOTAL", "TOTAUX", "TOTAL DES MOUVEMENTS", "Total des opérations", "TOTAL CREDIT", "Total débits", "TOTAL DES CREDITS",
                      "TOTAL CREDITS DU MOIS", "TOTAL DU MOIS", "Total général", "Total 1er trimestre", "SOUS-TOTAL", "REPORT", "REPORT A NOUVEAU", "Report de la page 2", "A REPORTER", "BALANCE",
                      "Opening balance", "Closing balance", "Votre nouveau solde au 31/12/2025", "Votre solde créditeur au 31/01/2026", "Votre ancien solde"):
            self.assertTrue(rules.NOT_A_MOVEMENT.search(label), label)
        for label in ("SOLDE MARIAGE AUBIN", "SOLDE FACTURE 12 MME AUBIN", "SOLDE FACTURE F-12 AGENCE LUMEN", "SOLDE F-2026-03", "SOLDE DEVIS 12", "SOLDE COMMANDE 45", "SOLDE PRESTATION AVRIL",
                      "Solde site vitrine", "Votre solde formation Aubin", "VIR SOLDE STAGE", "VIR SOLDE", "TOTAL ENERGIES MARKETING", "TOTALENERGIES MARKETING", "TOTAL FITNESS SARL", "TOTAL FORMATIONS EXEMPLE", "REPORTERS SANS LIMITE",
                      "REPORTAGE PHOTO MARIAGE", "REPORT ECHEANCE CLIENT DUPONT", "BALANCE TON SPORT ASSO", "BALANCE STUDIO SARL", "Balance ton podcast, montage"):
            self.assertFalse(rules.NOT_A_MOVEMENT.search(label), label)
        self.counts(2850.0, inv("F-1", "2026-05-05", "Mme Aubin", 600.0), bank(("2026-05-01", "SOLDE PRECEDENT", 4000.0), ("2026-05-06", "ACOMPTE MARIAGE AUBIN F-1", 600.0),
                    ("2026-07-06", "SOLDE MARIAGE AUBIN", 1400.0), ("2026-07-09", "TOTAL ENERGIES MARKETING", 850.0), ("2026-07-31", "TOTAL DES MOUVEMENTS", 2850.0)))

    def test_a_long_label_is_read_in_no_time(self):
        started = time.process_time()
        for start in ("SOLDE ", "TOTAL ", "VIR FRANCE TRAVAIL ", "REMB "):
            for tail in (" ", "au ", "- ", "1", "solde ", "france travail ", "remb "):
                rules.NOT_A_MOVEMENT.search(start + tail * 2000 + "x")
                rules.compute([bank(("2026-03-02", (start + tail * 2000 + "x")[:300], 10.0))], 2026)
        self.assertLess(time.process_time() - started, 2)


class TheSameMoneyInTwoFiles(Money):
    """Two exports of one account, a payment platform next to the bank, two accounts of the same person."""

    def test_one_transfer_in_two_exports_worded_differently(self):
        docs = [inv("F-1", "2026-02-05", "Agence Lumen", 1000.0), inv("F-2", "2026-03-05", "Agence Lumen", 800.0),
                bank(("2026-02-20", "VIR SEPA RECU /DE AGENCE LUMEN /MOTIF F-1", 1000.0), file="fevrier.pdf"),
                bank(("2026-02-20", "AGENCE LUMEN F-1", 1000.0), ("2026-03-20", "AGENCE LUMEN F-2", 800.0), file="export_2026.csv")]
        for some_order in itertools.permutations(docs):
            self.done(self.counts(1800.0, *some_order), "1 mouvement présent dans plusieurs relevés")

    def test_the_same_words_on_the_same_day_are_one_transfer(self):
        res = self.counts(400.0, bank(("2026-03-05", "VIR SEPA MME AUBIN", 250.0), iss=ME), bank(("2026-03-05", "Mme Aubin", 250.0), ("2026-06-05", "Galerie du Port", 150.0), file="export.csv"))
        self.done(res, "1 mouvement présent dans plusieurs relevés")

    def test_the_number_may_be_in_only_one_of_the_two_exports(self):
        for a, b in (("VIR SEPA RECU /DE AGENCE LUMEN /REF 826371923847162", "AGENCE LUMEN F-1"), ("AGENCE LUMEN F-1", "VIR SEPA RECU /DE AGENCE LUMEN /REF 826371923847162")):
            res = self.counts(1000.0, inv("F-1", "2026-02-05", "Agence Lumen", 1000.0, vat=20), bank(("2026-02-20", a, 1200.0), file="a.pdf"), bank(("2026-02-20", b, 1200.0), file="b.csv"))
            self.assertIn("facture F-1", res.receipts[0].source)

    def test_a_whole_account_in_pdf_and_in_csv(self):
        pdf = bank(*year_of("VIREMENT RECU DE STUDIO NORD MOTIF F-{m}", 500.0, day=10), *year_of("REMISE CHEQUE N 98765{m:02d}", 120.0, day=12), file="releves.pdf", iss=ME)
        csv = bank(*year_of("PAIEMENT CLIENT", 500.0, day=10), *year_of("Remise de chèques", 120.0, day=12), file="export.csv")
        self.done(self.counts(7440.0, pdf, csv), "24 mouvements présents dans plusieurs relevés")

    def test_a_client_who_pays_twice_the_same_day(self):
        res = self.counts(600.0, bank(("2026-03-05", "VIR SEPA MME AUBIN", 250.0), ("2026-03-05", "VIR SEPA MME AUBIN", 250.0), iss=ME),
                          bank(("2026-03-05", "Mme Aubin", 250.0), ("2026-03-05", "Mme Aubin", 250.0), ("2026-06-05", "Galerie du Port", 100.0), file="export.csv"))
        self.done(res, "2 mouvements présents dans plusieurs relevés")

    def test_two_clients_on_two_accounts_the_same_day(self):
        self.counts(500.0, bank(("2026-03-05", "VIR SEPA MME AUBIN", 100.0), ("2026-03-09", "VIR SEPA GALERIE DU PORT", 300.0), iss=ME),
                    bank(("2026-03-05", "VIR INST CLUB VOILE", 100.0), ("2026-03-12", "FRAIS", -2.0), file="b.pdf"))

    def test_other_pupils_on_the_same_days_are_never_dropped_in_silence(self):
        days = ("2026-03-03", "2026-03-10", "2026-03-17")
        one = bank(*[(d, f"VIR SEPA {n}", 50.0) for d, n in zip(days, ("MME AUBIN", "MME BRUN", "M CLAIR"))], file="a.pdf", iss=ME)
        two = bank(*[(d, f"VIR SEPA {n}", 50.0) for d, n in zip(days, ("MME DUVAL", "M ESTEVE", "MME FABRE"))], file="b.pdf")
        self.told(rules.compute([one, two], 2026, vl=False), "3 crédits du même montant dans deux relevés", "MME DUVAL", "50,00 €", "à vérifier")

    def test_two_labels_that_do_not_prove_it_are_said(self):
        res = self.counts(700.0, bank(("2026-03-05", "REMISE CHEQUE 0001234", 400.0), ("2026-03-09", "VIR SEPA GALERIE DU PORT", 300.0), iss=ME),
                          bank(("2026-03-05", "VERSEMENT", 400.0), ("2026-03-12", "FRAIS", -2.0), file="b.pdf"))
        self.told(res, "400,00 €", "deux relevés", "à vérifier")

    def test_the_value_date_of_one_export_is_a_day_later(self):
        docs = [inv("F-1", "2026-02-05", "Agence Lumen", 1000.0), bank(("2026-02-20", "VIR SEPA RECU /DE AGENCE LUMEN /MOTIF F-1", 1000.0), file="a.pdf"),
                bank(("2026-02-21", "AGENCE LUMEN F-1", 1000.0), file="b.csv")]
        self.told(self.counts(1000.0, *docs), "1 000,00 €", "deux relevés", "à vérifier")

    def test_lessons_either_side_of_two_monthly_statements_are_two_lessons(self):
        self.counts(120.0, bank(("2026-01-05", "FRAIS", -2.0), ("2026-01-30", "VIR SEPA MME AUBIN COURS", 60.0), file="1.pdf", iss=ME),
                    bank(("2026-02-01", "VIR SEPA MME AUBIN COURS", 60.0), ("2026-02-05", "FRAIS", -2.0), file="2.pdf"))

    def test_two_invoices_paid_either_side_of_two_monthly_statements(self):
        docs = [inv("2026-009", "2026-05-02", "Agence Lumen", 480.0), inv("2026-010", "2026-05-03", "Agence Lumen", 480.0),
                bank(FEES[0], ("2026-05-30", "VIR AGENCE LUMEN REF 2026-010", 480.0), file="5.pdf"), bank(("2026-06-01", "VIR SEPA RECU /DE AGENCE LUMEN /MOTIF 2026-009", 480.0), FEES[1], file="6.pdf")]
        self.quiet(self.counts(960.0, *docs))

    def test_two_numbers_on_the_same_day_are_two_payments(self):
        two = [bank(FEES[0], ("2026-05-30", "VIR AGENCE LUMEN F-1", 480.0), file="a.pdf"), bank(("2026-05-30", "VIR AGENCE LUMEN F-2", 480.0), FEES[1], file="b.pdf")]
        self.quiet(self.counts(960.0, inv("F-1", "2026-05-02", "Agence Lumen", 480.0), inv("F-2", "2026-05-03", "Agence Lumen", 480.0), *two))
        self.told(rules.compute(two, 2026, vl=False), "480,00 €", "F-1 »", "F-2 »", "deux relevés", "à vérifier")      # without the invoices, F-1 may be a misread F-2

    def test_two_clients_who_quote_their_invoices(self):
        docs = [inv("FA20260001", "2026-03-01", "Mme Aubin", 40.0), inv("FA20260010", "2026-03-10", "Mme Ines Perrin", 40.0), inv("FA20260011", "2026-03-10", "Mme Manon Marchal", 40.0),
                bank(("2026-03-03", "VIR SEPA MME AUBIN FA20260001", 40.0), ("2026-03-17", "VIR SEPA MME MANON MARCHAL FA20260011", 40.0), file="a.pdf"),
                bank(("2026-03-17", "VIR SEPA MME INES PERRIN FA20260010", 40.0), *FEES, file="b.pdf")]
        for some_order in itertools.permutations(docs, len(docs)):
            self.quiet(self.counts(120.0, *some_order))

    def test_a_salary_of_the_same_amount_the_same_day(self):
        months = range(1, 13)
        work, home = bank(*[(f"2026-{m:02d}-28", f"VIR SEPA AGENCE LUMEN F-2026-{m:03d}", 500.0) for m in months], file="pro.pdf"), bank(*[(f"2026-{m:02d}-28", f"VIR SEPA NOVA RETAIL SALAIRE {m:02d}/2026", 500.0) for m in months], file="perso.pdf")
        self.quiet(self.counts(6000.0, *[inv(f"F-2026-{m:03d}", f"2026-{m:02d}-01", "Agence Lumen", 500.0) for m in months], work, home))

    def test_other_clients_a_few_days_apart(self):
        a = bank(("2026-11-12", "VIR SEPA MME JEANNE HAMEL F-26", 60.0), ("2026-12-11", "VIR SEPA M KARIM VASSEUR F-27", 60.0), file="a.pdf", iss=ME)
        b = bank(("2026-11-19", "VIR SEPA MME INES TAILLARD F-25", 60.0), file="b.pdf")
        for docs in ([a, b], [a, b, inv("F-25", "2026-11-07", "M. Ines Taillard", 60.0), inv("F-26", "2026-11-09", "Mme Jeanne Hamel", 60.0), inv("F-27", "2026-12-06", "M. Karim Vasseur", 60.0)]):
            res = self.counts(180.0, *docs)
            self.assertFalse([f for f in res.flags if "Mêmes montants" in f], res.flags)

    def test_an_export_that_cuts_its_labels(self):
        long, cut = (("2026-01-20", "VIR SEPA MME SOPHIE AUBIN F-1", 900.0), ("2026-01-20", "VIR SEPA MME SOPHI", 900.0))
        self.quiet(self.counts(900.0, inv("F-1", "2026-01-10", "Mme Sophie Aubin", 900.0), bank(long, *FEES), bank(cut, *FEES, file="export.csv")))

    def test_two_halves_either_side_of_two_monthly_statements(self):
        halves = [("2026-01-30", "VIR AGENCE LUMEN F-1", 500.0), ("2026-02-02", "VIR AGENCE LUMEN F-1", 500.0)]
        self.quiet(self.counts(1000.0, inv("F-1", "2026-01-10", "Agence Lumen", 1000.0), bank(halves[0], file="1.pdf"), bank(halves[1], *FEES[1:], file="2.pdf")))
        self.told(self.counts(500.0, inv("F-1", "2026-01-10", "Agence Lumen", 500.0), bank(halves[0], file="1.pdf"), bank(halves[1], file="2.pdf")), "compté une fois", "à vérifier")

    def test_a_credit_that_names_nobody_after_a_transfer_of_ones_own(self):
        """One account in two monthly files: the money sent to a savings account did not come back. Two accounts: left out, and one question."""
        invoice, paid = inv("F-1", "2026-01-10", "Agence Lumen", 1000.0), ("2026-01-20", "VIR AGENCE LUMEN F-1", 1000.0)
        sent, came = ("2026-01-30", "VIR VERS LIVRET A", -500.0), ("2026-02-02", "VIR SEPA RECU", 500.0)
        self.told(self.counts(1500.0, invoice, bank(paid, sent, file="1.pdf"), bank(came, file="2.pdf")), "VIR SEPA RECU", "sans facture")
        res = self.counts(1000.0, invoice, bank(paid, sent, ("2026-02-28", "FRAIS", -2.0), file="a.pdf"), bank(came, ("2026-02-05", "CB COURSES", -20.0), file="b.pdf"))
        self.told(res, "« VIR SEPA RECU » du 02/02/2026 (500,00 €)", "« VIR VERS LIVRET A »", "non compté", "500,00 € manquent", "à vérifier")
        self.counts(1500.0, invoice, bank(paid, sent, ("2026-02-28", "FRAIS", -2.0), file="a.pdf"), bank(("2026-02-02", "VIR H&M", 500.0), ("2026-02-05", "CB COURSES", -20.0), file="b.pdf"))

    def test_a_client_next_to_the_word_account(self):
        out = ("2026-05-02", "VIR VERS COMPTE PERSO", -1000.0)
        for label in ("VIR GALERIE DU PORT SOLDE DE COMPTE", "VIR GALERIE DU PORT EPARGNE", "VIR GALERIE DU PORT COMMANDE DEPUIS MON SITE"):
            self.told(rules.compute([bank(("2026-03-20", "VIR AGENCE LUMEN", 2000.0), out, *FEES, iss=ME), bank(("2026-05-04", label, 1000.0), file="b.pdf")], 2026, vl=False), label, "à vérifier")
        for label in ("VIR CLARA EXEMPLAIRE", "VIREMENT DEPUIS COMPTE PRO", "VIR INTERNE", "VIR DE BNP PARIBAS COMPTE 4521"):
            self.done(self.counts(2000.0, inv("F-1", "2026-03-01", "Agence Lumen", 2000.0), bank(("2026-03-20", "VIR AGENCE LUMEN", 2000.0), out, *FEES, iss=ME), bank(("2026-05-04", label, 1000.0), file="b.pdf")), "1 virement", "entre vos comptes")

    def test_a_register_dated_two_days_before_the_bank(self):
        book, csv = bank(*year_of("Studio Nord F-{m}", 500.0, day=8), file="livre.xlsx", iss=ME), bank(*year_of("VIR SEPA STUDIO NORD", 500.0, day=10), file="export.csv")
        invoices = [inv(f"F-{m}", f"2026-{m:02d}-01", "Studio Nord", 500.0) for m in range(1, 13)]
        for docs in ([book, csv], [csv, book, *invoices]):
            self.told(self.counts(6000.0, *docs), "12 crédits du même montant dans deux relevés", "comptés une fois", "à vérifier")

    def test_one_receipt_banked_later_than_in_the_register(self):
        book = bank(("2026-02-20", "Identité visuelle F-01", 1500.0), ("2026-05-22", "Logo F-02", 900.0), ("2026-09-20", "Affiche F-03", 1100.0), file="livre.csv", iss=ME)
        for label in ("REMISE CHEQUE 0000123", "VIR SEPA GALERIE DU PORT"):
            res = self.counts(3500.0, book, bank(("2026-02-20", "VIR SEPA CLIENT ALPHA", 1500.0), ("2026-05-22", "VIR SEPA CLIENT BETA", 900.0), ("2026-09-22", label, 1100.0)))
            self.told(res, "1 100,00 €", label, "Affiche F-03", "deux relevés", "à vérifier")

    def test_a_register_with_a_single_sale(self):
        res = rules.compute([bank(("2026-02-20", "Identité visuelle", 1500.0), file="livre.csv", iss=ME), bank(("2026-02-22", "VIR SEPA STUDIO NORD", 1500.0), *FEES)], 2026, vl=False)
        self.told(res, "livre.csv", "releve.pdf", "1 500,00 €", "deux fois", "retirez l'un des deux", "à vérifier")

    def test_a_register_read_as_a_statement_is_said(self):
        book = bank(*year_of("Prestation de conseil {m}", 500.0, day=8), file="livre.xlsx", iss=ME)
        said = self.told(rules.compute([book, bank(*year_of("VIR SEPA STUDIO NORD", 500.0, day=10), file="export.csv")], 2026, vl=False), "livre.xlsx", "export.csv", "deux fois")
        self.assertIn("6 000,00 €", said)

    def test_a_payout_already_in_the_platform_s_own_export(self):
        for payout, source in (("Virement vers votre compte bancaire", "PAYPAL EUROPE SARL"), ("STRIPE PAYOUT", "STRIPE PAYMENTS EUROPE VIREMENT")):
            sales = bank(("2026-03-05", "Paiement reçu de Mme Aubin", 500.0), ("2026-03-05", "Commission", -15.0), ("2026-03-09", payout, -485.0), ("2026-06-05", "Paiement reçu de M Clair", 800.0),
                         ("2026-06-05", "Commission", -23.0), ("2026-06-09", payout, -777.0), file="plateforme.csv", iss=SHOP)
            res = self.counts(1300.0, sales, bank(("2026-03-10", source, 485.0), ("2026-06-10", source, 777.0), *FEES), box="5KO")
            self.done(res, "2 virements", "1 262,00 €", "entre vos comptes")
            self.assertFalse([f for f in res.flags if "net de commission" in f], res.flags)

    def test_an_export_of_sales_without_payouts(self):
        sales = bank(("2026-03-05", "Commande 1001", 400.0), ("2026-03-18", "Commande 1002", 600.0), file="ventes.csv", iss=SHOP)
        for more in (FEES, ()):
            res = self.counts(1970.0, bank(("2026-03-25", "STRIPE PAYMENTS EUROPE VIREMENT", 970.0), *more), sales, box="5KO")
            self.told(res, "970,00 €", "si « ventes.csv » est l'export de vos ventes", "comptés deux fois ; sinon", "trop basse", "à vérifier")

    def test_the_payout_has_no_name_in_the_export_of_paypal(self):
        sales = bank(("2026-03-05", "Client Un", 400.0), ("2026-03-18", "Client Deux", 600.0), ("2026-03-31", "", -970.0), file="paypal.csv", iss=SHOP)
        self.done(self.counts(1000.0, sales, bank(("2026-04-02", "VIR SEPA PAYPAL EUROPE", 970.0), *FEES), box="5KO"), "1 virement", "970,00 €", "entre vos comptes")

    def test_a_payout_alone_is_too_low_and_the_advice_does_not_double_it(self):
        said = self.told(self.counts(970.0, bank(("2026-03-31", "STRIPE PAYMENTS EUROPE VIREMENT", 970.0), iss=SHOP), box="5KO"), "net de commission", "trop basse", "à vérifier")
        self.assertNotIn("relevé de la plateforme", said)

    def test_a_transfer_between_two_accounts_of_the_user(self):
        work, home = bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 3000.0), ("2026-02-25", "VIR SEPA MME C EXEMPLAIRE", -2000.0), file="pro.pdf"), \
                     bank(("2026-02-25", "VIREMENT DEPUIS COMPTE PRO", 2000.0), ("2026-02-27", "CB CARREFOUR", -80.0), file="perso.pdf")
        self.done(self.counts(3000.0, inv("F-1", "2026-02-05", "Agence Lumen", 3000.0), work, home), "1 virement", "2 000,00 €", "entre vos comptes")

    def test_the_same_amount_paid_and_received_is_not_a_transfer(self):
        self.counts(800.0, bank(("2026-03-03", "VIR SEPA PAPETERIE CENTRALE", -500.0), ("2026-03-20", "VIR SEPA MME AUBIN", 300.0), iss=ME),
                    bank(("2026-03-05", "VIR SEPA GALERIE DU PORT", 500.0), ("2026-03-12", "FRAIS", -2.0), file="b.pdf"))
        res = self.counts(800.0, bank(("2026-03-03", "VIREMENT", -500.0), ("2026-03-20", "VIR SEPA MME AUBIN", 300.0), iss=ME), bank(("2026-03-05", "VIREMENT RECU", 500.0), ("2026-03-12", "FRAIS", -2.0), file="b.pdf"))
        self.told(res, "VIREMENT RECU", "500,00 €", "entre vos comptes", "à vérifier")


class RegisterOfReceipts(Money):
    """The « livre des recettes » holds the same euros as the statement: compared, never added."""
    SALES = [("2026-02-20", "Client Alpha, identité visuelle, F-01", 1500.0), ("2026-05-22", "Client Beta, logo, F-02", 900.0), ("2026-09-20", "Client Gamma, affiche, F-03", 1100.0)]
    STATEMENT = [("2026-02-20", "VIR SEPA CLIENT ALPHA F-01", 1500.0), ("2026-05-22", "VIR SEPA CLIENT BETA F-02", 900.0), ("2026-09-22", "REMISE CHEQUE 0000123", 1100.0)]

    def book(self, *lines):
        return bank(*lines, file="livre.xlsx", kind="receipts_ledger", iss=ME)

    def test_a_register_that_agrees_changes_nothing(self):
        self.done(self.counts(3500.0, bank(*self.STATEMENT, *FEES), self.book(*self.SALES)), "livre.xlsx", "3 500,00 €")

    def test_a_register_with_more_than_the_statement(self):
        res = self.counts(3500.0, bank(*self.STATEMENT, *FEES), self.book(*self.SALES, ("2026-10-02", "Mme Aubin, espèces", 300.0)))
        self.told(res, "livre.xlsx", "3 800,00 €", "3 500,00 €", "espèces", "autre compte", "à vérifier")

    def test_a_register_without_a_statement_is_the_cash_side(self):
        invoices = [inv("F-01", "2026-02-10", "Client Alpha", 1500.0), inv("F-02", "2026-05-12", "Client Beta", 900.0), inv("F-03", "2026-09-10", "Client Gamma", 1100.0), inv("F-04", "2026-10-10", "Client Delta", 4000.0)]
        res = self.counts(3500.0, *invoices, self.book(*self.SALES))
        self.told(res, "livre.xlsx", "à vérifier")
        self.told(res, "F-04", "non comptée")
        self.assertEqual(res.documents[-1]["kind"], "Livre des recettes")
        self.assertTrue(res.documents[-1]["used"])

    def test_vat_does_not_make_the_two_disagree(self):
        invoice = inv("F-1", "2026-02-05", "Agence Lumen", 1000.0, vat=20)
        for amount in (1000.0, 1200.0):                       # a register is kept with or without VAT
            self.done(self.counts(1000.0, invoice, bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 1200.0), *FEES), self.book(("2026-02-20", "Agence Lumen F-1", amount))), "livre.xlsx")


class WhoTheUserIs(Money):
    """Every file is read alone: only the whole pile tells a sale from a purchase, and a client from oneself."""
    SUPPLIERS = [("AC-881", 240.0, "Clara EXEMPLAIRE", "Papeterie Centrale SARL"), ("H-77120", 71.88, "Clara Exemplaire", "Hébergeur Fictif SAS"), ("T-5512", 480.0, "CLARA EXEMPLAIRE", "Télécom Fictif SA")]

    def purchases(self):
        return [inv(n, f"2026-0{i}-11", client, ht, vat=20, iss=Issuer(name, "", "")) for i, (n, ht, client, name) in enumerate(self.SUPPLIERS, 2)]

    def test_an_invoice_addressed_to_the_user_is_a_purchase(self):
        sales = [inv("F-1", "2026-02-05", "Agence Lumen", 1500.0), inv("F-2", "2026-05-05", "Agence Lumen", 1500.0)]
        for docs in (sales + self.purchases(), self.purchases() + sales):
            self.done(self.counts(3000.0, *docs), "3 achats", "AC-881")
        paid = bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 1500.0), ("2026-05-20", "VIR AGENCE LUMEN F-2", 1500.0), ("2026-02-12", "CB PAPETERIE CENTRALE", -288.0), *FEES)
        self.assertFalse([f for f in self.counts(3000.0, *sales, *self.purchases(), paid).flags if "sans encaissement" in f])

    def test_a_supplier_with_the_user_s_surname(self):
        garage = inv("E-9", "2026-04-06", "Clara Exemplaire", 90.0, iss=Issuer("Garage Exemplaire", "Réparation automobile", ""))
        self.done(self.counts(1500.0, inv("F-1", "2026-03-05", "Agence Lumen", 1000.0), inv("F-2", "2026-04-05", "Galerie du Port", 500.0), garage), "1 achat", "E-9")

    def test_two_people_in_one_pile_are_named(self):
        clara, paul = Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "111 111 111 00011"), Issuer("Paul FICTIF", "Consultant (BNC)", "222 222 222 00022")
        docs = [inv(f"C-{i}", f"2026-0{i}-05", "Agence Lumen", 1000.0, iss=clara) for i in (1, 2, 3)] + [inv(f"P-{i}", f"2026-0{i}-15", "Mme Aubin", 600.0, iss=paul) for i in (1, 2)]
        joint = bank(*[(f"2026-0{i}-20", f"VIR AGENCE LUMEN C-{i}", 1000.0) for i in (1, 2, 3)], *[(f"2026-0{i}-25", f"VIR MME AUBIN P-{i}", 600.0) for i in (1, 2)], *FEES)
        for pile in (docs, docs + [joint]):
            said = self.told(self.counts(4200.0, *pile), "Clara EXEMPLAIRE", "Paul FICTIF", "une analyse par personne")
            self.assertIn("3 000,00 €", said)
            self.assertIn("1 200,00 €", said)

    def test_the_user_s_own_invoices_are_never_dropped_for_a_majority(self):
        me, host = Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "111 111 111 00011"), Issuer("Hébergeur Fictif SAS", "", "333 333 333 00033")
        docs = [inv("F-1", "2026-02-05", "Agence Lumen", 1500.0, iss=me), inv("F-2", "2026-05-05", "Agence Lumen", 1500.0, iss=me)] + [inv(f"H-{i}", f"2026-0{i}-01", "Studio Pixel", 10.0, iss=host) for i in (1, 2, 3)]
        self.told(self.counts(3030.0, *docs), "Clara EXEMPLAIRE", "Hébergeur Fictif SAS")

    def test_a_trade_name_and_the_civil_name_of_one_person(self):
        docs = [inv("P-1", "2026-03-05", "Agence Lumen", 1000.0, iss=Issuer("Studio Pixel", "Graphiste (BNC)", "")), inv("P-2", "2026-05-05", "Mme Aubin", 400.0, iss=Issuer("Clara Exemplaire", "Graphiste (BNC)", ""))]
        self.told(self.counts(1400.0, *docs), "Studio Pixel", "Clara Exemplaire")
        for doc in docs:
            doc.issuer = Issuer(doc.issuer.name, doc.issuer.activity, "111 111 111 00011")
        self.assertFalse([f for f in self.counts(1400.0, *docs).flags if "Studio Pixel" in f], "one SIRET is one person")

    def own(self, name, label, amount=900.0, iss=None):
        iss = Issuer(name, "Consultante (BNC)", "")
        return inv("F-1", "2026-02-05", "Agence Lumen", 1000.0, iss=iss), bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-03-02", label, amount), *FEES)

    def test_a_transfer_from_oneself_in_any_spelling(self):
        for name, label in (("Clara Exemplaire", "VIR SEPA MLLE CLARA EXEMPLAIRE"), ("Hélène Géroult", "VIR HELENE GEROULT"), ("Mai LY", "VIR SEPA MAI LY"),
                            ("Anne LE GALL", "VIR SEPA MME LE GALL ANNE"), ("Lina MARTIN", "VIR MARTIN LINA")):
            res = self.counts(1000.0, *self.own(name, label))
            self.done(res, "votre nom", "900,00 €")
            self.assertTrue([e for e in res.excluded if label in e])

    def test_the_surname_alone_is_said(self):
        self.told(self.counts(1000.0, *self.own("Clara EXEMPLAIRE", "VIR SEPA MME EXEMPLAIRE")), "VIR SEPA MME EXEMPLAIRE", "900,00 €", "votre nom", "à vérifier")

    def test_a_client_is_not_taken_for_oneself(self):
        for name, label in (("CLARA EXEMPLAIRE CONSEIL", "VIR SEPA DUPONT CONSEIL SAS"), ("Clara EXEMPLAIRE", "VIR SEPA RECU /DE STUDIO NORD /MOTIF HONORAIRES C EXEMPLAIRE MARS"),
                            ("Clara EXEMPLAIRE", "VIR STUDIO NORD POUR CLARA EXEMPLAIRE"), ("Lina MARTIN", "VIR SARL MARTIN CONSEIL"), ("Marie EXEMPLE", "VIR SEPA MARIE LEROY COURS")):
            self.told(self.counts(1900.0, *self.own(name, label)), label, "sans facture correspondante")

    def test_neither_a_supplier_nor_the_urssaf_lend_their_name(self):
        supplier, office = Document("achat.pdf", "expense", Issuer("ATELIER BOIS SARL", "Menuiserie", "")), urssaf(("T1", 1500.0), iss=Issuer("URSSAF ILE DE FRANCE", "", ""))
        for label in ("VIR SEPA STUDIO NORD SARL", "VIR SEPA SPORT FRANCE SAS"):
            self.counts(3900.0, inv("F-1", "2026-02-05", "Agence Lumen", 1500.0), supplier, office, bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 1500.0), ("2026-04-20", label, 2400.0)))

    def test_the_holder_printed_on_a_statement(self):
        lines = [("2026-01-05", "VIR SEPA MADAME DURAND COURS JANVIER", 300.0), ("2026-02-05", "VIR SEPA MARIE LEROY COURS", 300.0), ("2026-03-05", "VIR SEPA PAUL MARTIN COURS", 200.0), ("2026-04-05", "VIR MARIE EXEMPLE", 900.0)]
        self.counts(800.0, bank(*lines, iss=Issuer("MADAME MARIE EXEMPLE", "Consultante (BNC)", "")))


class VatStaysOut(Money):
    """The box is without VAT whatever way the money was found."""

    def test_transfers_without_their_invoice_when_every_invoice_has_one_rate(self):
        res = self.counts(12000.0, *monthly(vat=20, months=(1, 2, 3)), bank(*year_of("VIR SEPA RECU /DE AGENCE LUMEN", 1200.0)))
        self.told(res, "9 crédits sans facture correspondante", "10 800,00 €", "9 000,00 €", "TVA", "client facturé sans TVA", "à confirmer")
        self.counts(20000.0, inv("F-1", "2026-02-05", "Agence Lumen", 5000.0, vat=20), inv("F-2", "2026-03-05", "Agence Lumen", 5000.0, vat=20),
                    bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 6000.0), ("2026-03-20", "VIR AGENCE LUMEN F-2", 6000.0), ("2026-04-20", "VIR SEPA GALERIE DU PORT", 12000.0)))

    def test_two_halves_either_side_of_new_year(self):
        self.counts(500.0, inv("F-1", "2026-12-05", "Studio Nord", 1000.0, vat=20), bank(("2026-12-20", "VIR SEPA STUDIO NORD", 600.0), ("2027-01-20", "VIR SEPA STUDIO NORD", 600.0)))

    def test_a_deposit_and_a_balance_without_numbers(self):
        self.counts(1000.0, inv("F-1", "2026-03-05", "Studio Clair", 300.0, vat=20), inv("F-2", "2026-04-05", "Studio Clair", 1000.0, vat=20), bank(("2026-03-10", "VIR STUDIO CLAIR", 360.0), ("2026-04-20", "VIR STUDIO CLAIR SOLDE", 840.0)))

    def test_a_cheque_a_short_name_and_a_number_in_capitals(self):
        self.counts(1000.0, inv("F-1", "2026-03-05", "Mme Aubin", 1000.0, vat=20), bank(("2026-03-20", "REMISE CHEQUE 0001234", 1200.0)))
        self.quiet(self.counts(1000.0, inv("F-1", "2026-03-05", "EDF", 1000.0, vat=20), bank(("2026-03-20", "VIR SEPA EDF SA", 1200.0), *FEES)))
        self.quiet(self.counts(1000.0, inv("Fa2026-012", "2026-03-05", "Studio Nord", 1000.0, vat=20), bank(("2026-03-20", "VIR SEPA STUDIO NORD FA2026-012 ACOMPTE", 600.0), ("2026-04-20", "VIR SEPA STUDIO NORD FA2026-012 SOLDE", 600.0), *FEES)))

    def test_a_retainer_whose_statement_starts_in_december(self):
        res = self.counts(1500.0, *monthly(500.0, 20, (1, 2, 3)), bank(("2025-12-28", "VIR SEPA AGENCE LUMEN", 600.0), *year_of("VIR SEPA AGENCE LUMEN", 600.0, (1, 2, 3), 28)))
        self.done(res, "1 crédit de 2025", "600,00 €")

    def test_a_rate_that_does_not_hold_keeps_the_printed_amount(self):
        paid = lambda amount: bank(("2026-03-20", "VIR SCI LILAS F-1", amount), *FEES)
        for ht, vat, ttc in ((1000.0, 20.0, 1150.0), (1000.0, 0.0, 1200.0), (1000.0, 0.0, 1100.0)):       # two rates, a rate not read, disbursements
            self.told(self.counts(1000.0, inv("F-1", "2026-03-05", "Sci Lilas", ht, vat=vat, ttc=ttc), paid(ttc)), "F-1", "1 000,00 €", "TTC", "à vérifier")
        self.quiet(self.counts(1000.0, inv("F-1", "2026-03-05", "Sci Lilas", 1000.0, vat=0.2, ttc=1200.0), paid(1200.0)))        # 0.2 is 20 %

    def test_the_reading_note_is_not_said_twice(self):
        note = "1 000,00 € HT et 1 150,00 € TTC ne correspondent pas à une TVA de 20 % : à vérifier."
        res = self.counts(1000.0, inv("F-1", "2026-03-05", "Sci Lilas", 1000.0, vat=20, ttc=1150.0, notes=[note], confidence=0.5), bank(("2026-03-20", "VIR SCI LILAS F-1", 1150.0), *FEES))
        self.told(res, "1 150,00 €")

    def test_the_net_to_pay_after_a_deposit_read_as_the_total(self):
        self.counts(1000.0, inv("F-1", "2026-02-05", "Sci Lilas", 1000.0, vat=20, ttc=1100.0), bank(("2026-01-20", "VIR SCI LILAS ACOMPTE F-1", 100.0), ("2026-02-20", "VIR SCI LILAS F-1", 1100.0)))

    def test_a_rate_that_the_totals_deny_is_not_applied_to_the_other_credits(self):
        res = self.counts(1400.0, inv("F-1", "2026-03-05", "Agence Lumen", 1000.0, vat=20, ttc=1000.0), bank(("2026-03-20", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-04-20", "VIR SEPA GALERIE DU PORT", 400.0), *FEES))
        self.told(res, "GALERIE DU PORT", "400,00 €", "TVA", "333,33 €", "à vérifier")

    def test_a_total_with_vat_read_as_a_total_without_is_said(self):
        months = [inv(f"F-{m}", f"2026-{m:02d}-03", "Agence Lumen", 1000.0, 20.0) for m in range(1, 7)]
        paid = [(f"2026-{m:02d}-20", f"VIR AGENCE LUMEN F-{m}", 1200.0) for m in range(1, 7)]
        months[3] = inv("F-4", "2026-04-03", "Agence Lumen", 1200.0)
        self.told(self.counts(6200.0, *months, bank(*paid, *FEES)), "F-4 (1 200,00 €)", "sans TVA", "à vérifier")
        first = [inv(f"F-{m}", f"2026-{m:02d}-03", "Agence Lumen", 1200.0) for m in (1, 2)]
        self.quiet(self.counts(5400.0, *first, *months[4:], inv("F-3", "2026-03-03", "Agence Lumen", 1000.0, 20.0), bank(*[p for p in paid if "F-4" not in p[1]], *FEES)))      # VAT from March on

    def test_rates_that_differ_are_not_guessed(self):
        docs = [inv("F-1", "2026-03-05", "Agence Lumen", 1000.0), inv("F-2", "2026-09-05", "Agence Lumen", 1000.0, vat=20),
                bank(("2026-03-20", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-09-20", "VIR AGENCE LUMEN F-2", 1200.0), ("2026-04-20", "VIR SEPA GALERIE DU PORT", 400.0))]
        self.told(self.counts(2400.0, *docs), "GALERIE DU PORT", "TVA", "333,33 €")

    def test_a_statement_alone_may_hold_vat(self):
        self.told(self.counts(14400.0, bank(*year_of("VIR SEPA RECU /DE AGENCE LUMEN", 1200.0), iss=ME)), "Pas de factures", "TVA", "à vérifier")

    def test_the_rate_is_printed_as_it_is_and_once(self):
        docs = [inv("F-1", "2026-03-05", "Agence Lumen", 1000.0, vat=5.5), inv("F-2", "2026-04-05", "Agence Lumen", 1000.0, vat=20), bank(("2026-03-20", "VIR AGENCE LUMEN F-1", 1055.0), ("2026-04-20", "VIR AGENCE LUMEN F-2", 1200.0), *FEES)]
        res = self.counts(2000.0, *docs)
        self.quiet(res)
        self.assertEqual(len([f for f in res.info if "TVA" in f]), 1, res.info)
        self.done(res, "TVA", "5,5 %", "20 %")

    def test_disbursements_are_said(self):
        lines = [("Formalités", 1000.0), ("Débours : frais de greffe avancés au nom du client", 250.0)]
        res = self.counts(1250.0, inv("F-1", "2026-03-05", "Agence Lumen", 1250.0, lines=lines), bank(("2026-03-20", "VIR AGENCE LUMEN F-1", 1250.0), *FEES))
        self.told(res, "F-1", "frais de greffe", "250,00 €", "à vérifier")


    def test_the_amount_retained_is_the_one_in_the_box(self):
        doc = inv("C-1", "2026-03-05", "Agence Lumen", 63.0, ttc=702.0)
        self.told(self.counts(63.0, doc), "C-1", "63,00 € HT", "702,00 € TTC", "63,00 € retenus", "à vérifier")
        self.told(self.counts(702.0, doc, bank(("2026-03-12", "VIR AGENCE LUMEN C-1", 702.0), *FEES)), "C-1", "63,00 € HT", "702,00 € TTC", "702,00 € retenus", "à vérifier")

    def test_the_proof_says_that_vat_was_taken_out_of_a_transfer(self):
        res = self.counts(2000.0, inv("F-1", "2026-03-05", "Agence Lumen", 1000.0, 20.0), bank(("2026-03-12", "VIR AGENCE LUMEN F-1", 1200.0), ("2026-04-12", "VIR STUDIO NORD", 1200.0), *FEES))
        self.assertIn("relevé 2026-04-12 « VIR STUDIO NORD » · TVA 20 % retirée", [r.source for r in res.receipts])


class LinesAgainstTheTotal(Money):
    """The printed total is what the client owes; the lines only split it."""

    def test_the_printed_total_wins_and_the_gap_is_said(self):
        for lines, total in (([("Audit", 400.0), ("Restitution", 0.0)], 1000.0), ([("Jour 1", 1000.0), ("Jour 2", 950.0)], 2400.0), ([("Audit", 0.0)], 1000.0)):
            res = self.counts(total, inv("F-1", "2026-02-05", "Agence Lumen", total, lines=lines))
            self.told(res, "F-1", rules._eur(sum(a for _, a in lines)), rules._eur(total), "à vérifier")

    def test_lines_that_lead_to_the_total_with_vat_win_over_a_misread_total(self):
        doc = inv("F-1", "2026-02-05", "Agence Lumen", 63.0, 20.0, ttc=1200.0, lines=[("Audit", 1000.0)])
        self.told(self.counts(1000.0, doc), "F-1", "63,00 € au total", "1 000,00 € retenus", "à vérifier")
        self.assertFalse([f for f in self.counts(1000.0, inv("F-1", "2026-02-05", "Agence Lumen", 1000.0, 20.0, lines=[("Audit, TTC", 1200.0)])).flags if "concordent" in f], "lines printed with VAT")

    def test_a_subtotal_read_as_a_line(self):
        res = self.counts(1130.0, inv("F-1", "2026-02-05", "Agence Lumen", 1130.0, lines=[("Site", 950.0), ("Sous-total", 950.0), ("Hébergement", 180.0)]))
        self.assertFalse([f for f in res.flags if "F-1" in f], res.flags)

    def test_lines_left_at_zero_do_not_erase_or_multiply_a_payment(self):
        paid = bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 1000.0), *FEES)
        two = inv("F-1", "2026-02-05", "Agence Lumen", 1000.0, lines=[("Audit", 0.0), ("Atelier", 0.0)])
        two.invoice.total_ttc = None                                        # the reader writes 0 for a price that is not printed
        for docs in ([two], [two, paid]):
            self.told(self.counts(1000.0, *docs), "F-1", "0,00 €", "1 000,00 € retenus", "à vérifier")
        self.counts(1000.0, inv("F-1", "2026-02-05", "Agence Lumen", 1000.0, lines=[("Audit", 0.0)]), paid)
        self.counts(1000.0, inv("F-1", "2026-02-05", "Agence Lumen", 0.0, lines=[("Audit", 0.0), ("Atelier", 0.0), ("Restitution", 0.0)]), paid)

    def test_a_total_that_the_document_does_not_print_is_not_trusted(self):
        note = "Total HT lu 9 000,00 €, introuvable dans le document : à vérifier sur l'original."
        self.counts(900.0, inv("F-1", "2026-02-05", "Agence Lumen", 9000.0, lines=[("Audit", 900.0)], notes=[note], confidence=0.5))

    def test_the_reading_note_is_not_said_twice(self):
        note = "Lignes lues : 400,00 € ; total HT : 1 000,00 €. À vérifier sur l'original."
        self.told(self.counts(1000.0, inv("F-1", "2026-02-05", "Agence Lumen", 1000.0, lines=[("Audit", 400.0)], notes=[note], confidence=0.5)), "400,00 €")


class TheSameInvoiceTwice(Money):
    """Without a statement nothing tells a corrected invoice, a pro forma or a deposit from a second sale."""

    def test_a_corrected_invoice_replaces_the_first(self):
        docs = [inv("F-12", "2026-02-01", "Agence Lumen", 900.0), inv("F-12", "2026-02-01", "Agence Lumen", 1000.0)]
        for some_order in itertools.permutations(docs):
            self.told(self.counts(1000.0, *some_order), "F-12", "900,00 €", "1 000,00 €", "à vérifier")

    def test_an_invoice_read_twice_a_cent_or_a_day_apart(self):
        first = inv("2026-012", "2026-02-01", "Agence Lumen", 900.0)
        self.done(self.counts(900.01, first, inv("2026-012", "2026-02-01", "Agence Lumen", 900.01)), "2026-012 : déposée 2 fois")
        self.told(self.counts(900.0, first, inv("2026-012", "2026-02-02", "Agence Lumen", 900.0)), "2026-012", "01/02/2026 et 02/02/2026", "comptés une fois", "à vérifier")

    def test_numbers_that_start_again_every_year(self):
        for number in ("F-01", "01"):
            docs = [inv(number, f"{year}-01-05", "Agence Lumen", 500.0) for year in (2025, 2026)]
            for some_order in itertools.permutations(docs):
                self.assertFalse([f for f in self.counts(500.0, *some_order).flags if "une fois" in f])
            self.quiet(self.counts(500.0, *docs, bank(("2026-01-20", f"VIR AGENCE LUMEN F {number}", 500.0), *FEES)))
        other = inv("F-01", "2025-12-20", "Studio Nord", 500.0)             # paid in January: the F-01 of 2026, of another client or amount, is still open
        for still_open in (inv("F-01", "2026-01-05", "Agence Lumen", 500.0), inv("F-01", "2026-01-05", "Studio Nord", 700.0)):
            self.told(self.counts(500.0, other, still_open, bank(("2026-01-10", "VIR STUDIO NORD F-01", 500.0), *FEES)), "1 facture de 2026", "F-01", "à vérifier")

    def test_a_number_read_twice_with_an_unreadable_date(self):
        self.told(self.counts(500.0, inv("F-1", "2026-02-05", "Agence Lumen", 500.0), inv("F-1", "", "Agence Lumen", 500.0), bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 500.0), *FEES)), "F-1", "comptés une fois")

    def test_numbers_that_start_again_every_month_are_real_invoices(self):
        res = self.counts(1500.0, inv("01", "2026-01-15", "Agence Lumen", 500.0), inv("01", "2026-02-15", "Galerie du Port", 700.0), inv("02", "2026-02-18", "Agence Lumen", 300.0))
        self.told(res, "01", "500,00 €", "700,00 €", "à vérifier")
        self.counts(1200.0, inv("01", "2026-01-15", "Agence Lumen", 500.0), inv("01", "2026-02-15", "Agence Lumen", 700.0))
        self.counts(1000.0, inv("01", "2026-01-15", "Agence Lumen", 500.0), inv("01", "2026-02-15", "Agence Lumen", 500.0))

    def test_a_pro_forma_is_not_an_invoice(self):
        self.told(self.counts(1800.0, inv("PRO FORMA 4", "2026-02-01", "Agence Lumen", 1800.0), inv("2026-011", "2026-02-10", "Agence Lumen", 1800.0)), "PRO FORMA 4", "1 800,00 €", "non comptée")

    def test_two_equal_invoices_days_apart_are_said(self):
        for number, date in (("PF-2026-04", "2026-02-01"), ("D-2026-07", "2026-01-02")):
            res = self.counts(3600.0, inv(number, date, "Agence Lumen", 1800.0), inv("2026-011", "2026-02-10", "Agence Lumen", 1800.0))
            self.told(res, number, "2026-011", "même montant", "devis", "à vérifier")
        retainer = self.counts(1800.0, inv("L-31", "2025-12-20", "Agence Lumen", 1800.0), inv("2026-001", "2026-01-20", "Agence Lumen", 1800.0))
        self.assertFalse([f for f in retainer.flags if "même montant" in f], "last year's invoice is not counted")

    def test_a_deposit_not_deducted_from_the_final_invoice_is_said(self):
        deposit, final = inv("F-1", "2026-03-05", "M Clair", 300.0, lines=[("Acompte 30 % prestation", 300.0)]), inv("F-2", "2026-04-05", "M Clair", 1000.0)
        self.told(self.counts(1300.0, deposit, final), "F-1", "F-2", "acompte", "à vérifier")
        for label in ("VIR M CLAIR F-2", "VIR M CLAIR"):
            paid = bank(("2026-03-10", "VIR M CLAIR F-1", 300.0), ("2026-04-20", label, 700.0), *FEES)
            res = self.counts(1000.0, deposit, final, paid)
            self.quiet(res)                                                 # the statement settles it: what is missing on F-2 is the deposit
            self.done(res, "F-2", "acompte F-1 (300,00 €)")
        self.told(self.counts(950.0, deposit, final, bank(("2026-03-10", "VIR M CLAIR F-1", 300.0), ("2026-04-20", "VIR M CLAIR F-2", 650.0), *FEES)), "F-2", "encaissé 650,00 €", "à vérifier")
        paid = bank(("2026-03-10", "VIR M CLAIR F-1", 300.0), ("2026-04-20", "VIR M CLAIR F-2", 700.0), *FEES)
        for other in (inv("F-1", "2026-03-05", "M Clair", 300.0), inv("F-1", "2026-05-05", "M Clair", 300.0, lines=[("Acompte autre mission", 300.0)])):      # a sale, a later deposit
            self.told(self.counts(1000.0, other, final, paid), "F-2", "encaissé 700,00 €", "à vérifier")
        deducted = inv("F-2", "2026-04-05", "M Clair", 700.0, lines=[("Prestation", 1000.0), ("Acompte déjà versé F-1", -300.0)])
        self.assertFalse([f for f in self.counts(1000.0, deposit, deducted).flags if "acompte" in f])

    def test_quote_words_do_not_drop_a_real_invoice(self):
        self.counts(1500.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0, lines=[("Création de logo, selon devis n° D-12", 1000.0)]), inv("F-2", "2026-04-05", "Studio Nord", 500.0))
        self.counts(1500.0, inv("DEV-2026-01", "2026-03-05", "Studio Nord", 1000.0), inv("DEV-2026-02", "2026-04-05", "Studio Nord", 500.0))

    def test_without_a_statement_every_invoice_is_only_supposed_paid(self):
        self.told(self.counts(1000.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0)), "Aucun relevé bancaire", "supposé à la date de facture", "impayée", "à vérifier")
        res = self.counts(1000.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), inv("2025-031", "2025-12-10", "Agence Lumen", 1200.0))
        self.told(res, "Aucun relevé bancaire", "2025-031 manque si le client l'a payée en 2026", "à vérifier")
        self.assertFalse([e for e in res.excluded if "encaissée le" in e], "nobody knows when it was paid")

    def test_a_credit_note_is_never_added(self):
        note = inv("AV-1", "2026-04-05", "Studio Nord", 200.0)
        note.doc_type = "credit_note"                                       # the reader named the document but forgot the flag
        self.counts(800.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), note)
        self.counts(800.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), note, bank(("2026-03-20", "VIR STUDIO NORD F-1", 1000.0), ("2026-04-10", "VIR SEPA STUDIO NORD AV-1", -200.0)))
        self.assertFalse(note.invoice.is_credit_note, "the documents given are not modified")
        negative = inv("AV-1", "2026-04-05", "Studio Nord", -200.0)
        self.quiet(self.counts(800.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), negative, bank(("2026-03-20", "VIR STUDIO NORD F-1", 1000.0), ("2026-04-10", "VIR SEPA STUDIO NORD AV-1", -200.0), *FEES)))
        same_number = [inv("F-1", "2026-03-05", "Agence Lumen", 1000.0), inv("F-1", "2026-04-05", "Agence Lumen", 200.0, credit=True)]
        self.counts(800.0, *same_number, bank(("2026-03-20", "VIR AGENCE LUMEN", 1000.0), ("2026-04-20", "VIR EMIS AGENCE LUMEN", -200.0)))


    def test_a_credit_note_read_as_an_invoice_is_said(self):
        sale = inv("F-1", "2026-03-05", "Studio Nord", 1000.0)
        for note in (inv("AV-1", "2026-04-05", "Studio Nord", 200.0), inv("F-2", "2026-04-05", "Studio Nord", 200.0, lines=[("Avoir sur facture F-1", 200.0)])):
            number = note.invoice.number
            self.told(self.counts(1200.0, sale, note), number, "200,00 €", "avoir", "à vérifier")
            res = self.counts(1000.0, sale, note, bank(("2026-03-20", "VIR STUDIO NORD F-1", 1000.0), ("2026-04-10", f"VIR SEPA STUDIO NORD {number}", -200.0), *FEES))
            self.told(res, number, "avoir", "à vérifier")
            self.assertFalse([f for f in res.flags if "sans encaissement" in f], "said once")
            self.told(res, "Argent rendu", f"VIR SEPA STUDIO NORD {number}", "200,00 €")
        self.assertFalse([f for f in self.counts(300.0, inv("AV-1", "2026-03-05", "Studio Nord", 100.0), inv("AV-2", "2026-04-05", "Studio Nord", 200.0)).flags if "avoir" in f],
                         "a numbering that starts with AV everywhere")


class Platforms(Money):
    """The commission is not deductible; above 15 % nobody can tell it from a partial payment, so the user is asked."""

    def test_a_large_gap_is_a_question(self):
        for payer, amount in (("FIVERR", 800.0), ("COMEUP", 800.0), ("UBER EATS", 638.0), ("WECASA", 638.0), ("STUDENT POP", 638.0), ("EXTRACADABRA", 638.0), ("SHERPADOM", 638.0), ("TRUCKRS", 638.0)):
            res = self.counts(amount, inv("F-1", "2026-10-05", "Studio Nord", 1000.0), bank(("2026-10-20", f"VIR SEPA {payer} F-1", amount), *FEES))
            said = self.told(res, "F-1", "1 000,00 €", "Montant encaissé retenu", f"commission de la plateforme ({payer.split()[0].capitalize()}", "celui de la facture", "à vérifier")
            self.assertNotIn("20 %", said)

    def test_the_new_platforms_are_known_without_an_invoice(self):
        self.told(self.counts(638.0, bank(("2026-10-20", "VIR SEPA WECASA", 638.0), iss=ME)), "Wecasa", "638,00 €", "net de commission", "cotisations")

    def test_one_payout_for_several_invoices(self):
        res = self.counts(88.0, inv("K-1", "2026-02-10", "Mme Aubin", 60.0), inv("K-2", "2026-02-11", "M Clair", 40.0), bank(("2026-02-20", "ETSY PAYMENTS", 88.0), *FEES))
        self.assertNotIn("Ajoutez vos factures", self.told(res, "Etsy", "88,00 €", "trop basse", "factures", "à vérifier"))
        self.told(res, "2 factures de 2026", "100,00 €", "K-1", "K-2", "sauf si elle figure déjà parmi les crédits comptés")

    def test_the_payout_of_a_marketplace_is_sales_not_a_refund(self):
        self.told(self.counts(300.0, bank(("2026-03-20", "VIR SEPA AMAZON PAYMENTS EUROPE", 300.0), *FEES, iss=ME)), "versement de plateforme (Amazon)", "la case est trop basse")

    def test_the_platforms_of_drivers_teachers_and_sellers(self):
        """Not Vinted, which keeps nothing on a sale: test_rules_credits."""
        for name in ("BOLT OPERATIONS OU", "HEETCH SAS", "FREENOW FRANCE", "FREE NOW", "JUST EAT FRANCE", "SQUARE EUROPE LTD", "LEBONCOIN", "ADYEN", "AMAZON SERVICES EUROPE", "TREATWELL", "VIVA WALLET"):
            self.told(self.counts(1920.0, bank(*year_of(f"VIR SEPA {name} PAYOUT", 160.0), *FEES, iss=ME)), "12 versements de plateforme", "si c'est le cas, la case est trop basse", "à vérifier")
        for name in ("SQUARE HABITAT", "FREE MOBILE", "BOLT ET FILS", "ALMA AUBIN", "JUST FOR YOU"):
            res = rules.compute([bank(*year_of(f"VIR SEPA {name}", 160.0), *FEES, iss=ME)], 2026, vl=False)
            self.assertFalse([f for f in res.flags if "plateforme" in f], name)

    def test_the_platform_is_read_on_every_export(self):
        poor, rich = bank(("2026-03-12", "VERSEMENT", 985.0), *FEES, file="export.csv"), bank(("2026-03-12", "VIR STRIPE F-1", 985.0), *FEES)
        for files in ([rich], [rich, poor], [poor, rich]):
            self.quiet(self.counts(1000.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), *files))

    def test_a_fee_billed_to_the_client_is_asked(self):
        """The platform may have billed it itself, and then it is not turnover (URSSAF, fiche plateformes n° 03)."""
        lines = [("Mission", 1000.0), ("Frais de service Malt à la charge du client", 40.0)]
        res = self.counts(1040.0, inv("F-1", "2026-03-05", "Studio Nord", 1040.0, lines=lines), bank(("2026-03-12", "VIR MALT F-1", 1000.0), *FEES))
        self.told(res, "F-1", "40,00 €", "Frais de service Malt", "1 000,00 €", "à vérifier")
        self.quiet(self.counts(1040.0, inv("F-1", "2026-03-05", "Studio Nord", 1040.0, lines=[("Mission", 1000.0), ("Frais de déplacement", 40.0)]), bank(("2026-03-12", "VIR MALT F-1", 1000.0), *FEES)))

    def test_sessions_at_one_price_are_worth_their_price(self):
        sales = [inv(f"F-{m}", f"2026-{m:02d}-05", "Mme Aubin", 60.0) for m in range(1, 5)]
        payouts = [(f"2026-{m:02d}-08", "STRIPE PAYMENTS EUROPE", 58.85) for m in range(1, 5)]
        self.told(self.counts(240.0, *sales, bank(*payouts, *FEES)), "4 factures payées par Stripe", "4,60 €", "à confirmer")
        res = self.counts(180.0, *sales, bank(*payouts[:3], *FEES))
        self.told(res, "3 factures payées par Stripe", "à confirmer")
        self.told(res, "1 facture de 2026", "F-4", "sans encaissement trouvé")
        self.told(self.counts(235.4, *sales[:3], bank(*payouts, *FEES)), "4 versements de plateforme", "sans facture correspondante")      # one of them pays something else

    def test_many_commissions_are_one_sentence(self):
        docs = [inv(f"F-{m}", f"2026-{m:02d}-01", "Studio Nord", 100.0 * m) for m in range(1, 7)]
        res = self.counts(2100.0, *docs, bank(*[(f"2026-{m:02d}-08", f"STRIPE F-{m}", 97.0 * m) for m in range(1, 7)], *FEES))
        self.done(res, "commission", "6 factures", "63,00 €")

    def test_a_usual_fee_on_a_named_invoice_is_not_a_question(self):
        self.quiet(self.counts(1000.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), bank(("2026-03-12", "VIR STRIPE F-1", 984.75), *FEES)))
        self.told(self.counts(1000.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), bank(("2026-03-12", "VIR SEPA MALT F-1", 900.0), *FEES)), "F-1", "100,00 €", "commission", "à vérifier")
        self.told(self.counts(1000.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), bank(("2026-03-12", "VIR STRIPE PAYMENTS", 984.75), *FEES)), "F-1", "15,25 €", "à confirmer")

    def test_an_invoice_in_dollars_is_worth_the_euros_received(self):
        dollars = inv("INV-0009", "2026-05-06", "Contoso Inc", 3000.0, notes=["Facture en USD : le montant à déclarer est celui reçu en euros, à vérifier sur votre relevé."])
        res = self.counts(2741.3, dollars, bank(("2026-05-12", "STRIPE PAYMENTS EUROPE INV-0009", 2741.3), *FEES))
        self.told(res, "INV-0009", "2 741,30 €", "en devise", "Stripe", "commission", "à vérifier")
        res = self.counts(2741.3, dollars, bank(("2026-05-12", "VIR CONTOSO INV-0009", 2741.3), *FEES))
        self.quiet(res)
        self.done(res, "INV-0009", "2 741,30 €", "en devise")
        self.told(self.counts(2741.3, dollars, bank(("2026-05-12", "STRIPE PAYMENTS EUROPE", 2741.3), *FEES)), "Stripe", "2 741,30 €", "sans facture correspondante")

    def test_the_currency_of_an_invoice_is_enough_without_the_note_of_its_reader(self):
        dollars = inv("INV-0009", "2026-05-06", "Contoso Inc", 3000.0)
        dollars.invoice.currency = "USD"
        self.told(self.counts(2741.3, dollars, bank(("2026-05-12", "STRIPE PAYMENTS EUROPE INV-0009", 2741.3), *FEES)), "INV-0009", "en devise", "à vérifier")
        self.told(self.counts(0, dollars), "INV-0009", "USD", "non comptée", "relevé")      # nothing gives the euros received

    def test_a_payout_next_to_an_ordinary_transfer_is_not_all_commission(self):
        res = self.counts(950.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0), bank(("2026-03-12", "VIR STRIPE F-1", 450.0), ("2026-03-14", "VIR STUDIO NORD F-1", 500.0), *FEES))
        self.told(res, "F-1", "encaissé 950,00 €", "à vérifier")


class AroundNewYear(Money):
    """A cheque counts the day it is received and a card payment the day the platform takes it, not the day the bank shows it."""

    def test_a_cheque_or_a_payout_credited_in_january_is_a_question(self):
        for label in ("REMISE CHEQUE K-9", "STRIPE PAYOUT K-9"):
            res = self.counts(0, inv("K-9", "2026-12-15", "Studio Nord", 2400.0), bank(("2026-12-02", "FRAIS", -3.0), ("2027-01-06", label, 2400.0)))
            self.told(res, "2 400,00 €", "06/01/2027", "chèque", "31/12/2026", "à vérifier")
            res = self.counts(900.0, inv("K-31", "2025-12-15", "Studio Nord", 900.0), bank(("2026-01-05", label.replace("K-9", "K-31"), 900.0), *FEES))
            self.told(res, "900,00 €", "05/01/2026", "chèque", "31/12/2025", "à vérifier")
        self.told(self.counts(500.0, bank(("2026-06-05", "VIR SEPA STUDIO NORD", 500.0), ("2027-01-06", "REMISE CHEQUE 12", 2400.0), iss=ME)), "2 400,00 €", "chèque", "31/12/2026")

    def test_a_payout_of_january_has_two_readings(self):
        res = self.counts(1000.0, inv("F-1", "2025-12-10", "Studio Nord", 1000.0), bank(("2026-01-04", "VIR STRIPE F-1", 985.0), *FEES))
        self.told(res, "985,00 €", "Urssaf", "versement", "impôts", "BNC", "2025", "à vérifier")

    def test_a_platform_that_pays_late_in_january(self):
        for day in ("15", "16", "31"):
            res = self.counts(500.0, inv("F-1", "2026-12-10", "Agence Lumen", 1000.0), inv("F-2", "2026-04-05", "Studio Nord", 500.0), bank(("2026-04-20", "VIR STUDIO NORD F-2", 500.0), (f"2027-01-{day}", "VIR MALT F-1", 900.0), *FEES))
            self.told(res, "900,00 €", f"{day}/01/2027", "31/12/2026", "à vérifier")
        self.quiet(self.counts(1000.0, inv("F-1", "2026-01-10", "Agence Lumen", 1000.0), bank(("2026-01-20", "VIR STRIPE F-1", 985.0), *FEES)))

    def test_an_ordinary_transfer_in_january_is_not(self):
        res = self.counts(500.0, inv("K-8", "2026-06-05", "Studio Nord", 500.0), inv("K-9", "2026-12-15", "Studio Nord", 2400.0),
                          bank(("2026-06-20", "VIR STUDIO NORD K-8", 500.0), ("2027-01-06", "VIR STUDIO NORD K-9", 2400.0), *FEES))
        self.assertIn("K-9 : encaissée le 06/01/2027, hors 2026", res.excluded)
        self.quiet(res)

    def test_a_payment_dated_long_before_its_invoice_is_said(self):
        sale = inv("F-1", "2026-09-05", "Studio Nord", 500.0)
        res = self.counts(0, sale, bank(("2025-09-20", "VIR STUDIO NORD F-1", 500.0), *FEES))
        self.told(res, "F-1", "facture du 05/09/2026", "payée le 20/09/2025", "à vérifier")
        res = self.counts(400.0, sale, bank(("2025-01-20", "VIR STUDIO NORD F-1", 100.0), ("2026-09-20", "VIR STUDIO NORD F-1", 400.0), *FEES))
        self.told(res, "F-1", "facture du 05/09/2026", "payée le 20/01/2025", "à vérifier")
        self.quiet(self.counts(0, inv("F-1", "2026-01-05", "Studio Nord", 500.0), bank(("2025-12-20", "VIR STUDIO NORD F-1", 500.0), *FEES)))      # a deposit in December

    def test_an_invoice_paid_in_three_parts_over_two_years(self):
        res = self.counts(600.0, inv("F-1", "2026-11-05", "Studio Nord", 900.0), bank(("2026-11-20", "VIR STUDIO NORD F-1 1/3", 300.0), ("2026-12-20", "VIR STUDIO NORD F-1 2/3", 300.0), ("2027-01-20", "VIR STUDIO NORD F-1 3/3", 300.0), *FEES))
        self.done(res, "F-1", "en plusieurs fois", "300,00 € hors 2026")

    def test_each_part_of_a_payment_keeps_its_date(self):
        lines = bank(("2026-03-20", "VIR STUDIO NORD ACOMPTE F-1", 360.0), ("2026-04-20", "VIR STUDIO NORD F-1", 840.0), *FEES)
        res = self.counts(1000.0, inv("F-1", "2026-03-05", "Studio Nord", 1000.0, vat=20), lines, urssaf(("T1", 300.0), ("T2", 700.0)))
        self.assertEqual([(r.date, round(r.amount_ht, 2)) for r in res.receipts], [("2026-03-20", 300.0), ("2026-04-20", 700.0)])
        self.quiet(res)                                                     # the quarters are the ones declared to URSSAF

    def test_credits_of_another_year_are_mentioned(self):
        self.done(self.counts(800.0, bank(("2025-12-20", "VIR SEPA STUDIO NORD", 700.0), ("2026-06-20", "VIR SEPA STUDIO NORD", 800.0), ("2027-01-20", "VIR SEPA STUDIO NORD", 900.0), iss=ME)), "700,00 €", "900,00 €", "2025", "2027")


class MoneyThatWentBack(Money):
    def test_a_bounced_cheque_is_not_a_receipt(self):
        res = self.counts(700.0, inv("F-1", "2026-03-05", "Mme Aubin", 400.0), inv("F-2", "2026-04-05", "M Clair", 700.0),
                          bank(("2026-03-20", "REMISE CHEQUE 0001234", 400.0), ("2026-03-29", "CHEQUE IMPAYE 0001234", -400.0), ("2026-04-20", "VIR M CLAIR F-2", 700.0)))
        self.told(res, "CHEQUE IMPAYE 0001234", "REMISE CHEQUE 0001234", "400,00 €", "à vérifier")

    def test_a_bounced_cheque_paid_again(self):
        """The bank took the 300 € back, then the client paid by transfer or by another cheque: 300 € came in once."""
        due = inv("F-1", "2026-03-02", "Agence Lumen", 900.0), inv("F-2", "2026-05-02", "M. Paul Garnier", 300.0)
        paid = ("2026-03-12", "VIR AGENCE LUMEN F-1", 900.0)
        for put, back, again in itertools.product(("REMISE CHEQUE 0045", "REMISE CHEQUES", "REMISE CHQ M GARNIER"), ("CHEQUE REJETE 0045", "IMPAYE CHQ 0045", "REJET CHEQUE SANS PROVISION"),
                                                 ("VIR M PAUL GARNIER F-2", "VIR M PAUL GARNIER", "VIR M PAUL GARNIER REMPLACE CHEQUE REJETE", "REMISE CHEQUE 0045", "REMISE CHEQUE 0046")):
            with self.subTest(put=put, back=back, again=again):
                res = self.counts(1200.0, *due, bank(paid, ("2026-05-20", put, 300.0), ("2026-05-28", back, -300.0), ("2026-06-15", again, 300.0), *FEES, iss=ME))
                self.told(res, f"« {put} » du 20/05/2026", f"« {back} »", "non compté", "à vérifier")

    def test_a_cheque_that_the_papers_do_not_undo(self):
        put = ("2026-05-20", "REMISE CHEQUE 0045", 300.0)
        for why, amount, *lines in (("another amount", 300.0, put, ("2026-05-28", "CHEQUE REJETE 0045", -280.0)), ("a fee", 300.0, put, ("2026-05-28", "FRAIS REJET CHEQUE", -300.0)),
                                    ("a cheque of the user", 300.0, put, ("2026-05-28", "CHEQUE 0045", -300.0)), ("before the deposit", 300.0, put, ("2026-05-12", "CHEQUE REJETE 0044", -300.0)),
                                    ("a transfer", 300.0, ("2026-05-20", "VIR AGENCE LUMEN", 300.0), ("2026-05-28", "CHEQUE REJETE 0045", -300.0)), ("two deposits, one rejected", 300.0, put, ("2026-05-22", "REMISE CHEQUE 0046", 300.0), ("2026-05-28", "CHEQUE REJETE 0045", -300.0)),
                                    ("the end of the year", 300.0, ("2026-12-22", "REMISE CHEQUE 0045", 300.0), ("2027-01-05", "CHEQUE REJETE 0045", -300.0))):
            with self.subTest(why):
                self.counts(amount, bank(*lines, *FEES, iss=ME))
        res = self.counts(300.0, bank(put, ("2026-05-22", "REMISE CHEQUE 0046", 300.0), ("2026-05-28", "CHEQUE REJETE 0045", -300.0), *FEES, iss=ME))
        self.assertEqual([a["label"] for a in res.aside], ["REMISE CHEQUE 0045"])

    def test_a_partial_refund_in_a_statement_alone_is_said(self):
        res = self.counts(1500.0, bank(("2026-03-20", "VIR AGENCE LUMEN", 1200.0), ("2026-03-22", "VIR STUDIO NORD", 300.0), ("2026-04-20", "VIR SORTANT REMBOURSEMENT AGENCE LUMEN", -300.0), *FEES, iss=ME))
        self.told(res, "REMBOURSEMENT AGENCE LUMEN", "300,00 €", "à vérifier")

    def test_a_refund_that_names_the_invoice_or_the_client_only(self):
        for label in ("REMBOURSEMENT F-1", "VIR REMBOURSEMENT AGENCE LUMEN"):
            res = self.counts(1000.0, inv("F-1", "2026-03-05", "Agence Lumen", 1000.0), inv("F-2", "2026-03-05", "Studio Nord", 10.0), bank(("2026-03-20", "VIR AGENCE LUMEN F-1", 990.0), ("2026-03-21", "VIR STUDIO NORD F-2", 10.0), ("2026-04-20", label, -300.0), *FEES))
            self.told(res, label, "300,00 €", "à vérifier")
        self.quiet(self.counts(10.0, inv("F-2", "2026-03-05", "Studio Nord", 10.0), bank(("2026-03-21", "VIR STUDIO NORD F-2", 10.0), ("2026-04-20", "REMBOURSEMENT TROP PERCU PAPETERIE FICTIVE", -300.0), *FEES)))

    def test_a_supplier_whose_numbers_look_like_the_user_s_is_not_a_refund(self):
        self.quiet(self.counts(700.0, inv("2026-003", "2026-04-05", "M Clair", 700.0), bank(("2026-04-20", "VIR M CLAIR 2026-003", 700.0), ("2026-05-05", "VIR PAPETERIE FICTIVE FACTURE 2026-003", -90.0), *FEES)))

    def test_the_user_s_own_loan_is_not_a_refund(self):
        self.quiet(self.counts(700.0, inv("F-2", "2026-04-05", "M Clair", 700.0), bank(("2026-04-20", "VIR M CLAIR F-2", 700.0), ("2026-05-05", "REMBOURSEMENT PRET 8123", -210.0), *FEES)))


class HalfOfANameAndAnotherNumber(Money):
    """The amount and one word of a name are not a proof, nor is a transfer that quotes another invoice."""
    def test_the_refund_of_a_credit_note(self):
        for client, label in (("Mme Anne Leroy", "CB LEROY MERLIN 20/04"), ("Studio Orange", "PRLV SEPA ORANGE SA"), ("M. Paul Martin", "VIR SEPA EMIS MARTIN IMMOBILIER LOYER AVRIL"), ("Théâtre du Livret", "VIR VERS LIVRET A CLARA EXEMPLAIRE"),
                              ("Leroy Merlin", "CB LEROY MERLIN 20/04")):
            docs = inv("F-1", "2026-03-01", client, 1000.0), inv("AV-2", "2026-04-01", client, 60.0, credit=True)
            paid = ("2026-03-10", f"VIR SEPA RECU {client.upper()} F-1", 1000.0)
            self.told(self.counts(1000.0, *docs, bank(paid, ("2026-04-20", label, -60.0), *FEES, iss=ME)), "avoir sans remboursement trouvé", "AV-2")
        for label in ("VIR SEPA EMIS MME ANNE LEROY", "VIR LEROY", "VIR LEROY REMBOURSEMENT COURS", "CHEQUE 123 MME LEROY", "REMBOURSEMENT CB ANNE LEROY"):
            docs = inv("F-1", "2026-03-01", "Mme Anne Leroy", 1000.0), inv("AV-2", "2026-04-01", "Mme Anne Leroy", 60.0, credit=True)
            self.quiet(self.counts(940.0, *docs, bank(("2026-03-10", "VIR SEPA MME ANNE LEROY F-1", 1000.0), ("2026-04-20", label, -60.0), *FEES, iss=ME)))

    def unpaid(self, client, label, amount=380.0):
        return rules.compute([inv("F-1", "2026-05-20", client, 380.0), inv("F-2", "2026-02-01", "Agence Lumen", 500.0), bank(("2026-02-10", "VIR SEPA AGENCE LUMEN F-2", 500.0), ("2026-06-12", label, amount), *FEES, iss=ME)], 2026, vl=False)

    def test_the_payment_of_an_invoice(self):
        for client, label in (("Mme Anne Leroy", "VIR SEPA LEROY MERLIN REMBOURSEMENT"), ("M. Paul Martin", "VIR MARTIN IMMOBILIER DEPOT DE GARANTIE")):
            res = self.unpaid(client, label)
            self.assertEqual(res.boxes, {"5HQ": 500.0}, label)
            self.told(res, label, "non compté", "à vérifier")
            self.told(res, "F-1", "sans encaissement trouvé")
        for client, label in (("Mme Anne Leroy", "VIR SEPA LEROY MERLIN"), ("Mme Lea Royer", "VIR MARC ROYER CADEAU"), ("Mme Anne Leroy", "VIR MAIF SINISTRE LEROY")):          # her last name, whoever pays, and nobody else's
            res = self.unpaid(client, label)
            self.assertEqual(res.boxes, {"5HQ": 880.0})
            self.told(res, f"F-1 et « {label} »", "à confirmer")

    def test_a_client_who_writes_less_than_their_name(self):
        for client, label in (("Mme Anne Leroy", "VIR LEROY"), ("Mme Anne Leroy", "VIR MME LEROY SEANCE MARS"), ("Mme Anne Leroy", "VIR A LEROY PRESTATION"), ("Agence Lumen", "VIR LUMEN SOLDE SITE"), ("Mme Anne Leroy", "VIR LEROY ANNE ET PAUL"), ("SARL Leroy Peinture", "VIR SEPA LEROY PEINTURE")):
            res = self.unpaid(client, label)
            self.assertEqual(res.boxes, {"5HQ": 880.0}, label)
            self.quiet(res)

    def test_a_transfer_that_quotes_an_invoice_that_is_not_in_the_pile(self):
        shop = Issuer("Clara Exemplaire", "Vente et réparation de vélos", "")
        docs = inv("F-1", "2026-05-05", "Agence Lumen", 500.0, cat="BIC_VENTES", iss=shop), inv("F-9", "2026-05-05", "Studio Pavot", 80.0, cat="BIC_SERVICES", iss=shop)
        both = lambda *lines: rules.compute([*docs, bank(("2026-05-20", "VIR SEPA STUDIO PAVOT F-9", 80.0), *lines, *FEES, iss=ME)], 2026, vl=False)
        for lines in ([("VIR SEPA AGENCE LUMEN F-7", 500.0)], [("VIR SEPA AGENCE LUMEN FACTURE F-7 REPARATION", 500.0)], [("VIR SEPA AGENCE LUMEN FACTURE 2026-007", 500.0)], [("VIR SEPA AGENCE LUMEN F-7", 300.0), ("VIR SEPA AGENCE LUMEN F-8", 200.0)]):
            res = both(*[("2026-06-2" + str(k), *l) for k, l in enumerate(lines)])
            self.assertEqual(res.boxes, {"5KP": 580.0} if "REPARATION" in lines[0][0] else {"5KO": 500.0, "5KP": 80.0}, "what the wording names, else what this client has bought")
            self.told(res, "F-1", "sans encaissement trouvé")
            self.told(res, f"« {lines[0][0]} »", "sans facture correspondante")
        for label in ("VIR SEPA AGENCE LUMEN FACTURE 1", "VIR SEPA AGENCE LUMEN FACTURE DU 05/05/2026", "VIR SEPA AGENCE LUMEN FACTURE MAI 2026", "VIR SEPA RECU /DE AGENCE LUMEN /MOTIF FACTURE /REF 88123",
                      *(f"VIR SEPA AGENCE LUMEN FACTURE {x}" for x in ("BANQUE 30004", "CPT 00020312345", "TRN 1Z9988", "REFDO KDO77AB12", "DEVIS 118", "CONTRAT 4521", "CLIENT 210", "500 EUR", "DU 5 MAI"))):
            res = both(("2026-06-20", label, 500.0))
            self.assertEqual(res.boxes, {"5KO": 500.0, "5KP": 80.0}, label)
            self.quiet(res)


class WhatALabelSaysOfAnInvoice(Money):
    LUMEN = inv("F-2026-004", "2026-05-05", "Agence Lumen", 1000.0)

    def test_our_number_however_it_is_cut_or_written(self):
        for quoted in ("F-2026-004", "F2026004", "2026-004", "F26004", "26-004", "F-2026-0", "FACTURE 4", "FACT N 004"):
            with self.subTest(quoted):
                self.quiet(self.counts(1000.0, self.LUMEN, bank(("2026-05-20", f"VIR SEPA AGENCE LUMEN {quoted}", 1000.0), *FEES)))

    def test_another_number_of_ours_is_not_this_one(self):
        for quoted in ("F-2026-007", "F2026007", "FACTURE 2026-007", "FACTURE F-2026-0071"):
            with self.subTest(quoted):
                res = self.counts(1000.0, self.LUMEN, bank(("2026-05-20", f"VIR SEPA AGENCE LUMEN {quoted}", 1000.0), *FEES))
                self.told(res, "F-2026-004", "sans encaissement trouvé")

    def test_two_payments_that_quote_the_quote(self):
        paid = [("2026-05-20", "VIR SEPA AGENCE LUMEN DEVIS 118 ACOMPTE", 300.0), ("2026-06-20", "VIR SEPA AGENCE LUMEN DEVIS 118 SOLDE", 700.0)]
        self.quiet(self.counts(1000.0, self.LUMEN, bank(*paid, *FEES)))

    def test_a_couple_with_the_last_name_first(self):
        bill = inv("F-1", "2026-05-05", "Mme Julie Dupont", 380.0)
        self.quiet(self.counts(380.0, bill, bank(("2026-05-20", "VIR SEPA M OU MME DUPONT PIERRE", 380.0), *FEES)))
        self.told(self.counts(380.0, inv("F-1", "2026-05-05", "Mme Anne Leroy", 380.0), bank(("2026-05-20", "VIR SEPA LEROY MERLIN", 380.0), *FEES)), "LEROY MERLIN", "à confirmer")

    def test_the_same_price_before_and_after_the_vat(self):
        """60 € in March without VAT, 60 € in June with it: one payment, and the box is 60 or 50."""
        march, june = inv("F-1", "2026-03-01", "Agence Lumen", 60.0), inv("F-2", "2026-06-01", "Agence Lumen", 50.0, vat=20.0)
        said = self.told(self.counts(60.0, march, june, bank(("2026-06-20", "VIR AGENCE LUMEN", 60.0), *FEES)), "F-1 et F-2", "60,00 €", "baisse de 10,00 €", "à vérifier")
        self.assertIn("un seul paiement trouvé", said)
        self.quiet(self.counts(110.0, march, june, bank(("2026-03-20", "VIR AGENCE LUMEN", 60.0), ("2026-06-20", "VIR AGENCE LUMEN", 60.0), *FEES)))
        named = self.counts(50.0, march, june, bank(("2026-06-20", "VIR AGENCE LUMEN F-2", 60.0), *FEES))
        self.assertFalse([f for f in named.flags if "un seul paiement trouvé" in f], named.flags)

    def test_families_who_pay_one_half_and_the_urssaf_the_other(self):
        bills = [inv(f"F-{k}", f"2026-03-0{k}", c, 100.0) for k, c in ((1, "Mme Julie Dupont"), (2, "M. Paul Martin"))]
        halves = [("2026-03-10", "VIR SEPA MME JULIE DUPONT F-1", 50.0), ("2026-03-11", "VIR SEPA M PAUL MARTIN F-2", 50.0)]
        res = self.counts(200.0, *bills, bank(*halves, ("2026-03-20", "VIR URSSAF AVANCE IMMEDIATE", 100.0), *FEES))
        self.told(res, "100,00 €", "versés par l'Urssaf", "AVANCE IMMEDIATE", "à confirmer")
        self.assertEqual(len([f for f in res.flags if not f.startswith(EVERY_DOSSIER)]), 1, res.flags)
        res = self.counts(100.0, *bills, bank(*halves, *FEES))
        self.assertNotIn("Urssaf", self.told(res, "2 factures encaissées en partie", "100,00 € HT", "à vérifier"))
        self.told(self.counts(50.0, bills[0], bank(halves[0], *FEES)), "F-1 : facture 100,00 € HT, encaissé 50,00 € HT")      # one alone keeps its sentence


class OneTransferForManyInvoices(Money):
    def test_the_invoices_of_a_month_or_from_one_to_another(self):
        for n, label in ((4, "VIR SEPA LINGUA VERTE FACTURES MARS"), (6, "VIR SEPA LINGUA VERTE"), (6, "VIR SEPA LINGUA VERTE F-1 A F-6"), (14, "VIR SEPA LINGUA VERTE")):
            docs = [inv(f"F-{k}", f"2026-03-{k:02d}", "Lingua Verte", 100.0 + 10 * k) for k in range(1, n + 1)]
            later = inv("F-90", "2026-03-30", "Lingua Verte", 77.0)
            due = sum(d.invoice.total_ht for d in docs)
            self.quiet(self.counts(due, *docs, bank(("2026-04-05", label, due), *FEES)))
            self.told(self.counts(due, *docs, later, bank(("2026-04-05", label, due), *FEES)), "1 facture de 2026 sans encaissement", "F-90")
        docs = [inv(f"F-{k}", f"2026-03-{k:02d}", "Lingua Verte", 100.0) for k in range(1, 5)]
        self.told(self.counts(390.0, *docs, bank(("2026-04-05", "VIR SEPA LINGUA VERTE", 390.0), *FEES)), "sans facture correspondante")


class TheSamePriceEveryYear(Money):
    def test_last_year_s_invoice_does_not_take_this_year_s_payment(self):
        docs = [inv(f"{y}-08", f"{y}-08-01", "Agence Lumen", 500.0) for y in (2025, 2026)]
        self.quiet(self.counts(500.0, *docs, bank(("2026-08-12", "VIR AGENCE LUMEN", 500.0), *FEES)))
        self.quiet(self.counts(500.0, *docs, bank(("2025-08-10", "VIR AGENCE LUMEN", 500.0), ("2026-08-12", "VIR AGENCE LUMEN", 500.0), *FEES)))
        self.quiet(self.counts(500.0, docs[0], bank(("2026-01-12", "VIR AGENCE LUMEN", 500.0), *FEES)))              # paid late, and nothing else to pay
        months = [inv(f"F-{m}", f"2026-{m:02d}-01", "Agence Lumen", 500.0) for m in (4, 5, 6)]                          # late by a month: the oldest first
        self.told(self.counts(1000.0, *months, bank(("2026-06-05", "VIR AGENCE LUMEN", 500.0), ("2026-07-05", "VIR AGENCE LUMEN", 500.0), *FEES)), "1 facture de 2026 sans encaissement", "F-6")


class TheRegisterAndTheRefunds(Money):
    def test_the_receipts_before_the_refunds(self):
        docs = [inv("F-1", "2026-01-10", "Agence Lumen", 1000.0), inv("F-2", "2026-02-10", "Studio Pavot", 500.0), inv("AV-1", "2026-03-01", "Studio Pavot", 500.0, credit=True),
                bank(("2026-01-20", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-02-20", "VIR STUDIO PAVOT F-2", 500.0), ("2026-03-05", "VIR EMIS STUDIO PAVOT AV-1", -500.0), *FEES)]
        book = lambda *lines: bank(*lines, file="livre.csv", kind="receipts_ledger")
        both = ("2026-01-20", "Agence Lumen F-1", 1000.0), ("2026-02-20", "Studio Pavot F-2", 500.0)
        self.quiet(self.counts(1000.0, *docs, book(*both)))
        self.quiet(self.counts(1000.0, *docs, book(*both, ("2026-03-05", "Remboursement Studio Pavot", -500.0))))
        self.told(self.counts(1000.0, *docs, book(*both, ("2026-04-05", "Mme Aubin, espèces", 60.0))), "Livre des recettes", "1 560,00 €", "à vérifier")


class PlatformsAtNewYear(Money):
    def test_only_a_bnc_has_a_rule_of_its_own(self):
        def asks(activity, cat, label):
            res = rules.compute([inv("F-1", "2026-02-01", "Agence Lumen", 500.0, cat=cat, iss=Issuer("Clara Exemplaire", activity, "")), bank(("2026-02-10", "VIR AGENCE LUMEN F-1", 500.0), ("2026-01-05", label, 400.0), *FEES)], 2026, vl=False)
            return bool([f for f in res.flags if "31/12/2025" in f and label in f])
        self.assertFalse(asks("Chauffeur VTC (prestation de services BIC)", "BIC_SERVICES", "VIR UBER BV"))
        self.assertTrue(asks("Chauffeur VTC (prestation de services BIC)", "BIC_SERVICES", "REMISE CHEQUE 554"))
        self.assertTrue(asks("Consultante (BNC)", "BNC", "VIR MALT COMMUNITY"))
        self.assertTrue(asks("Prestations", "UNKNOWN", "VIR MALT COMMUNITY"))


class ManyCreditsWithoutAnInvoiceOfOnePayer(Money):
    def test_a_payer_who_comes_back_does_not_hide_the_others(self):
        res = self.counts(500.0 + 213 + sum(1500 + m for m in range(1, 13)), inv("F-1", "2026-02-01", "Agence Lumen", 500.0),
                          bank(("2026-02-10", "VIR SEPA AGENCE LUMEN F-1", 500.0), ("2026-07-02", "VIR SEPA IMPRIMERIE VAUBAN", 213.0), *[(f"2026-{m:02d}-27", "VIR SEPA TRANSPORTS MODELES SARL", 1500.0 + m) for m in range(1, 13)]))
        self.told(res, "« VIR SEPA TRANSPORTS MODELES SARL » (12 fois, 18 078,00 €)", "« VIR SEPA IMPRIMERIE VAUBAN » du 02/07/2026 (213,00 €)")


class ManyCreditsWithoutAnInvoice(Money):
    def test_one_sentence_for_all_with_the_largest_first(self):
        lines = [(f"2026-{m:02d}-15", f"VIR SEPA CLIENT NUMERO {m}", 10.0 * m) for m in range(1, 13)]
        said = self.told(self.counts(1780.0, inv("F-1", "2026-02-05", "Agence Lumen", 1000.0), bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 1000.0), *lines)), "sans facture correspondante", "12 crédits", "780,00 €")
        self.assertIn("CLIENT NUMERO 12", said)
        self.assertNotIn("CLIENT NUMERO 1 ", said)

    def test_a_grant_is_in_the_sentence_and_a_loan_is_left_out(self):
        res = self.counts(2500.0, inv("F-1", "2026-02-05", "Agence Lumen", 1000.0), bank(("2026-02-20", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-03-10", "VIR ADIE MICROCREDIT", 5000.0), ("2026-04-10", "VIR REGION FICTIVE SUBVENTION", 1500.0)))
        self.told(res, "REGION FICTIVE SUBVENTION", "1 500,00 €", "une subvention est une recette de l'année", "à vérifier")
        self.assertEqual([a["why"] for a in res.aside if a["label"] == "VIR ADIE MICROCREDIT"], ["prêt ou crédit, d'après le libellé"])


class NothingIsModified(Money):
    def test_the_documents_given_are_left_as_they_were(self):
        docs = [inv("F-1", "2026-02-05", "Agence Lumen", 1000.0, vat=0.2, ttc=1200.0, lines=[("Audit", 400.0)]), inv("AV-1", "2026-03-05", "Agence Lumen", 100.0, credit=True),
                bank(("2026-02-20", "VIR SEPA RECU /DE AGENCE LUMEN", 1200.0)), bank(("2026-02-20", "AGENCE LUMEN F-1", 1200.0), ("2026-05-20", "VIR SEPA GALERIE", 60.0), file="b.csv")]
        before = copy.deepcopy(docs)
        first = rules.compute(docs, 2026, vl=False).to_dict()
        self.assertEqual(docs, before)
        self.assertEqual(rules.compute(docs, 2026, vl=False).to_dict(), first)

    def test_a_large_pile_is_quick(self):
        busy = [bank(*[(f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}", f"VIR SEPA CLIENT {i % 977} REF {i}", 10.0 + i % 50) for i in range(5000)], file=f"{k}.csv", iss=ME) for k in range(2)]
        started = time.process_time()
        rules.compute(monthly() + busy, 2026, vl=False)
        self.assertLess(time.process_time() - started, 5)


if __name__ == "__main__":
    unittest.main()
