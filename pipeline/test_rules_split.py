"""The box of a credit without an invoice when a person sells and serves, the split that the declarations give, and the money that goes back to a client.
Each wording that must change comes with the ones that must not. Seam: rules.compute. All names are invented."""
import unittest
from pipeline import rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap

KO, KP, HQ = "BIC_VENTES", "BIC_SERVICES", "BNC"
NAME = "Awa Verveine"
POTTER = "Céramiste, vente de poteries et cours de tournage"
CYCLES = "Vente et réparation de cycles"


def day(d: str, later: int) -> str:
    y, m, n = map(int, d.split("-"))
    return rules.date.fromordinal(rules.date(y, m, n).toordinal() + later).isoformat()


def pile(activity, bills, *moves, urssaf=(), answer=None, name=NAME, bought=(), unpaid=()):
    """`bills`: (number, date, client, (label, amount, category), ...), each paid ten days later by a transfer that gives its number; `unpaid`: without that transfer; `moves`: the other lines of the bank."""
    me, docs, lines = Issuer(name, activity, ""), [], [("2026-01-02", "FRAIS TENUE DE COMPTE", -3.0), *moves, ("2026-12-30", "FRAIS TENUE DE COMPTE", -3.0)]
    for number, on, client, *what in [*bills, *unpaid]:
        total = sum(a for _, a, _ in what)
        docs.append(Document(f"{number}.pdf", "invoice", me, invoice=Invoice(number, on, client, [InvoiceLine(*l) for l in what], total, 0, total, False)))
        if number not in {n for n, *_ in unpaid}:
            lines.append((day(on, 10), f"VIR {client.upper()} {number}", total))
    docs += [Document(f"{n}.pdf", "expense", Issuer(who, "", ""), invoice=Invoice(n, on, name, [InvoiceLine(label, a, "UNKNOWN")], a, 0, a, False)) for n, on, who, label, a in bought]
    docs.append(Document("releve.pdf", "bank_statement", Issuer(name, "", ""), bank=BankStatement(2026, [BankLine(*l) for l in sorted(lines)])))
    if urssaf:
        docs.append(Document("urssaf.pdf", "urssaf_recap", Issuer(name, "", ""), urssaf=UrssafRecap(2026, False, [UrssafQuarter(*q) for q in urssaf])))
    return rules.compute(docs, 2026, vl=False, activity=answer)


class Base(unittest.TestCase):
    def boxes(self, res, **want):
        self.assertEqual({k: round(v, 2) for k, v in res.boxes.items()}, {f"5{k}": v for k, v in want.items()}, res.flags + res.info)

    def told(self, among, *words):
        """Exactly one sentence carries all these words."""
        hits = [s for s in among if all(w in s for w in words)]
        self.assertEqual(len(hits), 1, f"{words} in {among}")
        return hits[0]

    def silent(self, among, *words):
        self.assertFalse([s for s in among if any(w in s for w in words)], among)


GOODS = [("F-1", "2026-01-12", "Robotique du Phare", ("Boîtiers imprimés x40", 900.0, KO)), ("F-2", "2026-03-10", "Maquettes Lumen", ("Façades en résine", 600.0, KO), ("Remise en service d'une imprimante", 100.0, KP))]
WORK = [("F-1", "2026-01-12", "Robotique du Phare", ("Révision complète", 900.0, KP)), ("F-2", "2026-03-10", "Maquettes Lumen", ("Réparation", 600.0, KP), ("Pneus", 100.0, KO))]
LESSONS = [("F-1", "2026-01-12", "École du Phare", ("Cours de modelage, 6 séances", 900.0, HQ)), ("F-2", "2026-03-10", "Restaurant Lumen", ("Assiettes grès x 20", 300.0, KO), ("Bols x 24", 100.0, KO))]


