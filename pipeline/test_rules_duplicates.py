"""The same invoice twice counts once, two invoices with the same number count twice, and what the names cannot settle is asked.
Seam: rules.compute. Names, numbers and amounts are fictitious."""
import html
import itertools
import time
import unittest
from pipeline import report, rules
from pipeline.schema import Issuer
from pipeline.test_rules_money import FEES, ME, Money, bank, inv

PAUL = Issuer("Paul EXEMPLAIRE", "Consultant (BNC)", "")
NO = "2026-001"
ONCE = "déposée 2 fois, comptée une fois"
DOUBT = "Peut-être un seul document"
SAME_NUMBER = "Même numéro sur des factures différentes"


def bill(client, ht=500.0, iss=ME, day="2026-03-01", number=NO, **kw):
    return inv(number, day, client, ht, iss=iss, **kw)


def paid(*labels, amount=500.0, day="2026-03-12"):
    return bank(*[(day, label, amount) for label in labels], *FEES)


class Twice(Money):
    def orders(self, amount, *docs, **kw):
        """The same box whatever the order of the files; gives the results."""
        return [self.counts(amount, *some_order, **kw) for some_order in itertools.permutations(docs)]

    def once(self, a, b):
        """One invoice, said among what was done, without a question: with a statement and without one."""
        for res in self.orders(500.0, a, b):
            self.done(res, NO, ONCE)
            self.assertFalse([f for f in res.flags if NO in f], res.flags)
        for res in self.orders(500.0, a, b, paid(f"VIR AGENCE LUMEN {NO}")):
            self.done(res, NO, ONCE)
            self.quiet(res)

    def asked(self, a, b, *words):
        """One invoice, and one question that shows both names."""
        for docs in ((a, b), (a, b, paid(f"VIR {a.invoice.client} {NO}"))):
            for res in self.orders(500.0, *docs):
                self.told(res, DOUBT, NO, "500,00 €", "il en manque un", "à vérifier", *words)
                self.assertFalse([i for i in res.info if ONCE in i], res.info)

    def two(self, a, b):
        """Two invoices: both count without a statement, and the bank settles it when there is one."""
        for res in self.orders(1000.0, a, b):
            self.assertFalse([i for i in res.info + res.flags if ONCE in i or DOUBT in i], res.info + res.flags)
        return self.counts(1000.0, a, b)


