"""The invoices show goods and work, the papers of the Urssaf show one of them, or the answer on the page does: which boxes, and the one question that says both amounts.
« lorsque l'activité d'une entreprise se rattache à plusieurs catégories d'activités », BOI-BIC-DECLA-10-10-20, § 70 and 90 (19/08/2026). Seam: rules.compute. All names are invented."""
import unittest
from pipeline import rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap

KO, KP, HQ = "BIC_VENTES", "BIC_SERVICES", "BNC"
SERVICES, SALES, LIBERAL = "Prestations de services (BIC prestations)", "Vente de marchandises (BIC ventes)", "Profession libérale (BNC)"
BOTH = "Vente de marchandises et prestations de services"
ASKS = "vos déclarations URSSAF 2026 ne montrent que"


def split(share, goods="Carrelage grès 60x60", work="Pose du carrelage", kind=KP):
    return [(work, 1 - share, kind), (goods, share, KO)]


def year(lines, declared=None, header="Carreleur", form="T", vl=False, credits=(), notes=(), total=1.0):
    """Six invoices of 1 000 €, paid the month after; `declared`: a category for everything, or {category: share}."""
    me, docs, money, due = Issuer("Ivan LAURIER", header, ""), [], [], {}
    period = lambda month: {"T": f"T{(month + 2) // 3}", "M": f"M{month}", "AN": "AN"}[form]
    for month in range(1, 7):
        rows = [InvoiceLine(label, round(1000.0 * part, 2), kind) for label, part, kind in lines if part]
        docs.append(Document(f"f{month}.pdf", "invoice", me, invoice=Invoice(f"26-{month:02d}", f"2026-{month:02d}-20", f"Client {'ABCDEF'[month - 1]}", rows, 1000.0, 0.0, 1000.0, False)))
        money.append((f"2026-{month + 1:02d}-08", f"VIR SEPA CLIENT {'ABCDEF'[month - 1]} 26-{month:02d}", 1000.0))
        due[period(month + 1)] = due.get(period(month + 1), 0.0) + 1000.0
    for day, label, amount in credits:
        money.append((day, label, amount))
        due[period(int(day[5:7]))] = due.get(period(int(day[5:7])), 0.0) + amount
    docs.append(Document("releve.pdf", "bank_statement", me, bank=BankStatement(2026, [BankLine(*m) for m in sorted([*money, ("2026-01-03", "FRAIS", -2.0), ("2026-12-29", "FRAIS", -2.0)])])))
    if declared:
        shares = declared if isinstance(declared, dict) else {declared: 1.0}
        every = ["AN"] if form == "AN" else [period(m) for m in range(1, 13)]
        docs.append(Document("urssaf.pdf", "urssaf_recap", me, urssaf=UrssafRecap(2026, vl, [UrssafQuarter(p, c, round(due.get(p, 0.0) * s * total, 2)) for p in dict.fromkeys(every) for c, s in shares.items()])))
    return docs


class Unsaid(unittest.TestCase):
    def boxes(self, expected, *args, answer=None, vl=False, **kw):
        res = rules.compute(year(*args, **kw), 2026, activity=answer, vl=vl)
        self.assertEqual({k: round(v, 2) for k, v in res.boxes.items() if v}, expected, res.flags)
        return res

    def asked(self, res, *words):
        """One question about the boxes, with these words, and no other."""
        about = [f for f in res.flags if "déclarations URSSAF" in f or "se lisent comme" in f or "se lit comme" in f or f.startswith(("URSSAF", "Activité", "Aussi", "Vos documents", "Vous avez indiqué"))]
        self.assertEqual(len(about), 1, res.flags)
        for w in (*words, ASKS, "corriger", "à vérifier"):
            self.assertIn(w, about[0])

    def quiet(self, res):
        self.assertFalse([f for f in res.flags if ASKS in f], res.flags)


