"""Seam: report.render(result, generated=...) -> HTML string. Expected values are literals from the break-ui fixtures."""
import html as html_lib
import re
import unittest
from pathlib import Path
from pipeline import report, rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice


def rec(date, source, cat, amt, inferred=False):
    return {"date": date, "source": source, "category": cat, "amount_ht": amt, "inferred_date": inferred}


BASE = {"year": 2026, "versement_liberatoire": False, "boxes": {}, "receipts": [], "excluded": [], "flags": []}


def page(**over):
    d = dict(BASE); d.update(over)
    return report.render(d, generated="14/10/2026")


def box_small(html, code):
    return re.search(rf'<span class="code">{code}</span>.*?<small>(.*?)</small>', html, re.S).group(1)


def seen(html):
    """What the reader sees, whatever the markup: tags out, one space between words, amounts with ordinary spaces."""
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", html.split("</head>")[1])).split())


def cases(html):
    return seen(html).split("Points à vérifier")[0]


class BoxCounts(unittest.TestCase):
    def test_each_box_counts_only_its_own_receipts(self):
        html = page(boxes={"5KO": 300.0, "5HQ": 2000.0},
                    receipts=[rec("2026-03-28", "f1", "BIC_VENTES", 100.0), rec("2026-06-15", "f2", "BIC_VENTES", 200.0),
                              rec("2026-02-05", "k1", "BNC", 2000.0)])
        self.assertIn("2 mouvements", box_small(html, "5KO"))
        self.assertIn("1 mouvement ·", box_small(html, "5HQ"))

    def test_generated_date_comes_from_the_caller(self):
        html = page(boxes={"5KP": 1.0}, receipts=[rec("2026-01-01", "x", "BIC_SERVICES", 1.0)])
        self.assertIn("généré le 14/10/2026", html)
        self.assertNotIn("{date}", html)


class Dates(unittest.TestCase):
    def test_non_iso_date_is_shown_raw_and_marked(self):
        html = page(boxes={"5HQ": 1500.0}, receipts=[rec("05/02/2026", "facture K-2", "BNC", 1500.0)])
        self.assertIn("05/02/2026", html)
        self.assertNotIn("26//2/05/0", html)   # what the old blind slicing produced from "05/02/2026"
        self.assertIn("date non reconnue", html)


class MissingYear(unittest.TestCase):
    def test_missing_year_renders_instead_of_crashing(self):
        d = {"boxes": {}, "receipts": []}
        html = report.render(d, generated="14/10/2026")
        self.assertIn("année inconnue", html)


class Labels(unittest.TestCase):
    def test_unknown_category_and_unknown_box_get_human_labels(self):
        html = page(boxes={"5XX": 1284.0}, receipts=[rec("2026-07-01", "facture G26-02", "UNKNOWN", 0.3, True)])
        self.assertNotIn("UNKNOWN", html)
        self.assertIn("à classer", html)
        self.assertIn("Case non reconnue", html)
        self.assertIn("à vérifier", box_small(html, "5XX"))

    def test_versement_liberatoire_unknown_is_not_printed_as_non(self):
        html = page(versement_liberatoire=None)
        self.assertIn("Versement libératoire : <strong>non renseigné</strong>", html)
        html = page(versement_liberatoire=False)
        self.assertIn("Versement libératoire : <strong>non</strong>", html)

    def test_negative_box_is_never_offered_as_an_amount_to_type(self):
        html = page(boxes={"5KP": -72.0})
        cases = html.split("Cases à remplir")[1].split("Points à vérifier")[0]
        self.assertNotIn("−72,00", cases)
        self.assertIn("0,00 €", cases)
        self.assertIn("avoirs supérieurs aux encaissements", cases)


