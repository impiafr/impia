"""A credit note deducted from the payment of an invoice of another activity, and clients whose own name holds the name of a platform.
Seam: rules.compute, and the page for what is read there. The boxes were worked out on paper first. Names, numbers and amounts are fictitious."""
import re
import unittest
from pipeline import report, rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap

ME = Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "")
MIXED = Issuer("Clara EXEMPLAIRE", "Réparatrice de vélos : vente de pièces + main-d'œuvre", "")
EVERY_DOSSIER = ("Case 5HY", "Aucun document URSSAF", "Versement libératoire")      # said whatever the money looks like
SALE, WORK = ("Pneus", "BIC_VENTES"), ("Main-d'œuvre", "BIC_SERVICES")
FEES = [("2026-01-02", "FRAIS TENUE DE COMPTE", -3.0), ("2026-12-28", "FRAIS TENUE DE COMPTE", -3.0)]      # a statement of the whole year


def inv(number, date, ht, *lines, client="Agence Lumen", iss=MIXED, vat=0.0, credit=None):
    """`lines`: one (label, category) for the whole amount, or several (label, category, amount). A number in AV is a credit note."""
    credit = number.startswith("AV") if credit is None else credit
    lines = [InvoiceLine(l[0], l[2] if len(l) > 2 else ht, l[1]) for l in lines or [("Mission", "BNC")]]
    return Document(f"{number}.pdf", "credit_note" if credit else "invoice", iss, invoice=Invoice(number, date, client, lines, ht, vat, round(ht * (1 + vat / 100), 2), credit))


def bank(*lines, file="releve.pdf", fees=True):
    return Document(file, "bank_statement", Issuer(), bank=BankStatement(2026, [BankLine(*l) for l in (*lines, *(FEES if fees else ()))]))


def urssaf(*quarters):
    return Document("urssaf.pdf", "urssaf_recap", MIXED, urssaf=UrssafRecap(2026, False, [UrssafQuarter(*q) for q in quarters]))


F1, F2, AV = inv("F-1", "2026-02-01", 500.0, SALE), inv("F-2", "2026-03-01", 1000.0, WORK), inv("AV-1", "2026-02-20", 200.0, SALE)
PAID_1, PAID_2 = ("2026-02-05", "VIR AGENCE LUMEN F-1", 500.0), ("2026-04-05", "VIR AGENCE LUMEN F-2", 800.0)


class Case(unittest.TestCase):
    def boxes(self, want, *docs, vl=False, **kw):
        res = rules.compute(list(docs), 2026, vl=vl, **kw)
        self.assertEqual({k: round(v, 2) for k, v in res.boxes.items()}, want, res.flags + res.info)
        self.adds_up(res)
        return res

    def adds_up(self, res):
        """The list of the page adds up to the boxes, a category under zero has no box, and no box is negative."""
        sums = {}
        for r in res.receipts:
            sums[r.category] = sums.get(r.category, 0) + r.amount_ht
        self.assertEqual(sorted(round(a, 2) for a in sums.values() if a >= 0.005), sorted(res.boxes.values()))
        self.assertTrue(all(v > 0 for v in res.boxes.values()))

    def told(self, res, *words):
        hits = [f for f in res.flags if all(w in f for w in words)]
        self.assertEqual(len(hits), 1, f"{words} in {res.flags}")
        return hits[0]

    def quiet(self, res):
        self.assertEqual([f for f in res.flags if not f.startswith(EVERY_DOSSIER)], [])

    def offset(self, res, *words):
        """One sentence says that the box was deduced, and nothing else is asked."""
        self.told(res, "Avoir déduit du paiement d'une facture d'une autre case", "AV-1", "à vérifier", *words)
        self.assertEqual(len([f for f in res.flags if not f.startswith(EVERY_DOSSIER)]), 1, res.flags)