class WhereACreditGoes(Base):
    """An activity that sells and serves: what the wording names, the market place, the payer, then what the invoices are mostly made of."""

    def test_what_the_invoices_are_mostly_made_of(self):
        for label in ("VIR STRIPE PAYOUT 7B8QV0", "VIR SEPA SUMUP PAYMENTS LTD PID88", "VERSEMENT ESPECES AGENCE", "REMISE CHEQUES 0012", "VIR SARL LES GLYCINES"):
            for activity in ("Fabrication et vente de pièces imprimées, réparation d'imprimantes 3D", CYCLES, "Vente de miel et ateliers", "Artisan : fourniture et pose de stores"):
                with self.subTest(label, activity=activity):
                    res = pile(activity, GOODS, ("2026-05-12", label, 200.0))
                    self.boxes(res, KO=1700.0, KP=100.0)
                    self.told(res.flags, "1 mouvement", "200,00 €", "placé en 5KO", "5KP", "à vérifier")
                    self.boxes(pile(activity, WORK, ("2026-05-12", label, 200.0)), KO=100.0, KP=1700.0)

    def test_what_the_wording_names(self):
        """The words of the work come before the thing it is done on: « cours de poterie »."""
        for label, box in (("VIR MME DUVAL CLEMENCE COURS DE POTERIE", HQ), ("VIR M LENTZ HUGO STAGE TOURNAGE JUILLET", HQ), ("VIR INST MME LENTZ ANNE SEANCE DU 12", HQ), ("Virement de Paul Garance • modelage", HQ), ("VIR SEPA MME DELORME YVETTE COURS TRIM 1", HQ),
                           ("VIR M LENTZ HUGO COMMANDE 118", KO), ("VIR INST M LENTZ HUGO ACHAT CADEAU ASSIETTES", KO), ("VIR MME DUVAL CLEMENCE ASSIETTES", KO), ("VIR INST M LENTZ HUGO BOL ET ASSIETTE", KO), ("VIR SEPA MME DELORME YVETTE POTERIES", KO)):
            with self.subTest(label):
                res = pile(POTTER, LESSONS, ("2026-05-12", label, 200.0))
                self.boxes(res, **({"HQ": 1100.0, "KO": 400.0} if box == HQ else {"HQ": 900.0, "KO": 600.0}))
                self.silent(res.flags, "mouvement")
        for label, box in (("VIR MME DUVAL CLEMENCE REPARATION VELO", KP), ("VIR M LENTZ HUGO REVISION", KP), ("VIR M LENTZ HUGO VELO", KO), ("VIR M LENTZ HUGO PNEUS", KO)):
            with self.subTest(label):
                self.boxes(pile("Vente de vélos, réparation", WORK, ("2026-05-12", label, 200.0)), **({"KO": 100.0, "KP": 1700.0} if box == KP else {"KO": 300.0, "KP": 1500.0}))

    def test_what_this_payer_buys(self):
        """Without a word, the client of the lessons pays for lessons and the restaurant for plates, whatever weighs most."""
        self.boxes(pile(POTTER, LESSONS, ("2026-05-12", "VIR RESTAURANT LUMEN", 200.0)), HQ=900.0, KO=600.0)
        more = LESSONS + [("F-3", "2026-04-10", "Hôtel Garance", ("Vases", 2000.0, KO))]
        self.boxes(pile(POTTER, more, ("2026-05-12", "VIR ECOLE DU PHARE", 200.0)), HQ=1100.0, KO=2400.0)
        self.boxes(pile(POTTER, more, ("2026-05-12", "VIR SUMUP PAYMENTS PID88", 200.0)), HQ=900.0, KO=2600.0)

    def test_the_sales_of_a_site_are_not_always_goods(self):
        """« VENTES JANVIER »: the files that a teachers' site sells for its author, and the declarations say that she mostly lives on them."""
        author = [("F-1", "2026-01-12", "Librairie Colibri", ("Jeux de cartes imprimés", 900.0, KO)), ("F-2", "2026-02-10", "Groupe La Providence", ("Licence, fichiers de lecture", 100.0, HQ))]
        res = pile("Création de ressources pédagogiques (profession libérale) et vente de jeux imprimés", author, ("2026-05-12", "VIREMENT DE CARTABLIA SAS REFERENCE : VENTES AVRIL", 200.0), urssaf=[("T1", HQ, 1500.0), ("T1", KO, 900.0)])
        self.boxes(res, HQ=300.0, KO=900.0)

    def test_an_open_invoice_of_this_amount(self):
        """A cheque has no name: the invoice of the same price that nobody seems to have paid tells more than the weight of the others. Two of them, in the two boxes: the weight again."""
        cheque = ("2026-05-12", "REMISE CHEQUES 0012", 200.0)
        repair, part = ("F-8", "2026-06-20", "Mme Anne Leroy", ("Réparation", 200.0, KP)), ("F-9", "2026-06-20", "M. Paul Martin", ("Pièce", 200.0, KO))
        for others, ko, kp in (([repair], 1500.0, 300.0), ([repair, part], 1700.0, 100.0), ([("F-8", "2026-06-20", "Mme Anne Leroy", ("Réparation", 90.0, KP))], 1700.0, 100.0)):
            with self.subTest(others):
                res = pile("Vente et réparation d'imprimantes 3D", GOODS, cheque, unpaid=others)
                self.boxes(res, KO=ko, KP=kp)
                self.told(res.flags, "1 mouvement (200,00 €) sans catégorie lisible", "à vérifier")

    def test_a_market_place_of_goods_first(self):
        self.boxes(pile(CYCLES, WORK, ("2026-05-12", "VIR MANGOPAY LEBONCOIN 88120", 200.0)), KO=300.0, KP=1500.0)

    def test_a_header_with_one_nature_and_lines_of_both(self):
        """What reads like goods has its own box; without a word, the header answers."""
        for label, ko in (("VIR M LENTZ HUGO PNEUS", 300.0), ("VIR M LENTZ HUGO", 100.0), ("VIR SUMUP PAYMENTS PID88", 100.0), ("VIR M LENTZ HUGO POSE PNEUS", 100.0)):
            with self.subTest(label):
                self.boxes(pile("Artisan réparateur de cycles", WORK, ("2026-05-12", label, 200.0)), KO=ko, KP=1800.0 - ko)

    def test_one_activity_keeps_its_box(self):
        only = [("F-1", "2026-01-12", "Robotique du Phare", ("Cours de vente", 900.0, HQ))]
        self.boxes(pile("Formation à la vente (BNC)", only, ("2026-05-12", "VIR M LENTZ HUGO VENTE", 200.0)), HQ=1100.0)
        self.boxes(pile("Vente de poteries", [("F-1", "2026-01-12", "Restaurant Lumen", ("Assiettes", 900.0, KO))], ("2026-05-12", "VIR M LENTZ HUGO COURS", 200.0)), KO=1100.0)
        self.boxes(pile(POTTER, LESSONS, ("2026-05-12", "VIR M LENTZ HUGO COURS", 200.0), answer="Vente de marchandises (BIC ventes)"), KO=1500.0)

    def test_nothing_tells_without_an_invoice(self):
        self.boxes(pile(CYCLES, [], ("2026-05-12", "VIR SUMUP PAYMENTS PID88", 200.0)), KP=200.0)

    def test_a_line_without_a_category_stays_with_the_services(self):
        res = pile(CYCLES, GOODS + [("F-3", "2026-04-10", "Hôtel Garance", ("Divers", 50.0, "UNKNOWN"))], ("2026-05-12", "VIR SUMUP PAYMENTS PID88", 200.0))
        self.boxes(res, KO=1700.0, KP=150.0)
        said = self.told(res.flags, "Activité mixte")
        for words in ("1 mouvement (F-3 ; 50,00 €)", "placé en 5KP", "1 mouvement (200,00 €)", "placé en 5KO"):
            self.assertIn(words, said)