class EmptyAndExcluded(unittest.TestCase):
    def test_empty_year_shows_one_row_and_no_total(self):
        html = page(receipts=[], excluded=["V-104 : encaissée le 2027-01-12, hors 2026"])
        self.assertIn("Aucun encaissement retenu en 2026", html)
        self.assertNotIn("Total encaissé", html)

    def test_excluded_get_their_own_section_collapsed_after_five(self):
        excl = [f"Facture 2026-{i:03d} : aucun encaissement trouvé" for i in range(1, 31)]
        html = page(boxes={"5KP": 1.0}, receipts=[rec("2026-01-01", "x", "BIC_SERVICES", 1.0)], excluded=excl)
        self.assertIn("Non retenus (30)", html)
        self.assertIn("Voir les 25 autres", html)
        self.assertNotIn('class="excl"', html.split("Non retenus")[0], "excluded rows must not sit inside the receipts table")
        html_none = page(boxes={"5KP": 1.0}, receipts=[rec("2026-01-01", "x", "BIC_SERVICES", 1.0)], excluded=[])
        self.assertNotIn("Non retenus", html_none)


class FlagOrder(unittest.TestCase):
    def test_sort_key_is_the_ecart_not_the_biggest_number_in_the_sentence(self):
        html = page(boxes={"5KP": 1.0}, receipts=[rec("2026-01-01", "x", "BIC_SERVICES", 1.0)], flags=[
            "URSSAF T1 : 100000.00 € déclarés vs 100001.00 € encaissés (BIC_SERVICES). Écart +1.00 €, à vérifier avant de déclarer.",
            "URSSAF T2 : 0.00 € déclarés vs 5000.00 € encaissés (BIC_SERVICES). Écart +5000.00 €, à vérifier avant de déclarer."])
        self.assertLess(html.index("Écart +5000.00"), html.index("Écart +1.00"))

    def test_biggest_gap_comes_first_among_warnings(self):
        html = page(boxes={"5KP": 1.0}, receipts=[rec("2026-01-01", "x", "BIC_SERVICES", 1.0)], flags=[
            "URSSAF T2 : 0.00 € déclarés vs 1.00 € encaissés (BIC_VENTES). Écart +1.00 €, à vérifier avant de déclarer.",
            "URSSAF T1 : 2000.00 € déclarés vs 123456.78 € encaissés (BIC_SERVICES). Écart +121456.78 €, à vérifier avant de déclarer."],
            info=["Case 5HY : ne rien y inscrire (réservée aux revenus non soumis aux cotisations)."])
        first_warn = html.index('class="flag warn"')
        self.assertLess(html.index("121456.78"), html.index("Écart +1.00"))
        self.assertLess(first_warn, html.index('class="flag info"'))


    def test_the_gap_comes_first_then_how_to_correct_it(self):
        text = seen(page(flags=["En cas d'écart confirmé, la période se rectifie d'abord auprès de l'Urssaf : à vérifier avant de déclarer.",
                                "Lecture à vérifier : « scan.pdf ».", "Virement du 03/02/2026 « VIR X » (9 000,00 €) sans facture correspondante : compté, à confirmer.",
                                "URSSAF T4 : absent de vos documents, 8 000,00 € encaissés, non comparés.",
                                "URSSAF T3 : 2 000,00 € déclarés vs 3 000,00 € encaissés (BNC). Écart +1 000,00 €, à vérifier avant de déclarer."]))
        order = [text.index(w) for w in ("URSSAF T3", "En cas d'écart confirmé", "Lecture à vérifier", "Virement du", "URSSAF T4")]
        self.assertEqual(order, sorted(order))

    def test_every_wording_of_the_gap_is_recognised(self):
        for gap in ("URSSAF : 6 500,00 € déclarés en BNC vs 7 500,00 € encaissés. Écart +1 000,00 €.",
                    "URSSAF : écart sur 3 trimestres (T1, T2, T3) en BNC, total +300,00 €. Détail : T1 +100,00 €."):
            text = seen(page(flags=["Lecture à vérifier : « scan.pdf ».", gap]))
            self.assertLess(text.index("URSSAF :"), text.index("Lecture à vérifier"))