class TwoIssuers(Twice):
    def test_a_couple_with_the_same_number_day_client_and_amount(self):
        a, b = bill("Agence Lumen"), bill("Agence Lumen", iss=PAUL)
        res = self.two(a, b)
        self.told(res, "plusieurs émetteurs", "Clara EXEMPLAIRE (1 facture, 500,00 €", "Paul EXEMPLAIRE (1 facture, 500,00 €")
        self.told(res, SAME_NUMBER, "Clara EXEMPLAIRE, 500,00 €", "Paul EXEMPLAIRE, 500,00 €", "à vérifier")
        both = self.counts(1000.0, a, b, paid(f"VIR AGENCE LUMEN {NO}", f"VIR AGENCE LUMEN {NO}"))
        self.assertEqual(len([f for f in both.flags if not f.startswith(("Case", "Aucun document", "Versement"))]), 1, both.flags)
        self.told(both, "plusieurs émetteurs")
        one = self.counts(500.0, a, b, paid(f"VIR AGENCE LUMEN {NO}"))
        self.told(one, "1 facture de 2026", "500,00 €", NO)
        self.told(one, "plusieurs émetteurs")

    def test_a_whole_year_of_a_couple_is_one_question(self):
        """Each one numbers their own invoices: the same numbers say nothing more than « plusieurs émetteurs »."""
        his = [bill("Agence Lumen", 300.0, day=f"2026-{m:02d}-02", number=f"2026-{m:03d}", iss=PAUL) for m in range(1, 13)]
        hers = [bill("Studio Pavot", 500.0, day=f"2026-{m:02d}-02", number=f"2026-{m:03d}") for m in range(1, 13)]
        res = self.counts(9600.0, *his, *hers)
        self.told(res, "plusieurs émetteurs")
        self.assertFalse([f for f in res.flags if SAME_NUMBER in f or "Deux montants" in f], res.flags)

    def test_a_number_that_identifies_wins_over_the_name(self):
        clara = Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "111 111 111 00011")
        self.once(bill("Agence Lumen", iss=clara), bill("Agence Lumen", iss=Issuer("Studio Pavot", "Consultante (BNC)", "11111111100011")))
        self.once(bill("Agence Lumen", iss=clara), bill("Agence Lumen", iss=Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "111 111 117 00011")))
        self.asked(bill("Agence Lumen", iss=clara), bill("Agence Lumen", iss=Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "222 333 444 00011")), "SIRET 111 111 111 00011", "SIRET 222 333 444 00011")

    def test_initials_tell_two_people_apart(self):
        a, b = bill("Agence Lumen", iss=Issuer("C. EXEMPLAIRE", "BNC")), bill("Agence Lumen", iss=Issuer("P. EXEMPLAIRE", "BNC"))
        self.told(self.two(a, b), "plusieurs émetteurs")
        self.once(bill("Agence Lumen"), bill("Agence Lumen", iss=Issuer("C. EXEMPLAIRE", "BNC")))

    def test_first_names_of_a_couple_one_letter_apart_are_asked(self):
        people = [Issuer(f"{name} EXEMPLAIRE", "Consultante (BNC)", "") for name in ("Michel", "Michèle")]
        self.asked(*(bill("Agence Lumen", iss=who) for who in people), "Michel EXEMPLAIRE", "Michèle EXEMPLAIRE")

    def test_a_trade_name_without_a_siren_is_never_a_silent_double(self):
        res = self.two(bill("Agence Lumen"), bill("Agence Lumen", iss=Issuer("Studio Pavot", "Consultante (BNC)")))
        self.told(res, "plusieurs émetteurs")
        self.told(res, SAME_NUMBER, "Studio Pavot", "Clara EXEMPLAIRE")

    def test_an_issuer_that_could_not_be_read(self):
        blank = Issuer("", "", "")
        self.once(bill("Agence Lumen"), bill("Agence Lumen", iss=blank))
        other = bill("Studio Pavot", 300.0, number="2026-007", iss=PAUL)      # two people in the pile: whose is it?
        for res in self.orders(800.0, bill("Agence Lumen"), bill("Agence Lumen", iss=blank), other):
            self.told(res, DOUBT, "Clara EXEMPLAIRE", "émetteur non lu", "500,00 €")