class TheDeclaredSplit(Base):
    """The user has already said how much of each: the credits without a category follow the declaration when the total of a period is the declared one."""
    A, B, C = ("2026-02-12", "VIR M LENTZ HUGO", 200.0), ("2026-02-14", "REMISE CHEQUES 0012", 150.0), ("2026-05-12", "VIR SUMUP PAYMENTS PID88", 300.0)

    def year(self, *moves, urssaf, activity=CYCLES, bills=GOODS):
        return pile(activity, bills, *moves, urssaf=urssaf)

    def settled(self, res, count, amount):
        self.silent(res.flags, "mixte", "mouvement", "Vérifiez la catégorie", "répartition")
        self.told(res.info, count, amount, "répartition de vos déclarations")

    def test_one_way_gives_the_declared_amounts(self):
        """What the invoices weigh most is only a guess: the cheque is for goods, the transfer for work."""
        for t1, ko in (((KP, 300.0), (KO, 1650.0)), 1650.0), (((KP, 250.0), (KO, 1700.0)), 1700.0), (((KP, 450.0), (KO, 1500.0)), 1500.0), (((KP, 100.0), (KO, 1850.0)), 1850.0):
            with self.subTest(t1):
                res = self.year(self.A, self.B, urssaf=[("T1", *q) for q in t1])
                self.boxes(res, KO=ko, KP=1950.0 - ko)
                self.settled(res, "2 crédits sans facture", "350,00 €")

    def test_a_credit_for_both(self):
        """The payout of a week of cards: goods and labour in one amount."""
        res = self.year(self.A, urssaf=[("T1", KP, 180.0), ("T1", KO, 1620.0)])
        self.boxes(res, KO=1620.0, KP=180.0)
        self.settled(res, "1 crédit sans facture", "200,00 €")
        self.assertEqual(round(sum(r.amount_ht for r in res.receipts), 2), 1800.0)
        self.assertEqual(sorted(r.amount_ht for r in res.receipts if "LENTZ" in r.source), [80.0, 120.0])

    def test_each_period_for_itself(self):
        """The spring is not declared to the euro: its credit is still asked about, the winter is settled."""
        res = self.year(self.A, self.C, urssaf=[("T1", KP, 300.0), ("T1", KO, 1500.0), ("T2", KP, 40.0), ("T2", KO, 90.0)])
        self.boxes(res, KO=1800.0, KP=300.0)
        self.told(res.info, "1 crédit sans facture", "200,00 €", "répartition de vos déclarations")
        self.told(res.flags, "1 mouvement (300,00 €)", "placé en 5KO", "à vérifier")
        res = self.year(self.A, self.C, urssaf=[("T1", KP, 300.0), ("T1", KO, 1500.0)])
        self.boxes(res, KO=1800.0, KP=300.0)
        self.told(res.flags, "1 mouvement (300,00 €)", "à vérifier")

    def test_months_the_year_and_a_payment_declared_later(self):
        for urssaf in ([("M01", KO, 900.0), ("M02", KP, 200.0), ("M03", KO, 600.0), ("M03", KP, 100.0)], [("AN", KO, 1500.0), ("AN", KP, 300.0)]):
            with self.subTest(urssaf):
                res = self.year(self.A, urssaf=urssaf)
                self.boxes(res, KO=1500.0, KP=300.0)
                self.settled(res, "1 crédit sans facture", "200,00 €")
        res = self.year(self.A, self.C, urssaf=[("T1", KO, 1500.0), ("T1", KP, 350.0), ("T2", KO, 250.0)])      # 50 € cashed in the spring, declared with the winter
        self.boxes(res, KO=1750.0, KP=350.0)
        self.settled(res, "2 crédits sans facture", "500,00 €")

    def test_another_total_proves_nothing(self):
        for urssaf in ([("T1", KP, 300.0), ("T1", KO, 1400.0)], [("T1", KP, 700.0), ("T1", KO, 1500.0)], [("T1", "UNKNOWN", 1800.0)]):
            with self.subTest(urssaf):
                res = self.year(self.A, urssaf=urssaf)
                self.silent(res.info, "répartition de vos déclarations")
                self.told(res.flags, "1 mouvement (200,00 €)", "à vérifier")

    def test_invoices_that_say_otherwise_are_asked_about(self):
        """600 € of work declared, 300 at most without touching an invoice that was read: a question, as before."""
        res = self.year(self.A, urssaf=[("T1", KP, 700.0), ("T1", KO, 1100.0)])
        self.told(res.flags, "Activité mixte", "à vérifier avant de déclarer")
        self.silent(res.info, "répartition de vos déclarations")