class ACreditNoteOfAnotherActivity(Case):
    def test_it_reduces_the_box_of_what_it_cancels(self):
        for label in ("VIR AGENCE LUMEN F-2", "VIR SEPA AGENCE LUMEN", "AGENCE LUMEN FACTURE F-2 MOINS AV-1"):
            for order in (1, -1):
                with self.subTest(label, order=order):
                    res = self.boxes({"5KO": 300.0, "5KP": 1000.0}, *[F1, F2, AV, bank(PAID_1, ("2026-04-05", label, 800.0))][::order])
                    self.offset(res, "AV-1 (200,00 € HT) sur F-2", "5KO baisse de 200,00 €", "F-2 compte en entier en 5KP")

    def test_with_the_versement_liberatoire_and_for_the_second_person(self):
        self.boxes({"5TA": 300.0, "5TB": 1000.0}, F1, F2, AV, bank(PAID_1, PAID_2), vl=True)
        self.boxes({"5LO": 300.0, "5LP": 1000.0}, F1, F2, AV, bank(PAID_1, PAID_2), person=2)

    def test_the_other_way_round(self):
        # a service partly cancelled, deducted from a sale
        res = self.boxes({"5KO": 1000.0, "5KP": 300.0}, inv("F-1", "2026-02-01", 500.0, WORK), inv("F-2", "2026-03-01", 1000.0, SALE), inv("AV-1", "2026-02-20", 200.0, WORK), bank(PAID_1, PAID_2))
        self.offset(res, "5KP baisse", "en entier en 5KO")

    def test_the_total_is_the_money_received(self):
        res = self.boxes({"5KO": 300.0, "5KP": 1000.0}, F1, F2, AV, bank(PAID_1, PAID_2))
        self.assertAlmostEqual(sum(r.amount_ht for r in res.receipts), 1300.0)
        self.assertEqual(sorted((r.date, r.category, round(r.amount_ht, 2)) for r in res.receipts),
                         [("2026-02-05", "BIC_VENTES", 500.0), ("2026-04-05", "BIC_SERVICES", 1000.0), ("2026-04-05", "BIC_VENTES", -200.0)])

    def test_an_invoice_with_sales_and_services(self):
        both = inv("F-2", "2026-03-01", 1000.0, ("Pneus", "BIC_VENTES", 600.0), ("Main-d'œuvre", "BIC_SERVICES", 400.0))
        self.offset(self.boxes({"5KO": 900.0, "5KP": 400.0}, F1, both, AV, bank(PAID_1, PAID_2)))

    def test_a_credit_note_with_sales_and_services(self):
        both = inv("AV-1", "2026-02-20", 200.0, ("Pneus", "BIC_VENTES", 150.0), ("Main-d'œuvre", "BIC_SERVICES", 50.0))
        self.offset(self.boxes({"5KO": 350.0, "5KP": 950.0}, F1, F2, both, bank(PAID_1, PAID_2)))

    def test_each_with_its_own_vat(self):
        # 1 000 HT at 20 % less 200 HT at 5,5 % : 1 200 - 211
        docs = inv("F-1", "2026-02-01", 500.0, SALE, vat=5.5), inv("F-2", "2026-03-01", 1000.0, WORK, vat=20.0), inv("AV-1", "2026-02-20", 200.0, SALE, vat=5.5)
        self.boxes({"5KO": 300.0, "5KP": 1000.0}, *docs, bank(("2026-02-05", "VIR AGENCE LUMEN F-1", 527.5), ("2026-04-05", "VIR AGENCE LUMEN F-2", 989.0)))

    def test_an_invoice_paid_in_two_parts(self):
        # the credit note came after the first part: the second one is short
        note = inv("AV-1", "2026-03-20", 200.0, SALE)
        res = self.boxes({"5KO": 300.0, "5KP": 1000.0}, F1, F2, note, bank(PAID_1, ("2026-03-10", "VIR AGENCE LUMEN F-2", 500.0), ("2026-04-05", "VIR AGENCE LUMEN F-2", 300.0)))
        self.offset(res)
        self.assertEqual({q: round(sum(r.amount_ht for r in res.receipts if rules.quarter(r.date) == q), 2) for q in ("T1", "T2")}, {"T1": 1000.0, "T2": 300.0}, "each quarter is the money received")

    def test_one_activity_is_as_before(self):
        docs = inv("F-1", "2026-02-01", 500.0, iss=ME), inv("F-2", "2026-03-01", 1000.0, iss=ME), inv("AV-1", "2026-02-20", 200.0, iss=ME), bank(PAID_1, PAID_2)
        res = self.boxes({"5HQ": 1300.0}, *docs)
        self.quiet(res)
        self.assertIn("Avoir AV-1 (200,00 € HT) déduit du paiement de F-2 : déjà compté.", res.info)
        self.assertEqual(len(res.receipts), 2)
        for one in (SALE, WORK):          # a mixed activity, the credit note and the invoice of the same kind
            res = self.boxes({"5KO" if one is SALE else "5KP": 1300.0}, inv("F-1", "2026-02-01", 500.0, one), inv("F-2", "2026-03-01", 1000.0, one), inv("AV-1", "2026-02-20", 200.0, one), bank(PAID_1, PAID_2))
            self.assertEqual(len(res.receipts), 2)
            self.assertFalse([f for f in res.flags if "AV-1" in f], res.flags)

    def test_an_answer_that_leaves_one_box_leaves_nothing_to_split(self):
        self.boxes({"5KO": 1300.0}, F1, F2, AV, bank(PAID_1, PAID_2), activity="Vente de marchandises (BIC ventes)")

    def test_a_credit_note_paid_back_is_as_before(self):
        self.quiet(self.boxes({"5KO": 300.0, "5KP": 1000.0}, F1, F2, AV, bank(PAID_1, ("2026-04-05", "VIR AGENCE LUMEN F-2", 1000.0), ("2026-03-05", "VIR EMIS AGENCE LUMEN AV-1", -200.0))))


