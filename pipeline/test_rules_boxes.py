"""Which box: category, versement libératoire, declarant, and what the URSSAF documents say. Seam: rules.compute.

The URSSAF document of the year is an official paper, a word on an invoice or the category of a line is a guess. The user's
answer wins over both, and a contradiction is always said. Sources: form 2042-C-PRO n° 11222*28 and the URSSAF notice on the
attestation fiscale (NAT/6870/02.2026), which gives the box of each category for each person of the household."""
import copy
import unittest
from pipeline import rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap

BIC, BNC, SALES, MIXED = ("Prestations de services (BIC prestations)", "Activité libérale (BNC)", "Vente de marchandises (BIC ventes)",
                          "Ventes + prestations de services (activité mixte)")       # what the page sends, see ACTIVITY_TEXT in app/api/index.py
BIKES = "Vente et réparation de vélos"


def inv(number, date, amount, category="BNC", activity="", client="Agence Lumen", credit=False, label="Prestation"):
    return Document(f"{number}.pdf", "credit_note" if credit else "invoice", Issuer("Lou EXEMPLE", activity),
                    invoice=Invoice(number, date, client, [InvoiceLine(label, amount, category)], amount, 0, amount, credit))


def bank(*lines, activity=""):
    return Document("releve.pdf", "bank_statement", Issuer("", activity), bank=BankStatement(2026, [BankLine(*l) for l in lines]))


def urssaf(*periods, vl=False, year=2026, file="urssaf.pdf"):
    return Document(file, "urssaf_recap", urssaf=UrssafRecap(year, vl, [UrssafQuarter(*p) for p in periods]))


def paid(*sales, activity=""):
    """[(day, amount, category)] -> one invoice per sale, and the statement of the whole year that shows each of them paid."""
    invoices = [inv(f"F-{i}", f"{day[:8]}01", amount, category, activity) for i, (day, amount, category) in enumerate(sales, 1)]
    return invoices + [bank(*[(day, f"VIR AGENCE LUMEN F-{i}", amount) for i, (day, amount, _) in enumerate(sales, 1)],
                            *[(f"{sales[0][0][:4]}-{day}", "FRAIS TENUE DE COMPTE", -3.0) for day in ("01-02", "12-28")])]


def add(doc, *lines):
    """The invoice with these lines as well, and the total that a real one would print."""
    doc.invoice.lines += [InvoiceLine(*l) for l in lines]
    doc.invoice.total_ht = doc.invoice.total_ttc = sum(l.amount_ht for l in doc.invoice.lines)
    return doc


def compute(docs, year=2026, **answers):
    return rules.compute(docs, year, **answers)


class Case(unittest.TestCase):
    def said(self, sentences, *words):
        """The one sentence that holds every word."""
        found = [s for s in sentences if all(w in s for w in words)]
        self.assertEqual(len(found), 1, (words, sentences))
        return found[0]

    def silent(self, sentences, *words):
        self.assertEqual([s for s in sentences if any(w in s for w in words)], [])


ONE = [("2026-02-20", 3000.0, "BNC")]
T1 = ("T1", "BNC", 3000.0)


class VersementLiberatoire(Case):
    def test_without_an_answer_the_document_of_the_year_decides(self):
        for option, box in ((True, "5TE"), (False, "5HQ")):
            res = compute(paid(*ONE, activity="Consultante (BNC)") + [urssaf(T1, vl=option)])
            self.assertEqual(res.boxes, {box: 3000.0})
            self.silent(res.flags, "ibératoire")

    def test_an_answer_that_contradicts_the_document_is_applied_and_said(self):
        for answer, box, other in ((False, "5HQ", "5TE"), (True, "5TE", "5HQ")):
            res = compute(paid(*ONE, activity="Consultante (BNC)") + [urssaf(T1, vl=not answer)], vl=answer)
            self.assertEqual(res.boxes, {box: 3000.0})
            self.said(res.flags, "ibératoire", "vous avez indiqué « oui »" if answer else "vous avez indiqué « non »", f"{other} au lieu de {box}", "à vérifier")

    def test_an_answer_that_agrees_says_nothing(self):
        self.silent(compute(paid(*ONE, activity="Consultante (BNC)") + [urssaf(T1, vl=True)], vl=True).flags, "ibératoire")

    def test_the_option_of_another_year_is_kept_and_said(self):
        # it runs until it is cancelled, before 30 September for the next year (service-public F23267)
        docs = paid(*ONE, activity="Consultante (BNC)") + [urssaf(("T1", "BNC", 900.0), year=2025, vl=True), urssaf(("T1", "BNC", 900.0), year=2024, vl=False)]
        res = compute(docs)
        self.assertEqual(res.boxes, {"5TE": 3000.0})
        self.said(res.flags, "ibératoire", "2025", "5HQ", "à vérifier")
        res = compute(docs, vl=False)
        self.assertEqual(res.boxes, {"5HQ": 3000.0})
        self.said(res.flags, "vous avez indiqué « non »", "URSSAF 2025 indique « oui »", "5TE au lieu de 5HQ", "à vérifier")
        self.silent(compute(docs, vl=True).flags, "ibératoire")
        self.silent(compute(docs + [urssaf(T1, vl=False)], vl=False).flags, "ibératoire")          # the document of the year confirms the answer

    def test_documents_of_the_year_that_disagree_are_said(self):
        # a misread page, or an option taken within the three months after the business was created: it then holds for the whole year (CGI, art. 151-0, IV), and a tie says « oui »
        quarters = [urssaf((f"T{q}", "BNC", 0.0), vl=option) for q, option in ((2, False), (3, True), (4, True))]
        res = compute(paid(*ONE, activity="Consultante (BNC)") + [urssaf(T1, vl=False)] + quarters)
        self.assertEqual(res.boxes, {"5TE": 3000.0})
        self.said(res.flags, "ibératoire", "2 fois « oui »", "2 fois « non »", "« oui » est retenu", "5HQ au lieu de 5TE", "à vérifier")
        res = compute(paid(*ONE, activity="Consultante (BNC)") + [urssaf(T1, vl=False)] + quarters[:2])
        self.assertEqual(res.boxes, {"5HQ": 3000.0}, "two against one")
        res = compute(paid(*ONE, activity="Consultante (BNC)") + quarters[1:] + [urssaf(T1, vl=False, file="T1_flou.pdf")])
        self.assertEqual(res.boxes, {"5TE": 3000.0}, "two against one")
        self.said(res.flags, "ibératoire", "« oui » est retenu", "T1_flou.pdf", "5HQ au lieu de 5TE")

    def test_an_unknown_option_names_the_box_it_would_change(self):
        for option in (None, "NON"):                          # a reader may send back text: only a real yes or no counts
            res = compute(paid(*ONE, activity="Consultante (BNC)") + [urssaf(T1, vl=option)])
            self.assertEqual(res.boxes, {"5HQ": 3000.0})
            self.said(res.flags, "ibératoire inconnue", "5TE au lieu de 5HQ", "à vérifier")

    def test_nothing_cashed_nothing_to_say_about_the_option(self):
        for answer in (None, True):
            res = compute([bank(("2026-02-20", "CB PAPETERIE", -12.0))], activity=BNC, vl=answer)
            self.assertEqual(res.boxes, {})
            self.silent(res.flags + res.info, "ibératoire")

    def test_the_option_that_was_read_is_told(self):
        """One word on one document changes every box, and nothing else in the pile can contradict it: the user must be able to see it."""
        docs = paid(*ONE, activity="Consultante (BNC)")
        for read, there, not_there in ((True, "5TE", "5HQ"), (False, "5HQ", "5TE")):
            word = "oui" if read else "non"
            self.said(compute(docs + [urssaf(T1, vl=read)]).info, f"Versement libératoire « {word} »", "vos documents URSSAF", f"placés en {there}, pas en {not_there}")
            self.said(compute(docs + [urssaf(T1, vl=read)], vl=read).info, f"Versement libératoire « {word} »", "votre réponse")
            self.silent(compute(docs + [urssaf(T1, vl=not read)], vl=read).info, "placés en")                              # already in what to check
        self.silent(compute(docs + [urssaf(T1, vl=None)]).info, "placés en")

    def test_what_changes_no_box_is_information(self):
        res = compute(paid(*ONE, activity="Consultante (BNC)") + [urssaf(T1, vl=True)])
        self.said(res.info, "montants placés en 5TE, pas en 5HQ")
        self.said(res.info, "acompte de prélèvement à la source")
        self.said(res.info, "Case 5HY")
        self.assertEqual(res.flags, [])


