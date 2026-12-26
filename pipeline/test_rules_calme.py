"""What an ordinary year does not ask: the papers answer, so the sentence is information. Each kind comes with the cases that must still be asked.
Seam: rules.compute. Names, numbers and amounts are fictitious."""
import unittest
from pipeline import rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap

DESIGN = "Graphisme et identité visuelle"
WHOLE_YEAR = [("2026-01-02", "FRAIS TENUE DE COMPTE", -3.0), ("2026-12-30", "FRAIS TENUE DE COMPTE", -3.0)]


def me(activity=DESIGN):
    return Issuer("Clara EXEMPLAIRE", activity, "")


def inv(number, date, client, *lines, activity=DESIGN, credit=False):
    """lines: (label, amount, category), or one amount."""
    lines = [InvoiceLine("Prestation", l, "BNC") if isinstance(l, float) else InvoiceLine(*l) for l in lines]
    total = sum(l.amount_ht for l in lines)
    return Document(f"{number.replace('/', '-')}.pdf", "credit_note" if credit else "invoice", me(activity), invoice=Invoice(number, date, client, lines, total, 0.0, total, credit))


def bank(*lines, whole=True, file="releve.pdf"):
    return Document(file, "bank_statement", Issuer(), bank=BankStatement(2026, [BankLine(*l) for l in [*lines, *(WHOLE_YEAR if whole else [])]]))


def bill(issuer="Imprimerie Fictive SAS", client="Clara Exemplaire", amount=84.0, number="IF-9", kind="expense", **kw):
    """What the user bought. A till receipt has no client, and some readers give no amount either."""
    invoice = Invoice(number, "2026-05-04", client, [InvoiceLine("Papier", amount, "UNKNOWN")], amount, 0.0, amount) if amount else None
    return Document(f"achat-{number}.pdf", kind, Issuer(issuer, "", ""), invoice=invoice, **kw)


LUMEN = [inv("F-1", "2026-03-02", "Agence Lumen", 500.0), bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0))]


class Calm(unittest.TestCase):
    def compute(self, *docs, **answers):
        return rules.compute(list(docs), 2026, vl=False, **answers)

    def asked(self, res, *words):
        self.assertEqual(len([f for f in res.flags if all(w in f for w in words)]), 1, (words, res.flags))

    def informed(self, res, *words):
        """Said once, among what was done, and not among the questions."""
        self.assertEqual(len([f for f in res.info if all(w in f for w in words)]), 1, (words, res.info, res.flags))
        self.assertEqual([f for f in res.flags if all(w in f for w in words)], [])

    def quiet(self, res):
        self.assertEqual([f for f in res.flags if not f.startswith("Aucun document URSSAF")], [])


