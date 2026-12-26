"""A credit without an invoice: what decides is what the person declared to the URSSAF, then what the pile of invoices explains, then who pays
and why. Seam: rules.compute. All names are invented."""
import unittest
from pipeline.schema import Document, Issuer, Invoice, InvoiceLine, BankStatement, BankLine, UrssafRecap, UrssafQuarter
from pipeline import rules

NAME = "Clara Exemplaire"
FIRMS = ("Studio Pavot SARL", "PME Atlas SAS", "Startup Kiwi SAS")
FAMILIES = ("Mme Odile Verdon", "M. Paul Garance", "Mme Lise Tilleul")
LUMEN = [("2026-04-11", "VIR AGENCE LUMEN SARL", 700.0)]


def inv(k, date, client, amount, label, category="BNC", activity="Rédaction web (BNC)", name=NAME):
    return Document(f"{k}.pdf", "invoice", Issuer(name, activity, ""),
                    invoice=Invoice(f"2026-{k:02d}", date, client, [InvoiceLine(label, amount, category)], amount, 0, None, False))


def year(*credits, clients=FIRMS, label="Rédaction d'articles", category="BNC", activity="Rédaction web (BNC)", price=500.0, numbers=range(1, 7), urssaf=None, name=NAME, more=()):
    """Six invoices from January to June, each one paid ten days later with its number, and the other credits of the year."""
    docs, lines = [], list(credits)
    for i, k in enumerate(numbers):
        client = clients[i % len(clients)]
        docs.append(inv(k, f"2026-{i + 1:02d}-05", client, price, label, category, activity, name))
        lines.append((f"2026-{i + 1:02d}-15", f"VIR {client.upper()} 2026-{k:02d}", price))
    docs.append(Document("releve.pdf", "bank_statement", Issuer(name, "", ""), bank=BankStatement(2026, [BankLine(*l) for l in sorted(lines)])))
    if urssaf:
        docs.append(Document("urssaf.pdf", "urssaf_recap", Issuer(name, "", ""), urssaf=UrssafRecap(2026, False, [UrssafQuarter(q, category, a) for q, a in urssaf])))
    return rules.compute([*docs, *more], 2026, vl=False)


def monthly(label, amount, months=range(1, 13), day=3):
    return [(f"2026-{m:02d}-{day:02d}", label, amount) for m in months]


class Base(unittest.TestCase):
    def total(self, res, expected):
        self.assertAlmostEqual(sum(res.boxes.values()), expected, 2, res.flags)

    def asked(self, res, *words):
        """The questions that name a credit without an invoice."""
        return [f for f in res.flags if "sans facture" in f and all(w in f for w in words)]


class Declared(Base):
    """What was declared to the URSSAF settles the credits of the same periods."""
    EXACT = [("T1", 1500.0), ("T2", 1500.0)]

    def test_the_invoices_alone_give_what_was_declared(self):
        res = year(*monthly("VIR MME VERVEINE ALIX", 300.0, range(1, 7)), ("2026-02-10", "VIR NOUR BASILIC TARTE", 12.0), urssaf=self.EXACT)
        self.total(res, 3000.0)
        self.assertEqual(self.asked(res), [])
        self.assertFalse(any("URSSAF" in f for f in res.flags), res.flags)
        told = [i for i in res.info if "VERVEINE" in i and "BASILIC" in i]
        self.assertEqual(len(told), 1, res.info)
        self.assertIn("1 812,00 €", told[0])
        self.assertEqual(sum(a["amount"] for a in res.aside), 1812.0)

    def test_the_declared_amount_is_only_reached_with_them(self):
        res = year(("2026-02-10", "VIR SARL LES GLYCINES", 800.0), ("2026-05-10", "VIR MME VERVEINE ALIX", 90.0), urssaf=[("T1", 2300.0), ("T2", 1590.0)])
        self.total(res, 3890.0)
        self.assertEqual(self.asked(res), [], "they were declared: nothing to confirm")

    def test_it_is_reached_with_some_of_them(self):
        """Two cheques of private clients were declared, the share of the rent was not."""
        res = year(("2026-02-03", "REMISE DE CHEQUES N 4684128", 337.5), ("2026-03-04", "REMISE DE CHEQUES N 4684777", 60.0),
                   *monthly("VIR M BASILIC NOUR MAISON", 600.0, range(1, 7)), urssaf=[("T1", 1898.0), ("T2", 1500.0)])
        self.total(res, 3397.5)
        self.assertEqual(self.asked(res), [])

    def test_a_declaration_by_month_is_compared_by_quarter(self):
        res = year(*monthly("VIR M BASILIC NOUR", 250.0, range(1, 7)), urssaf=[(f"M{m}", 500.0) for m in range(1, 7)])
        self.total(res, 3000.0)

    def test_a_yearly_total_settles_the_year(self):
        res = year(*monthly("VIR M BASILIC NOUR", 250.0), urssaf=[("AN", 3000.0)])
        self.total(res, 3000.0)

    def test_a_quarter_at_zero_or_missing_proves_nothing(self):
        """The fourth quarter is declared in January: the credit of November counts, and is asked."""
        for quarters in (self.EXACT, [*self.EXACT, ("T3", 0.0), ("T4", 0.0)]):
            res = year(("2026-11-10", "VIR SARL LES GLYCINES", 800.0), urssaf=quarters)
            self.total(res, 3800.0)
            self.assertEqual(len(self.asked(res, "GLYCINES")), 1, res.flags)

    def test_a_client_who_names_an_invoice_counts_even_if_it_was_not_declared(self):
        """Forgotten twice, in the pile and in the declaration: still turnover."""
        for label in ("VIR SARL LES GLYCINES FACTURE 2026-09", "VIR STUDIO PAVOT SARL"):
            res = year(("2026-05-12", label, 640.0), urssaf=self.EXACT)
            self.total(res, 3640.0)
            self.assertEqual(len(self.asked(res, "640,00 €")), 1, res.flags)
            self.assertTrue(any(f.startswith("URSSAF T2") for f in res.flags), res.flags)

    def test_what_reads_like_work_and_was_not_declared_is_left_out_and_asked(self):
        """« Rédaction mars » by somebody who employs them, or a client who was forgotten: the papers do not say."""
        res = year(("2026-03-12", "VIR MME VERVEINE ALIX REDACTION MARS", 186.4), urssaf=self.EXACT)
        self.total(res, 3000.0)
        self.assertEqual(len(self.asked(res, "VERVEINE", "Urssaf")), 1, res.flags)

    def test_a_doubt_on_a_label_is_settled_as_well(self):
        """« Trop perçu » is left out with a question; nothing is left to ask when the declaration is reached without it."""
        credit = ("2026-05-02", "VIR PHARE ASSURANCES TROP PERCU DOSSIER 88", 95.0)
        self.assertTrue(any("TROP PERCU" in f for f in year(credit).flags))
        res = year(credit, urssaf=self.EXACT)
        self.total(res, 3000.0)
        self.assertFalse(any("TROP PERCU" in f for f in res.flags), res.flags)
        self.assertTrue(any("TROP PERCU" in i for i in res.info), res.info)

    def test_a_gap_that_nothing_explains_stays_said(self):
        res = year(("2026-02-10", "VIR SARL LES GLYCINES", 800.0), urssaf=[("T1", 2900.0), ("T2", 1500.0)])
        self.total(res, 3800.0)
        self.assertTrue(any(f.startswith("URSSAF T1") for f in res.flags), res.flags)
        self.assertEqual(len(self.asked(res, "GLYCINES")), 1)