class CategoryDeclaredToTheUrssaf(Case):
    def test_words_that_are_bic_or_bnc_leave_the_choice_to_the_document(self):
        for activity in ("Prestations de conseil", "Services de traduction", "Conseil en vente", "Graphiste, prestations de services", "Graphiste",
                         "Conseil et services aux entreprises", "Formateur en techniques de vente", ""):
            for read in ("BNC", "BIC_SERVICES", "UNKNOWN"):
                docs = paid(("2026-02-20", 3000.0, read), activity=activity) + [urssaf(T1)]
                res = compute(docs)
                self.assertEqual(res.boxes, {"5HQ": 3000.0}, (activity, read))
                self.assertEqual(res.activity_source, "documents")
                self.assertEqual(res.flags, [], (activity, read))
                self.said(res.info, "BNC (5HQ)", "document URSSAF 2026")

    def test_the_only_category_printed_counts_even_at_zero(self):
        # a business that starts in autumn: three declarations at 0 €, the fourth is not due yet
        docs = paid(("2026-11-20", 3000.0, "BIC_SERVICES"), activity="Coach sportif")
        res = compute(docs + [urssaf(("T1", "BNC", 0.0), ("T2", "BNC", 0.0), ("T3", "BNC", 0.0))])
        self.assertEqual((res.boxes, res.flags), ({"5HQ": 3000.0}, []))
        res = compute(docs + [urssaf(("T1", "BNC", 0.0), ("T1", "BIC_VENTES", 0.0))])
        self.said(res.flags, "Activité « Coach sportif »", "à vérifier")

    def test_a_statement_and_the_document_are_enough(self):
        res = compute([bank(("2026-02-20", "VIR SEPA CLIENT", 3000.0)), urssaf(T1)])
        self.assertEqual((res.boxes, res.activity, res.activity_source), ({"5HQ": 3000.0}, "BNC", "documents"))
        self.silent(res.flags, "ctivité", "Écart")

    def test_an_activity_written_otherwise_on_the_invoices_is_said(self):
        for activity in ("Photographe, vente de tirages", "Développeur web (BIC prestations)", "Artisan plombier"):
            res = compute(paid(*ONE, activity=activity) + [urssaf(T1)])
            self.assertEqual(res.boxes, {"5HQ": 3000.0})
            self.said(res.flags, f"« {activity} »", "3 000,00 € en BNC", "suivent le document URSSAF", "à vérifier")
        res = compute(paid(("2026-02-20", 3000.0, "BNC"), activity="Prestations de conseil") + [urssaf(("T1", "BIC_VENTES", 3000.0))])
        self.assertEqual(res.boxes, {"5KO": 3000.0})
        self.said(res.flags, "« Prestations de conseil »", "3 000,00 € en ventes", "suivent le document URSSAF")

    def test_the_answer_wins_and_the_contradiction_is_said_once(self):
        res = compute(paid(*ONE, activity="Consultante (BNC)") + [urssaf(T1)], activity=BIC)
        self.assertEqual((res.boxes, res.activity_source), ({"5KP": 3000.0}, "user"))
        self.said(res.flags, "Vous avez indiqué", BIC, "3 000,00 € en BNC (5HQ)", "suivent votre réponse")
        self.silent(res.flags, "URSSAF T1")

    def test_the_answer_wins_over_the_words_and_it_is_said_once(self):
        res = compute(paid(("2026-02-20", 3000.0, "BIC_VENTES"), activity="Vente de bijoux"), activity=BNC, vl=False)
        self.assertEqual(res.boxes, {"5HQ": 3000.0})
        self.said(res.flags, "Vous avez indiqué", "« Vente de bijoux » (ventes, 5KO)", "suivent votre réponse")
        self.silent(res.flags, "se lit")

    def test_prestations_is_also_what_a_liberal_profession_answers(self):
        sales = (("2026-02-20", 3000.0, "BNC"), ("2026-03-20", 400.0, "BIC_SERVICES"))
        res = compute(paid(*sales, activity="Traductrice"), activity=BIC, vl=False)
        self.assertEqual(res.boxes, {"5KP": 3400.0})
        self.said(res.flags, "Vous avez indiqué", "vos factures se lisent comme du BNC (5HQ)", "suivent votre réponse")
        for docs, answer in ((paid(*sales, activity="Développeur web (BIC prestations)"), BIC), (paid(*sales) + [urssaf(("T1", "BIC_SERVICES", 3400.0))], BIC), (paid(*sales[1:], activity="Traductrice"), BNC)):
            self.silent(compute(docs, activity=answer, vl=False).flags, "Vous avez indiqué")

    def test_an_answer_the_document_confirms_is_not_questioned(self):
        res = compute(paid(*ONE, activity="Développeur web (BIC prestations)") + [urssaf(T1)], activity=BNC)
        self.assertEqual((res.boxes, res.flags), ({"5HQ": 3000.0}, []))

    def test_one_activity_is_not_spread_over_three_boxes(self):
        docs = paid(("2026-02-20", 3000.0, "BIC_SERVICES"), ("2026-02-25", 2000.0, "BNC"), ("2026-06-20", 500.0, "BIC_VENTES"), activity="Développeur web freelance")
        self.assertEqual(compute(docs + [urssaf(("T1", "BNC", 5000.0), ("T2", "BNC", 500.0), ("T3", "BNC", 0.0))]).boxes, {"5HQ": 5500.0})

    def test_two_declared_categories_make_a_mixed_activity(self):
        for activity, services, box in (("Vente de bijoux", "BIC_SERVICES", "5KP"), ("Photographe (BNC)", "BNC", "5HQ"), ("", "BNC", "5HQ")):
            docs = paid(("2026-02-20", 1000.0, "BIC_VENTES"), ("2026-03-02", 500.0, "BIC_SERVICES"), activity=activity)
            res = compute(docs + [urssaf(("T1", "BIC_VENTES", 1000.0), ("T1", services, 500.0))])
            self.assertEqual(res.boxes, {"5KO": 1000.0, box: 500.0}, activity)
            self.assertEqual(res.flags, [], "two categories are not two amounts for one period")

    def test_a_document_read_as_bic_while_the_invoices_read_as_bnc_is_said(self):
        # BNC is read where it is written, any service may be taken for BIC: the reverse would be a false alarm
        paper = urssaf(("T1", "BIC_SERVICES", 3000.0))
        res = compute(paid(*ONE, activity="Graphiste") + [paper])
        self.assertEqual(res.boxes, {"5KP": 3000.0})
        self.said(res.flags, "factures se lisent comme du BNC (5HQ)", "3 000,00 € en prestations BIC (5KP)", "suivent le document URSSAF", "à vérifier")
        self.silent(res.info, "lue sur votre document")
        self.silent(compute(paid(*ONE, activity="Plombier (BIC prestations)") + [paper]).flags, "BNC")
        for activity, declared, box in (("Photographe (BNC) et vente de tirages", "BIC_SERVICES", "5KP"), ("Photographe", "BIC_SERVICES", "5KP"), (BIKES, "BNC", "5HQ")):
            docs = paid(("2026-02-20", 1000.0, "BIC_VENTES"), ("2026-03-02", 500.0, "BNC"), activity=activity)
            res = compute(docs + [urssaf(("T1", "BIC_VENTES", 1000.0), ("T1", declared, 500.0))])
            self.assertEqual(res.boxes, {"5KO": 1000.0, box: 500.0})
            self.said(res.flags, f"500,00 € en {rules.CAT_LABEL[declared]} ({box})", "suivent le document URSSAF")

    def test_two_documents_read_in_two_ways_are_one_activity(self):
        # « Autres prestations de services » is BNC at the URSSAF, and easily taken for BIC
        year = (("T1", 3000.0), ("T2", 2500.0), ("T3", 2000.0), ("T4", 4500.0))
        history, paper = urssaf(*[(q, "BNC", a) for q, a in year], file="historique.pdf"), urssaf(("AN", "BIC_SERVICES", 12000.0), file="attestation.pdf")
        sales = [(f"2026-{3 * i - 1:02d}-20", a, "BIC_SERVICES" if i == 2 else "BNC") for i, (_, a) in enumerate(year, 1)]
        for docs in (paid(*sales, activity="Traductrice") + [history, paper], [paper, history]):
            res = compute(docs)
            self.assertEqual(res.boxes, {"5HQ": 12000.0}, "one amount, not two")
            self.said(res.flags, "BNC (historique.pdf)", "prestations BIC (attestation.pdf)", "5HQ", "5KP", "à vérifier")
            self.silent(res.flags, "cart")
            self.silent(compute(docs, activity=BNC).flags, "attestation.pdf")
        pdfs = [urssaf((q, "BIC_SERVICES" if q == "T2" else "BNC", a), file=f"{q}.pdf") for q, a in year]
        self.assertEqual(compute(paid(*sales, activity="Traductrice") + pdfs).boxes, {"5HQ": 12000.0})
        self.assertEqual(compute(paid(*sales, activity="Plombier (BIC prestations)") + pdfs).boxes, {"5KP": 12000.0}, "the invoices settle it")
        both = urssaf(("AN", "BNC", 9500.0), ("AN", "BIC_SERVICES", 2500.0))
        self.assertEqual(compute(paid(*sales, activity="Traductrice") + pdfs + [both]).boxes, {"5HQ": 9500.0, "5KP": 2500.0}, "one document prints both: two activities")

    def test_a_stray_line_does_not_make_a_second_activity(self):
        res = compute(paid(*ONE, activity="Consultante (BNC)") + [urssaf(T1, ("T1", "BIC_SERVICES", 9.0))])
        self.assertEqual(res.boxes, {"5HQ": 3000.0})
        self.said(res.flags, "9,00 € en prestations BIC", "à vérifier")

    def test_a_small_second_activity_that_the_invoices_show_too_has_its_box(self):
        docs = paid(("2026-02-20", 10000.0, "BIC_VENTES"), ("2026-03-02", 280.0, "BIC_SERVICES"), activity="Créatrice de bijoux")
        res = compute(docs + [urssaf(("T1", "BIC_VENTES", 10000.0), ("T1", "BIC_SERVICES", 280.0))])
        self.assertEqual((res.boxes, res.flags), ({"5KO": 10000.0, "5KP": 280.0}, []))

    def test_a_document_of_one_quarter_does_not_decide_for_the_others(self):
        # sales only in the first quarter, workshops later: T2 and T3 are not in the dossier
        docs = paid(("2026-02-20", 1500.0, "BIC_VENTES"), ("2026-05-22", 900.0, "BIC_SERVICES"), ("2026-09-15", 1100.0, "BIC_SERVICES"), activity="Créatrice de bijoux")
        res = compute(docs + [urssaf(("T1", "BIC_VENTES", 1500.0), ("T1", "BIC_SERVICES", 0.0))])
        self.assertEqual(res.boxes, {"5KO": 1500.0, "5KP": 2000.0})
        self.said(res.flags, "URSSAF sont en ventes", "2 factures (F-2, F-3 ; 2 000,00 €)", "5KP", "à vérifier")

    def test_december_is_not_settled_by_october_and_november(self):
        docs = paid(("2026-10-20", 1500.0, "BIC_VENTES"), ("2026-12-15", 400.0, "BIC_SERVICES"), activity="Créatrice de bijoux")
        res = compute(docs + [urssaf(("M10", "BIC_VENTES", 1500.0), ("M11", "BIC_VENTES", 0.0))])
        self.assertEqual(res.boxes, {"5KO": 1500.0, "5KP": 400.0})
        self.said(res.flags, "F-2", "400,00 €", "5KP")
        self.said(res.info, "URSSAF décembre", "400,00 €")

    def test_the_documents_given_are_left_as_they_were(self):
        docs = paid(*ONE, activity="Vente de bijoux") + [urssaf(T1, year=0)]
        before = copy.deepcopy(docs)
        compute(docs, activity=SALES)
        self.assertEqual(docs, before)