class Activity(Calm):
    """The category decides the box: when every line reads the same and no header says otherwise, the documents have answered."""

    def year(self, activity, *lines, extra=()):
        total = sum(l[1] for l in lines)
        return self.compute(inv("F-1", "2026-03-02", "Agence Lumen", *lines, activity=activity), *extra, bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", total)))

    def test_every_line_reads_the_same(self):
        for activity, category, box in ((DESIGN, "BNC", "5HQ"), ("Dessinateur projeteur en bâtiment", "BNC", "5HQ"), ("Conseil en communication", "BNC", "5HQ"),
                                        ("Transport de personnes - VTC", "BIC_SERVICES", "5KP"), ("Création de bijoux", "BIC_VENTES", "5KO")):
            with self.subTest(activity):
                res = self.year(activity, ("Première ligne", 300.0, category), ("Seconde ligne", 200.0, category), ("Frais de port", 9.0, "UNKNOWN"))
                self.assertEqual(res.boxes, {box: 509.0})
                self.informed(res, activity, box, "espace Urssaf")
                self.quiet(res)

    def test_goods_and_labour_each_on_their_line(self):
        res = self.year("Électricité générale", ("Tableau électrique", 400.0, "BIC_VENTES"), ("Pose et raccordement", 600.0, "BIC_SERVICES"))
        self.assertEqual(res.boxes, {"5KO": 400.0, "5KP": 600.0})
        self.informed(res, "Électricité générale", "5KO", "5KP")

    def test_the_maintenance_of_a_website_is_not_a_craft(self):
        lines = [("Site vitrine", 300.0, "BNC")]
        declared = Document("urssaf.pdf", "urssaf_recap", me("Développement web et maintenance de sites"), urssaf=UrssafRecap(2026, False, [UrssafQuarter("T1", "BNC", 300.0)]))
        for extra in ((), (declared,)):
            res = self.year("Développement web et maintenance de sites", *lines, extra=extra)
            self.assertEqual(res.boxes, {"5HQ": 300.0})
            self.quiet(res)
        self.asked(self.year("Dépannage et maintenance de chaudières", *lines, extra=(declared,)), "maintenance de chaudières", "document URSSAF", "à vérifier")

    def test_what_the_documents_do_not_settle_is_asked(self):
        for why, activity, lines in (
                ("a line that was not read", DESIGN, [("Logo", 300.0, "BNC"), ("Divers", 200.0, "UNKNOWN")]),
                ("nothing was read", DESIGN, [("Logo", 300.0, "UNKNOWN")]),
                ("two kinds of services", DESIGN, [("Logo", 300.0, "BNC"), ("Pose", 200.0, "BIC_SERVICES")]),
                ("a liberal who sells goods", DESIGN, [("Logo", 300.0, "BNC"), ("Affiches", 200.0, "BIC_VENTES")]),
                ("one small line read as goods", "Électricité générale", [("Câble", 10.0, "BIC_VENTES"), ("Pose", 900.0, "BIC_SERVICES")]),
                ("the header says goods", "Création et vente d'affiches, prestations", [("Affiches", 300.0, "BNC")]),
                ("any service may be taken for BIC", "Conseil en organisation", [("Mission", 300.0, "BIC_SERVICES")]),
                ("no header", "", [("Mission", 300.0, "BIC_SERVICES")])):
            with self.subTest(why):
                res = self.year(activity, *lines)
                self.assertTrue([f for f in res.flags if f.startswith("Activité") or "Activité" in f], res.flags)

    def test_the_lines_and_the_trade_of_the_header(self):
        """The reader took the lines for another nature than the trade that the header names: the box may be the wrong one."""
        for activity, category in (("Artiste peintre", "BIC_VENTES"), ("Illustratrice", "BIC_VENTES"), ("Traductrice indépendante", "BIC_SERVICES"), ("Rédaction web", "BIC_SERVICES"), ("Développeur web", "BIC_SERVICES"),
                                   ("Métier inconnu", "BIC_SERVICES"), ("Plombier chauffagiste", "BNC"), ("Coiffure à domicile", "BNC"), ("Nettoyage de bureaux", "BNC"), ("Peinture en bâtiment", "BNC")):
            with self.subTest(activity):
                self.asked(self.year(activity, ("Travail de mars", 300.0, category)), activity, "ne tranchent pas", "à vérifier")
        for activity, category, box in (("Prestations de nettoyage", "BIC_SERVICES", "5KP"), ("Nettoyage professionnel de vitres", "BIC_SERVICES", "5KP"), ("Services de repassage à domicile", "BIC_SERVICES", "5KP"), ("Artisan peintre", "BIC_SERVICES", "5KP"),
                                        ("Peinture en bâtiment", "BIC_SERVICES", "5KP"), ("Barbier coiffeur", "BIC_SERVICES", "5KP"), ("Cours de couture", "BNC", "5HQ"), ("Dessinateur en menuiserie", "BNC", "5HQ"),
                                        ("Montage vidéo", "BNC", "5HQ"), ("Savons et bougies", "BIC_VENTES", "5KO"), ("Artiste peintre, vente de toiles", "BIC_VENTES", "5KO")):
            with self.subTest(activity):
                res = self.year(activity, ("Travail de mars", 300.0, category))
                self.assertEqual(res.boxes, {box: 300.0})
                self.quiet(res)

    def test_a_credit_without_an_invoice_next_to_two_natures(self):
        """Nothing says whether it pays for goods or for labour."""
        res = self.compute(inv("F-1", "2026-03-02", "Agence Lumen", ("Tableau", 400.0, "BIC_VENTES"), ("Pose", 600.0, "BIC_SERVICES"), activity="Électricité générale"),
                           bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 1000.0), ("2026-04-20", "VIR SEPA STUDIO PAVOT", 700.0)))
        self.asked(res, "Électricité générale", "ne tranchent pas")