class TwoClients(Twice):
    PAIRS = (("SARL Martin", "SARL Dupont"), ("Martin SAS", "Dupont SAS"), ("Jean Martin", "Jean Dupont"), ("M. Jean MARTIN", "Mme Jeanne DUPONT"),
             ("Agence Lumen", "Agence Pavot"), ("Cabinet Martin", "Cabinet Dupont"), ("Cabinet Conseil Atlas", "Cabinet Conseil Kiwi"), ("Mairie de Lunel", "Mairie de Pavot"),
             ("Agence Conseil", "Agence Service"), ("Client 1", "Client 2"), ("Client A", "Client B"), ("H&M", "3M"), ("P. Martin", "J. Martin"), ("Paul Martin", "Jean Martin"),
             ("Martin Paul", "Jean Martin"), ("Léa", "Léo"), ("PME Atlas", "PME Kiwi"))

    def test_a_legal_form_a_trade_or_a_first_name_is_not_a_client(self):
        for first, second in self.PAIRS:
            with self.subTest(f"{first} / {second}"):
                res = self.two(bill(first), bill(second))
                self.told(res, SAME_NUMBER, f"{first}, 500,00 €", f"{second}, 500,00 €", "compterait deux fois", "à vérifier")
                self.quiet(self.counts(1000.0, bill(first), bill(second), paid(f"VIR {first} {NO}", f"VIR {second} {NO}")))
                self.told(self.counts(500.0, bill(first), bill(second), paid(f"VIR {second} {NO}")), "1 facture de 2026", NO, "à vérifier")

    def test_the_transfer_pays_the_client_it_names(self):
        a, b = bill("Jean Martin", lines=[("Vente", 500.0)], cat="BIC_VENTES"), bill("Jean Dupont")
        for some_order in itertools.permutations((a, b)):
            res = rules.compute([*some_order, paid(f"VIR JEAN DUPONT {NO}")], 2026, vl=False)
            self.assertIn("Facture n° 2026-001", res.receipts[0].proof[0]["text"])
            self.assertEqual([r.category for r in res.receipts], ["BNC"])

    def test_two_pairs_under_one_number_are_told_apart(self):
        res = self.counts(1000.0, bill("SARL Martin"), bill("SARL Dupont"), bill("Martin"), bill("DUPONT"))
        for name in ("SARL Martin", "SARL Dupont"):
            self.done(res, f"{NO} ({name})", ONCE)

    def test_an_unread_client_never_joins_two_clients(self):
        """Whatever comes first, and even when the unread copy is a cent higher."""
        for ht in (500.0, 500.01):
            for some_order in itertools.permutations((bill("", ht), bill("SARL Martin"), bill("SARL Dupont"))):
                res = rules.compute(list(some_order), 2026, vl=False)
                self.assertAlmostEqual(res.boxes["5HQ"], 1000.0, delta=0.02)