DEV = "Développement web et maintenance de sites"


class AClientWhoPaysInParts(Base):
    """The bank writes the company, the invoice the sign: « SARL VIEUX PRESSOIR » is the Auberge du Vieux Pressoir. Two or three transfers that add up to the invoice, to the cent."""
    def open_(self, client, *moves, amount=1350.0):
        return pile(DEV, [("F-1", "2026-01-12", "Kaolin Systèmes", ("Développement", 900.0, HQ))], *[(f"2026-0{4 + k}-08", *m) for k, m in enumerate(moves)],
                    unpaid=[("F-14", "2026-03-16", client, ("Site vitrine et réservation en ligne", amount, HQ))])

    def test_two_or_three_parts(self):
        for client, *moves in (("Auberge du Vieux Pressoir", ("VIR SEPA RECU /DE SARL VIEUX PRESSOIR /MOTIF SITE INTERNET ACOMPTE", 675.0), ("VIR SEPA RECU /DE SARL VIEUX PRESSOIR /MOTIF SOLDE SITE INTERNET", 675.0)),
                               ("Théâtre du Pont Vert", ("VIR ASSO PONT VERT", 400.0), ("VIR ASSO PONT VERT", 950.0)),
                               ("Librairie des Trois Marches", ("VIR EURL TROIS MARCHES 1/3", 450.0), ("VIR EURL TROIS MARCHES 2/3", 450.0), ("VIR EURL TROIS MARCHES 3/3", 450.0)),
                               ("Auberge du Vieux Pressoir", ("VIR SARL VIEUX PRESSOIR ACOMPTE F-14", 405.0), ("VIR SARL VIEUX PRESSOIR SOLDE", 945.0))):
            with self.subTest(client, moves=moves):
                res = self.open_(client, *moves)
                self.boxes(res, HQ=2250.0)
                self.silent(res.flags, "F-14", "VIR")
                self.assertTrue(all("facture" in r.source for r in res.receipts), [r.source for r in res.receipts])

    def test_what_does_not_add_up_or_comes_from_another(self):
        for client, *moves in (("Auberge du Vieux Pressoir", ("VIR SARL VIEUX PRESSOIR", 675.0), ("VIR SARL VIEUX PRESSOIR", 600.0)), ("Auberge du Vieux Pressoir", ("VIR SARL PRESSOIR NORMAND", 675.0), ("VIR SARL PRESSOIR NORMAND", 675.0)),
                               ("Mme Anne Leroy", ("VIR M PAUL LEROY", 675.0), ("VIR M PAUL LEROY", 675.0))):
            with self.subTest(client, moves=moves):
                self.told(self.open_(client, *moves).flags, "F-14", "à vérifier")