class WhoPays(Base):
    """Without a declaration, the pile of invoices explains the activity: a credit without an invoice counts when something says trade."""
    def out(self, *credits, **kw):
        res = year(*credits, **kw)
        self.total(res, 3000.0)
        told = self.asked(res, "non compté", "il compte")
        self.assertEqual(len(told), 1, res.flags)
        for _, label, _ in credits:
            self.assertIn(label, told[0])
        self.assertIn(f"{sum(c[2] for c in credits):,.2f}".replace(",", " ").replace(".", ","), told[0].replace(" ", " ").replace(" ", " "))
        return res

    def personal(self, credit, **kw):
        """Left out as well, and the label answers the question by itself."""
        res = year(credit, **kw)
        self.total(res, 3000.0)
        self.assertFalse(self.asked(res), res.flags)
        self.assertTrue(any(credit[1] in i and "argent personnel" in i for i in res.info), res.info)

    def counted(self, *credits, **kw):
        res = year(*credits, **kw)
        self.total(res, 3000.0 + sum(c[2] for c in credits))
        self.assertEqual(len(self.asked(res, "à confirmer")), 1, res.flags)
        return res

    def test_a_private_person_does_not_pay_somebody_who_works_for_companies(self):
        self.out(("2026-07-02", "VIR MME VERVEINE ALIX", 300.0), ("2026-08-02", "VIR INST M NOUR BASILIC POUR MARDI", 75.0))

    def test_an_unknown_company_counts(self):
        for label in ("VIR SARL LES GLYCINES", "VIR SEPA BOULANGERIE DES HALLES", "VIR CABINET MME DURAND", "VIR SEPA ULMUS SAS VERSEMENT PROJET 148820"):
            self.counted(("2026-07-02", label, 640.0))

    def test_what_names_the_trade_counts_whoever_pays(self):
        for label in ("VIR MME VERVEINE ALIX FACTURE 9", "VIR MME VERVEINE ALIX ACOMPTE", "VIR M BASILIC REDACTION BLOG", "VIR MME VERVEINE ALIX ARTICLES MARS", "VIR MME VERVEINE ALIX PRESTATION", "VIR M BASILIC NOUR DEVIS 14"):
            self.counted(("2026-07-02", label, 300.0))

    def test_a_client_of_the_pile_counts(self):
        self.counted(("2026-07-02", "VIR STUDIO PAVOT SARL", 300.0))
        self.counted(("2026-07-02", "VIR INST MME ODILE VERDON", 300.0), clients=FAMILIES)

    def test_cheques_and_cash_count_as_before(self):
        for label in ("REMISE CHEQUE 7780021", "VERSEMENT ESPECES GUICHET", "REMISE CARTES 060126 COMMERCANT 5528104"):
            self.counted(("2026-07-02", label, 130.0))

    def test_private_clients_an_unknown_person_counts(self):
        for clients in (FAMILIES, ("Odile Verdon", "Paul Garance", "Studio Pavot SARL")):
            self.counted(("2026-07-02", "VIR MME VERVEINE ALIX", 60.0), clients=clients, label="Cours de guitare")
            self.counted(("2026-07-02", "VIR INST NOUR BASILIC", 60.0), clients=clients, label="Cours de guitare")

    def test_private_clients_the_reason_of_the_payment_tells(self):
        for label, amount in (("VIR MME VERVEINE ALIX LOYER ET COURSES", 600.0), ("VIR M BASILIC NOUR COMPTE JOINT", 600.0), ("VIR INST NOUR BASILIC COURSES COLOC", 300.0), ("VIR INST NOUR BASILIC ESSENCE WEEK END", 60.0),
                              ("VIR SEPA RECU /DE NOUR BASILIC /MOTIF CAGNOTTE LEA /REF NOTPROVIDED", 60.0)):
            self.personal(("2026-07-02", label, amount), clients=FAMILIES, label="Cours de guitare")
        self.counted(("2026-07-02", "VIR MME VERVEINE ALIX COURS JUILLET", 60.0), clients=FAMILIES, label="Cours de guitare")
        self.counted(("2026-07-02", "VIR MME VERVEINE ALIX GUITARE LEA", 60.0), clients=FAMILIES, label="Cours de guitare")

    def test_the_word_of_the_trade_wins_over_the_everyday_word(self):
        """« Courses » is what a driver sells."""
        self.counted(("2026-07-02", "VIR NOUR BASILIC COURSES JUILLET", 90.0), clients=FAMILIES, label="Course gare - hôtel", category="BIC_SERVICES", activity="Transport de personnes, courses (BIC)")

    def test_a_private_word_and_the_words_of_the_trade(self):
        """Shopping is what a home help does, and a wedding kitty pays a photographer, for 45 € as for 450 €. « NOTRE PART » is what nobody's client writes, whatever the sum."""
        for activity, line, words in (("Services à la personne", "Ménage 3 h", "COURSES"), ("Photographe", "Reportage photo", "CAGNOTTE MARIAGE"), ("Menuisier", "Pose", "ACHAT ETAGERE")):
            kw = dict(clients=FAMILIES, label=line, category="BIC_SERVICES", activity=activity)
            credit = lambda amount: ("2026-07-02", f"VIR INST MME ROSE BASILIC {words}", amount)
            for amount in (45.0, 450.0):
                with self.subTest(words, amount=amount):
                    self.counted(credit(amount), **kw)
                    self.total(year(credit(amount), clients=FIRMS), 3000.0)
        kw = dict(clients=FAMILIES, label="Ménage 3 h", category="BIC_SERVICES", activity="Services à la personne")
        self.total(year(("2026-07-02", "VIR INST MME ROSE BASILIC NOTRE PART", 450.0), clients=FAMILIES, label="Reportage photo", category="BIC_SERVICES", activity="Photographe"), 3000.0)
        for words in ("PART RESTO", "ACHAT VOITURE", "PIZZA"):
            self.total(year(("2026-07-02", f"VIR INST MME ROSE BASILIC {words}", 450.0), **kw), 3000.0)
        self.counted(("2026-07-02", "VIR INST MME ROSE BASILIC RESTO MARIAGE", 45.0), clients=FAMILIES, label="Buffet", category="BIC_SERVICES", activity="Traiteur")
        self.out(("2026-07-02", "VIR INST NOUR BASILIC ACHAT PIANO", 5900.0), **kw)
        res = year(("2026-07-02", "VIR INST MME ROSE BASILIC CAGNOTTE ANNIVERSAIRE", 450.0), **kw)       # the other word keeps it out: at least it is said
        self.assertTrue(any("CAGNOTTE ANNIVERSAIRE" in f for f in res.flags + res.info), res.info)

    def test_a_kitty_declared_to_the_urssaf(self):
        res = year(("2026-07-02", "VIR INST MME INES BASILIC CAGNOTTE REPAS", 620.0), clients=FAMILIES, label="Buffet", category="BIC_SERVICES", activity="Traiteur à domicile", urssaf=[("T1", 1500.0), ("T2", 1500.0), ("T3", 620.0)])
        self.total(res, 3620.0)
        self.assertFalse(self.asked(res), res.flags)

    def test_an_organisation_is_not_a_person(self):
        self.counted(("2026-07-02", "VIR SEPA RECU /DE THEATRE DU LAVOIR /MOTIF ATELIER", 100.0), activity="Graphiste", label="Affiche")
        self.out(("2026-07-02", "VIR SEPA RECU /DE NOUR BASILIC /MOTIF ATELIER", 100.0), activity="Graphiste", label="Affiche")

    def test_less_than_any_invoice_and_another_reason(self):
        res = year(("2026-07-02", "VIR INST NOUR BASILIC PIZZA SAMEDI", 11.0), clients=FAMILIES, label="Cours de guitare")
        self.total(res, 3000.0)
        self.assertTrue(any("PIZZA SAMEDI" in i for i in res.info), res.info)
        self.counted(("2026-07-02", "VIR INST NOUR BASILIC", 11.0), clients=FAMILIES, label="Cours de guitare")

    def test_somebody_of_the_same_family_is_no_client(self):
        for label, left_out in (("VIR M EXEMPLAIRE PAUL", self.out), ("Paul Exemplaire", self.out), ("VIR M ET MME EXEMPLAIRE PERE NOEL", self.personal), ("VIR SEPA M OU MME EXEMPLAIRE JEAN AIDE LOYER", self.personal)):
            left_out(("2026-07-02", label, 1200.0), clients=FAMILIES, label="Cours de guitare")
        self.counted(("2026-07-02", "VIR EXEMPLAIRE AUTOS SARL", 1200.0))
        self.out(("2026-07-02", "VIR MME EXEMPLAIRE ANNE COURS JUILLET", 60.0), clients=FAMILIES, label="Cours de guitare")

    def test_the_first_name_of_the_user_is_not_a_family(self):
        self.counted(("2026-07-02", "VIR MME VERVEINE CLARA", 60.0), clients=FAMILIES, label="Cours de guitare")

    def test_a_private_sale(self):
        self.personal(("2026-07-02", "VIR INST NOUR BASILIC ACHAT CLIO", 2300.0))
        self.personal(("2026-07-02", "VIR MANGOPAY SA VINTED PAIEMENT", 38.0))
        goods = dict(label="Bougie parfumée", category="BIC_VENTES", activity="Vente de bougies")
        self.counted(("2026-07-02", "VIR INST NOUR BASILIC ACHAT BOUGIES", 38.0), **goods)
        res = year(("2026-07-02", "VIR MANGOPAY SA VINTED PAIEMENT", 38.0), **goods)
        self.total(res, 3038.0)

    def test_many_unknown_people_are_buyers(self):
        """The invoices are for companies, and a public nobody bills pays as well."""
        people = [(f"2026-0{i + 1}-20", f"M. {n}", 60.0) for i, n in enumerate(("Nour Basilic", "Alix Verveine", "Lou Romarin", "Zoe Sauge", "Max Aneth", "Tom Cerfeuil"))]
        self.counted(*people)

    def test_the_payer_is_found_in_every_layout(self):
        for label in ("VIREMENT EN VOTRE FAVEUR | MME VERVEINE ALIX | LOYER", "VIR INST RE 55120 DE: MME ALIX VERVEINE VERS: CLARA EXEMPLAIRE MOTIF: LOYER REF: NOTPROVIDED"):
            self.out(("2026-07-02", label, 350.0), clients=FAMILIES, label="Cours de guitare")
        self.counted(("2026-07-02", "VIREMENT POUR MME EXEMPLAIRE CLARA DE GALERIE DU PORT", 350.0))

    def test_a_supplier_gives_money_back(self):
        bill = Document("achat.pdf", "expense", Issuer("Papeterie du Nord", "", ""), invoice=Invoice("A-1", "2026-06-20", NAME, [InvoiceLine("Papier", 90.0, "UNKNOWN")], 90.0, 0, None, False))
        self.out(("2026-07-02", "VIR PAPETERIE DU NORD 88120", 45.0), more=[bill])

    def test_a_pile_that_explains_little_leaves_the_credits_counted(self):
        """Two invoices out of a year of work, or numbers that are missing between them: the other clients may be in the credits."""
        lone = ("2026-07-02", "VIR MME VERVEINE ALIX", 300.0)
        self.total(year(lone, numbers=(1, 2)), 1300.0)
        self.total(year(lone, numbers=(1, 2, 5, 9, 12, 14)), 3300.0)

    def test_without_an_invoice_only_a_relative_is_left_out(self):
        lines = [BankLine("2026-07-02", "VIR MME VERVEINE ALIX", 300.0), BankLine("2026-08-02", "VIR M EXEMPLAIRE PAUL", 200.0)]
        res = rules.compute([Document("releve.pdf", "bank_statement", Issuer(NAME, "Cours de guitare (BNC)", ""), bank=BankStatement(2026, lines))], 2026, vl=False)
        self.total(res, 300.0)

    def test_the_declared_total_is_the_safety_net(self):
        """Left out, and the box ends below what was declared: the gap is said."""
        res = year(("2026-05-02", "VIR MME VERVEINE ALIX", 300.0), ("2026-05-20", "VIR M BASILIC NOUR", 200.0), urssaf=[("T1", 1500.0), ("T2", 1850.0)])
        self.total(res, 3000.0)
        self.assertTrue(any(f.startswith("URSSAF T2") for f in res.flags), res.flags)