class ActivityWording(Case):
    def test_what_a_text_says(self):
        for text, category in (
                ("Vente de bijoux faits main", "BIC_VENTES"), ("Achat-revente de livres", "BIC_VENTES"), ("Fleuriste (BIC ventes)", "BIC_VENTES"),
                ("Prestation de réparation", "BIC_SERVICES"), ("Services de vente", "UNKNOWN"),
                ("Fabrication et vente de savons", "BIC_VENTES"), ("Restauration, vente à emporter", "BIC_VENTES"), ("Boutique de vente en ligne", "BIC_VENTES"),
                ("Vente de produits d'entretien", "BIC_VENTES"), ("Prestations artisanales (BIC)", "BIC_SERVICES"), ("Coach sportif, prestations de services (BIC)", "BIC_SERVICES"),
                ("Graphiste libérale", "BNC"), ("Prestations BNC", "BNC"), ("Prestations de conseil", "UNKNOWN"), ("Services de traduction", "UNKNOWN"),
                ("Conseil en vente", "UNKNOWN"), ("Formateur en techniques de vente", "UNKNOWN"), ("Consultant force de vente", "UNKNOWN"),
                ("Vente de prestations de services", "UNKNOWN"), ("Inventeur", "UNKNOWN"), ("Traiteur", "UNKNOWN")):
            self.assertEqual((rules._activity_category(text), rules._activity_is_mixed(text)), (category, False), text)
        for text in ("Vente et réparation de vélos", "Vente et pose de cuisines", "Achat-vente et dépannage informatique", "Réparateur vélos : vente pièces + main-d'œuvre",
                     "Vente de vélos, main-d’œuvre", "Artisan menuisier - vente et pose", "Photographe (BNC) et vente de tirages", "Vente de laine et ateliers", MIXED):
            self.assertEqual((rules._activity_category(text), rules._activity_is_mixed(text)), ("UNKNOWN", True), text)

    def test_sales_and_repairs_are_split_line_by_line(self):
        res = compute(paid(("2026-02-20", 2000.0, "BIC_SERVICES"), ("2026-03-20", 1000.0, "BIC_VENTES"), activity=BIKES))
        self.assertEqual(res.boxes, {"5KP": 2000.0, "5KO": 1000.0})
        self.silent(res.flags, "ctivité", "atégorie")

    def test_a_liberal_activity_with_sales_has_two_boxes(self):
        res = compute(paid(("2026-02-20", 1200.0, "BIC_SERVICES"), ("2026-03-20", 1400.0, "BIC_VENTES"), activity="Photographe (BNC) et vente de tirages"))
        self.assertEqual(res.boxes, {"5HQ": 1200.0, "5KO": 1400.0})

    def test_suppliers_and_banks_do_not_vote(self):
        shop, credit = Issuer("Papeterie Fictive", "Vente de fournitures"), Issuer("Crédit Imaginaire", "banque")
        docs = paid(("2026-02-20", 1500.0, "BNC"), ("2026-05-20", 1500.0, "BNC"), activity="Graphiste (BNC)")
        docs += [Document(f"achat_{i}.pdf", "expense", shop) for i in range(3)] + [Document(f"r{i}.pdf", "bank_statement", credit, bank=BankStatement(2026, [])) for i in range(12)]
        self.assertEqual(compute(docs).boxes, {"5HQ": 3000.0})
        self.assertEqual(compute([bank(("2026-02-20", "VIR CLIENT", 80.0), activity="Consultante (BNC)")] + docs[-15:-12]).boxes, {"5HQ": 80.0}, "no invoice: the statement of the user")
        office = urssaf(("T1", "BNC", 80.0))
        office.issuer = Issuer("Urssaf", "Gestion des cotisations sociales")
        self.assertEqual(compute([bank(("2026-02-20", "VIR CLIENT", 80.0), activity="Banque et services financiers"), office]).activity, "BNC")

    def test_a_category_nobody_wrote_is_always_said(self):
        """Asked, or among the information when every line reads as BNC or as goods and no header says otherwise: a coach sells no goods (test_rules_calme).
        Lines that say nothing go where the trade goes: a coach and an adviser are liberal."""
        for activity in ("Coach professionnel", "Prestations de conseil", ""):
            for read, box in (("BNC", "5HQ"), ("BIC_SERVICES", "5KP"), ("BIC_VENTES", "5KO"), ("UNKNOWN", "5KP")):
                box = "5HQ" if read == "UNKNOWN" and activity else box
                res, answered = compute(paid(("2026-02-20", 3000.0, read), activity=activity)), read in ("BNC", "BIC_VENTES") and not (read == "BIC_VENTES" and activity)
                self.assertEqual((res.boxes, res.activity_source), ({box: 3000.0}, "documents" if answered and activity else "unknown"))
                if answered:
                    self.said(res.info, f"Activité « {activity} »" if activity else "Toutes les lignes", box, "espace Urssaf")
                    self.silent(res.flags, "Activité")
                else:
                    self.said(res.flags, f"Activité « {activity} »" if activity else "Activité non précisée", box, "à vérifier")

    def test_a_reader_who_hesitates_does_not_split_one_activity(self):
        docs = paid(("2026-01-20", 1000.0, "BNC"), ("2026-02-20", 600.0, "BIC_SERVICES"), ("2026-03-20", 1000.0, "BNC"), activity="Coach professionnel")
        docs[-1].bank.lines.append(BankLine("2026-04-20", "VIR SEPA STUDIO AUBIN", 50.0))
        self.assertEqual(compute(docs).boxes, {"5HQ": 2650.0})

    def test_a_line_of_another_nature_is_said(self):
        """Against the answer of the user the box is kept; against a header alone the line has its own box (test_rules_credits)."""
        for activity, answer, read, boxes, other in (("Vente de bijoux", None, "BIC_SERVICES", {"5KO": 800.0, "5KP": 700.0}, "prestations"), ("", BIC, "BIC_VENTES", {"5KP": 1500.0}, "ventes")):
            res = compute(paid(("2026-02-20", 800.0, "UNKNOWN"), ("2026-03-20", 700.0, read), activity=activity), activity=answer)
            self.assertEqual(res.boxes, boxes)
            self.said(res.flags, "F-2", "700,00 €", other, "5KO", "5KP", "à vérifier")
        doc = add(inv("F-1", "2026-02-20", 800.0, "BIC_VENTES", "Vente de bijoux"), ("Frais de port", 8.0, "BIC_SERVICES"))
        self.silent(compute([doc]).flags, "Frais", "F-1")
        self.said(compute([add(doc, ("Remise en état d'un bracelet", 40.0, "BIC_SERVICES"))]).flags, "F-1 ; 40,00 €", "5KP")

    def test_an_activity_written_on_some_invoices_only_is_said(self):
        docs = [inv(f"G-{i}", f"2026-0{i}-05", 1000.0, "BNC", "Graphiste (BNC)") for i in (1, 2, 3)] + [inv(f"R-{i}", f"2026-0{i}-15", 400.0, "BNC", "Réparation de vélos") for i in (1, 2)]
        for answer in (None, BNC):
            res = compute(docs, activity=answer)
            self.assertEqual(res.boxes, {"5HQ": 3800.0})
            self.said(res.flags, "2 factures (R-1, R-2 ; 800,00 €)", "prestations BIC", "5HQ", "5KP", "à vérifier")
        add(docs[-1], ("Fidélité", -20.0, "UNKNOWN"))
        self.assertEqual(compute(docs + [urssaf(("T4", "BNC", 1.0))]).boxes, {"5HQ": 3000.0, "5KP": 780.0}, "the declarations cover another period: the header is believed")