class AClientWhoBecomesTheEmployer(Base):
    """A transfer without an invoice or a reason, that the next pay of the same payer lacks to the cent: an advance on wages."""
    WAGES = ("2026-09-29", "VIR KAOLIN SYSTEMES SALAIRE SEPT", 987.16), ("2026-10-29", "VIR KAOLIN SYSTEMES SALAIRE OCT", 2337.16), ("2026-11-27", "VIR KAOLIN SYSTEMES SALAIRE NOV", 2337.16)
    BILL = [("F-1", "2026-01-12", "Kaolin Systèmes SAS", ("Développement, 3 jours", 900.0, HQ))]

    def hired(self, label, amount=1350.0, on="2026-09-11", wages=WAGES):
        return pile(DEV, self.BILL, (on, label, amount), *wages)

    def test_what_the_pay_lacks(self):
        for label in ("VIR SEPA RECU /DE KAOLIN SYSTEMES /MOTIF VIREMENT /REF NOTPROVIDED", "VIR KAOLIN SYSTEMES", "VIR SEPA KAOLIN SYSTEMES SAS ACOMPTE", "VIR INST KAOLIN SYSTEMES AVANCE"):
            with self.subTest(label):
                res = self.hired(label)
                self.boxes(res, HQ=900.0)
                self.told(res.info, label, "1 350,00 €", "29/09/2026", "avance sur salaire")
                self.silent(res.flags, f"« {label} »")
        other = tuple((d, l.replace("SALAIRE", "PAIE"), a) for d, l, a in self.WAGES)
        self.boxes(self.hired("VIR KAOLIN SYSTEMES", wages=other), HQ=900.0)
        self.boxes(self.hired("VIR KAOLIN SYSTEMES", on="2026-08-25"), HQ=900.0)          # the end of the month before

    def test_what_nothing_proves(self):
        for label, amount, on, wages in (("VIR KAOLIN SYSTEMES", 1300.0, "2026-09-11", self.WAGES), ("VIR KAOLIN SYSTEMES", 1350.0, "2026-06-11", self.WAGES), ("VIR KAOLIN SYSTEMES", 1350.0, "2026-10-02", self.WAGES),
                                         ("VIR KAOLIN SYSTEMES PRESTATION MIGRATION", 1350.0, "2026-09-11", self.WAGES), ("VIR AGENCE LUMEN", 1350.0, "2026-09-11", self.WAGES), ("VIR KAOLIN SYSTEMES", 1350.0, "2026-09-11", self.WAGES[:2])):
            with self.subTest(label, amount=amount, on=on):
                self.silent(self.hired(label, amount, on, wages).info, "avance sur salaire")