class PayAndAids(Base):
    """What the credit says it is, with or without the word « salaire »."""
    def test_pay_by_its_structure(self):
        for label in ("VIR SEPA RECU /DE SOCIETE DU JOURNAL LE PHARE /MOTIF PIGES {} 2026 BULLETIN 0181 /REF PAIE2601", "VIR SEPA VILLE DE VALBRUNE TRAITEMENT {}", "VIR SEPA CLINIQUE DU PARC REF PAIE000318 {}"):
            res = year(*((f"2026-{m + 1:02d}-28", label.format(name), 812.33 + m) for m, name in enumerate(("JANVIER", "FEVRIER", "MARS", "AVRIL"))))
            self.total(res, 3000.0)
            self.assertEqual(self.asked(res), [])
        res = year(*monthly("VIR SEPA VILLE DE VALBRUNE TRAITEMENT", 1127.8, day=28))
        self.total(res, 3000.0)

    def test_the_last_pay(self):
        for label in ("VIR SEPA EDITIONS DU PHARE SA SOLDE TOUT CPTE", "VIR HYPER VALBRUNE SOLDE DE TOUT COMPTE", "VIR HYPER VALBRUNE SOLDE TOUT COMPTE"):
            res = year(("2026-01-09", label, 2914.36))
            self.total(res, 3000.0)
            self.assertEqual(self.asked(res), [])

    def test_work_that_uses_these_words_counts(self):
        for label in ("VIR SARL LES GLYCINES TRAITEMENT TOITURE", "VIR COMMUNE DE VALBRUNE BULLETIN 2026", "VIR SARL LES GLYCINES SOLDE TOUT", "VIR SARL LES GLYCINES TRAITEMENT DE TEXTE"):
            res = year(("2026-07-02", label, 640.0))
            self.total(res, 3640.0)

    def test_aids_and_money_given_back(self):
        """They hold without any paid invoice: a barber who only has the till is given the same aid."""
        for label in ("VIR SEPA CROUS DE NANTES BOURSE", "VIR SEPA ASP AIDE UNIQUE APPRENTISSAGE 522145", "VIR SEPA SCI LE PHARE RESTIT DEPOT GARANTIE", "VIR PHARE ASSURANCES TROP PERCU COTISATION 2025",
                      "VIR SEPA RECU /DE MUTUELLE DU PHARE /MOTIF PRESTATIONS SANTE /REF 796628446"):
            self.total(year(("2026-07-02", label, 395.0)), 3000.0)
            alone = rules.compute([Document("releve.pdf", "bank_statement", Issuer(NAME, "Coiffeuse", ""), bank=BankStatement(2026, [BankLine("2026-07-02", label, 395.0), BankLine("2026-07-03", "VIR SARL LES GLYCINES", 100.0)]))], 2026, vl=False)
            self.total(alone, 100.0)

    def test_who_pays_a_salary_pays_the_bonus_too(self):
        pay = monthly("VIR HYPER VALBRUNE SAS SALAIRE", 1204.5, range(1, 7), 28)
        res = year(*pay, ("2026-07-02", "VIR HYPER VALBRUNE SAS PRIME ANNUELLE", 400.0))
        self.total(res, 3000.0)
        self.assertEqual(len([f for f in res.flags if "PRIME ANNUELLE" in f and "non compté" in f and "à vérifier" in f]), 1, res.flags)
        self.total(year(*pay, ("2026-07-02", "VIR HYPER VALBRUNE SAS FACTURE 9", 400.0)), 3400.0)

    def test_an_employer_who_is_also_a_client_is_asked_about(self):
        res = year(("2026-07-11", "VIR SEPA RECU /DE STUDIO PAVOT /MOTIF VIRT 000231 /REF NOTPROVIDED", 354.27), ("2026-03-06", "VIR SEPA RECU /DE STUDIO PAVOT /MOTIF SALAIRE PIGE FEVRIER 2026", 236.18))
        self.assertTrue(any("VIRT 000231" in f for f in res.flags), res.flags)
        self.assertTrue(any("SALAIRE PIGE" in f for f in res.flags), res.flags)