class WhatToType(unittest.TestCase):
    """The first thing the récapitulatif answers: which figure, in which box, where in the online return."""

    def typed(self, value):
        """What a click on the amount copies: the text of the selectable element."""
        return re.sub(r"<[^>]+>", "", re.search(r'<span class="type">(.*?)</span></span>', page(boxes={"5KP": value})).group(1))

    def test_the_figure_to_type_is_in_whole_euros_and_the_exact_amount_stays_visible(self):
        self.assertEqual(self.typed(107272.40), "107272")      # digits only: the online field takes neither space nor cents
        self.assertEqual(self.typed(640.5), "641")             # 0,50 counts for 1 (CGI art. 1657); round(640.5) gives 640
        self.assertEqual(self.typed(7500.0), "7500")
        self.assertIn("montant exact : 107 272,40 €", seen(page(boxes={"5KP": 107272.40})))

    # Form 2042-C-PRO n° 11222*28 (revenus 2025), pages 1, 3 and 6. Columns: declarant 1, declarant 2, dependant.
    # https://www.impots.gouv.fr/sites/default/files/formulaires/2042/2026/2042_5474.pdf
    FORM = {("5KO", "5LO", "5MO"): ("Revenus industriels et commerciaux professionnels", "ventes de marchandises et assimilées"),
            ("5KP", "5LP", "5MP"): ("Revenus industriels et commerciaux professionnels", "prestations de services et locations meublées"),
            ("5HQ", "5IQ", "5JQ"): ("Revenus non commerciaux professionnels", "revenus imposables"),
            ("5TA", "5UA", "5VA"): ("ayant opté pour le versement libératoire", "ventes de marchandises et assimilées"),
            ("5TB", "5UB", "5VB"): ("ayant opté pour le versement libératoire", "prestations de services et locations meublées"),
            ("5TE", "5UE", "5VE"): ("ayant opté pour le versement libératoire", "recettes brutes")}

    def test_each_box_says_where_it_is_whose_it_is_and_the_boxes_of_the_others(self):
        people = ("déclarant 1", "déclarant 2", "personne à charge")
        for codes, (rubric, line) in self.FORM.items():
            for i, code in enumerate(codes):
                with self.subTest(code):
                    text = cases(page(boxes={code: 1200.0}))
                    self.assertNotIn("Case non reconnue", text)
                    self.assertIn("étape 3", text)
                    self.assertIn(rubric, text)
                    self.assertIn(line, text)
                    self.assertIn(f"Case de la {people[i]}" if i == 2 else f"Case du {people[i]}", text)
                    for j in {0, 1, 2} - {i}:
                        self.assertIn(f"{people[j]} : {codes[j]}", text.replace("Déclarant", "déclarant"))

    def test_every_box_the_rules_can_give_is_described_here(self):
        docs = [Document(file="f.pdf", doc_type="invoice", invoice=Invoice(number="F-1", date="2026-02-01", client="Client", total_ht=100.0, lines=[]))]
        for activity in ("ventes", "prestations BIC", "BNC"):
            for vl in (False, True):
                for person in (1, 2, 3):
                    with self.subTest(activity=activity, vl=vl, person=person):
                        res = rules.compute(docs, 2026, activity=activity, vl=vl, person=person).to_dict()
                        self.assertEqual(len(res["boxes"]), 1)
                        self.assertNotIn("Case non reconnue", report.render(res))

    def test_the_other_fields_of_the_form_are_named(self):
        text = cases(page(boxes={"5KP": 1200.0, "5IQ": 800.0}))
        for field in ("Identification", "SIRET", "5DB", "5BF", "5YI", "5BO"):      # months and end of activity: 5KP is declarant 1, 5IQ declarant 2
            self.assertIn(field, text)
        self.assertNotIn("5DB", cases(page(boxes={"5TB": 1200.0})))               # that part of the form has no such box
        self.assertIn("SIRET", cases(page(boxes={"5TB": 1200.0})))

    def test_status_comes_before_the_first_amount(self):
        text = cases(page(boxes={"5KP": 1200.0}))
        for words in ("en développement", "n'est pas un conseil fiscal"):
            self.assertLess(text.index(words), text.index("1 200"))
        self.assertNotIn("supprimés", seen(page()))            # the text of a PDF may stay 30 days at the model's provider

    def test_the_income_of_2025_is_compared_the_income_of_2026_is_kept(self):
        past = report.render({**BASE, "year": 2025, "boxes": {"5KP": 1200.0}}, generated="23/12/2026")
        self.assertIn("Cases à comparer avec votre déclaration", past)
        self.assertNotIn("Cases à remplir", past)
        self.assertNotIn("à saisir", past)
        self.assertIn("devaient être déclarés au printemps 2026", past)
        self.assertIn("Réclamation", past)
        self.assertIn("31/12/2028", past)                      # 31 December of the second year after the tax notice
        future = report.render({**BASE, "boxes": {"5KP": 1200.0}}, generated="23/12/2026")
        self.assertIn("Cases à remplir", future)
        self.assertIn("ouvre au printemps 2027", future)
        self.assertIn("à revérifier sur celui de 2027", future)      # the 2027 form is not published yet
        self.assertNotIn("ouvre au printemps", report.render({**BASE, "boxes": {"5KP": 1200.0}}, generated="02/05/2027"))

    def test_no_amount_never_reads_as_nothing_to_declare(self):
        text = cases(page())
        self.assertNotIn("Aucun montant à déclarer", text)
        self.assertIn("Cela ne veut pas dire que vous n'avez rien à déclarer", text)
        self.assertIn("reste obligatoire", text)               # a nil turnover is declared too: service-public.fr F23267

    def test_an_amount_read_on_a_statement_is_not_called_free_of_vat(self):
        invoice = Document(file="f.pdf", doc_type="invoice", invoice=Invoice(number="F-1", date="2026-02-01", client="Client", total_ht=1000.0, vat_rate=20.0, total_ttc=1200.0, lines=[]))
        bank = Document(file="r.csv", doc_type="bank_statement", bank=BankStatement(year=2026, lines=[
            BankLine("2026-02-10", "VIR CLIENT F-1", 1200.0), BankLine("2026-03-10", "VIR AUTRE CLIENT", 12000.0)]))
        both = report.render(rules.compute([invoice, bank], 2026, activity="BNC", vl=False).to_dict())
        self.assertIn("hors TVA pour les lignes avec facture", box_small(both, "5HQ"))
        alone = report.render(rules.compute([bank], 2026, activity="BNC", vl=False).to_dict())
        self.assertNotIn("hors TVA", seen(alone))
        self.assertIn("TVA comprise si vous la facturez", box_small(alone, "5HQ"))
        self.assertIn("· hors TVA ·", box_small(report.render(rules.compute([invoice], 2026, activity="BNC", vl=False).to_dict()), "5HQ"))
        declared = box_small(page(boxes={"5HQ": 900.0}, receipts=[rec("2026-03-31", "URSSAF, 1er trimestre 2026 · montant déclaré", "BNC", 900.0)]), "5HQ")
        self.assertNotIn("TVA", declared)      # no invoice and no statement: nothing is known of the VAT