class MixedActivity(Case):
    CREDITS = (("2026-03-04", "REMISE CHEQUES 0001", 1200.0), ("2026-04-08", "VIR M. DIALLO VELO CARGO", 2400.0), ("2026-05-02", "VIREMENT CARTES", 640.0))

    def test_what_has_no_category_is_said_once_with_its_total(self):
        res = compute([bank(*self.CREDITS)], activity=MIXED)
        self.assertEqual(res.boxes, {"5KP": 4240.0})
        self.silent(res.flags, "autres prestations")
        self.said(compute([inv("F-1", "2026-02-01", 100.0, "BIC_SERVICES"), inv("F-2", "2026-02-01", 60.0, "UNKNOWN")], activity=MIXED).flags,
                  "1 mouvement", "F-2 ; 60,00 €", "autres prestations (100,00 €)", "5HQ")
        self.said(res.flags, "Activité mixte", "3 mouvements", "4 240,00 €", "5KP", "5KO", "5HQ", "à vérifier")
        docs = [inv(f"F-{i}", "2026-02-01", 100.0, "UNKNOWN", "Photographe (BNC) et vente de tirages") for i in range(3)]
        res = compute(docs)
        self.assertEqual(res.boxes, {"5HQ": 300.0}, "the text says what the services are")
        self.said(res.flags, "Activité mixte", "3 mouvements", "F-0, F-1, F-2", "300,00 €", "5HQ", "5KO")
        self.silent(res.flags, "5KP")

    def test_services_of_a_mixed_activity_are_bic_or_bnc(self):
        sales = paid(("2026-02-20", 1000.0, "BIC_VENTES"), ("2026-03-20", 500.0, "BIC_SERVICES"))
        self.said(compute(sales, activity=MIXED).flags, "Activité mixte", "500,00 €", "5KP", "5HQ", "à vérifier")
        res = compute(sales + [urssaf(("T1", "BIC_VENTES", 1000.0), ("T1", "BNC", 500.0))], activity=MIXED)
        self.assertEqual((res.boxes, res.flags), ({"5KO": 1000.0, "5HQ": 500.0}, []))

    def test_postage_and_discounts_follow_the_line_they_come_with(self):
        sale, repair = inv("V-1", "2026-02-20", 500.0, "BIC_VENTES", BIKES, label="Vélo"), inv("S-1", "2026-03-20", 300.0, "BIC_SERVICES", BIKES, label="Révision")
        add(sale, ("Livraison", 20.0, "BIC_SERVICES"), ("Fidélité", -50.0, "UNKNOWN"), ("Remise en état de la selle", 15.0, "BIC_SERVICES"))
        add(repair, ("Frais de déplacement", 30.0, "UNKNOWN"), ("Sonnette", 10.0, "BIC_VENTES"))
        note = add(inv("AV-1", "2026-04-01", 60.0, "BIC_SERVICES", BIKES, credit=True, label="Révision"), ("Sonnette", 10.0, "BIC_VENTES"))
        res = compute([sale, repair, note])
        self.assertEqual(res.boxes, {"5KO": 470.0, "5KP": 285.0})
        self.said(res.flags, "Activité mixte", "2 factures (V-1, S-1 ; 80,00 €)", "remise ou frais sans catégorie", "5KO", "5KP", "à vérifier")

    def test_a_discount_keeps_the_nature_it_was_read_with(self):
        # it moves an amount from one box to the other: overruled only when the invoice has no line of that nature
        def boxes(*lines):
            doc = inv("F-1", "2026-02-20", sum(l[1] for l in lines), activity=BIKES)
            doc.invoice.lines = [InvoiceLine(*l) for l in lines]
            res = compute([doc])
            self.silent(res.flags, "Activité mixte")
            return res.boxes
        bike, repair = ("Vélo", 700.0, "BIC_VENTES"), ("Réparation", 300.0, "BIC_SERVICES")
        self.assertEqual(boxes(bike, repair, ("Remise sur la réparation", -100.0, "BIC_SERVICES")), {"5KO": 700.0, "5KP": 200.0})
        self.assertEqual(boxes(bike, repair, ("Fidélité", -100.0, "BIC_VENTES")), {"5KO": 600.0, "5KP": 300.0})
        self.assertEqual(boxes(bike, ("Fidélité", -100.0, "BIC_SERVICES")), {"5KO": 600.0})
        self.assertEqual(boxes(bike, ("Remise", -100.0, "UNKNOWN"), ("Livraison", 20.0, "BIC_SERVICES")), {"5KO": 620.0})

    def test_the_declarations_settle_what_they_cover_only(self):
        docs = paid(("2026-02-20", 1000.0, "BNC"), ("2026-11-20", 300.0, "UNKNOWN"), activity=MIXED)
        docs[-1].bank.lines.append(BankLine("2026-03-20", "VIR SEPA MME AUBIN", 200.0))
        res = compute(docs + [urssaf(("T1", "BNC", 1200.0), ("T2", "BNC", 0.0), ("T3", "BNC", 0.0))])
        self.assertEqual(res.boxes, {"5HQ": 1500.0})
        self.said(res.flags, "Activité mixte", "1 mouvement", "F-2 ; 300,00 €", "5HQ", "5KO")
        self.silent(compute(docs[:1] + docs[-1:] + [urssaf(("AN", "BNC", 1500.0))]).flags, "Activité mixte")          # everything was declared in one category

    QUARTERS = (("T1", "BIC_VENTES", 1900.0), ("T2", "BIC_SERVICES", 1200.0), ("T3", "BIC_VENTES", 2000.0), ("T4", "BIC_SERVICES", 700.0))
    READ = (("2026-02-20", 1900.0, "BIC_SERVICES"), ("2026-05-22", 1200.0, "BIC_SERVICES"), ("2026-08-28", 2000.0, "BIC_SERVICES"), ("2026-11-15", 700.0, "BIC_SERVICES"))

    def test_the_zero_lines_printed_on_every_document_do_not_stop_the_split(self):
        zeros = [(q, c, 0.0) for q, kept, _ in self.QUARTERS for c in rules.BOXES if c != kept]
        res = compute(paid(*self.READ) + [urssaf(*self.QUARTERS, *zeros)], activity=MIXED)
        self.assertEqual(res.boxes, {"5KO": 3900.0, "5KP": 1900.0})
        self.said(res.flags, "répartition URSSAF (facture F-1, facture F-3 reclassés)", "à vérifier")        # F-1 is also worth T2 + T4: the quarter decides
        self.silent(res.flags + res.info, "cart", "cohérent")

    def test_a_quarter_not_declared_yet_does_not_stop_it_either(self):
        res = compute(paid(*self.READ) + [urssaf(*self.QUARTERS[:3])], activity=MIXED)
        self.assertEqual(res.boxes, {"5KO": 3900.0, "5KP": 1900.0})
        self.silent(res.flags, "Écart", "écart")

    def test_a_split_that_no_invoice_can_give_is_said_once(self):
        docs = paid(("2026-02-20", 3000.0, "UNKNOWN"), activity="Graphiste (BNC)")
        res = compute(docs + [urssaf(("T1", "BNC", 2000.0), ("T1", "BIC_VENTES", 1000.0))])
        self.assertEqual(res.boxes, {"5HQ": 3000.0})
        self.assertEqual(len(res.flags), 1, res.flags)
        self.said(res.flags, "Activité mixte", "1 000,00 € ventes / 2 000,00 € BNC", "à vérifier", "Vérifiez la catégorie")

    def test_months_follow_the_declared_split(self):
        docs = paid(("2026-01-20", 1900.0, "BIC_SERVICES"), ("2026-02-22", 1200.0, "BIC_SERVICES"), ("2026-03-22", 800.0, "BIC_SERVICES"))
        res = compute(docs + [urssaf(("M1", "BIC_VENTES", 1900.0), ("M2", "BIC_SERVICES", 1200.0), ("M3", "BIC_VENTES", 800.0))], activity=MIXED)
        self.assertEqual(res.boxes, {"5KO": 2700.0, "5KP": 1200.0})

    def test_a_document_without_categories_is_compared_as_a_whole(self):
        docs = paid(("2026-01-20", 1900.0, "BIC_VENTES"), ("2026-02-22", 1200.0, "BIC_SERVICES"), activity=BIKES)
        self.silent(compute(docs + [urssaf(("T1", "UNKNOWN", 3100.0))]).flags, "URSSAF", "UNKNOWN")
        gap = self.said(compute(docs + [urssaf(("T1", "UNKNOWN", 3000.0))]).flags, "URSSAF T1", "3 000,00 € déclarés", "3 100,00 €")
        self.assertNotIn("UNKNOWN", gap)