class OneInvoice(Twice):
    def test_the_same_client_written_in_another_way(self):
        for other in ("AGENCE LUMEN SAS", "Lumen", "LUMEN SAS", "Agencé Lumén", "S.A.S. Agence Lumen", "Lumen Agence", "AgenceLumen", "Agence Lurnen", "Agence Lum3n", "Agence Lumen (client)", "Agence  LUMEN\n"):
            with self.subTest(other):
                self.once(bill("Agence Lumen"), bill(other))
        for first, second in (("Hélène Forêt", "HELENE FORET"), ("Jean Martin", "MARTIN Jean"), ("Jean Martin", "J. Martin"), ("Jean Martin", "M. Martin"), ("SARL Martin", "Martin"),
                              ("Agence Conseil", "Agence Conseil SARL"), ("H&M", "H & M")):
            with self.subTest(f"{first} / {second}"):
                for res in self.orders(500.0, bill(first), bill(second)):
                    self.done(res, NO, ONCE)
                    self.assertFalse([f for f in res.flags if NO in f], res.flags)

    def test_short_words_for_the_same_client(self):
        for a, b in (("Sté Aubin", "Société Aubin"), ("Ets Aubin", "Etablissements Aubin"), ("Assoc. du Port", "Association du Port"), ("Commune de Vannes", "Mairie de Vannes"), ("Ville de Vannes", "Mairie de Vannes"), ("Cie du Port", "Compagnie du Port")):
            with self.subTest(a):
                for res in self.orders(500.0, bill(a), bill(b)):
                    self.done(res, NO, ONCE)
        for a, b in (("Sté Aubin", "Sté Pavot"), ("Mairie de Vannes", "Mairie de Lorient"), ("Ets Aubin", "Ets Pavot")):
            self.orders(1000.0, bill(a), bill(b))

    def test_a_couple_as_clients(self):
        for a, b in (("M. Aubin", "Mme Aubin"), ("Monsieur Aubin", "Madame Aubin"), ("C. Aubin", "Paul Aubin")):
            for res in self.orders(500.0, bill(a), bill(b)):
                self.told(res, NO, DOUBT, "il en manque un", "à vérifier")
        for a, b in (("C. Aubin", "Clara Aubin"), ("Mme Aubin", "Aubin"), ("M. et Mme Aubin", "Mme Aubin"), ("Mme C. Aubin", "Mme Clara Aubin")):
            for res in self.orders(500.0, bill(a), bill(b)):
                self.done(res, NO, ONCE)

    def test_the_order_of_the_files_does_not_choose_the_copy(self):
        """One copy is read as a sale, the other as a service; one copy says when it was paid."""
        shop = Issuer("Tom MODELE", "Réparateur vélos : vente pièces + main-d'œuvre", "")
        a, b = (bill("Agence Lumen", iss=shop, cat=c) for c in ("BIC_VENTES", "BIC_SERVICES"))
        for docs in ((a, b), (a, b, paid(f"VIR AGENCE LUMEN {NO}"))):
            some = [rules.compute(list(o), 2026, vl=False) for o in itertools.permutations(docs)]
            self.assertEqual(len({tuple(r.boxes.items()) for r in some}), 1)
            for res in some:
                self.told(res, "Deux copies de la même facture", NO, "5KO", "5KP", "à vérifier")
        for res in self.orders(500.0, bill("Agence Lumen", cat="BNC"), bill("Agence Lumen", cat="BIC_SERVICES")):         # one activity, one box
            self.assertFalse([f for f in res.flags if "Deux copies" in f], res.flags)
        late = bill("Agence Lumen", day="2026-12-10")
        late.invoice.paid_date = "2027-01-08"
        for some_order in itertools.permutations((bill("Agence Lumen", day="2026-12-10"), late)):
            self.assertEqual(rules.compute(list(some_order), 2026, activity="Consultante (BNC)", vl=False).boxes, {})

    def test_two_copies_with_neither_number_nor_client(self):
        for res in self.orders(1000.0, bill("", number=""), bill("", number="")):
            self.told(res, "sans numéro", "même montant", "à vérifier")
        for res in self.orders(1100.0, bill("", number=""), bill("", 600.0, number="")):
            self.assertFalse([f for f in res.flags if "même montant" in f], res.flags)

    def test_the_bills_of_a_supplier_do_not_choose_the_box(self):
        nobody, shop = Issuer("Clara EXEMPLAIRE", "", ""), Issuer("Bureau Direct SARL", "Vente de fournitures", "")
        own = lambda iss, cat: [bill("Agence Lumen", iss=iss, cat=cat), paid(f"VIR AGENCE LUMEN {NO}")]
        bills = [bill("Clara EXEMPLAIRE", 200.0, iss=shop, number=f"M-{n}", cat="BIC_VENTES") for n in (1, 2)]
        for iss, cat, kw in ((ME, "BNC", {}), (nobody, "UNKNOWN", {}), (ME, "BNC", {"activity": "Consultante (BNC)"})):
            alone, more = (rules.compute(own(iss, cat) + some, 2026, vl=False, **kw) for some in ([], bills))
            self.assertEqual(more.boxes, alone.boxes)
            self.assertEqual([f for f in more.flags if "achat" not in f], alone.flags)

    def test_a_client_that_could_not_be_read(self):
        self.once(bill("Agence Lumen"), bill(""))
        self.once(bill("Agence Lumen"), bill("Client :"))
        self.once(bill(""), bill(""))
        res = self.counts(500.0, bill(""), bill("Agence Lumen"), paid("VIR AGENCE LUMEN"))      # the copy that was read is the one kept
        self.quiet(res)

    def test_a_scan_with_neither_name_is_asked(self):
        self.asked(bill("Agence Lumen"), bill("", iss=Issuer()), "client non lu")

    def test_a_letter_misread_counts_once_and_two_near_names_are_asked(self):
        for first, second in (("Agence Lumen", "Agence Lumfn"), ("Martin", "Marlin"), ("Dupont", "DUPOND"), ("Jean Martin", "Jean Martn"), ("SARL Martin", "SAS Martin"), ("SARL Martin", "Jean Martin"),
                              ("Agence Lumen", "Studio Lumen"), ("Cabinet", "Cabinet Dupont"), ("SCI Pavot 1", "SCI Pavot 2")):
            with self.subTest(f"{first} / {second}"):
                self.asked(bill(first), bill(second), first, second)

    def test_a_copy_left_unmerged_is_never_a_silent_double(self):
        """No number on the scan, or too much misread: both stay without a statement, with a question; the statement pays one."""
        for copy in (bill("LUMEN SAS", number=""), bill("", number=""), bill("Lvnnem"), bill("Agence Lumfn", number="")):
            with self.subTest(copy.invoice):
                res = self.counts(1000.0, bill("Agence Lumen"), copy)
                self.assertEqual(len([f for f in res.flags if f"{NO} (" in f]), 1, res.flags)
                self.told(self.counts(500.0, bill("Agence Lumen"), copy, paid(f"VIR AGENCE LUMEN {NO}")), "1 facture de 2026", "500,00 €")

    def test_the_same_credit_note_twice(self):
        sale, note = bill("SARL Martin", 1000.0, number="F-1"), lambda who: bill(who, -200.0, number="AV-1", credit=True)
        self.done(self.counts(800.0, sale, note("SARL Martin"), note("Martin")), "AV-1", ONCE)
        self.told(self.counts(600.0, sale, note("SARL Martin"), note("SARL Dupont")), SAME_NUMBER, "AV-1", "SARL Dupont", "compterait deux fois")
        self.told(self.counts(800.0, sale, note("SARL Martin"), note("SAS Martin")), DOUBT, "AV-1", "à vérifier")