class WhatToCheck(unittest.TestCase):
    def test_the_list_decides_never_the_words(self):
        html = page(flags=["Une phrase inconnue."], info=["URSSAF : écart de 0,00 €, à vérifier par personne."])
        warn, info = html.split('class="flag info"')
        self.assertIn("Une phrase inconnue.", warn.split('class="flag warn"')[1])
        self.assertIn("à vérifier par personne", info)
        self.assertRegex(seen(html), "À vérifier Une phrase inconnue. Information URSSAF")      # told apart in black and white too

    def test_what_concerns_the_box_itself_comes_before_any_gap(self):
        text = seen(page(flags=["URSSAF T1 : 0,00 € déclarés vs 9 000,00 € encaissés (BNC). Écart +9 000,00 €, à vérifier avant de déclarer.",
                                "Option versement libératoire inconnue : supposée NON, à vérifier."]))
        self.assertLess(text.index("Option versement libératoire"), text.index("URSSAF T1"))

    def test_an_amount_is_never_cut_at_the_end_of_a_line(self):
        html = page(flags=["Écart +1 000,00 €, à vérifier."], info=["Total 12 345,67 €."], excluded=["Relevé du 05/02/2026 « VIR X » 2 400,00 € : personnel"])
        for amount in ("+1 000,00 €", "12 345,67 €", "2 400,00 €"):
            self.assertIn(amount.replace(" ", "\u00a0"), html)      # « +1 » at the end of a line, « 000,00 € » on the next: read as 1 €