class Purchases(Calm):
    def test_a_purchase_is_information(self):
        for d in (bill(), bill(client=""), bill(amount=0), bill(client="EXEMPLAIRE Clara EI")):
            res = self.compute(*LUMEN, d)
            self.informed(res, d.file, "achat")
            self.quiet(res)
        platform = self.compute(*LUMEN, bill("Etsy Ireland UC", number="ET-1"), bill("Etsy Ireland UC", number="ET-2"))
        self.informed(platform, "2 achats", "achat-ET-1.pdf", "achat-ET-2.pdf")

    def test_what_may_be_a_sale_is_asked(self):
        paid = lambda label, amount: bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), ("2026-05-20", label, amount))
        for why, docs in (
                ("the user issued it", [*LUMEN, bill("Clara Exemplaire", "Studio Pavot")]),
                ("nobody was read as the issuer", [*LUMEN, bill("")]),
                ("billed to somebody else", [*LUMEN, bill(client="Studio Pavot")]),
                ("the issuer is a client: the two names may be the wrong way round", [*LUMEN, bill("Agence Lumen")]),
                ("a credit has this amount", [LUMEN[0], bill("Studio Pavot", amount=640.0), paid("VIR SEPA RECU 0098", 640.0)]),
                ("the issuer has paid", [LUMEN[0], bill("Studio Pavot", amount=0), paid("VIR SEPA STUDIO PAVOT", 640.0)]),
                ("hardly readable", [*LUMEN, bill(confidence=0.4)])):
            with self.subTest(why):
                self.asked(self.compute(*docs), docs[1].file if docs[1].doc_type == "expense" else docs[-1].file, "non pris en compte", "à vérifier")

    def test_the_issuer_has_paid_less_than_the_document(self):
        """A network that writes the invoices of its agents keeps its share: the paper explains the credit, and may be a sale."""
        months = [bill("Réseau Fictif Immo", amount=1200.0, number=f"RF-{m}") for m in (4, 5)]
        for credits in ([("2026-05-15", "VIR SEPA RESEAU FICTIF IMMO", 1110.0)], [("2026-05-15", "VIR SEPA RESEAU FICTIF IMMO", 2400.0)]):
            self.asked(self.compute(LUMEN[0], *months, bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), *credits)), "2 documents non pris en compte", "achat-RF-4.pdf", "à vérifier")
        telecom = [bill("Orange", amount=39.99, number=f"T-{m}") for m in (4, 5)]          # the town of Orange, and a supplier who gives a little back
        for label, amount in (("VIR SEPA MAIRIE D ORANGE", 450.0), ("VIR SEPA ORANGE", 12.0)):
            self.informed(self.compute(LUMEN[0], *telecom, bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), ("2026-05-15", label, amount))), "2 achats", "achat-T-4.pdf")

    def test_a_purchase_read_as_an_invoice(self):
        """Every file is read alone: the bill of a supplier often comes as « invoice »."""
        res = self.compute(*LUMEN, bill(kind="invoice"), bill("Papeterie Fictive", number="P-77"))
        self.assertEqual(res.boxes, {"5HQ": 500.0})
        self.informed(res, "2 achats", "achat-IF-9.pdf", "achat-P-77.pdf")
        self.quiet(res)
        for why, docs in (("a number like those of the user", [*LUMEN, bill("Studio Pavot", number="F-2", kind="invoice")]),
                          ("the issuer has paid it", [LUMEN[0], bill("Studio Pavot", number="77", amount=640.0, kind="invoice"), bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), ("2026-05-20", "VIR SEPA RECU 0098", 640.0))])):
            with self.subTest(why):
                self.asked(self.compute(*docs), "reçue d'un autre émetteur", "à vérifier")

    def test_a_file_that_is_no_purchase_keeps_its_question(self):
        res = self.compute(*LUMEN, bill(), Document("scan.pdf", "other", Issuer()))
        self.asked(res, "1 document non pris en compte", "scan.pdf")
        self.informed(res, "achat-IF-9.pdf")