class Declarant(Case):
    def test_the_box_of_each_person_on_the_form(self):
        table = {"BIC_VENTES": (("5KO", "5LO", "5MO"), ("5TA", "5UA", "5VA")), "BIC_SERVICES": (("5KP", "5LP", "5MP"), ("5TB", "5UB", "5VB")),
                 "BNC": (("5HQ", "5IQ", "5JQ"), ("5TE", "5UE", "5VE"))}
        for activity, category in ((SALES, "BIC_VENTES"), (BIC, "BIC_SERVICES"), (BNC, "BNC")):
            for option in (False, True):
                for person in (1, 2, 3):
                    res = compute(paid(("2026-02-20", 3000.0, category)), activity=activity, vl=option, person=person)
                    self.assertEqual(res.boxes, {table[category][option][person - 1]: 3000.0})

    def test_whose_box_it_is_is_said_on_the_box_only(self):
        for person in (1, 2, 3):
            self.silent(compute(paid(*ONE), activity=BNC, vl=False, person=person).info, "Cases d")

    def test_every_sentence_names_the_boxes_of_that_person(self):
        res = compute(paid(*ONE, activity="Coach") + [urssaf(T1, vl=True)], activity=BIC, vl=False, person=2)
        self.said(res.flags, "ibératoire", "5UB au lieu de 5LP")
        self.said(res.flags, "Vous avez indiqué", "5IQ")
        for code in ("5KP", "5HQ", "5TB", "5TE"):
            self.silent(res.flags + res.info, code)