class WhereItComesFrom(unittest.TestCase):
    def test_each_box_has_its_own_lines_and_its_own_total(self):
        html = page(boxes={"5KO": 300.0, "5HQ": 2000.0}, receipts=[rec("2026-03-28", "f1", "BIC_VENTES", 100.0), rec("2026-02-05", "k1", "BNC", 2000.0),
                                                                    rec("2026-06-15", "f2", "BIC_VENTES", 200.0)])
        self.assertRegex(seen(html).split("D'où viennent les montants")[1],
                         "Case 5HQ .*k1 .*Total case 5HQ 2 000,00 € Case 5KO .*f1 .*f2 .*Total case 5KO 300,00 € Total encaissé 2026 2 300,00 €")
        self.assertNotIn("Montant HT", html)                  # a line read on a statement alone may include VAT

    def test_receipts_without_a_box_are_shown_apart(self):
        proof = seen(page(receipts=[rec("2026-03-28", "avoir A-1", "BIC_SERVICES", -72.0)])).split("D'où viennent les montants")[1]
        self.assertIn("Sans case : prestations BIC", proof)
        self.assertIn("−72,00 €", proof)

    def test_dates_are_french_and_an_invoice_number_that_looks_like_one_is_left_alone(self):
        html = page(boxes={"5HQ": 2.0}, receipts=[rec("2026-04-05", "facture 2026-01-12 · virement 2026-04-05", "BNC", 1.0), rec("2026-05-05", "relevé 2026-05-05 « VIR 2026-01-13 »", "BNC", 1.0)],
                    documents=[{"file": "a.pdf", "kind": "Facture", "detail": "n° 2026-01-12 · 2026-01-20 · 2 000,00 € HT", "used": True, "notes": [], "confidence": 1.0}])
        text = seen(html)
        for expected in ("facture 2026-01-12 · virement 05/04/2026", "relevé 05/05/2026 « VIR 2026-01-13 »", "n° 2026-01-12 · 20/01/2026 · 2 000,00 € HT"):
            self.assertIn(expected, text)

    def test_files_that_were_not_read_are_not_counted_as_read(self):
        row = {"detail": "", "used": True, "notes": [], "confidence": 1.0}
        html = page(documents=[{**row, "file": "a.pdf", "kind": "Facture"}, {**row, "file": "photo.jpg", "kind": "Non lu", "used": False, "confidence": 0.0}])
        self.assertIn("Documents lus (1 sur 2)", html)
        self.assertIn("photo.jpg", html)