class Unpaid(Calm):
    def test_the_last_weeks_of_the_year_are_paid_the_next_one(self):
        for day in ("2026-11-24", "2026-12-18"):
            res = self.compute(*LUMEN, inv("F-2", day, "Studio Pavot", 310.0))
            self.assertEqual(res.boxes, {"5HQ": 500.0})
            self.informed(res, "F-2", "310,00 €", "sans encaissement")
            self.quiet(res)

    def test_what_should_have_been_paid_is_asked(self):
        old, new = inv("F-2", "2026-06-18", "Studio Pavot", 310.0), inv("F-3", "2026-12-18", "Startup Kiwi", 90.0)
        res = self.compute(*LUMEN, old, new)
        self.asked(res, "1 facture de 2026", "F-2", "310,00 €", "à vérifier")
        self.informed(res, "F-3", "90,00 €")

    def test_a_paper_says_it_was_paid(self):
        late = inv("F-2", "2026-11-24", "Studio Pavot", 310.0)
        paid = inv("F-2", "2026-11-24", "Studio Pavot", 310.0)
        paid.invoice.paid_date = "2026-12-15"
        book = Document("livre.pdf", "receipts_ledger", me(), bank=BankStatement(2026, [BankLine("2026-03-20", "Agence Lumen F-1", 500.0), BankLine("2026-12-15", "Studio Pavot espèces", 310.0)]))
        declared = Document("urssaf.pdf", "urssaf_recap", me(), urssaf=UrssafRecap(2026, False, [UrssafQuarter("T1", "BNC", 500.0), UrssafQuarter("T4", "BNC", 310.0)]))
        for docs in ((paid,), (late, book), (late, declared)):
            res = self.compute(*LUMEN, *docs)
            self.assertEqual(res.boxes, {"5HQ": 500.0})
            self.asked(res, "sans encaissement trouvé", "F-2", "310,00 €", "à vérifier")
        paid.invoice.paid_date = "2027-01-08"
        self.informed(self.compute(*LUMEN, paid), "F-2", "sans encaissement")

    def test_a_statement_that_stops_too_soon(self):
        """The client may have paid after the last day read, on the account where clients pay."""
        first, card = ("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), [(f"2026-{m:02d}-08", "CARTE SUPERETTE", -9.0) for m in range(1, 13)]
        month = lambda m, account, day, *lines: bank((f"2026-{m:02d}-02", f"CARTE {account}", -7.0 - day), *lines, (f"2026-{m:02d}-{day}", f"PRLV {account}", -9.0 - day), whole=False, file=f"{account}-{m:02d}.pdf")
        late, home = inv("F-2", "2026-11-10", "Studio Pavot", 900.0), bank(*[(f"2026-{m:02d}-17", "CARTE EPICERIE", -5.0) for m in range(1, 13)], file="perso.pdf")
        pro = lambda last: [month(m, "PRO", 28, *([first] if m == 3 else [])) for m in range(1, last + 1)]
        for why, docs in (("the last statement ends on 8 December", [bank(first, *card, whole=False)]), ("the account of the clients stops in October", [bank(first, *card[:10], whole=False, file="pro.pdf"), home]),
                          ("the same, month by month", [*pro(10), *[month(m, "PERSO", 29) for m in range(1, 13)]])):
            with self.subTest(why):
                self.asked(self.compute(LUMEN[0], late, *docs), "sans encaissement trouvé", "F-2", "à vérifier")
        for why, docs in (("month by month until the end", [*pro(12), *[month(m, "PERSO", 29) for m in range(1, 13)]]), ("a savings account that rests since June", [bank(first), bank(("2026-06-02", "INTERETS", 4.0), whole=False, file="livret.pdf")]),
                          ("the first half of the year, given twice", [bank(first, *card), bank(first, *card[:6], whole=False, file="export.csv")])):
            with self.subTest(why):
                self.informed(self.compute(LUMEN[0], late, *docs), "F-2", "sans encaissement")

    def test_what_the_statements_leave_open_is_asked(self):
        december, etsy = inv("F-2", "2026-12-04", "Studio Pavot", 310.0), inv("F-2", "2026-12-04", "Clients Etsy (ventes en ligne)", 310.0)
        until = lambda *lines: bank(("2026-01-02", "FRAIS", -3.0), ("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), *lines, whole=False)
        for why, docs in (
                ("no statement for December", [december, until(("2026-11-28", "FRAIS", -3.0))]),
                ("a credit without an invoice has its amount", [december, until(("2026-05-20", "REMISE CHEQUE 0011223", 310.0), ("2026-12-30", "FRAIS", -3.0))]),
                ("an older invoice of this client was not paid here either", [december, inv("F-0", "2026-05-04", "Studio Pavot", 120.0), until(("2026-12-30", "FRAIS", -3.0))]),
                ("the sales of a platform, whose payouts are far below", [etsy, until(("2026-12-20", "VIR ETSY IRELAND UC PAYOUT", 100.0), ("2026-12-30", "FRAIS", -3.0))])):
            with self.subTest(why):
                self.asked(self.compute(LUMEN[0], *docs), "sans encaissement trouvé", "F-2", "à vérifier")
        self.asked(self.compute(LUMEN[0], december, until(("2026-12-20", "VIR SEPA STUDIO PAVOT", 280.0), ("2026-12-30", "FRAIS", -3.0))), "F-2", "310,00 €", "280,00 €", "Si le reste", "à vérifier")      # paid in part
        res = self.compute(LUMEN[0], etsy, until(("2026-12-20", "VIR ETSY IRELAND UC PAYOUT", 200.0), ("2026-12-30", "FRAIS", -3.0)))      # a plausible share: these payouts pay it (test_rules_journal)
        self.assertEqual(res.boxes, {"5HQ": 810.0})
        self.asked(res, "Ventes par Etsy", "F-2", "à confirmer")


class SamePrice(Calm):
    """A credit of the amount of an invoice, that names it otherwise than in full."""

    def paid(self, number, client, label, *others, amount=280.0, day="2026-03-10", billed="Traduction"):
        return self.compute(inv(number, "2026-02-27", client, (billed, amount, "BNC")), *others, bank((day, label, amount)))

    def test_the_label_says_which_invoice(self):
        for number, client, label in (
                ("2602", "Kubik Escalade SARL", "KUBIK ESCALADE Virements entrants LR2602"), ("2026-12", "Lycée agricole des Combes", "VIR AGENT COMPTABLE EPLEFPA COMBES - F2026-12"),
                ("F26-01", "Commune de Kerlouan-sur-Mer", "VIR SGC LESNEVEN MANDAT 118 BORD 14 COMMUNE DE KERLOUAN"), ("2026-003", "Ostéopathe Marion Quint", "VIR INST MLE QUINT MARION"),
                ("26/15", "Centre de loisirs du Marais", "VIR SEPA CTRE LOISIRS DU MARAIS"), ("26/04", "Mme Lacoste, pour Jules", "VIR SEPA MME LACOSTE VIRGINIE"),
                ("2026-13", "Me Solange Tardieu, notaire", "VIR ETUDE TARDIEU TRADUCTION DOSSIER 26118"),
                ("F-14", "Mme Anne Leroy", "VIR SEPA RECU FACT 14"), ("F-14", "Clinique vétérinaire des Tilleuls", "VIR SELARL CVT FACT F14"), ("LR-7", "Mme Anne Leroy", "VIR SEPA RECU LR7")):
            with self.subTest(label):
                res = self.paid(number, client, label)
                self.assertEqual(res.boxes, {"5HQ": 280.0})
                self.quiet(res)

    def test_a_label_that_may_be_somebody_else_is_asked(self):
        for number, client, label in (
                ("2602", "Kubik Escalade SARL", "VIR SEPA RECU 0098"), ("2602", "Mme Anne Leroy", "VIR LEROY MERLIN"), ("26/04", "M. Lacoste, pour Jules", "VIR SEPA MME LACOSTE VIRGINIE"),
                ("F26-01", "Commune de Saint-Yrieix", "VIR COMMUNE DE SAINT MALO"), ("F26-01", "Commune de Saint-Yrieix", "VIR SGC LIMOGES MANDAT 118"), ("02", "Mme Anne Leroy", "VIR SEPA AB02 REF 7710"),
                ("F-14", "Mme Anne Leroy", "VIR SEPA RECU 14"), ("F-14", "Mme Anne Leroy", "VIR SEPA DEVIS 14"), ("F-14", "Mme Anne Leroy", "VIR SEPA CLIENT 14"), ("F-14", "Mme Anne Leroy", "VIR SEPA FACT 14 MARS")):
            with self.subTest(label):
                self.asked(self.paid(number, client, label), "1 facture rapprochée", number, "à confirmer")

    def test_a_cheque_names_nobody(self):
        other = inv("F-9", "2026-02-20", "Studio Pavot", 95.0)
        res = self.paid("F-1", "Mme Anne Leroy", "REMISE CHEQUE N 7780021")
        self.informed(res, "chèque", "F-1", "7780021")
        self.quiet(res)
        # two invoices of one price, a cheque each: whichever pays which, both are paid
        both = self.compute(inv("F-1", "2026-02-27", "Mme Anne Leroy", 60.0), inv("F-2", "2026-02-27", "M. Paul Garnier", 60.0), bank(("2026-03-10", "REM CHQ 77101", 60.0), ("2026-03-12", "REM CHQ 77102", 60.0)))
        self.assertEqual(both.boxes, {"5HQ": 120.0})
        self.quiet(both)
        for why, res in (
                ("another invoice of this price waits", self.paid("F-1", "Mme Anne Leroy", "REMISE CHEQUE N 7780021", inv("F-2", "2026-02-20", "M. Paul Garnier", 280.0))),
                ("several cheques in one deposit", self.paid("F-1", "Mme Anne Leroy", "REMISE DE CHEQUES N 7780021 (2 CHQ)", other)),
                ("long after the invoice", self.paid("F-1", "Mme Anne Leroy", "REMISE CHEQUE N 7780021", day="2026-10-10"))):
            with self.subTest(why):
                self.asked(res, "1 facture rapprochée", "7780021", "à confirmer")


class Allowances(Calm):
    CREDITS = [("2026-04-07", "VIR CPAM LILLE DOUAI 261380077214", 46.8), *[(f"2026-{m:02d}-05", "VIR SEPA CAF DU RHONE", 148.52) for m in (2, 3, 4)], ("2026-05-12", "VIR FRANCE TRAVAIL OCCITANIE", 900.0)]

    def with_credits(self, *credits, activity=DESIGN, client="Agence Lumen", line=("Logo", 500.0, "BNC")):
        return self.compute(inv("F-1", "2026-03-02", client, line, activity=activity), bank(("2026-03-20", f"VIR SEPA {client.upper()} F-1", 500.0), *credits))

    def test_a_body_that_pays_no_client_of_this_activity(self):
        res = self.with_credits(*self.CREDITS)
        self.assertEqual(res.boxes, {"5HQ": 500.0})
        self.informed(res, "5 crédits non comptés", "CPAM", "CAF", "FRANCE TRAVAIL")
        self.quiet(res)
        self.assertEqual(len(res.aside), 5)
        self.assertFalse([a for a in res.aside if "à vérifier" in a["why"]], res.aside)

    def test_the_payer_as_each_bank_writes_it(self):
        for label in ("Virement reçu de CPAM DU RHONE", "Virement de la part de CAF DU RHONE", "Payment from FRANCE TRAVAIL", "VIR SEPA RECU /DE CPAM QUIMPER /MOTIF 389621095470 /REF 5092303830", "VIR HARMONIE MUTUELLE REMB SOINS",
                      "VIR SEPA MGEN REMB SOINS", "VIR ALAN REMBOURSEMENT SANTE", "VIR ASSUREUR FICTIF TROP PERCU COTISATION 2025", "VIR SEPA SCI DU PORT RESTIT DEPOT GARANTIE"):
            with self.subTest(label):
                self.informed(self.with_credits(("2026-04-07", label, 46.8)), "1 crédit non compté", label)
        self.asked(self.with_credits(("2026-04-07", "VIR HARMONIE MUTUELLE REMB SOINS", 46.8), client="Harmonie Mutuelle"), "non compté", "HARMONIE", "à vérifier")

    def test_what_may_pay_for_the_work_is_asked(self):
        cpam, caf, _, _, work = self.CREDITS
        for why, res in (
                ("a taxi", self.with_credits(cpam, activity="Taxi conventionné", line=("Course", 500.0, "BIC_SERVICES"))),
                ("only the regime is known", self.with_credits(cpam, activity="Activité libérale (BNC)")), ("the same, for services", self.with_credits(work, activity="Micro-entrepreneur, prestations de services")),
                ("far more than anybody is paid back", self.with_credits(*[(f"2026-{m:02d}-12", "VIR CPAM RHONE 201872", 1450.0) for m in (2, 3, 4)])),
                ("a consultant in human resources", self.with_credits(work, activity="Conseil en ressources humaines")), ("children after school", self.with_credits(caf, activity="Accueil périscolaire")),
                ("care paid back by a person", self.with_credits(("2026-04-07", "VIR MME AUBIN REMBOURSEMENT SOINS", 46.8))), ("the insurer is a client", self.with_credits(("2026-04-07", "VIR ALAN REMBOURSEMENT SANTE", 46.8), client="Alan Assurance")),
                ("workshops for families", self.with_credits(caf, activity="Animation d'ateliers parents-enfants")), ("a trainer", self.with_credits(work, activity="Formatrice en bureautique")),
                ("somebody helped with a public body", self.with_credits(("2026-04-07", "VIR SOPHIE DELMAS DOSSIER CAF", 90.0))),
                ("one of the clients", self.with_credits(caf, client="Caf de l'Isère")), ("the activity is not known", self.with_credits(cpam, activity="")),
                ("money that replaces income", self.with_credits(("2026-04-07", "VIR CPAM DU RHONE IJ DU 01 AU 05/06", 74.6))),
                ("the words of a market", self.with_credits(("2026-04-07", "VIR FRANCE TRAVAIL MARCHE 2026-11", 740.0))),
                ("an office that pays for town halls", self.with_credits(("2026-04-07", "VIR DGFIP RHONE 7710", 740.0)))):
            with self.subTest(why):
                self.asked(res, "non compté", "à vérifier")
        nurse = self.with_credits(cpam, activity="Infirmière libérale")          # what the health insurance pays a nurse for is turnover
        self.assertEqual(nurse.boxes, {"5HQ": 546.8})
        self.assertTrue([f for f in nurse.info if "CPAM" in f and "46,80 €, compté" in f], nurse.flags)
        on_the_lines = self.with_credits(cpam, activity="", line=("Soins infirmiers à domicile", 500.0, "BNC"))
        self.assertEqual(on_the_lines.boxes, {"5HQ": 546.8})
        self.assertTrue([f for f in on_the_lines.info if "CPAM" in f and "46,80 €, compté" in f], on_the_lines.flags)
        for activity, line in (("", "Site du cabinet infirmier"), ("Création de sites", "Site pour infirmière"), ("Prothésiste ongulaire", "Pose de gel")):        # one job for a nurse, and a trade called nearly like one
            other = self.compute(inv("F-1", "2026-03-02", "Agence Lumen", (line, 500.0, "BNC"), activity=activity), inv("F-2", "2026-03-02", "Studio Pavot", (line if activity else "Logo", 90.0, "BNC"), activity=activity),
                                 bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), cpam))
            self.assertEqual(other.boxes, {"5HQ": 500.0})
        without = self.compute(bank(cpam, ("2026-03-20", "VIR SEPA AGENCE LUMEN", 500.0)))      # no invoice: nothing says what the user does
        self.asked(without, "1 crédit non compté", "CPAM", "à vérifier")

    def test_a_body_that_is_a_client_pays_its_invoice(self):
        """The invoice writes the name in full, the bank its initials."""
        for client, label in (("Caisse d'Allocations Familiales du Rhône", "VIR SEPA CAF DU RHONE"), ("Caisse Primaire d'Assurance Maladie du Rhône", "VIR CPAM RHONE 0098"),
                              ("Pôle emploi Occitanie", "VIR FRANCE TRAVAIL OCCITANIE"), ("Mutualité Sociale Agricole Ain-Rhône", "VIR MSA AIN RHONE")):
            with self.subTest(client):
                exact = self.compute(*self.pile(inv("F-2", "2026-11-10", client, 900.0), ("2026-12-15", label, 900.0)))
                self.assertEqual(exact.boxes, {"5HQ": 1400.0})
                self.quiet(exact)
                part = self.compute(*self.pile(inv("F-2", "2026-11-10", client, 900.0), ("2026-12-15", label, 600.0)))
                self.asked(part, "non compté", label, "à vérifier")
                self.asked(part, "sans encaissement trouvé", "F-2")
        for number in (900.0, 600.0):          # another office than the client: an allowance has the price of an invoice by chance, and the invoice stays asked
            res = self.compute(*self.pile(inv("F-2", "2026-11-10", "Agence de l'Est", 900.0), ("2026-12-15", "VIR CAF DU RHONE", number)))
            self.assertEqual(res.boxes, {"5HQ": 500.0})
            (self.asked if number == 900.0 else self.informed)(res, "F-2", "sans encaissement")
            self.informed(res, "CAF", f"{number:.0f},00 €")

    def test_a_client_that_pays_an_allowance_as_well(self):
        """« CAF DU RHONE » pays, « ALLOCATIONS FAMILIALES » says why: the same name twice is not a client."""
        res = self.compute(*self.pile(inv("F-2", "2026-05-10", "CAF du Rhône", 900.0), ("2026-05-20", "VIR CAF DU RHONE F-2", 900.0), ("2026-06-05", "VIR CAF DU RHONE ALLOCATIONS FAMILIALES", 148.52)))
        self.assertEqual(res.boxes, {"5HQ": 1400.0})
        self.asked(res, "non compté", "ALLOCATIONS FAMILIALES", "à vérifier")

    def pile(self, invoice, *credits):
        return LUMEN[0], invoice, bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), *credits)

    def test_the_two_kinds_are_told_apart(self):
        res = self.with_credits(*self.CREDITS, ("2026-06-22", "VIR SEPA ASSUREUR FICTIF INDEMNITE 26 118842", 184.2))
        self.asked(res, "1 crédit non compté", "INDEMNITE", "à vérifier")
        self.informed(res, "5 crédits non comptés", "CPAM")