YEAR = (("2026-02-20", 1500.0, "BNC"), ("2026-05-22", 900.0, "BNC"), ("2026-09-15", 1100.0, "BNC"), ("2026-11-10", 2300.0, "BNC"), ("2026-12-15", 200.0, "BNC"))
DECLARED = (("T1", "BNC", 1500.0), ("T2", "BNC", 900.0), ("T3", "BNC", 1100.0))
NURSE = "Infirmière libérale"


class UrssafPeriods(Case):
    def test_the_last_quarter_not_declared_yet_is_a_date_not_a_gap(self):
        # T4 and December are declared until 31 January (autoentrepreneur.urssaf.fr, questions fréquentes)
        for docs in (paid(*YEAR, activity=NURSE), paid(*YEAR, activity=NURSE)[:-1]):              # with a statement, and from the invoice dates alone
            res = compute(docs + [urssaf(*DECLARED)])
            self.silent(res.flags, "URSSAF", "cart")
            self.said(res.info, "URSSAF T4", "absent", "2 500,00 €", "31 janvier 2027")

    def test_a_page_of_payments_says_what_to_add_instead(self):
        page = Document("versements.pdf", "other", confidence=1.0, notes=["Cette page montre vos paiements. Ajoutez plutôt votre attestation fiscale."])
        flags = compute(paid(*ONE) + [page], activity=BNC, vl=False).flags
        self.said(flags, "versements.pdf", "Ajoutez plutôt votre attestation")
        self.silent(flags, "Aucun document URSSAF")
        res = compute(paid(*ONE) + [page, urssaf(T1)], activity=BNC, vl=False)
        self.silent(res.flags, "versements.pdf")
        self.said(res.info, "versements.pdf", "Ajoutez plutôt votre attestation")
        quote = Document("devis.pdf", "other", confidence=1.0, notes=["Remarque du modèle de lecture : devis"])
        self.said(compute(paid(*ONE) + [quote], activity=BNC, vl=False).flags, "devis.pdf", "non pris en compte")

    def test_a_history_printed_before_the_declaration_gives_way(self):
        for recaps in ([urssaf(T1), urssaf(("T1", "BNC", 0.0))], [urssaf(("T1", "BNC", 0.0)), urssaf(T1)]):
            flags = compute(paid(*ONE) + recaps, activity=BNC, vl=False).flags
            self.said(flags, "URSSAF", "0,00 € et 3 000,00 € ; 3 000,00 € retenu", "à vérifier")
            self.silent(flags, "encaissés")

    def test_amounts_declared_to_the_euro_are_not_a_gap(self):
        receipts = paid(*[(f"2026-{m:02d}-15", 100.4, "BNC") for m in range(1, 13)])
        declared = lambda january: [urssaf(*[(f"M{m}", "BNC", january if m == 1 else 100.0) for m in range(1, 13)])]
        self.silent(compute(receipts + declared(100.0), activity=BNC, vl=False).flags, "URSSAF")
        self.said(compute(receipts + declared(90.0), activity=BNC, vl=False).flags, "URSSAF T1", "290,00 € déclarés", "301,20 €")
        self.silent(compute(receipts[:-1] + declared(100.0), activity=BNC, vl=False).flags, "encaissés")      # the year only, from the invoice dates
        self.said(compute(paid(("2026-02-20", 1000.2, "BNC")) + [urssaf(("T1", "BNC", 999.0))], activity=BNC, vl=False).flags, "URSSAF T1", "999,00 € déclarés", "1 000,20 €")
        one = paid(("2026-02-20", 1000.0, "BNC"), ("2026-05-20", 1000.0, "BNC"), ("2026-08-20", 1000.0, "BNC"), ("2026-11-20", 1000.0, "BNC"))
        quarters = lambda first: [urssaf(("T1", "BNC", first), *[(f"T{q}", "BNC", 1000.0) for q in (2, 3, 4)])]
        self.said(compute(one + quarters(996.0), activity=BNC, vl=False).flags, "URSSAF T1", "996,00 € déclarés")
        self.said(compute(one + [urssaf(("AN", "BNC", 3998.0))], activity=BNC, vl=False).flags, "URSSAF", "3 998,00 € déclarés")
        cents = paid(*[(f"2026-{m:02d}-20", 500.4, "BNC") for m in (2, 5, 8, 11)])       # four declarations of 500 €
        self.silent(compute(cents + [urssaf(("AN", "BNC", 2000.0))], activity=BNC, vl=False).flags, "URSSAF")
        self.said(compute(cents + [urssaf(("AN", "BNC", 1998.0))], activity=BNC, vl=False).flags, "URSSAF", "1 998,00 € déclarés")
        self.said(compute(one, activity=BNC, vl=False).flags, "Aucun document URSSAF")
        both = paid(("2026-02-20", 1002.0, "BIC_SERVICES"), ("2026-02-21", 498.0, "BIC_VENTES"), activity="Vente et réparation de vélos")
        self.said(compute(both + [urssaf(("T1", "BIC_SERVICES", 1000.0), ("T1", "BIC_VENTES", 500.0))], vl=False).flags, "1 002,00 €", "1 000,00 €", "à vérifier")

    def test_a_monthly_declarant_waits_for_december_only(self):
        months = [(f"M{m}", "BNC", {2: 1500.0, 5: 900.0, 9: 1100.0, 11: 2300.0}.get(m, 0.0)) for m in range(1, 12)]
        res = compute(paid(*YEAR, activity=NURSE) + [urssaf(m) for m in months])
        self.silent(res.flags, "URSSAF", "cart")
        self.said(res.info, "URSSAF décembre", "200,00 €", "31 janvier 2027")
        self.said(compute(paid(*YEAR, activity=NURSE) + [urssaf(*months[:4], *months[5:])]).flags, "URSSAF mai, décembre", "1 100,00 €", "Ajoutez")

    def test_a_missing_quarter_is_named_not_shown_as_zero(self):
        res = compute(paid(*YEAR, activity=NURSE) + [urssaf(DECLARED[2])])
        self.silent(res.flags, "0,00 € déclarés", "cart")
        self.said(res.flags, "URSSAF T1, T2, T4", "4 900,00 €", "non comparés")

    def test_a_quarter_declared_at_zero_is_a_gap(self):
        res = compute(paid(*YEAR, activity=NURSE) + [urssaf(DECLARED[0], ("T2", "BNC", 0.0), DECLARED[2], ("T4", "BNC", 2500.0))])
        self.said(res.flags, "URSSAF T2 : 0,00 € déclarés vs 900,00 € encaissés")
        self.silent(res.flags + res.info, "absent")
        self.said(res.flags, "En cas d'écart confirmé", "Urssaf")

    def test_a_last_quarter_at_zero_may_only_be_early(self):
        res = compute(paid(*YEAR, activity=NURSE) + [urssaf(*DECLARED, ("T4", "BNC", 0.0))])
        self.said(res.flags, "URSSAF T4 : 0,00 € déclarés vs 2 500,00 € encaissés", "31 janvier 2027")
        self.silent(res.flags, "En cas d'écart confirmé")

    def test_a_gap_says_what_comes_first(self):
        docs = paid(("2026-02-20", 3000.0, "BNC"), ("2026-05-22", 4500.0, "BNC"), activity=NURSE)
        for option, box in ((True, "5TE"), (False, "5HQ")):
            res = compute(docs + [urssaf(("T1", "BNC", 3000.0), ("T2", "BNC", 4000.0), vl=option)])
            self.assertEqual(res.boxes, {box: 7500.0})
            told = self.said(res.flags, "En cas d'écart confirmé", "Urssaf", "à vérifier")
            self.assertEqual("versement libératoire" in told, option)      # the box takes the turnover of the declarations (brochure IR 2026, p. 163-164)

    def test_cents_that_add_up_are_not_a_gap(self):
        sales = [(f"2026-{m:02d}-20", 1000.4, "BNC") for m in (2, 5, 8, 11)]
        self.assertEqual(compute(paid(*sales, activity=NURSE) + [urssaf(*[(f"T{q}", "BNC", 1000.0) for q in (1, 2, 3, 4)])]).flags, [])

    def test_a_shift_between_quarters_that_adds_up_is_information(self):
        res = compute(paid(("2026-02-20", 1500.0, "BNC"), ("2026-05-22", 900.0, "BNC"), activity=NURSE) + [urssaf(("T1", "BNC", 1000.0), ("T2", "BNC", 1400.0))])
        self.assertEqual(res.flags, [])
        self.said(res.info, "total annuel déclaré cohérent")
        res = compute(paid(("2026-02-20", 1500.0, "BNC"), ("2026-11-22", 900.0, "BNC"), activity=NURSE) + [urssaf(("T1", "BNC", 1000.0), ("T2", "BNC", 1400.0))])
        self.assertEqual(res.flags, [], "declared before it was cashed, and T4 is not in the dossier: the year adds up all the same")
        self.silent(res.info, "absent")

    def test_two_lines_of_one_document_add_up_two_documents_conflict(self):
        docs = paid(*ONE, activity=NURSE)
        for lines in ((("T1", "BNC", 2000.0), ("T1", "BNC", 1000.0)), (T1, T1)):                     # « BNC » and « BNC Cipav » ; one line printed twice
            self.assertEqual(compute(docs + [urssaf(*lines)]).flags, [])
            self.assertEqual(compute(docs + [urssaf(*lines), urssaf(*lines)]).flags, [], "the same file twice")
        self.said(compute(docs + [urssaf(T1), urssaf(("T1", "BNC", 2000.0))]).flags, "deux montants différents")

    def test_a_year_that_was_not_read_is_said_once_with_the_files(self):
        res = compute(paid(*ONE, activity=NURSE) + [urssaf(T1, year=0, file="T1.pdf"), urssaf(("T2", "BNC", 0.0), year=0, file="T2.pdf")])
        self.said(res.flags, "T1.pdf, T2.pdf", "supposée 2026", "à vérifier")

    def test_a_document_of_another_year_or_without_amounts_is_not_a_missing_one(self):
        res = compute(paid(*ONE, activity=NURSE) + [urssaf(T1, year=2025)])
        self.said(res.flags, "document URSSAF porte sur 2025, pas sur 2026", "non comparés", "à vérifier")
        self.silent(res.flags, "Aucun document URSSAF")
        res = compute(paid(*ONE, activity=NURSE) + [urssaf()])
        self.said(res.flags, "URSSAF 2026", "aucun montant")
        self.silent(res.flags, "absent", "Aucun document URSSAF")