class TheCopyThatWasPaid(Twice):
    def test_the_vat_read_on_one_copy(self):
        a, b = bill("Agence Lumen", 1000.0, vat=20.0), bill("Agence Lumen", 1000.0)
        b.file = "copie.pdf"
        for res in self.orders(1000.0, a, b, paid("VIR AGENCE LUMEN", amount=1200.0)) + self.orders(1000.0, a, b, paid("VIR AGENCE LUMEN", amount=1000.0)):
            self.quiet(res)
        for docs in (([a, b], paid("VIR AGENCE LUMEN", amount=900.0)),):
            res = rules.compute([*docs[0], docs[1]], 2026, vl=False)
            self.told(res, "TVA lue sur un seul exemplaire", NO, "TVA à 20 %", "sans TVA", "à vérifier")

    def test_the_currency_read_on_one_copy(self):
        a, b = bill("Agence Lumen", 1000.0), bill("Agence Lumen", 1000.0)
        a.invoice.currency, b.file = "USD", "copie.pdf"
        for res in self.orders(880.0, a, b, paid(f"VIR AGENCE LUMEN {NO}", amount=880.0)):
            self.told(res, "lue dans deux monnaies", NO, "USD", "EUR", "à vérifier")
            self.assertFalse([f for f in res.flags if "Si le reste" in f], res.flags)
        for res in self.orders(1000.0, a, b, paid(f"VIR AGENCE LUMEN {NO}", amount=1000.0)):
            self.quiet(res)