class Private(Calm):
    """Money between people, or of the household, when the label itself says so."""
    LINE = ("Logo", 500.0, "BNC")

    def credit(self, label, amount=38.0, times=1, activity=DESIGN, line=LINE, name="Clara EXEMPLAIRE", extra=()):
        i = inv("F-1", "2026-03-02", "Agence Lumen", line, activity=activity)
        i.issuer.name = name
        return self.compute(i, *extra, bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), *[(f"2026-{m:02d}-27", label, amount) for m in range(4, 4 + times)]))

    def test_the_label_says_it_is_private(self):
        for label in ("VIR INST MME AUBIN LEA PART LOCATION OUESSANT", "VIR INST M PAUL GARNIER ESSENCE WEEK END", "VIR MME LEA AUBIN TA PART CADEAU PAPA", "VIR M PAUL GARNIER CAGNOTTE", "MANGOPAY SA VINTED PAIEMENT",
                      "VIR INST M LUC EXEMPLAIRE ANNIV CLARA BISOUS", "VIR SEPA M ET MME EXEMPLAIRE NOEL", "VIR SEPA M LUC EXEMPLAIRE AIDE LOYER", "VIR MME LEA AUBIN JOYEUX ANNIVERSAIRE CLARA", "VIR SEPA MME LEA AUBIN CADEAU NOEL"):
            with self.subTest(label):
                res = self.credit(label)
                self.assertEqual(res.boxes, {"5HQ": 500.0})
                self.informed(res, label)
                self.quiet(res)

    def test_the_same_share_of_the_rent_every_month(self):
        self.quiet(self.credit("VIR M PAUL GARNIER LOYER", 450.0, times=8))
        self.asked(self.credit("VIR M PAUL GARNIER LOYER", 450.0, times=8, activity="Gîte rural", line=("Séjour", 500.0, "BIC_SERVICES")), "PAUL GARNIER LOYER", "à ")

    def test_one_person_one_amount_and_a_word_of_the_house(self):
        shares = [(f"2026-{m:02d}-03", f"VIR {who} PAUL GARNIER {why}", 350.0) for m, who, why in ((4, "M", "MAISON"), (5, "MME", "LOYER"), (6, "M", "PARTICIPATION CHARGES"), (7, "M", "COURSES"))]
        res = lambda *credits: self.compute(LUMEN[0], inv("F-2", "2026-04-02", "Studio Pavot SARL", 100.0), inv("F-3", "2026-04-03", "PME Atlas SAS", 100.0), bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), ("2026-04-20", "VIR STUDIO PAVOT F-2", 100.0), ("2026-04-21", "VIR PME ATLAS F-3", 100.0), *credits))
        self.assertEqual(res(*shares).boxes, {"5HQ": 700.0})
        self.quiet(res(*shares))
        self.asked(res(*shares[:2]), "MAISON", "à vérifier")

    def test_what_may_pay_for_something_is_asked(self):
        for why, label, more in (
                ("no reason", "VIR MME LEA AUBIN", {}), ("a relative, no reason", "VIR SEPA M LUC EXEMPLAIRE", {}),
                ("a rent paid by a stranger", "VIR SEPA MME LEA AUBIN LOYER", {}), ("each one pays their part of the stay", "VIR MME LEA AUBIN PART LOCATION", {"activity": "Gîte rural", "line": ("Séjour", 500.0, "BIC_SERVICES")}),
                ("a driver", "VIR M PAUL GARNIER ESSENCE", {"activity": "Chauffeur VTC", "line": ("Trajet", 500.0, "BIC_SERVICES")}),
                ("a party for Clara", "VIR M LUC EXEMPLAIRE SOIREE ANNIVERSAIRE CLARA", {"activity": "Animation de soirées", "line": ("Soirée", 500.0, "BNC")}),
                ("the invoice is named", "VIR M PAUL GARNIER ESSENCE FACTURE 12", {}), ("somebody who sells goods", "MANGOPAY SA VINTED PAIEMENT", {"activity": "Vente de vêtements", "line": ("Robes", 500.0, "BIC_VENTES")})):
            with self.subTest(why):
                self.assertTrue([f for f in self.credit(label, **more).flags if label in f or "Vinted" in f], label)

    def test_the_pay_of_the_other_one(self):
        """Twelve times the same hospital, « PAIE MME VASSEUR »: nobody sells that. Once, it is asked."""
        self.quiet(self.credit("VIR CENTRE HOSP VALBRUNE PAIE MME VASSEUR", 1677.0, times=8))
        self.asked(self.credit("VIR CENTRE HOSP VALBRUNE PAIE MME VASSEUR", 1677.0), "non compté", "PAIE MME VASSEUR", "à vérifier")
        self.asked(self.credit("VIR PME ATLAS PAIE MME VASSEUR", 90.0, times=8, activity="Gestion de paie", line=("Bulletins de paie", 500.0, "BNC")), "PAIE MME VASSEUR", "à vérifier")

    def test_a_relative_when_the_declaration_is_reached(self):
        declared = Document("urssaf.pdf", "urssaf_recap", me(), urssaf=UrssafRecap(2026, False, [UrssafQuarter("T1", "BNC", 500.0), UrssafQuarter("T2", "BNC", 0.0)]))
        band = {"activity": "Cours de guitare", "line": ("Cours et concert", 500.0, "BNC")}
        t1 = lambda label: self.compute(inv("F-1", "2026-03-02", "Agence Lumen", band["line"], activity=band["activity"]), declared, bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), ("2026-03-24", label, 38.0)))
        self.quiet(t1("VIR INST LUC EXEMPLAIRE CONCERT"))
        self.asked(t1("VIR INST PAUL GARNIER CONCERT"), "déclarations Urssaf", "GARNIER", "à vérifier")