class GoodsBesideWork(Unsaid):
    def test_the_supplies_of_a_craft_have_their_box(self):
        for share, goods in ((0.06, 360.0), (0.15, 900.0), (0.4, 2400.0), (0.8, 4800.0)):
            for header in ("Carreleur", "Artisan carreleur : pose", "Vente et pose de carrelage", "Prestations de services", ""):
                with self.subTest(header, share=share):
                    self.asked(self.boxes({"5KP": 6000.0 - goods, "5KO": goods}, split(share), KP, header), "(5KP)", "(5KO)", rules._eur(goods), rules._eur(6000.0 - goods), "6 000,00 € en prestations BIC")

    def test_months_a_yearly_total_and_quarters(self):
        for form in ("T", "M", "AN"):
            with self.subTest(form):
                self.asked(self.boxes({"5KP": 3600.0, "5KO": 2400.0}, split(0.4), KP, form=form), "2 400,00 €", "3 600,00 €")

    def test_few_products_beside_the_work(self):
        """A hairdresser, a beautician, a groomer who resell; 5 % of the lines is where a second activity starts."""
        for header, work, goods in (("Coiffure", "Coupe femme", "Shampoing 250 ml"), ("Institut de beauté", "Soin du visage", "Crème de jour"), ("Toilettage canin", "Toilettage caniche", "Croquettes 3 kg")):
            with self.subTest(header):
                self.asked(self.boxes({"5KP": 5400.0, "5KO": 600.0}, split(0.1, goods, work), KP, header), "600,00 €")
                self.quiet(self.boxes({"5KP": 6000.0}, split(0.04, goods, work), KP, header))

    def test_what_is_not_separate(self):
        self.quiet(self.boxes({"5KP": 6000.0}, [("Fourniture et pose de carrelage", 1.0, KP)], KP))
        self.quiet(self.boxes({"5KP": 6000.0}, [("Pose de carrelage", 0.9, KP), ("Frais de port", 0.1, KO)], KP))

    def test_both_were_declared(self):
        self.quiet(self.boxes({"5KP": 3600.0, "5KO": 2400.0}, split(0.4), {KP: 0.6, KO: 0.4}))
        self.quiet(self.boxes({"5KP": 3600.0, "5KO": 2400.0}, split(0.4)))

    def test_with_the_option_the_declaration_comes_first(self):
        for paper, answer in ((True, None), (True, True)):
            res = rules.compute(year(split(0.4), KP, vl=paper), 2026, vl=answer)
            self.assertEqual(res.boxes, {"5TB": 3600.0, "5TA": 2400.0})
            self.asked(res, "(5TB)", "(5TA)", "se corrige d'abord")
        self.assertEqual(rules.compute(year(split(0.7, "Huile essentielle", "Séance", HQ), HQ, "Naturopathe", vl=True), 2026).boxes, {"5TE": 1800.0, "5TA": 4200.0})

    def test_the_sales_come_after_the_declared_periods(self):
        docs = year(split(0.0), KP)
        docs[-1].urssaf.quarters = [q for q in docs[-1].urssaf.quarters if q.quarter in ("T1", "T2")]
        docs[5].invoice.lines, docs[5].invoice.date = [InvoiceLine("Carrelage grès", 1000.0, KO)], "2026-07-02"
        res = rules.compute(docs, 2026, vl=False)
        self.assertEqual(res.boxes, {"5KP": 5000.0, "5KO": 1000.0})
        self.quiet(res)
        self.assertTrue([f for f in res.flags if "Hors de ces périodes" in f and "5KO" in f], res.flags)

    def test_a_transfer_without_an_invoice_stays_with_the_work(self):
        self.asked(self.boxes({"5KP": 4100.0, "5KO": 2400.0}, split(0.4), KP, credits=[("2026-11-20", "VIR SEPA MME ROUX ODETTE", 500.0)]), "2 400,00 €", "4 100,00 €")


class WorkBesideGoods(Unsaid):
    def test_the_work_of_a_shop_has_its_box(self):
        for header, goods, work in (("Vente de carrelage", "Carrelage grès", "Pose"), ("Vente de cycles", "Vélo de ville", "Révision complète"), ("Traiteur", "Buffet froid", "Service en salle")):
            with self.subTest(header):
                self.asked(self.boxes({"5KO": 5100.0, "5KP": 900.0}, split(0.85, goods, work), KO, header), "900,00 €", "5 100,00 €", "6 000,00 € en ventes")
                self.quiet(self.boxes({"5KO": 6000.0}, split(0.97, goods, work), KO, header))