class CorrectedVersions(Twice):
    """Same number and day, another amount."""

    def test_two_invoices_are_not_two_versions(self):
        for a, b in ((bill("SARL Martin"), bill("SARL Dupont", 900.0)), (bill("Jean Martin"), bill("Jean Dupont", 900.0)), (bill("Agence Lumen"), bill("Agence Lumen", 900.0, iss=PAUL))):
            for res in self.orders(1400.0, a, b):
                self.assertFalse([f for f in res.flags if "Deux montants" in f or DOUBT in f], res.flags)
            lines = bank(("2026-03-12", f"VIR {a.invoice.client} {NO}", 500.0), ("2026-03-13", f"VIR {b.invoice.client} {NO}", 900.0), *FEES)
            self.assertFalse([f for f in self.counts(1400.0, a, b, lines).flags if "sans facture" in f or "Deux montants" in f])

    def test_a_corrected_version_is_still_one_invoice(self):
        for other in ("Agence Lumen", "AGENCE LUMEN SAS", "Lumen"):
            for res in self.orders(900.0, bill("Agence Lumen"), bill(other, 900.0)):
                self.told(res, "Deux montants différents", "900,00 € retenus", "500,00 € écartés", "à vérifier")
        self.told(self.counts(900.0, bill("Agence Lumen"), bill("Agence Lumen", 900.0), bill("Lumen")), "Deux montants différents")

    def test_a_doubt_on_the_name_is_said_with_the_amounts(self):
        for a, b, *words in ((bill("SARL Martin"), bill("SAS Martin", 900.0), "SARL Martin", "SAS Martin"), (bill("Agence Lumen"), bill("", 900.0), "Agence Lumen", "client non lu")):
            for res in self.orders(900.0, a, b):
                self.told(res, DOUBT, "500,00 €", "900,00 €", "le plus élevé est retenu", "il en manque un", *words)
                self.assertFalse([f for f in res.flags if "Deux montants" in f], res.flags)


class OrdinaryPiles(Twice):
    def test_ordinary_piles_gain_no_question(self):
        docs = [bill(who, number=f"2026-{n:03d}", day=f"2026-{n:02d}-03") for n, who in enumerate(("SARL Martin", "SARL Dupont", "Jean Martin", "Jean Dupont", "Agence Lumen", "Studio Pavot"), 1)]
        res = self.counts(3000.0, *docs)
        self.assertEqual([f for f in res.flags if not f.startswith(("Aucun relevé", "Aucun document", "Versement"))], [])
        cities = [bill(who, number=f"2026-{n:03d}") for n, who in enumerate(("Mairie de Lunel", "Musée de Lunel", "SARL Pavot", "Cabinet Martin", "Studio Martin"), 1)]      # one day, one price
        self.assertEqual([f for f in self.counts(2500.0, *cities).flags if not f.startswith(("Aucun relevé", "Aucun document", "Versement"))], [])
        self.quiet(self.counts(3000.0, *docs, bank(*[(f"2026-{n:02d}-20", f"VIR {d.invoice.client} {d.invoice.number}", 500.0) for n, d in enumerate(docs, 1)], *FEES)))

    def test_the_question_reaches_the_page(self):
        res = self.counts(500.0, bill("SARL Martin"), bill("SAS Martin"))
        page = html.unescape(report.render(res.to_dict()))
        at = page.index("Points à vérifier avant de déclarer")
        self.assertIn("SARL Martin, 500,00 € et SAS Martin, 500,00 €", page[at:].replace("\u00a0", " ").replace("\u202f", " "))

    def test_every_invoice_twice_stays_one_line_each_and_no_question(self):
        docs = [bill("Agence Lumen", number=f"2026-{n:03d}", day=f"2026-{n:02d}-03") for n in range(1, 13)]
        copies = [bill("LUMEN SAS", number=d.invoice.number, day=d.invoice.date) for d in docs]
        res = self.counts(6000.0, *docs, *copies)
        self.assertEqual(len([i for i in res.info if ONCE in i]), 12)
        self.assertEqual([f for f in res.flags if not f.startswith(("Aucun relevé", "Aucun document", "Versement"))], [])

    def test_many_doubts_are_one_sentence(self):
        docs = [bill(who, number=f"2026-{n:03d}", day=f"2026-{n:02d}-03") for n in range(1, 13) for who in ("SARL Martin", "SAS Martin")]
        self.told(self.counts(6000.0, *docs), DOUBT, "et 7 autres")

    def test_a_big_pile_stays_fast(self):
        docs = [bill(f"Client Numéro{chr(97 + n % 26)}{chr(97 + n // 26 % 26)}", 100.0 + n, number=f"F-{n // 2}", day="2026-03-01") for n in range(1000)]
        start = time.process_time()
        rules._dedupe_invoices(docs)
        self.assertLess(time.process_time() - start, 1.0)


if __name__ == "__main__":
    unittest.main()