class LargerThanItsCategory(Case):
    def test_no_negative_box_and_it_is_said(self):
        small = inv("F-1", "2026-02-01", 120.0, SALE)
        res = self.boxes({"5KP": 1000.0}, small, F2, AV, bank(("2026-02-05", "VIR AGENCE LUMEN F-1", 120.0), PAID_2))
        said = self.told(res, "AV-1", "F-2", "5KO", "5KP", "80,00 €", "à vérifier")
        self.assertNotIn("-80", said)
        self.assertEqual(len([f for f in res.flags if "5KO" in f or "AV-1" in f]), 1, res.flags)

    def test_nothing_received_in_its_category(self):
        res = self.boxes({"5KP": 1000.0}, F2, AV, bank(PAID_2))
        self.told(res, "AV-1", "F-2", "5KO", "200,00 €", "avant 2026", "à vérifier")

    def test_the_sale_of_another_client_hides_nothing(self):
        # the only sales of the year are another client's: the credit note cancels a sale that is not in the pile
        other = inv("F-9", "2026-02-01", 500.0, SALE, client="Studio Pavot")
        res = self.boxes({"5KO": 300.0, "5KP": 1000.0}, other, F2, AV, bank(("2026-02-05", "VIR STUDIO PAVOT F-9", 500.0), PAID_2))
        self.told(res, "AV-1", "200,00 €", "avant 2026", "à vérifier")

    def test_a_credit_note_of_the_year_before(self):
        res = self.boxes({"5KO": 300.0, "5KP": 1000.0}, F1, F2, inv("AV-1", "2025-12-20", 200.0, SALE), bank(PAID_1, PAID_2))
        self.told(res, "AV-1", "200,00 €", "avant 2026", "à vérifier")


class ACreditNoteAndAnInvoiceOfTheSameAmount(Case):
    """Nothing was paid and nothing was given back. The credit note cancels that invoice, or cancels another one and pays it."""

    def test_it_names_another_sale(self):
        f1, f2 = inv("F-1", "2026-02-01", 1000.0, SALE), inv("F-2", "2026-04-10", 1000.0, WORK)
        note = inv("AV-1", "2026-04-01", 1000.0, ("Annulation vente vélo F-1", "BIC_VENTES"))
        res = self.boxes({"5KO": 1000.0}, f1, f2, note, bank(("2026-02-05", "VIR AGENCE LUMEN F-1", 1000.0)))
        self.told(res, "AV-1", "F-2", "5KO baisse de 1 000,00 €", "5KP", "à vérifier")
        self.assertEqual(len([f for f in res.flags if "AV-1" in f or "F-2" in f]), 1, res.flags)

    def test_it_names_a_sale_of_another_year(self):
        for old in ([inv("F-2025-9", "2025-11-05", 1000.0, iss=ME)], []):
            res = self.boxes({"5HQ": 500.0}, *old, inv("AV-1", "2026-02-05", 1000.0, ("Annulation facture F-2025-9", "BNC"), iss=ME), inv("F-1", "2026-03-05", 1000.0, iss=ME),
                             inv("F-2", "2026-04-05", 500.0, client="Studio Pavot", iss=ME), bank(("2026-04-20", "VIR STUDIO PAVOT F-2", 500.0)))
            self.told(res, "AV-1", "F-1", "avant 2026", "Urssaf", "il manque 1 000,00 €", "à vérifier")

    def test_it_cancels_that_invoice(self):
        for label in ("Annulation F-1", "Avoir", "Annulation facture"):
            self.quiet(self.boxes({"5HQ": 500.0}, inv("F-1", "2026-03-05", 1000.0, iss=ME), inv("AV-1", "2026-03-20", 1000.0, (label, "BNC"), iss=ME), inv("F-2", "2026-04-05", 500.0, client="Studio Pavot", iss=ME),
                                  bank(("2026-04-20", "VIR STUDIO PAVOT F-2", 500.0))))


