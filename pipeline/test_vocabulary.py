"""The word lists of vocabulary.py: well-formed entries, and a lookup that finds whole words, beginnings of words and groups of words.  python -m unittest pipeline.test_vocabulary"""
import re
import unittest

from pipeline import vocabulary as v

ENTRY = re.compile(r"[a-z0-9]+(?: [a-z0-9]+)*(?<=[a-z0-9]{4})\*|[a-z0-9]+(?: [a-z0-9]+)*")


def entries(text: str) -> list[str]:
    return [e.strip() for e in text.split(",") if e.strip()]


class Lists(unittest.TestCase):
    def test_entries_are_small_letters_without_accents_and_a_beginning_has_four_letters(self):
        lists = [x for *_, header, pays in v.TRADES for x in (header, pays)] + [x for pair in (*v.PRIVATE.values(), *v.BODIES.values()) for x in pair]
        wrong = [e for text in lists for e in entries(text) if not ENTRY.fullmatch(e)]
        self.assertEqual(wrong, [])

    def test_each_trade_says_how_it_is_printed_what_its_clients_write_and_its_category(self):
        for name, kind, header, pays in v.TRADES:
            with self.subTest(name):
                self.assertIn(kind, ("BIC_VENTES", "BIC_SERVICES", "BNC"))
                self.assertTrue(entries(header) and len(entries(pays)) > 5)


class Lookup(unittest.TestCase):
    words = v.Words("coupe, couleur*, je te dois, part du loy*")

    def test_a_whole_word_a_beginning_and_a_group(self):
        self.assertEqual(self.words.found("vir inst mme diallo coupe et couleurs"), ["coupe", "couleurs"])
        self.assertEqual(self.words.found("tiens je te dois 20 eur"), ["je te dois"])
        self.assertEqual(self.words.found("ma part du loyer de mai"), ["part du loyer"])

    def test_a_word_inside_another_or_a_group_cut_by_the_end_is_not_found(self):
        for text in ("vir decoupe laser", "je te", "part du", ""):
            self.assertEqual(self.words.found(text), [])
            self.assertNotIn(text, self.words)

    def test_which_list_holds_what_was_found(self):
        two = v.Words("coupe, couleur*", "coupe, je te dois")
        self.assertEqual((two.lists("coupe"), two.lists("couleurs"), two.lists("je te dois"), two.lists("rien")), ({0, 1}, {0}, {1}, set()))

    def test_the_trade_gives_the_words_of_its_clients(self):
        self.assertIn("coupe et couleur", v.of_trades(("coiffure a domicile",)))
        self.assertNotIn("coupe et couleur", v.of_trades(("conseil en organisation",)))
        self.assertEqual(v.of_trades(("activite inconnue de tous",)).found("coupe et couleur"), [])

    def test_nothing_that_a_user_wrote_stays_in_memory(self):
        v.of_trades(("coiffure a domicile, mme verveine alix",))
        self.assertEqual({name for name, it in vars(v).items() if hasattr(it, "cache_info")}, {"_headers", "_institutions", "of_category", "private"}, "they take names of lists of this file, or nothing")


if __name__ == "__main__":
    unittest.main()