class DecidedByTheTrade(Base):
    """What the label leaves in doubt and the trade settles is settled once: who pays does not decide it again."""
    def test_a_present_bought_from_a_shop(self):
        shop = dict(label="Bague en argent", category="BIC_VENTES", activity="Vente de bijoux")
        for what in ("BRACELET CADEAU NOEL", "CADEAU NOEL"):
            res = year(("2026-07-02", f"VIR INST MME ALIX VERVEINE {what}", 60.0), **shop)
            self.total(res, 3060.0)
            self.assertEqual(len(self.asked(res, "CADEAU", "à confirmer")), 1, res.flags)
            self.total(year(("2026-07-02", f"VIR INST MME ALIX VERVEINE {what}", 60.0)), 3000.0 if what[0] == "C" else 3060.0)
        res = year(("2026-07-02", "VIR INST MME ALIX VERVEINE CADEAU DE MARIAGE", 60.0), **shop)          # one gives money for a wedding
        self.total(res, 3000.0)
        self.assertTrue([f for f in res.flags if "CADEAU" in f], res.flags)

    def test_the_declaration_settles_it_as_well(self):
        res = year(("2026-05-02", "VIR INST MME ALIX VERVEINE CADEAU NOEL", 60.0), label="Bague en argent", category="BIC_VENTES", activity="Vente de bijoux", urssaf=[("T1", 1500.0), ("T2", 1500.0)])
        self.total(res, 3000.0)

    def test_an_invoice_of_december_and_the_payment_of_another_kind(self):
        """Not paid yet is how a year ends, unless a credit left out has its amount."""
        late = inv(7, "2026-12-05", "Agence Lumen", 300.0, "Rédaction d'articles")
        whole = [("2026-01-02", "FRAIS TENUE DE COMPTE", -3.0), ("2026-12-30", "FRAIS TENUE DE COMPTE", -3.0)]
        res = year(*whole, more=[late])
        self.assertTrue(any("2026-07" in i for i in res.info) and not any("2026-07" in f for f in res.flags), res.flags)
        self.assertTrue(any("2026-07" in f for f in year(*whole, ("2026-11-20", "VIR MME VERVEINE ALIX", 300.0), more=[late]).flags))