class ACreditNoteOnASaleOfAnotherYear(Case):
    SAID = "AV-1", "avant 2026", "l'Urssaf demande de rectifier la période", "l'impôt retient l'année où l'argent est rendu", "à vérifier"

    def note(self, amount, label="Annulation facture F-2025-9"):
        return inv("AV-1", "2026-02-05", amount, (label, "BNC"), iss=ME)

    def test_paid_back(self):
        old, back = inv("F-2025-9", "2025-11-05", 60.0, iss=ME), ("2026-02-10", "VIR EMIS AGENCE LUMEN AV-1", -60.0)
        others = inv("F-2", "2026-04-05", 60.0, client="Studio Pavot", iss=ME), inv("F-3", "2026-05-05", 500.0, client="Startup Kiwi", iss=ME)
        paid = ("2026-04-20", "VIR STUDIO PAVOT F-2", 60.0), ("2026-05-20", "VIR STARTUP KIWI F-3", 500.0)
        for docs in ((old, *others), others):               # another client paid the same amount: it proves nothing
            self.told(self.boxes({"5HQ": 500.0}, *docs, self.note(60.0), bank(back, *paid)), *self.SAID, "60,00 € remboursés")

    def test_the_client_also_paid_this_year(self):
        """The invoice that the credit note names is not in the pile, and an invoice of 2026 is large enough to hide it."""
        this = inv("F-1", "2026-03-05", 1000.0, iss=ME), bank(("2026-02-10", "VIR EMIS AGENCE LUMEN AV-1", -500.0), ("2026-03-22", "VIR AGENCE LUMEN F-1", 1000.0))
        self.told(self.boxes({"5HQ": 500.0}, self.note(500.0), *this), *self.SAID)
        self.quiet(self.boxes({"5HQ": 500.0}, self.note(500.0, "Annulation partielle F-1"), *this))

    def test_deducted_from_a_payment(self):
        for old in ([inv("F-2025-9", "2025-11-05", 500.0, iss=ME)], []):
            res = self.boxes({"5HQ": 500.0}, *old, self.note(500.0), inv("F-1", "2026-03-05", 1000.0, iss=ME), bank(("2026-03-22", "VIR AGENCE LUMEN F-1", 500.0)))
            self.told(res, *self.SAID, "500,00 € déduits")
        self.quiet(self.boxes({"5HQ": 500.0}, self.note(500.0, "Avoir"), inv("F-1", "2026-03-05", 1000.0, iss=ME), bank(("2026-03-22", "VIR AGENCE LUMEN F-1", 500.0))))


class WhatCannotBeTold(Case):
    def test_the_category_is_not_read(self):
        res = self.boxes({"5KO": 500.0, "5KP": 800.0}, F1, F2, inv("AV-1", "2026-02-20", 200.0, ("Geste commercial", "UNKNOWN")), bank(PAID_1, PAID_2))
        self.told(res, "AV-1", "200,00 €", "F-2", "05/04/2026", "5KO", "5KP", "à vérifier")

    def test_several_make_one_sentence(self):
        docs = [d for n in (1, 2, 3) for d in (inv(f"F-{n}", f"2026-0{n}-01", 1000.0, WORK), inv(f"AV-{n}", f"2026-0{n}-02", 100.0 + n, ("Geste", "UNKNOWN")))]
        res = self.boxes({"5KO": 500.0, "5KP": 2694.0}, *docs, inv("V-1", "2026-05-01", 500.0, SALE), bank(("2026-05-05", "VIR AGENCE LUMEN V-1", 500.0), *[(f"2026-0{n}-05", f"VIR AGENCE LUMEN F-{n}", 900.0 - n) for n in (1, 2, 3)]))
        self.told(res, "AV-1", "AV-2", "AV-3", "à vérifier")

    def test_the_invoice_it_names_tells(self):
        for label in ("Avoir sur facture F-1", "Annulation partielle F-1"):
            self.offset(self.boxes({"5KO": 300.0, "5KP": 1000.0}, F1, F2, inv("AV-1", "2026-02-20", 200.0, (label, "UNKNOWN")), bank(PAID_1, PAID_2)))
        # on the invoice it was deducted from: the same box, nothing to ask
        self.assertFalse([f for f in self.boxes({"5KO": 500.0, "5KP": 800.0}, F1, F2, inv("AV-1", "2026-03-02", 200.0, ("Avoir sur facture F-2", "UNKNOWN")), bank(PAID_1, PAID_2)).flags if "AV-1" in f])

    def test_the_line_says_one_thing_and_the_invoice_another(self):
        res = self.boxes({"5KO": 500.0, "5KP": 800.0}, F1, F2, inv("AV-1", "2026-02-20", 200.0, ("Avoir sur facture F-1", "BIC_SERVICES")), bank(PAID_1, PAID_2))
        self.told(res, "AV-1", "F-2", "à vérifier")

    def test_an_invoice_paid_over_two_years(self):
        def paid(note_day):
            return [F1, inv("F-2", "2025-11-01", 1000.0, WORK), inv("AV-1", note_day, 200.0, SALE),
                    bank(PAID_1, ("2025-12-20", "VIR AGENCE LUMEN F-2", 500.0), ("2026-01-20", "VIR AGENCE LUMEN F-2", 300.0))]
        self.told(self.boxes({"5KO": 500.0, "5KP": 300.0}, *paid("2025-12-01")), "AV-1", "F-2", "2025", "à vérifier")
        self.boxes({"5KO": 300.0, "5KP": 500.0}, *paid("2026-01-10"))      # after the payment of 2025: only the one of 2026 can be short

    def test_a_credit_note_that_cancels_an_unpaid_invoice(self):
        # nothing was received for F-0 and nothing was given back: the 200 € missing on F-2 may simply not be paid
        res = self.boxes({"5KO": 500.0, "5KP": 800.0}, inv("F-0", "2026-01-15", 200.0, SALE), F1, F2, AV, bank(PAID_1, PAID_2))
        self.told(res, "AV-1", "F-0", "F-2", "à vérifier")

    def test_a_pile_with_one_kind_of_work_is_not_asked(self):
        nobody = Issuer("Clara EXEMPLAIRE", "", "")
        docs = inv("F-1", "2026-02-01", 500.0, iss=nobody), inv("F-2", "2026-03-01", 1000.0, iss=nobody), inv("AV-1", "2026-02-20", 200.0, ("Geste", "UNKNOWN"), iss=nobody)
        self.assertFalse([f for f in self.boxes({"5HQ": 1300.0}, *docs, bank(PAID_1, PAID_2)).flags if "AV-1" in f])


