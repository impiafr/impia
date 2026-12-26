"""Whole invented years (testset/years.py) through the rules: the right boxes, the right questions and no other, whatever the order or the
cutting of the files. The seeds are the first ones, not chosen. Many more years by hand: python testset/years.py 50
Seam: rules.compute. Names, numbers and amounts are fictitious."""
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "testset"))
import years  # noqa: E402


class WholeYears(unittest.TestCase):
    def right(self, seeds, thorough):
        for trade in years.TRADES:
            for seed in seeds:
                with self.subTest(year=f"{trade}-{seed}"):
                    found = years.problems(years.Year(trade, seed), thorough)
                    self.assertFalse(found, "\n".join([f"python testset/years.py {trade}-{seed}", *found]))

    def test_the_boxes_and_the_questions_of_each_trade(self):
        self.right(range(1, 7), thorough=False)

    def test_the_same_papers_given_in_another_way_and_the_declarations(self):
        self.right([0], thorough=True)


class TheJudge(unittest.TestCase):
    """What the tests above would miss if the judge were blind."""

    def said(self, change):
        """What problems() says of a year whose result is spoiled by `change`."""
        compute = years.rules.compute

        def spoiled(*args, **kw):
            res = deepcopy(compute(*args, **kw))
            change(res)
            return res
        with mock.patch.object(years.rules, "compute", spoiled):
            return "\n".join(years.problems(years.Year("driver", 0), thorough=False))

    def test_an_engine_without_a_mistake_is_right(self):
        self.assertEqual(self.said(lambda res: None), "")

    def test_a_wrong_box_a_lost_question_a_useless_one_and_forgotten_money_are_all_seen(self):
        self.assertIn("should be", self.said(lambda res: res.boxes.update({"5KP": res.boxes["5KP"] - 10})))
        self.assertIn("never asked", self.said(lambda res: res.flags.clear()))
        self.assertIn("asked for nothing", self.said(lambda res: res.flags.append("Loyer du 03/05/2026 : à vérifier.")))
        self.assertIn("never mentions", self.said(lambda res: res.aside.clear()))


if __name__ == "__main__":
    unittest.main()