LESSONS = dict(clients=FAMILIES, label="Cours de guitare", activity="Professeur de guitare (BNC)")
WEDDINGS = dict(label="Reportage", category="BIC_SERVICES", activity="Photographe de mariage et d'entreprise (BIC)")


class Forgotten(Base):
    """The invoices reach the declared amount alone: the rest is left out, and what may be a sale forgotten twice is one question."""
    EXACT = [("T1", 1500.0), ("T2", 1500.0)]

    def test_who_may_be_a_client_is_asked_about(self):
        for credit, kw in ((("2026-05-12", "VIR SEPA LA CANTINE BLEUE", 900.0), {}), (("2026-05-12", "VIR ASSOCIATION LES GLYCINES", 900.0), {}), (("2026-05-12", "VIR SEPA MME VERVEINE ALIX", 140.0), LESSONS),
                           (("2026-05-12", "VIR SEPA URSSAF SERVICE AVANCE IMMEDIATE", 400.0), LESSONS), (("2026-05-12", "VIR SEPA MME ODILE VERDON REMB COURS", 400.0), LESSONS)):
            res = year(credit, urssaf=self.EXACT, **kw)
            self.total(res, 3000.0)
            told = [f for f in res.flags if credit[1] in f]
            self.assertEqual(len(told), 1, res.flags)
            self.assertIn("à vérifier", told[0])

    def test_pupils_who_pay_each_month_make_one_question(self):
        res = year(*(c for n in ("ALIX VERVEINE", "NOUR BASILIC", "LOU ROMARIN", "ZOE SAUGE", "TOM CERFEUIL") for c in monthly(f"VIR INST {n}", 140.0, range(1, 7))), urssaf=self.EXACT, **LESSONS)
        self.total(res, 3000.0)
        self.assertEqual(len(self.asked(res, "4 200,00 €", "Urssaf")), 1, res.flags)

    def test_private_money_is_only_information(self):
        for label, kw in (("VIREMENT DE M ACHARD SIMON REF : MAISON", LESSONS), ("VIR SEPA SIMON ACHARD LOYER", {}), ("VIR SEPA MME VERVEINE ALIX", {}), ("VIR MUTUELLE DU PHARE PRESTATIONS SANTE", LESSONS), ("VIR M EXEMPLAIRE PAUL", LESSONS)):
            res = year(*monthly(label, 300.0, range(1, 7)), urssaf=self.EXACT, **kw)
            self.total(res, 3000.0)
            self.assertFalse([f for f in res.flags if label in f], res.flags)
            self.assertTrue(any(label in i for i in res.info), res.info)

    def test_the_rent_never_fills_the_gap_of_a_declaration(self):
        """Declared on the date of the invoice, paid in July: the rent has the amount that is missing in June."""
        res = year(("2026-05-03", "VIR M BASILIC NOUR LOYER", 500.0), ("2026-07-15", "VIR PME ATLAS SAS 2026-07", 500.0), urssaf=[("T1", 1500.0), ("T2", 2000.0)], more=[inv(7, "2026-06-28", "PME Atlas SAS", 500.0, "Rédaction d'articles")])
        self.total(res, 3500.0)
        self.assertTrue(any("répartition par trimestre" in i for i in res.info), res.info)
        self.assertEqual(len(self.asked(res, "LOYER")), 1, res.flags)


class TheTrade(Base):
    """What the person does decides whether private people are clients, not the names in the pile."""
    PEOPLE = [("2026-07-02", "VIR SEPA M ET MME VERVEINE ALIX", 1400.0), ("2026-08-02", "VIR SEPA MME SAUGE ZOE", 1600.0)]

    def test_private_clients_beside_the_companies(self):
        for kw in (WEDDINGS, dict(activity="Rédaction web et cours de yoga (BNC)"), dict(activity="Sophrologue"), dict(activity="", label="Pose de parquet", category="BIC_SERVICES")):
            res = year(*self.PEOPLE, **kw)
            self.total(res, 6000.0)
            self.assertEqual(len(self.asked(res, "à confirmer")), 1, res.flags)

    def test_two_plain_words_are_not_a_person(self):
        for clients in (("Librairie Pavot", "PME Atlas SAS", "Startup Kiwi SAS"), FIRMS):
            res = year(*monthly("VIR SEPA M ACHARD SIMON", 600.0), clients=clients)
            self.total(res, 3000.0)
            self.assertEqual(len(self.asked(res, "ACHARD")), 1, res.flags)

    def test_a_third_word_after_the_name(self):
        """A single lesson is cheaper than any invoice of the pile: what follows the name does not make it private."""
        for label in ("VIR SEPA M DUPONT JEAN PIERRE", "VIR SEPA M OU MME VERVEINE ALIX ET NOUR", "VIR SEPA MME VERVEINE ALIX SOLFEGE", "VIR INST MME VERVEINE ALIX REF AB12", "VIR SEPA MME VERVEINE ALIX MERCI"):
            self.total(year(*monthly(label, 35.0, range(1, 11)), **LESSONS), 3350.0)
        self.total(year(("2026-07-02", "VIR INST NOUR BASILIC PIZZA", 11.0), **LESSONS), 3000.0)

    def test_the_words_of_the_trade_are_not_private_words(self):
        for label, kw in (("VIR SEPA MAIRIE DE VALBRUNE PIGE BULLETIN MUNICIPAL", {}), ("VIR SEPA LA CANTINE BLEUE ACHAT TEXTES", {}),
                          ("VIR SEPA MME VERVEINE ALIX LOYER SEMAINE", dict(clients=FAMILIES, label="Séjour d'une semaine", category="BIC_SERVICES", activity="Gîte rural, meublé de tourisme (BIC)")),
                          ("VIR SEPA COMMUNE DE VALBRUNE TRAITEMENT", dict(label="Désinsectisation", category="BIC_SERVICES", activity="Dératisation et désinsectisation (BIC)"))):
            res = year(*monthly(label, 90.0), **kw)
            self.total(res, 4080.0)
            self.assertEqual(len(self.asked(res, "à confirmer")), 1, res.flags)

    def test_a_doubtful_word_beside_the_words_of_a_sale(self):
        for activity, label in (("Pâtisserie, gâteaux sur commande", "VIR SEPA MME VERVEINE ALIX GATEAU ANNIVERSAIRE LEA"), ("Formatrice (BNC)", "VIR COMITE DU LAVOIR INDEMNITE ATELIER"),
                                ("Consultante (BNC)", "VIR PAIE FACILE SARL FACTURE 2026/04"), ("Consultante (BNC)", "VIR SINISTRE EXPERT SARL FACTURE 12"), ("Consultante (BNC)", "VIR SARL MAMAN LOUVE FACTURE 12")):
            res = rules.compute([Document("releve.pdf", "bank_statement", Issuer(NAME, activity, ""), bank=BankStatement(2026, [BankLine("2026-06-15", label, 600.0)]))], 2026, vl=False)
            self.total(res, 600.0)
        res = year(("2026-07-02", "VIR MACIF INDEMNITE SINISTRE AUTO", 600.0))          # nobody's turnover: said, and not asked
        self.total(res, 3000.0)
        self.assertTrue([i for i in res.info if "SINISTRE" in i and "assurance" in i], res.info)
        res = year(("2026-07-02", "VIR MAMAN FACTURE EDF", 600.0))
        self.total(res, 3000.0)
        self.assertTrue(any("MAMAN FACTURE EDF" in i for i in res.info), res.info)
        for label in ("VIR EDF REMBOURSEMENT FACTURE 12", "VIR MME VERVEINE ALIX ANNIVERSAIRE LEA", "VIR HYPER VALBRUNE INDEMNITE DE STAGE"):
            res = year(("2026-07-02", label, 600.0))
            self.total(res, 3000.0)
            self.assertTrue(any(label in f for f in res.flags), res.flags)