class ThePageAddsUp(Case):
    def page(self, res):
        """The words of the page, as they are read."""
        return re.sub(r"\s+", " ", re.sub(r"<style.*?</style>|<[^>]+>", " ", report.render(res.to_dict()), flags=re.S))

    def test_the_list_under_each_box(self):
        text = self.page(self.boxes({"5KO": 300.0, "5KP": 1000.0}, F1, F2, AV, bank(PAID_1, PAID_2)))
        for said in ("avoir AV-1 · déduit du virement 05/04/2026 −200,00 €", "Total case 5KO 300,00 €", "Total case 5KP 1 000,00 €", "Total encaissé 2026 1 300,00 €"):
            self.assertIn(said, text)

    def test_the_question_is_among_the_points_to_check(self):
        for docs, said in (((F1, F2, inv("AV-1", "2026-02-20", 200.0, ("Geste", "UNKNOWN")), bank(PAID_1, PAID_2)), "Avoir déduit du paiement d'une autre facture : AV-1"),
                           ((F2, AV, bank(PAID_2)), "Avoirs supérieurs de 200,00 €"),
                           ((inv("F-3", "2026-03-01", 1000.0, client="Uber France", iss=ME), bank(("2026-03-22", "VIR UBER FRANCE F-3", 960.0))), "F-3 : facture 1 000,00 € HT, encaissé 960,00 € HT")):
            points = self.page(rules.compute(list(docs), 2026, vl=False)).replace("&#x27;", "'").split("Points à vérifier avant de déclarer")[1].split("D'où viennent les montants")[0]
            self.assertIn(said, points)

    def test_a_period_corrected_at_the_urssaf(self):
        # the sale of the first quarter declared again at 300 €: the year adds up
        res = self.boxes({"5KO": 300.0, "5KP": 1000.0}, F1, F2, AV, bank(PAID_1, PAID_2), urssaf(("T1", "BIC_VENTES", 300.0), ("T2", "BIC_SERVICES", 1000.0)))
        self.assertFalse([f for f in res.flags if "URSSAF" in f], res.flags)

    def test_the_declarations_made_the_same_way_leave_nothing_to_say(self):
        res = self.boxes({"5KO": 300.0, "5KP": 1000.0}, F1, F2, AV, bank(PAID_1, PAID_2), urssaf(("AN", "BIC_VENTES", 300.0), ("AN", "BIC_SERVICES", 1000.0)))
        self.assertFalse([f for f in res.flags if "URSSAF" in f], res.flags)
        self.assertAlmostEqual(sum(r["cashed"] for r in res.comparison["rows"]), 1300.0)

    def test_the_declarations_made_the_other_way_are_said(self):
        res = self.boxes({"5KO": 300.0, "5KP": 1000.0}, F1, F2, AV, bank(PAID_1, PAID_2), urssaf(("T1", "BIC_VENTES", 500.0), ("T2", "BIC_SERVICES", 800.0)))
        self.told(res, "Activité mixte", "300,00 €", "500,00 €", "à vérifier")
        self.assertEqual([(r["period"], r["cashed"], r["gap"]) for r in res.comparison["rows"]], [("T1", 500.0, 0.0), ("T2", 800.0, 0.0)])