class KeptBack(Calm):
    """The guarantee of a public contract, 5 % released one year later."""

    def paid(self, *docs, label="VIR DRFIP RHONE RESTITUTION RETENUE DE GARANTIE", rest=250.0):
        return self.compute(*docs, bank(("2026-04-02", "VIR DRFIP RHONE MANDAT 5521 F-9", 4750.0), ("2026-11-02", label, rest)), activity="Prestations de services (BIC prestations)")

    def test_it_is_the_rest_of_the_invoice(self):
        works = inv("F-9", "2026-03-02", "Mairie de Valbrune", ("Peinture du gymnase", 5000.0, "BIC_SERVICES"))
        res = self.paid(works)
        self.assertEqual(res.boxes, {"5KP": 5000.0})
        self.quiet(res)
        self.assertEqual(self.paid(works, label="VIR DRFIP RHONE RESTITUTION").boxes, {"5KP": 5000.0})          # to the cent, what this body still owes
        self.assertEqual(self.paid(works, label="VIR DRFIP RHONE RESTITUTION", rest=249.0).boxes, {"5KP": 4750.0})
        self.assertEqual(self.paid(works, label="VIR DRFIP RHONE REMBOURSEMENT IMPOT").boxes, {"5KP": 4750.0})
        self.asked(self.paid(works, rest=90.0), "RETENUE DE GARANTIE", "compté, à confirmer")

    def test_nobody_else_is_paid_a_guarantee_kept_back(self):
        """The invoice is of another year, or is not in the pile."""
        res = self.compute(LUMEN[0], bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0), ("2026-11-02", "VIR DRFIP RHONE RESTITUTION RETENUE DE GARANTIE", 250.0)))
        self.assertEqual(res.boxes, {"5HQ": 750.0})
        self.asked(res, "RETENUE DE GARANTIE", "compté, à confirmer")


if __name__ == "__main__":
    unittest.main()