class ActivityLine(unittest.TestCase):
    def test_where_the_activity_came_from_is_printed(self):
        self.assertIn("Activité : <strong>Consultante (BNC)</strong> (lue dans vos documents).", page(activity="Consultante (BNC)", activity_source="documents"))
        self.assertIn("Activité : <strong>Activité libérale (BNC)</strong> (votre réponse).", page(activity="Activité libérale (BNC)", activity_source="user"))
        self.assertIn("Activité : <strong>non précisée</strong>", page(activity="", activity_source="unknown"))
        coach = seen(page(activity="Coach professionnel", activity_source="unknown"))      # read, but it does not say which box
        self.assertIn("Activité : Coach professionnel (lue dans vos documents, sans mention BIC ni BNC : case à vérifier).", coach)
        self.assertNotIn("Activité :", page())

    def test_activity_flags_are_amber(self):
        html = page(flags=["Vous avez indiqué « X » ; vos documents mentionnent « Y » (BNC). Les cases suivent votre réponse : vérifiez-la avant de déclarer.",
                           "Activité non précisée et non lisible dans vos documents : montants classés en prestations de services. Indiquez votre activité en haut de la page si ce n'est pas la bonne."])
        self.assertEqual(html.count('class="flag warn"'), 2)


class DocumentsRead(unittest.TestCase):
    def test_each_file_has_a_row_and_unused_ones_are_marked(self):
        docs = [{"file": "facture_K-1.pdf", "kind": "Facture", "detail": "n° K-1 · 2026-01-20 · 2 000,00 € HT", "used": True, "notes": [], "confidence": 0.9},
                {"file": "devis.pdf", "kind": "Non reconnu", "detail": "ni facture, ni relevé, ni récapitulatif URSSAF", "used": False, "notes": [], "confidence": 0.9},
                {"file": "scan.pdf", "kind": "Facture", "detail": "n° S-2 · 2026-03-01 · 150,00 € HT", "used": True,
                 "notes": ["Document lu par OCR (scan ou photo) : vérifiez chaque montant avec l'original."], "confidence": 0.4}]
        html = page(documents=docs)
        self.assertIn("Documents lus (3)", html)
        self.assertIn("facture_K-1.pdf", html)
        self.assertIn('<tr class="unused"><td class="src">devis.pdf</td>', html)
        self.assertIn("non pris en compte", html)
        self.assertIn("lecture incertaine — Document lu par OCR", html)
        self.assertNotIn("Documents lus", page())

    def test_what_was_confirmed_is_printed_next_to_the_file(self):
        html = page(documents=[{"file": "releve.pdf", "kind": "Relevé bancaire", "detail": "12 mouvements", "used": True, "notes": ["Rubrique non comptée : livret."],
                                "verified": ["Relevé lu par colonnes, sans IA.", "Solde recalculé."], "confidence": 1.0}])
        self.assertIn('Rubrique non comptée : livret.<small class="ok">Relevé lu par colonnes, sans IA. Solde recalculé.</small>', html)



PUBLIC = Path(__file__).resolve().parents[1] / "public"


class ThePage(unittest.TestCase):
    """What can be checked on the static page without a browser."""

    def setUp(self):
        self.html, self.js = ((PUBLIC / f).read_text(encoding="utf-8") for f in ("index.html", "app.js"))

    def test_no_answer_is_given_in_place_of_the_user(self):
        # « Non » was pressed when the page opened: it won over an URSSAF document that said the opposite, in silence
        self.assertEqual(re.findall(r'data-v="([^"]+)" aria-pressed="true"', self.html), ["auto", "1", "2026", "?"])
        self.assertNotRegex(self.js, r"vl(:|=|',)\s*'non'")

    def test_the_page_promises_the_limit_it_applies(self):
        self.assertIn("MAX=40,", self.js)
        self.assertEqual(set(re.findall(r"(\d+) fichiers", self.html)), {"40"})

    def test_what_is_said_of_the_documents_is_also_true_of_mistral(self):
        for promise in ("nulle part", "Rien d'autre", "puis supprimés", "puis oubliés", "est lu, puis oublié"):
            self.assertNotIn(promise, self.html)
        self.assertEqual(self.html.count("30 jours"), 2)      # at the top, before the first file, and in the detail


if __name__ == "__main__":
    unittest.main()