class ClientsNamedLikeAPlatform(Case):
    """« Brasserie du Malt » pays its invoice itself: nobody kept a commission."""
    def test_a_part_not_paid_is_asked(self):
        for client, label in (("Brasserie du Malt", "VIR BRASSERIE DU MALT F-3"), ("Brasserie du Malt SARL", "VIR SEPA BRASSERIE MALT F-3"), ("Etsy Martin", "VIR MME MARTIN ETSY F-3"), ("Mme Etsy MARTIN", "VIR ETSY MARTIN F-3"), ("Malt & Houblon", "VIR MALT ET HOUBLON F-3")):
            for paid in (960.0, 880.0):
                with self.subTest(client, label=label, paid=paid):
                    res = self.boxes({"5HQ": paid}, inv("F-3", "2026-03-01", 1000.0, client=client, iss=ME), bank(("2026-03-22", label, paid)))
                    self.told(res, "F-3", "1 000,00 €", rules._eur(paid), "à vérifier")
                    self.assertFalse([x for x in res.flags + res.info if "commission" in x])

    def test_the_same_sentence_as_for_any_other_client(self):
        said = [self.told(self.boxes({"5HQ": 960.0}, inv("F-3", "2026-03-01", 1000.0, client=c, iss=ME), bank(("2026-03-22", f"VIR {c.upper()} F-3", 960.0))), "F-3") for c in ("Agence Lumen", "Brasserie du Malt")]
        self.assertEqual(*said)

    def test_the_platform_itself_is_the_client(self):
        """« Uber BV » buys a service, or keeps a commission on it: the money received counts, and the sentence says what a commission would change."""
        for client in ("Uber BV", "Uber France", "Malt Community SA", "Etsy Ireland UC", "Deliveroo France SAS"):
            for paid, asked in ((960.0, True), (700.0, False)):
                with self.subTest(client, paid=paid):
                    res = self.boxes({"5HQ": paid}, inv("F-3", "2026-03-01", 1000.0, client=client, iss=ME), bank(("2026-03-22", f"VIR {client.upper()} F-3", paid)))
                    self.assertEqual("commission" in self.told(res, "F-3", "1 000,00 €", rules._eur(paid), "à vérifier"), asked)
            self.quiet(self.boxes({"5HQ": 1000.0}, inv("F-3", "2026-03-01", 1000.0, client=client, iss=ME), bank(("2026-03-22", f"VIR {client.upper()} F-3", 1000.0))))

    def test_without_the_number(self):
        for client in ("Agence Lumen", "Brasserie du Malt", "Uber France"):
            with self.subTest(client):
                res = self.boxes({"5HQ": 960.0}, inv("F-3", "2026-03-01", 1000.0, client=client, iss=ME), bank(("2026-03-22", f"VIR {client.upper()}", 960.0)))
                self.told(res, "F-3", "1 000,00 €", "960,00 €", "Si le reste")
                self.assertEqual(any("commission" in x for x in res.flags + res.info), client == "Uber France")      # as with the number

    def test_its_payment_is_not_the_payout_of_another_invoice(self):
        docs = inv("F-3", "2026-03-01", 1000.0, iss=ME), inv("F-4", "2026-03-01", 300.0, client="Brasserie du Malt", iss=ME)
        res = self.boxes({"5HQ": 960.0}, *docs, bank(("2026-03-22", "VIR BRASSERIE DU MALT", 960.0)))
        self.told(res, "sans encaissement trouvé", "F-3")

    def test_paid_in_full_says_nothing(self):
        for client in ("Brasserie du Malt", "Uber France", "Etsy Martin"):
            self.quiet(self.boxes({"5HQ": 1000.0}, inv("F-3", "2026-03-01", 1000.0, client=client, iss=ME), bank(("2026-03-22", f"VIR {client.upper()} F-3", 1000.0))))

    def test_in_early_january_it_is_a_transfer(self):
        paid = lambda c: self.boxes({"5HQ": 1000.0}, inv("F-3", "2025-12-20", 1000.0, client=c, iss=ME), bank(("2026-01-05", f"VIR {c.upper()} F-3", 1000.0)))
        self.quiet(paid("Brasserie du Malt"))

    def test_next_to_a_transfer_between_accounts(self):
        # the same 1 000 € left another account that week: a question, as for any other client
        for client in ("Agence Lumen", "Brasserie du Malt"):
            res = self.boxes({"5HQ": 1000.0}, inv("F-3", "2026-03-01", 1000.0, client=client, iss=ME), inv("F-4", "2026-03-02", 1000.0, client="Studio Pavot", iss=ME),
                             bank(("2026-03-22", f"VIR {client.upper()} F-3", 1000.0)), bank(("2026-03-21", "VIR VERS COMPTE PERSO", -1000.0), file="b.pdf", fees=False))
            self.assertFalse([x for x in res.info if "entre vos comptes" in x], client)

    def test_a_real_payout_is_as_before(self):
        for label in ("VIR STRIPE PAYMENTS UK F-3", "VIR MALT COMMUNITY SA F-3", "VIR UBER BV F-3", "VIR ETSY PAYMENTS IRELAND F-3"):
            for others in ((), (inv("F-9", "2026-03-01", 700.0, client="Uber France", iss=ME), inv("F-8", "2026-03-01", 800.0, client="Brasserie du Malt", iss=ME))):
                with self.subTest(label, others=len(others)):
                    res = rules.compute([inv("F-3", "2026-03-01", 1000.0, iss=ME), *others, bank(("2026-03-22", label, 960.0))], 2026, vl=False)
                    self.assertEqual(res.boxes, {"5HQ": 1000.0})
                    self.assertTrue([i for i in res.info if "F-3" in i and "40,00 € de commission" in i], res.info)
        for label in ("STRIPE PAYMENTS UK", "MALT COMMUNITY SA", "UBER BV"):         # without the number: the amount tells, and it is confirmed
            docs = inv("F-3", "2026-03-01", 1000.0, iss=ME), inv("F-9", "2026-03-01", 700.0, client="Uber France", iss=ME), inv("F-8", "2026-03-01", 800.0, client="Brasserie du Malt", iss=ME)
            res = self.boxes({"5HQ": 1000.0}, *docs, bank(("2026-03-22", label, 960.0)))
            self.told(res, "F-3", "commission", "à confirmer")

    def test_a_platform_and_a_client_of_the_same_word(self):
        # « VIR MALT » may be the brewery or the platform: today's figure, and a question even for a small gap
        res = self.boxes({"5HQ": 1000.0}, inv("F-3", "2026-03-01", 1000.0, client="Brasserie du Malt", iss=ME), bank(("2026-03-22", "VIR MALT COMMUNITY SA F-3", 960.0)))
        self.told(res, "F-3", "40,00 €", "commission", "à vérifier")

    def test_such_a_client_paying_through_a_payment_service(self):
        self.quiet(self.boxes({"5HQ": 1000.0}, inv("F-3", "2026-03-01", 1000.0, client="Uber France", iss=ME), bank(("2026-03-22", "VIR STRIPE F-3", 985.0))))

    def test_a_payout_short_of_a_credit_note_is_no_commission(self):
        docs = inv("F-3", "2026-03-01", 1000.0, iss=ME), inv("AV-1", "2026-03-05", 40.0, iss=ME)
        res = self.boxes({"5HQ": 960.0}, *docs, bank(("2026-03-22", "VIR STRIPE F-3", 960.0)))
        self.assertFalse([x for x in res.flags + res.info if "commission" in x])

    def test_a_commission_close_to_a_credit_note(self):
        # 40,35 € kept on 1 000 €, and a credit note of 40 €: one or the other, today's figure and the question
        for docs, want in (((inv("F-3", "2026-03-01", 1000.0, iss=ME), inv("AV-1", "2026-03-05", 40.0, iss=ME)), {"5HQ": 1000.0}),
                           ((inv("F-3", "2026-03-01", 1000.0, WORK), inv("AV-1", "2026-03-05", 40.0, SALE)), {"5KP": 1000.0})):
            res = self.boxes(want, *docs, bank(("2026-03-22", "VIR STRIPE F-3", 959.65)))
            self.told(res, "F-3", "40,35 €", "commission", "à vérifier")
            self.told(res, "AV-1", "non déduit", "à vérifier")
            self.assertFalse([i for i in res.info if "AV-1" in i])


