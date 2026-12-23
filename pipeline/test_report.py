"""Seam: report.render(result, generated=...) -> HTML string. Expected values are literals from the break-ui fixtures."""
import re
import unittest
from pipeline import report


def rec(date, source, cat, amt, inferred=False):
    return {"date": date, "source": source, "category": cat, "amount_ht": amt, "inferred_date": inferred}


BASE = {"year": 2026, "versement_liberatoire": False, "boxes": {}, "receipts": [], "excluded": [], "flags": []}


def page(**over):
    d = dict(BASE); d.update(over)
    return report.render(d, generated="14/10/2026")


def box_small(html, code):
    return re.search(rf'<span class="code">{code}</span>.*?<small>(.*?)</small>', html, re.S).group(1)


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
            "URSSAF T1 : 2000.00 € déclarés vs 123456.78 € encaissés (BIC_SERVICES). Écart +121456.78 €, à vérifier avant de déclarer.",
            "Case 5HY : ne rien y inscrire (réservée aux revenus non soumis aux cotisations)."])
        first_warn = html.index('class="flag warn"')
        self.assertLess(html.index("121456.78"), html.index("Écart +1.00"))
        self.assertLess(first_warn, html.index('class="flag info"'))


class ActivityLine(unittest.TestCase):
    def test_where_the_activity_came_from_is_printed(self):
        self.assertIn("Activité : <strong>Consultante (BNC)</strong> (lue dans vos documents).", page(activity="Consultante (BNC)", activity_source="documents"))
        self.assertIn("Activité : <strong>Activité libérale (BNC)</strong> (votre réponse).", page(activity="Activité libérale (BNC)", activity_source="user"))
        self.assertIn("Activité : <strong>non précisée</strong>", page(activity="", activity_source="unknown"))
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


if __name__ == "__main__":
    unittest.main()