class GoodsBesideALiberalWork(Unsaid):
    def test_small_sales_stay_with_it_and_are_asked(self):
        for header in ("Naturopathe", "Formatrice", ""):
            with self.subTest(header):
                self.asked(self.boxes({"5HQ": 6000.0}, split(0.15, "Livret imprimé", "Séance", HQ), HQ, header), "900,00 €", "5 100,00 €", "(5KO)", "(5HQ)", "prolongent")
                self.quiet(self.boxes({"5HQ": 6000.0}, split(0.03, "Livret imprimé", "Séance", HQ), HQ, header))

    def test_two_kinds_of_work_were_declared_and_no_sale(self):
        res = self.boxes({"5HQ": 3000.0, "5KP": 1800.0, "5KO": 1200.0}, [("Séance", 0.5, HQ), ("Pose", 0.3, KP), ("Livre", 0.2, KO)], {HQ: 0.6, KP: 0.4}, "Coach")
        self.asked(res, "3 000,00 € en BNC (5HQ), 1 800,00 € en prestations BIC (5KP) et 1 200,00 € en ventes (5KO)", "3 600,00 € en BNC et 2 400,00 € en prestations BIC")

    def test_sales_that_weigh_more_are_an_activity(self):
        self.asked(self.boxes({"5HQ": 1800.0, "5KO": 4200.0}, split(0.7, "Huile essentielle", "Séance", HQ), HQ, "Naturopathe"), "4 200,00 €", "1 800,00 €")

    def test_a_service_read_as_bic_is_not_a_second_activity(self):
        self.quiet(self.boxes({"5HQ": 6000.0}, [("Séance", 0.7, HQ), ("Atelier", 0.3, KP)], HQ, "Naturopathe"))


class AgainstEverything(Unsaid):
    def test_the_lines_say_the_contrary(self):
        self.asked(self.boxes({"5KP": 6000.0}, [("Carrelage grès", 1.0, KO)], KP), "6 000,00 €", "5KO", "5KP")
        self.asked(self.boxes({"5KO": 6000.0}, [("Menu du jour", 1.0, KP)], KO, "Restaurant"), "6 000,00 €", "5KO", "5KP")

    def test_the_answer_of_the_page_is_followed_and_asked(self):
        for answer, box in ((SERVICES, "5KP"), (SALES, "5KO"), (LIBERAL, "5HQ")):
            with self.subTest(answer):
                self.asked(self.boxes({box: 6000.0}, split(0.4), KP, answer=answer), answer, "2 400,00 €", "3 600,00 €", "(5KP)", "(5KO)", "Mixte")
        self.asked(self.boxes({"5KP": 3600.0, "5KO": 2400.0}, split(0.4), KP, answer=BOTH), "2 400,00 €", "3 600,00 €")
        self.quiet(self.boxes({"5KP": 6000.0}, split(0.04), KP, answer=SERVICES))
        self.quiet(self.boxes({"5KP": 6000.0}, split(0.0), KP, answer=BOTH))

    def test_the_sales_were_never_declared(self):
        """The declarations hold the work to the euro: the sales are missing there, and the gap says so."""
        res = self.boxes({"5KP": 3600.0, "5KO": 2400.0}, split(0.4), {KP: 1.0}, total=0.6)
        self.assertEqual(len([f for f in res.flags if ASKS in f]), 1, res.flags)
        self.assertTrue([f for f in res.flags if f.startswith("URSSAF") and "ventes" in f.lower() and "+" in f], res.flags)

    def test_a_paper_that_prints_no_category_says_nothing(self):
        self.quiet(rules.compute(year(split(0.4), {KP: 0.5, "UNKNOWN": 0.5}), 2026, vl=False))


if __name__ == "__main__":
    unittest.main()