class SeveralCreditNotes(Case):
    def test_two_deducted_from_one_payment(self):
        notes = [inv("AV-1", "2026-02-20", 100.0, SALE), inv("AV-2", "2026-02-21", 50.0, SALE)]
        paid = bank(PAID_1, ("2026-04-05", "VIR AGENCE LUMEN F-2", 850.0))
        res = self.boxes({"5KO": 350.0, "5KP": 1000.0}, F1, F2, *notes, paid)
        self.told(res, "AV-1 (100,00 € HT) sur F-2", "AV-2 (50,00 € HT) sur F-2", "à vérifier")
        self.assertEqual(len([f for f in res.flags if not f.startswith(EVERY_DOSSIER)]), 1, res.flags)
        one = [inv(d.invoice.number, d.invoice.date, d.invoice.total_ht, iss=ME) for d in (F1, F2, *notes)]
        self.quiet(self.boxes({"5HQ": 1350.0}, *one, paid))
        late = inv("AV-2", "2026-05-21", 50.0, SALE)                                  # written after the payment: not what it was short of
        self.told(self.boxes({"5KO": 500.0, "5KP": 850.0}, F1, F2, notes[0], late, paid), "2 avoirs sans remboursement")

    def test_the_same_number_every_year(self):
        docs = [inv(n, d, a, iss=ME) for n, d, a in (("F2025-1", "2025-02-10", 1000.0), ("AV1", "2025-03-01", 100.0), ("F2026-1", "2026-02-10", 1000.0), ("AV1", "2026-03-01", 100.0))]
        lines = [(f"{y}-{day}", f"VIR AGENCE LUMEN {n}", a) for y in (2025, 2026) for day, n, a in (("02-20", f"F{y}-1", 1000.0), ("03-10", "AV1", -100.0))]
        res = self.boxes({"5HQ": 900.0}, *docs, bank(*lines))
        self.assertLessEqual(len([f for f in res.flags if "AV1" in f]), 1, res.flags)

    def test_the_bill_of_a_supplier_is_not_the_refund_of_a_short_number(self):
        docs = [inv("11", "2026-01-05", 1000.0, iss=ME), inv("12", "2026-02-05", 200.0, iss=ME, credit=True)]
        paid = ("2026-01-20", "VIR AGENCE LUMEN FACTURE 11", 1000.0)
        for label in ("PRLV EDF FACTURE 12", "VIR PAPETERIE FICTIVE FACTURE 12"):
            self.told(self.boxes({"5HQ": 1000.0}, *docs, bank(paid, ("2026-03-02", label, -60.0))), "avoir sans remboursement trouvé", "12 (200,00 € HT)")
        for label, amount in (("VIR AGENCE LUMEN AVOIR N 12", -60.0), ("VIR REMBOURSEMENT AVOIR N 12", -60.0)):
            said = self.told(self.boxes({"5HQ": 940.0}, *docs, bank(paid, ("2026-03-02", label, amount))), "Avoir 12", "200,00 € HT", "remboursé 60,00 €", f"« {label} »", "à vérifier")
            self.assertNotIn("encaissé", said)

    def test_putting_back_is_not_a_discount(self):
        for label, asks in (("Annulation remise en ligne du site", False), ("Annulation remise en état du mur", False), ("Remise à niveau annulée", False), ("Remise en main propre annulée", False), ("Remise de fin d'année", True), ("Remise 10 %", True)):
            note = inv("AV-1", "2026-05-01", 100.0, (label, "BNC"), iss=ME)
            res = self.boxes({"5HQ": 400.0}, inv("F-1", "2026-02-01", 500.0, iss=ME), note, bank(PAID_1, ("2026-05-10", "VIR AGENCE LUMEN AV-1", -100.0)))
            self.told(res, "ristourne", label) if asks else self.quiet(res)