class MoneyThatGoesBack(Base):
    """An order, sessions or a word of the trade next to the word of a refund, and somebody who had paid at least as much: the box goes down, and one point says so."""
    COACH, TEA = "Coaching sportif, cours collectifs", "Vente de thés, infusions et accessoires"

    def back(self, activity, *moves, cat=HQ, **kw):
        return pile(activity, [("F-1", "2026-01-12", "Fit'Zone Cergy", ("Cours collectifs" if cat == HQ else "Thé vert, 2 kg", 490.0, cat))], *moves, **kw)

    def lowered(self, res, label, amount, **boxes):
        self.boxes(res, **boxes)
        self.told(res.flags, "Rendu à un client, déduit", f"« {label} »", f"baisse de {rules._eur(amount)}", "à vérifier")
        self.silent(res.flags, "Argent rendu", "Argent envoyé")

    def test_the_same_person_and_the_words_of_the_sale(self):
        for paid, label in (("VIR INST MME VASQUEZ INES CARNET 5 SEANCES", "VIR EMIS MME VASQUEZ INES REMB 3 SEANCES BLESSURE"), ("VIR INST MME VASQUEZ INES", "VIR SEPA MME INES VASQUEZ REMBOURSEMENT COACHING"),
                            ("VIR SEPA RECU /DE MME VASQUEZ INES /MOTIF COURS COLLECTIFS", "VIR SEPA EMIS /MOTIF REMBT COURS NON SUIVIS /BEN MME VASQUEZ INES"), ("Virement de Ines Vasquez • 5 séances", "Virement vers Ines Vasquez • séances annulées")):
            with self.subTest(label):
                self.lowered(self.back(self.COACH, ("2026-04-21", paid, 225.0), ("2026-05-28", label, -135.0)), label, 135.0, HQ=580.0)

    def test_an_order(self):
        for paid, label in (("Paiement Express Checkout de Mireille Chaumont - commande #1238", "Remboursement envoyé à Mireille Chaumont - commande #1238"), ("VIR STRIPE PAYOUT 6HY5N3", "Gaëtan Le Moigne - Virement émis - Remboursement commande 1187 colis perdu"),
                            ("REMISE CB TPE 4587", "VIR EMIS MME LEA BONNEFOY REMBOURSEMENT COMMANDE"), ("VIR SUMUP PAYMENTS PID88", "VIR INST LEA BONNEFOY REMB COMMANDE THES")):
            with self.subTest(label):
                self.lowered(self.back(self.TEA, ("2026-04-21", paid, 89.0), ("2026-05-28", label, -44.5), cat=KO), label, 44.5, KO=534.5)

    def test_the_box_of_what_they_paid(self):
        res = pile(POTTER, LESSONS, ("2026-04-21", "VIR MME DUVAL CLEMENCE ASSIETTES", 200.0), ("2026-05-28", "VIR EMIS MME DUVAL CLEMENCE REMB ASSIETTES CASSEES", -50.0))
        self.lowered(res, "VIR EMIS MME DUVAL CLEMENCE REMB ASSIETTES CASSEES", 50.0, HQ=900.0, KO=550.0)

    def test_the_question_names_the_box_of_the_credit(self):
        res = pile(POTTER, LESSONS, ("2026-04-21", "VIR MME DUVAL CLEMENCE ASSIETTES", 200.0), ("2026-05-28", "VIR EMIS MME DUVAL CLEMENCE TROP PERCU", -50.0))
        self.boxes(res, HQ=900.0, KO=600.0)
        self.told(res.flags, "Argent rendu", "baisse de 50,00 € en 5KO")

    def test_what_a_body_that_pays_takes_back(self):
        nurse = "Infirmière diplômée d'État libérale - soins infirmiers à domicile"
        paid = [(f"2026-0{m}-12", f"VIREMENT EN VOTRE FAVEUR CPAM DU FINISTERE ACTES LOT 61{m}", 400.0) for m in range(3, 9)]
        for label in ("PRELEVEMENT CPAM DU FINISTERE RECUPERATION INDU LOT 631 ACTES EN DOUBLE", "PRLV SEPA CPAM DU FINISTERE INDU", "PRLV CPAM FINISTERE RECUPERATION INDUS"):
            with self.subTest(label):
                res = pile(nurse, [("F-1", "2026-01-12", "EHPAD Kerlys", ("Vacations infirmières", 660.0, HQ))], *paid, ("2026-09-16", label, -86.4))
                self.boxes(res, HQ=2973.6)
                self.told(res.info, f"« {label} »", "86,40 €", "déduit")
                self.silent(res.flags, "INDU")
        res = self.back(self.COACH, ("2026-03-05", "VIR CPAM DU FINISTERE INDEMNITES JOURNALIERES", 300.0), ("2026-09-16", "PRELEVEMENT CPAM DU FINISTERE RECUPERATION INDU IJ", -86.4))
        self.boxes(res, HQ=490.0)          # what was never counted is not deducted

    def test_what_stays_a_question(self):
        """No word of a sale, or more than they paid, or before they paid: the question of before, and never silence."""
        for label, amount, on in (("VIR EMIS MME VASQUEZ INES REMB BLESSURE", -135.0, "2026-05-28"), ("VIR EMIS MME VASQUEZ INES REMB SEANCES", -335.0, "2026-05-28"), ("VIR EMIS MME VASQUEZ INES TROP PERCU", -135.0, "2026-05-28")):
            with self.subTest(label, amount=amount):
                res = self.back(self.COACH, ("2026-04-21", "VIR INST MME VASQUEZ INES CARNET 5 SEANCES", 225.0), (on, label, amount))
                self.boxes(res, HQ=715.0)
                self.told(res.flags, "Argent rendu", f"« {label} »", "à vérifier")

    def test_what_is_not_a_refund_of_a_sale(self):
        for label in ("VIR EMIS MME VASQUEZ INES REMB PRET SEANCES", "VIR EMIS M SALIF OUEDRAOGO REMB PRET FOUR", "VIR EMIS TEIXEIRA ROSA REMBOURSEMENT CAUTION", "VIR MAMAN REMBOURSEMENT COURSES", "VIR EMIS HUGO LENTZ REMBOURSEMENT STAGE",
                      "CB REMBOURSEMENT COMMANDE FNAC", "PRLV SEPA GYM PRO ABONNEMENT SEANCES"):
            with self.subTest(label):
                res = self.back(self.COACH, ("2026-04-21", "VIR INST MME VASQUEZ INES CARNET 5 SEANCES", 225.0), ("2026-05-28", label, -60.0))
                self.boxes(res, HQ=715.0)
                self.silent(res.flags, "déduit")

    def test_an_order_from_another_shop(self):
        """Nobody has a name on the payouts: « COMMANDE FNAC » is what a friend had bought for the user, not an order of tea."""
        for label in ("VIR EMIS PAUL DURAND REMB COMMANDE FNAC", "VIR EMIS PAUL DURAND REMBOURSEMENT COMMANDE GROUPEE CHAUSSURES"):
            with self.subTest(label):
                res = self.back(self.TEA, ("2026-04-21", "VIR STRIPE PAYOUT 6HY5N3", 89.0), ("2026-05-28", label, -60.0), cat=KO)
                self.boxes(res, KO=579.0)
        for label in ("VIR EMIS PAUL DURAND REMB COMMANDE N 1187", "VIR EMIS PAUL DURAND REMB COMMANDE ANNULEE"):
            with self.subTest(label):
                self.lowered(self.back(self.TEA, ("2026-04-21", "VIR STRIPE PAYOUT 6HY5N3", 89.0), ("2026-05-28", label, -60.0), cat=KO), label, 60.0, KO=519.0)

    def test_never_more_than_they_paid_nor_twice(self):
        res = self.back(self.COACH, ("2026-04-21", "VIR INST MME VASQUEZ INES CARNET 5 SEANCES", 225.0), ("2026-05-28", "VIR EMIS MME VASQUEZ INES REMB 3 SEANCES", -135.0), ("2026-06-28", "VIR EMIS MME VASQUEZ INES REMB 3 SEANCES", -135.0))
        self.boxes(res, HQ=580.0)
        self.told(res.flags, "Argent rendu", "28/06/2026")


if __name__ == "__main__":
    unittest.main()