class ThePile(Base):
    """Which piles of invoices explain the year."""
    LONE = ("2026-07-02", "VIR SEPA MME VERVEINE ALIX", 900.0)

    def pile(self, numbers, *credits, more=()):
        docs, lines = [], list(credits)
        for k, number in enumerate(numbers, 1):
            docs.append(Document(f"f{k}.pdf", "invoice", Issuer(NAME, "Rédaction web (BNC)", ""), invoice=Invoice(number, f"2026-{k:02d}-05", FIRMS[k % 3], [InvoiceLine("Rédaction d'articles", 500.0, "BNC")], 500.0, 0, None, False)))
            lines.append((f"2026-{k:02d}-15", f"VIR {FIRMS[k % 3].upper()} {number}", 500.0))
        docs.append(Document("releve.pdf", "bank_statement", Issuer(NAME, "", ""), bank=BankStatement(2026, [BankLine(*l) for l in sorted(lines)])))
        return rules.compute([*docs, *more], 2026, vl=False)

    def test_numbers_are_missing_wherever_the_year_is(self):
        for shape in ("FA-{:03d}/2026", "2026-{:03d}", "F{:02d}-26", "26-{:02d}", "FA{:03d}"):
            self.total(self.pile([shape.format(k) for k in (1, 4, 9, 14)], self.LONE), 2900.0)
            self.total(self.pile([shape.format(k) for k in (1, 2, 3, 4)], self.LONE), 2000.0)

    def test_the_last_invoice_of_the_year_before(self):
        old = Document("f0.pdf", "invoice", Issuer(NAME, "Rédaction web (BNC)", ""), invoice=Invoice("F2025-48", "2025-12-18", FIRMS[1], [InvoiceLine("Rédaction d'articles", 420.0, "BNC")], 420.0, 0, None, False))
        self.total(self.pile(["F2026-01", "F2026-02", "F2026-03"], self.LONE, ("2026-01-08", "VIR PME ATLAS SAS F2025-48", 420.0), more=[old]), 1920.0)

    def test_one_cancelled_number(self):
        self.total(year(self.LONE, numbers=(1, 2, 3, 5, 6, 7)), 3000.0)
        self.total(year(self.LONE, numbers=(1, 2, 3, 5, 6, 9)), 3900.0)

    def test_an_invoice_that_nobody_paid_has_this_amount(self):
        """The manager pays for the company."""
        for total, credits in ((1500.0, [("2026-07-15", "VIR SEPA M BASILIC NOUR", 750.0), ("2026-08-15", "VIR SEPA M BASILIC NOUR", 750.0)]), (1499.9, [("2026-07-15", "VIR SEPA M BASILIC NOUR", 1500.0)])):
            res = year(*credits, more=[inv(7, "2026-07-01", "Les Glycines SARL", total, "Rédaction d'articles")])
            self.total(res, 4500.0)
            self.assertEqual(len(self.asked(res, "BASILIC", "à confirmer")), 1, res.flags)
        for label in ("VIR MME ODETTE EXEMPLAIRE CADEAU", "VIR COFIDIS DEBLOCAGE PRET", "VIR CPAM DU RHONE REMBOURSEMENT SOINS"):
            self.total(year(("2026-07-15", label, 1250.0), more=[inv(7, "2026-07-01", "Les Glycines SARL", 1250.0, "Rédaction d'articles")]), 3000.0)
        gift = year(("2026-07-10", "VIR LES GLYCINES SARL F-7", 1237.5), ("2026-07-15", "VIR MARRAINE CADEAU", 1250.0), more=[inv(7, "2026-07-01", "Les Glycines SARL", 1250.0, "Rédaction d'articles")])
        self.total(gift, 4237.5)
        owed = inv(7, "2026-01-02", "Les Glycines SARL", 1200.0, "Rédaction d'articles")
        self.total(year(*monthly("VIR SEPA M ACHARD SIMON MAISON", 600.0), more=[owed]), 3000.0)