class BilledInDecemberCreditedInJanuary(Case):
    def note(self, number, ht, day="2026-02-01", credit=True):
        return inv(number, day, ht, credit=credit, iss=ME)

    def test_two_credit_notes_without_a_number_are_two(self):
        sale = inv("F-3", "2026-04-15", 1000.0, iss=ME, client="Studio Pavot")
        res = self.boxes({"5HQ": 840.0}, sale, self.note("", 100.0), self.note("", 60.0), bank(("2026-04-20", "VIR STUDIO PAVOT F-3", 1000.0), *[(f"2026-02-0{d}", "VIR EMIS AGENCE LUMEN REMBOURSEMENT", -a) for d, a in ((5, 100.0), (6, 60.0))]))
        for amount in ("100,00 €", "60,00 €"):
            self.told(res, f"Avoir sans numéro de Agence Lumen du 01/02/2026 : {amount} remboursés", "à vérifier")

    def test_the_sale_was_cashed_this_year(self):
        old = inv("F-9", "2025-12-20", 1000.0, iss=ME)
        note = self.note("AV-1", 100.0)
        note.invoice.lines[0].label = "Avoir sur facture F-9"
        res = self.boxes({"5HQ": 900.0}, old, note, bank(("2026-01-10", "VIR AGENCE LUMEN F-9", 1000.0), ("2026-02-05", "VIR EMIS AGENCE LUMEN AV-1", -100.0)))
        self.quiet(res)
        res = self.boxes({"5HQ": 400.0}, old, note, inv("F-10", "2026-01-15", 500.0, iss=ME), bank(("2026-01-20", "VIR AGENCE LUMEN F-10", 500.0), ("2026-02-05", "VIR EMIS AGENCE LUMEN AV-1", -100.0)))
        self.told(res, "AV-1", "encaissée avant 2026", "à vérifier")


class APlatformInTheWordsOfSomebodyElse(Case):
    def test_a_brewery_that_is_not_a_client_of_the_pile(self):
        for label in ("VIR SEPA RECU /DE BRASSERIE DU MALT /MOTIF SOLDE TRAVAUX", "VIR ATELIER MALT ET HOUBLON"):
            res = self.boxes({"5HQ": 244.0}, inv("F-3", "2026-03-19", 253.0, client="Mme Lea Hamel", iss=ME), bank(("2026-06-29", label, 244.0)))
            self.told(res, label, "sans facture correspondante")
            self.told(res, "F-3", "sans encaissement trouvé")
        for label in ("VIR MALT COMMUNITY SA", "VIR SEPA RECU /DE MALT /MOTIF 88", "VIREMENT DE MALT"):
            self.told(self.boxes({"5HQ": 253.0}, inv("F-3", "2026-03-19", 253.0, client="Mme Lea Hamel", iss=ME), bank(("2026-06-29", label, 244.0))), "versement Malt", "9,00 € de commission")

    def test_a_client_who_names_the_place_of_the_sale(self):
        bill = inv("F-1", "2026-03-01", 500.0, client="Paul Martin", iss=ME)
        for place in ("LEBONCOIN", "VINTED", "PLANITY", "PAYPAL"):
            self.told(self.boxes({"5HQ": 480.0}, bill, bank(("2026-03-10", f"VIR PAUL MARTIN F-1 {place}", 480.0))), "facture 500,00 € HT, encaissé 480,00 € HT")
            self.boxes({"5HQ": 500.0}, bill, bank(("2026-03-10", f"VIR {place} PAUL MARTIN F-1", 480.0)))


if __name__ == "__main__":
    unittest.main()