class UrssafDocumentsAlone(Case):
    """The notice says the amounts of the attestation are the ones to report: they are shown, and said to be unchecked."""

    def test_the_attestation_fills_the_boxes(self):
        res = compute([urssaf(("AN", "BNC", 37086.0), ("AN", "BIC_VENTES", 0.0), year=2025)], year=2025)
        self.assertEqual(res.boxes, {"5HQ": 37086.0})
        self.said(res.flags, "repris de vos documents URSSAF", "à vérifier")
        self.silent(res.flags, "Écart", "période")
        res = compute([urssaf(("AN", "BIC_VENTES", 9450.0), ("AN", "BNC", 18200.0), year=2025, vl=True)], year=2025, person=2)
        self.assertEqual(res.boxes, {"5UA": 9450.0, "5UE": 18200.0})

    def test_a_part_of_the_year_is_said(self):
        res = compute([urssaf(*DECLARED)])
        self.assertEqual(res.boxes, {"5HQ": 3500.0})
        self.said(res.flags, "repris de vos documents URSSAF", "absents : T4")

    def test_a_category_nobody_wrote_is_said_here_too(self):
        res = compute([urssaf(("AN", "UNKNOWN", 5000.0))])
        self.assertEqual(res.boxes, {"5KP": 5000.0})
        self.said(res.flags, "Activité non précisée", "5KP")