class House(Base):
    """The share of the house, and pay that does not say its name."""
    def test_the_share_of_the_house_without_a_title(self):
        for label, kw in (("VIR SEPA SIMON ACHARD MAISON", {}), ("VIREMENT DE M ACHARD SIMON REF : MAISON", LESSONS), ("VIR SEPA SIMON ACHARD COURSES", LESSONS), ("VIR SEPA SIMON ACHARD", {}), ("VIR SEPA SIMON ACHARD EDF", {})):
            res = year(*monthly(label, 600.0), **kw)
            self.total(res, 3000.0)
            told, silent = [[f for f in fs if "SIMON" in f and "7 200,00 €" in f] for fs in ((res.info, res.flags) if "ACHARD" != label.split()[-1] else (res.flags, res.info))]     # the word of the house is an answer
            self.assertEqual((len(told), silent), (1, []), label)

    def test_five_friends_do_not_make_the_partner_a_client(self):
        friends = [(f"2026-07-{k:02d}", f"VIR INST M {name}", 80.0) for k, name in enumerate(("BASILIC NOUR", "ROMARIN LOU", "CERFEUIL TOM", "SARRIETTE LEO", "ANETH JULES"), 1)]
        res = year(*monthly("VIR SEPA M ACHARD SIMON", 600.0), *friends)
        self.total(res, 3400.0)
        self.assertEqual(len(self.asked(res, "ACHARD", "7 200,00 €")), 1, res.flags)

    def test_the_bonus_of_an_employer_who_says_remuneration(self):
        bonus = [("2026-06-12", "VIR DE HYPER VALBRUNE SAS 13EME MOIS", 700.68), ("2026-03-06", "VIR DE HYPER VALBRUNE SAS NOTE DE FRAIS MARS", 83.79)]
        self.total(year(*monthly("VIR DE HYPER VALBRUNE SAS REMUNERATION", 1325.5, day=27), *bonus), 3000.0)
        self.total(year(("2026-06-02", "VIR KIOSQUE DU PARC SAS AUDIT REMUNERATION", 600.0), ("2026-07-02", "VIR LES GLYCINES SARL PRIME", 450.0)), 3450.0)

    def test_a_pupil_who_pays_each_month(self):
        for label in ("VIR SEPA ALIX VERVEINE", "VIR SEPA MME VERVEINE ALIX", "VIR SEPA MME VERVEINE ALIX GUITARE"):
            self.total(year(*monthly(label, 60.0), **LESSONS), 3720.0)

    def test_a_company_each_month_is_not_a_partner(self):
        for label in ("VIR SEPA SARL LES GLYCINES", "VIR COMMUNE DE VALBRUNE MAISON DE QUARTIER", "VIR SEPA LA CANTINE BLEUE"):
            self.total(year(*monthly(label, 300.0)), 6600.0)

    def test_a_wage_by_its_amounts(self):
        """The whole year, nearly the same sum and never quite, cents and all: a wage. A retainer is a round sum, and what the URSSAF was told is turnover."""
        label = "VIR TRANSPORTS DU PHARE SARL"
        pay = [(f"2026-{m:02d}-27", label, round(2036.96 + 3.17 * (m * 5 % 13), 2)) for m in range(1, 13)]
        res = year(*pay)
        self.total(res, 3000.0)
        self.assertEqual(len(self.asked(res, "TRANSPORTS DU PHARE", "à vérifier")), 1, res.flags)
        self.total(year(*monthly(label, 2000.0)), 27000.0)
        self.total(year(*pay[:9]), 3000.0 + sum(a for *_, a in pay[:9]))
        self.total(year(*((d, l, a / 3) for d, l, a in pay)), 3000.0 + sum(round(a / 3, 9) for *_, a in pay))
        quarters = [(f"T{q}", round((1500.0 if q < 3 else 0) + sum(a for *_, a in pay[3 * q - 3:3 * q]))) for q in range(1, 5)]
        res = year(*pay, urssaf=quarters)
        self.total(res, 3000.0 + sum(a for *_, a in pay))
        self.assertFalse(self.asked(res), res.flags)

    def test_who_pays_each_month_is_not_always_an_employer(self):
        """A delivery platform, a booking site or a publisher pays each month a sum with cents, close to the last one: without a word of pay, it counts and is asked."""
        for label, mean, kw in (("VIR SEPA STUART DELIVERY", 905, dict(activity="Coursier à vélo", label="5 courses", category="BIC_SERVICES")), ("VIR AIRBNB PAYMENTS LUX", 1760, dict(activity="Location de gîte", label="Séjour", category="BIC_SERVICES")),
                                ("VIR SEPA EDITIONS DU PHARE", 238, {}), ("VIR SEPA CLINIQUE DES CEDRES", 1405, dict(activity="Infirmière libérale (BNC)", label="Soins"))):
            pay = [(f"2026-{m:02d}-27", label, round(mean * (1 + (m * 5 % 13 - 6) / 130), 2)) for m in range(1, 13)]
            res = year(*pay, **kw)
            self.total(res, 3000.0 + sum(a for *_, a in pay))
            self.assertEqual(len(self.asked(res, "à confirmer")), 1, res.flags)
            said = [(d, l + " SALAIRE", a) for d, l, a in pay]
            self.total(year(*said, ("2026-07-10", label + " NOTE DE FRAIS MARS", 81.4), **kw), 3000.0)

    def test_what_an_employer_pays_beside_the_salary(self):
        pay = monthly("VIR SEPA MAIRIE DE VALBRUNE SALAIRE", 900.0, day=28)
        self.total(year(*pay, ("2026-06-20", "VIR SEPA MAIRIE DE VALBRUNE MANDAT 1034 BUDGET CULTURE", 450.0)), 3450.0)
        self.total(year(*monthly("VIR SEPA COLLEGE SALAIRE", 900.0, day=28), ("2026-06-20", "VIR SEPA COLLEGE JEAN MOULIN", 450.0)), 3450.0)
        self.total(year(*monthly("VIR SEPA SALAIRE HYPER VALBRUNE", 1200.0, day=28), ("2026-06-20", "VIR SEPA HYPER VALBRUNE PRIME ANNUELLE", 450.0)), 3000.0)
        self.total(year(*monthly("VIR HYPER VALBRUNE SAS SALAIRE", 1204.5, day=28), ("2026-06-20", "VIR HYPER VALBRUNE SAS NOTE DE FRAIS MARS", 45.0), label="Frais de rédaction"), 3000.0)


