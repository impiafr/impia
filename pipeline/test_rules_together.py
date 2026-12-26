"""Dossiers where two of the rules on refunds, labels, accounts, duplicates and offsets meet: one movement, one figure, one question.
Seam: rules.compute. Names, numbers and amounts are fictitious."""
import unittest
from pipeline.test_rules_accounts import B, EDF, F1, FEES, L, P1, PAID, TWICE, Accounts, b, bank, inv
from pipeline.test_rules_money import inv as money_inv

LIVRET = ("2026-05-22", "VIR AGENCE LUMEN LIVRET A IMPRIMER", 500.0)       # a client of the pile, and a word of savings
OUT = ("2026-05-21", "VIR VERS COMPTE PERSO", -500.0)


def note(amount):
    return money_inv("AV-1", "2026-04-01", L, amount, credit=True)


class Together(Accounts):
    def not_settled(self, credit):
        """The first file has movements of its own around the credit, the second one has none: one account or two."""
        return self.both_ways(1800.0 if "CLARA" in credit[1] else 2300.0, F1, bank(P1, ("2026-05-02", "CB PAPETERIE", -12.0), ("2026-05-12", "PRLV EDF", -70.0), credit, ("2026-05-28", "CB COURSES", -30.0)),
                              b(("2026-02-02", "VIR PME ATLAS", 800.0), ("2026-02-05", "CB CAFE", -3.0), credit))

    def test_a_client_of_the_pile_on_two_accounts_whatever_its_label_says(self):
        self.asked(self.both_ways(2000.0, F1, bank(P1, LIVRET, *FEES), b(LIVRET, EDF)), TWICE, "LIVRET A IMPRIMER")
        self.asked(self.not_settled(LIVRET), "compté une fois", "LIVRET A IMPRIMER", "deux comptes")

    def test_the_user_s_own_transfer_on_two_accounts_is_not_asked(self):
        self.no_question(self.not_settled(("2026-05-22", "VIR CLARA EXEMPLAIRE", 500.0)))

    def test_a_client_of_the_pile_is_not_a_transfer_between_accounts(self):
        res = self.both_ways(1500.0, F1, bank(P1, OUT, *FEES), b(LIVRET, EDF))
        self.asked(res, "LIVRET A IMPRIMER", "la même somme est sortie", "à vérifier")
        self.assertFalse([i for i in res.info if "entre vos comptes" in i], res.info)

    def test_one_question_about_a_credit_on_two_accounts_that_also_left_a_third_place(self):
        res = self.both_ways(2000.0, F1, bank(P1, PAID, OUT, *FEES), b(PAID, EDF))
        self.assertIn("500,00 € de trop", self.asked(res, B))

    def test_a_client_called_like_a_platform_gets_no_more_than_they_paid(self):
        def back(amount):
            return self.both_ways(960.0, inv("F-3", "2026-03-01", "Brasserie du Malt", 1000.0), bank(("2026-03-22", "VIR BRASSERIE DU MALT F-3", 960.0), ("2026-04-22", "VIR EMIS BRASSERIE DU MALT", -amount), *FEES))
        self.asked(back(950.0), "Argent envoyé", "950,00 €")
        self.assertFalse([f for f in back(970.0).flags if "Argent" in f])

    def test_a_credit_note_and_the_money_that_may_be_the_same(self):
        """Neither is deducted: the two sentences must not read as two drops."""
        for lines in ((P1, ("2026-04-02", "VIR EMIS AGENCE LUMEN", -100.0), ("2026-04-20", "VIR EMIS AGENCE LUMEN", -100.0)),
                      (("2026-03-22", "VIR STRIPE F-1", 985.0), ("2026-04-02", "PRLV STRIPE REFUND F-1", -200.0))):
            res = self.both_ways(1000.0, F1, note(200.0), bank(*lines, *FEES))
            self.asked(res, "Argent", "baisse de 200,00 €")
            self.asked(res, "AV-1", "non déduit", "une seule baisse")
        res = self.both_ways(1700.0, F1, inv("F-2", "2026-03-02", "Studio Pavot", 700.0), note(200.0),
                             bank(P1, ("2026-03-23", "VIR STUDIO PAVOT F-2", 700.0), ("2026-04-02", "VIR EMIS STUDIO PAVOT", -50.0), *FEES))
        self.assertNotIn("une seule baisse", self.asked(res, "AV-1", "non déduit"), "another client's money")

    def test_the_legal_forms_of_each_rule(self):
        """« Société » before a bank is not a client, « SCI Aubin » is not Mme Aubin, « SELARL » says who is not the user."""
        self.no_question(self.both_ways(1000.0, F1, bank(P1, ("2026-05-22", "VIR CLARA EXEMPLAIRE SOCIETE GENERALE", 500.0), *FEES)))
        paid = inv("F-1", "2026-03-05", "Mme Aubin", 300.0), ("2026-03-22", "VIR F-1", 300.0)
        self.assertFalse([f for f in self.both_ways(300.0, paid[0], bank(paid[1], ("2026-04-02", "VIR SCI AUBIN", -50.0), *FEES)).flags if "Argent" in f])
        self.asked(self.both_ways(1000.0, F1, bank(P1, ("2026-05-22", "VIR CLARA EXEMPLAIRE SELARL", 500.0), *FEES)), "porte votre nom", "500,00 €")

    def test_a_credit_note_given_back_in_two_transfers_or_less_a_fee(self):
        """The refunds that name the invoice were deducted: the credit note that cancels a part of it is not a second question."""
        credit = money_inv("AV-1", "2026-06-05", L, 200.0, credit=True, lines=[("Avoir sur F-1", 200.0)])
        for sums in ((100.0, 100.0), (195.0,), (200.0,)):
            res = self.both_ways(1000.0 - sum(sums), F1, credit, bank(P1, *[(f"2026-0{k}-09", "VIR SEPA AGENCE LUMEN REMBOURSEMENT F-1", -a) for k, a in enumerate(sums, 6)], *FEES))
            self.assertFalse([f for f in res.flags if "sans remboursement trouvé" in f], res.flags)
        self.asked(self.both_ways(950.0, F1, credit, bank(P1, ("2026-06-09", "VIR SEPA AGENCE LUMEN REMBOURSEMENT F-1", -50.0), *FEES)), "AV-1", "non déduit", "à vérifier")

    def test_the_order_of_the_files_changes_no_list(self):
        cheques = [inv(f"F-{k}", f"2026-{k:02d}-02", c, 300.0 + k) for k, c in enumerate((L, "Studio Pavot", "PME Atlas"), 1)]
        self.both_ways(906.0, *cheques, inv("F-9", "2026-04-02", "Startup Kiwi", 80.0), inv("F-10", "2026-05-02", L, 90.0), bank(*[(f"2026-{k:02d}-20", "REMISE CHEQUE 77", 300.0 + k) for k in (1, 2, 3)], *FEES))


if __name__ == "__main__":
    unittest.main()