class OtherSituations(Case):
    def test_a_furnished_let_has_its_own_boxes(self):
        lets = ([inv("L-1", "2026-07-01", 820.0, "BIC_SERVICES", "Location meublée de tourisme")], [inv("L-1", "2026-07-01", 820.0, "BIC_SERVICES", label="Location saisonnière, juillet")],
                [bank(("2026-07-10", "VIR AIRBNB PAYMENTS LUXEMBOURG", 820.0), ("2026-08-10", "VIR BOOKING.COM BV", 640.0))])
        for docs in lets:
            self.said(compute(docs, vl=False).flags, "Location meublée", "5NJ", "5NK", "5NL", "ne recopiez pas ces montants tels quels", "à vérifier")
            self.said(compute(docs, vl=True, person=2).flags, "Location meublée", "notice Urssaf", "chambres d'hôtes en 5UA", "5UB", "à vérifier")
        for docs in ([inv("V-1", "2026-07-01", 820.0, "BIC_VENTES", "Vente de meubles")], [inv("S-1", "2026-07-01", 820.0, "BNC", BNC, label="Site web du gîte des Lilas")],
                     [bank(("2026-07-10", "CB AIRBNB PARIS", -120.0), ("2026-07-11", "VIR CLIENT", 50.0))]):
            self.silent(compute(docs).flags, "Location meublée")

    def test_a_furnished_let_told_on_the_page(self):
        """No invoice and no platform: the activity that the user chose is the only thing that says it."""
        paid = [bank(("2026-07-10", "VIR MME KONE SEMAINE DU 4", 420.0))]
        for activity in ("Location meublée", "Location saisonnière", "LMNP", "Gîte et chambres d'hôtes", "Location de courte durée", "Location Airbnb", "Hébergement touristique"):
            self.said(compute(paid, vl=False, activity=activity).flags, "Location meublée", "5NJ", "ne recopiez pas ces montants tels quels")
        for activity in ("Conciergerie Airbnb", "Photographe de locations saisonnières", "Location de meubles", "Ménage en gîtes"):
            self.silent(compute(paid, vl=False, activity=activity).flags, "Location meublée")

    def test_above_the_micro_ceiling(self):
        # 188 700 / 77 700 € for 2025, 203 100 / 83 600 € from 2026 (brochure IR 2026 p. 168, service-public F32353)
        for year, amount, activity, over in ((2026, 83599.0, BNC, False), (2026, 83601.0, BNC, True), (2025, 77701.0, BIC, True), (2026, 90000.0, SALES, False), (2026, 203101.0, SALES, True)):
            res = compute([inv("F-1", f"{year}-03-01", amount, "UNKNOWN")], year=year, activity=activity)
            self.assertEqual(any("plafond" in f for f in res.flags), over, (year, amount, activity))

    def test_a_refund_of_a_sale_cashed_the_year_before(self):
        # the URSSAF corrects the period of the sale (« Déterminer mon chiffre d'affaires »); no tax text settles it, so the amount stays
        docs = [inv("K-1", "2025-12-01", 2000.0, activity=NURSE), inv("K-2", "2026-02-10", 5000.0, activity=NURSE), inv("AV-1", "2026-03-01", 2000.0, activity=NURSE, credit=True),
                bank(("2025-12-10", "VIR AGENCE LUMEN K-1", 2000.0), ("2026-02-20", "VIR AGENCE LUMEN K-2", 5000.0), ("2026-03-05", "VIR AGENCE LUMEN AV-1", -2000.0))]
        res = compute(docs)
        self.assertEqual(res.boxes, {"5HQ": 3000.0})
        self.said(res.flags, "AV-1", "2 000,00 €", "avant 2026", "à vérifier")
        docs[0], docs[-1].bank.lines[0] = inv("K-1", "2026-01-05", 2000.0, activity=NURSE), BankLine("2026-01-10", "VIR AGENCE LUMEN K-1", 2000.0)
        self.silent(compute(docs).flags, "AV-1")
        partial = [inv("K-2", "2026-02-10", 5000.0, activity=NURSE), inv("AV-1", "2026-03-01", 150.0, activity=NURSE, credit=True, client="AGENCE LUMEN SARL")]
        self.silent(compute(partial).flags, "AV-1")
        partial += [inv("K-1", "2025-12-01", 2000.0, activity=NURSE), bank(("2025-12-10", "VIR AGENCE LUMEN K-1", 2000.0), ("2026-02-20", "VIR AGENCE LUMEN K-2", 5000.0), ("2026-03-05", "VIR AGENCE LUMEN AV-1", -150.0))]
        self.said(compute(partial).flags, "AV-1", "150,00 €", "avant 2026", "à vérifier")         # which of the two sales it refunds is not written


if __name__ == "__main__":
    unittest.main()