class WhoIsWho(Base):
    """A supplier, a relative: the payer is one, not any word of the label."""
    def bill(self, who, amount=1500.0):
        return Document(f"{who}.pdf", "expense", Issuer(who, "", ""), invoice=Invoice("SP-12", "2026-02-10", NAME, [InvoiceLine("Achat", amount, "UNKNOWN")], amount, 0, None, False))

    def test_a_supplier_who_is_a_client_too(self):
        self.total(year(("2026-06-20", "VIR SEPA STUDIO VERVEINE PRESTATION MARS", 600.0), more=[self.bill("Studio Verveine")]), 3600.0)
        self.total(year(("2026-06-20", "VIR SEPA MAIRIE D ORANGE ATELIER ECRITURE", 450.0), more=[self.bill("Orange")]), 3450.0)
        self.total(year(("2026-06-20", "VIR SEPA MAIRIE D ORANGE", 450.0), more=[self.bill("Orange")]), 3450.0)
        self.total(year(("2026-06-20", "VIR SEPA STUDIO VERVEINE AVOIR 88", 600.0), more=[self.bill("Studio Verveine")]), 3000.0)

    def test_only_the_last_name_makes_a_relative(self):
        for name, label in (("Julie Thomas", "VIR SEPA THOMAS LEROUX"), ("Anne Sophie Vidal", "VIR SEPA MME SOPHIE BERTRAND"), ("Yassine El Amrani", "VIR SEPA EL HADDAD KARIM"), ("Camille Petit", "VIR SEPA PETIT BATEAU"),
                            ("Jean Da Silva", "VIR SEPA DA COSTA MARIA"), ("Ines Ben Salah", "VIR SEPA BEN YOUSSEF SAMI"), ("Marie Rose", "VIR SEPA ROSE ET BASILIC RESTAURANT")):
            self.total(year(("2026-05-12", label, 300.0), name=name, **LESSONS), 3300.0)
        for name, label in (("Yassine El Amrani", "VIR SEPA M EL AMRANI KARIM"), ("Jean Da Silva", "VIR SEPA MARIA DA SILVA"), ("Clara EXEMPLAIRE", "VIR M LUC EXEMPLAIRE"), ("Ines Haddad-Morel", "VIR MME HADDAD SOUAD"), ("Clara Exemplaire EI", "VIR M LUC EXEMPLAIRE")):
            self.total(year(("2026-05-12", label, 300.0), name=name, **LESSONS), 3000.0)


class AdvancePaid(Base):
    """The Urssaf pays one half of what private people owe for work at home."""
    BILLS = [("Mme Odile Verdon", 310.0), ("M. Paul Garance", 320.0), ("Mme Lise Tilleul", 330.0)]

    def lessons(self, *credits):
        docs = [inv(k, f"2026-03-{k:02d}", c, a, "Cours de maths", activity="Soutien scolaire (BNC)") for k, (c, a) in enumerate(self.BILLS, 1)]
        halves = [(f"2026-03-{k + 7:02d}", f"VIR {c.upper().replace('.', '')} 2026-{k:02d}", a / 2) for k, (c, a) in enumerate(self.BILLS, 1)]
        return rules.compute([*docs, Document("releve.pdf", "bank_statement", Issuer(NAME, "", ""), bank=BankStatement(2026, [BankLine(*l) for l in sorted([*halves, *credits])]))], 2026, vl=False)

    def test_each_half_or_all_of_them_at_once(self):
        for credits in ([(f"2026-03-{k + 8:02d}", "VIR URSSAF AVANCE IMMEDIATE", a / 2) for k, (_, a) in enumerate(self.BILLS, 1)], [("2026-03-20", "VIR URSSAF AVANCE IMMEDIATE", 480.0)]):
            res = self.lessons(*credits)
            self.total(res, 960.0)
            told = [f for f in res.flags if "URSSAF AVANCE IMMEDIATE" in f]
            self.assertEqual(len(told), 1, res.flags)
            self.assertIn("à confirmer", told[0])

    def test_a_number_without_letters(self):
        bill = inv(1, "2026-05-02", "M. Luc Perrin", 350.0, "Cours de maths", activity="Soutien scolaire (BNC)")
        bill.invoice.number = "136"
        for other, total in (("VIR INST DE URSSAF SAP 136", 350.0), ("VIR URSSAF REMBOURSEMENT TROP PERCU", 175.0)):
            res = rules.compute([bill, Document("releve.pdf", "bank_statement", Issuer(NAME, "", ""), bank=BankStatement(2026, [BankLine("2026-05-04", "PRLV TELECOM", -20.0), BankLine("2026-05-10", "VIR INST DE M LUC PERRIN 136", 175.0), BankLine("2026-05-10", other, 175.0)]))], 2026, vl=False)
            self.total(res, total)

    def test_one_transfer_for_the_lessons_of_a_month(self):
        """The Urssaf pays everything, one lesson alone and the others together. More than what is owed, or without a sign of that, it stays asked."""
        bills = [inv(k, f"2026-{m:02d}-20", c, a, "Cours de maths", activity="Soutien scolaire (BNC)") for k, (m, c, a) in enumerate(((1, "Mme Odile Verdon", 75.0), (2, "Mme Odile Verdon", 90.0), (2, "M. Paul Garance", 120.0)), 1)]
        first, group = ("2026-01-31", "URSSAF RHONE ALPES", 75.0), ("2026-02-28", "URSSAF RHONE ALPES", 210.0)
        for credits, total in (([first, group], 285.0), ([first, (*group[:2], 260.0)], 75.0), ([group], 0.0), ([("2026-02-28", "URSSAF CN CESU", 210.0)], 210.0), ([first, ("2026-02-28", "URSSAF REMBOURSEMENT", 60.0)], 75.0)):
            with self.subTest(credits):
                res = rules.compute([*bills, Document("releve.pdf", "bank_statement", Issuer(NAME, "", ""), bank=BankStatement(2026, [BankLine(*l) for l in credits]))], 2026, vl=False)
                self.total(res, total)
                self.assertTrue([f for f in res.flags + res.info + res.excluded if credits[-1][1] in f and rules._eur(credits[-1][2]) in f], res.flags)

    def test_what_no_invoice_explains_counts_too(self):
        res = year(("2026-05-20", "VIR SEPA URSSAF SERVICE AVANCE IMMEDIATE", 400.0), **LESSONS)
        self.total(res, 3400.0)
        self.assertEqual(len(self.asked(res, "AVANCE IMMEDIATE", "à confirmer")), 1, res.flags)
        self.total(year(("2026-05-20", "VIR URSSAF AVANCE IMMEDIATE REMBOURSEMENT", 400.0), **LESSONS), 3000.0)


class OneLabel(Base):
    """The bank writes « | » inside a label: the payer alone does not count when the rest says pay or a refund."""
    def test_the_whole_label_is_read(self):
        res = year(*((d, "STUDIO PAVOT SARL | SALAIRE 01/2026", a) for d, _, a in monthly("", 1671.5, day=27)))
        self.total(res, 3000.0)
        res = year(("2026-06-15", "Studio Pavot SARL | VIR STUDIO PAVOT REMBOURSEMENT", 777.0))
        self.total(res, 3000.0)
        self.total(year(("2026-06-15", "VIREMENT EN VOTRE FAVEUR | SARL LES GLYCINES | REDACTION", 777.0)), 3777.0)


if __name__ == "__main__":
    unittest.main()
