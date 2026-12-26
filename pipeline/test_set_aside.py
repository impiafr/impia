"""Seams: rules.compute(...).aside, the credits the rules do not count, and their list in report.render. Only what the rules decided."""
import unittest
from pipeline import report, rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer
from pipeline.test_report import page, seen


def bank(*lines, file="releve.pdf"):
    return Document(file, "bank_statement", issuer=Issuer("Clara EXEMPLAIRE", "Consultante (BNC)"), bank=BankStatement(2026, [BankLine(*l) for l in lines]))


def invoice(number, day, amount):
    return Document(f"facture_{number}.pdf", "invoice", issuer=Issuer("Clara EXEMPLAIRE", "Consultante (BNC)"),
                    invoice=Invoice(number=number, date=day, client="PME Atlas", total_ht=amount, lines=[InvoiceLine("Mission", amount, "BNC")]))


def compute(*docs):
    return rules.compute(list(docs), 2026, activity="Activité libérale (BNC)", vl=False)


def aside(res):
    return [(a["date"], a["label"], a["amount"], a["why"]) for a in res.aside]


class Rules(unittest.TestCase):
    def test_savings_refund_and_next_year(self):
        res = compute(invoice("K-4", "2026-11-03", 1000.0), invoice("K-5", "2026-12-20", 1200.0),
                      bank(("2026-06-15", "VIR DEPUIS MON LIVRET A", 500.0), ("2026-09-18", "REMBOURSEMENT CB BOUTIQUE EN LIGNE", 49.0),
                           ("2026-11-20", "VIR PME Atlas K-4", 1000.0), ("2027-01-12", "VIR PME Atlas K-5", 1200.0)))
        self.assertEqual(res.boxes, {"5HQ": 1000.0})
        self.assertCountEqual(aside(res), [
            ("2026-06-15", "VIR DEPUIS MON LIVRET A", 500.0, "virement de votre épargne ou d'un autre de vos comptes, d'après le libellé"),
            ("2026-09-18", "REMBOURSEMENT CB BOUTIQUE EN LIGNE", 49.0, "remboursement ou paiement annulé, d'après le libellé"),
            ("2027-01-12", "VIR PME Atlas K-5", 1200.0, "facture K-5 payée en 2027 : compte pour 2027")])

    def test_a_label_that_only_suggests_it_stays_to_check(self):
        res = compute(bank(("2026-03-01", "VIR CPAM 75 HONORAIRE", 80.0), ("2026-03-05", "VIR CLIENT", 900.0)))
        self.assertEqual([a["why"] for a in res.aside], ["argent personnel ou versé par un organisme, d'après le libellé : à vérifier"])
        self.assertTrue([f for f in res.flags if "1 crédit non compté" in f])

    def test_a_transfer_in_the_name_of_the_user(self):
        res = compute(invoice("K-4", "2026-11-03", 1000.0), bank(("2026-11-20", "VIR PME Atlas K-4", 1000.0), ("2026-04-01", "VIR SEPA CLARA EXEMPLAIRE", 300.0)))
        self.assertEqual(aside(res), [("2026-04-01", "VIR SEPA CLARA EXEMPLAIRE", 300.0, "virement à votre propre nom, considéré comme personnel : à confirmer")])

    def test_what_is_counted_or_is_not_a_credit_is_not_listed(self):
        res = compute(invoice("K-4", "2026-11-03", 1000.0), invoice("K-9", "2026-11-30", 70.0), bank(("2026-11-20", "VIR PME Atlas K-4", 1000.0), ("2026-05-01", "CB BOUTIQUE", -20.0)))
        self.assertEqual(res.aside, [])
        self.assertTrue([x for x in res.excluded if x.startswith("K-9")])      # not paid: no money was set aside

    def test_every_credit_set_aside_is_also_in_the_written_list(self):
        res = compute(bank(("2026-06-15", "VIR DEPUIS MON LIVRET A", 500.0), ("2026-03-05", "VIR CLIENT", 900.0)))
        self.assertIn("VIR DEPUIS MON LIVRET A", res.excluded[res.aside[0]["said"]])


class Page(unittest.TestCase):
    ITEM = {"date": "2026-06-15", "label": "VIR <b> LIVRET", "amount": 500.0, "why": "virement de votre épargne", "said": 0}

    def test_amount_date_and_reason_said_once(self):
        html = page(excluded=["Relevé du 15/06/2026 « VIR <b> LIVRET » 500,00 € : hors chiffre d'affaires", "K-9 (30/11/2026) : aucun encaissement trouvé"], aside=[self.ITEM])
        self.assertRegex(seen(html), r"Mis de côté \(1\) .*15/06/2026 VIR <b> LIVRET virement de votre épargne 500,00 €")
        self.assertIn("Non retenus (1)", html)
        self.assertNotIn("VIR <b>", html)
        self.assertEqual(html.count("LIVRET"), 1)

    def test_no_title_without_a_line_and_a_long_list_is_folded(self):
        self.assertNotIn("Mis de côté", page())
        html = page(excluded=["x"] * 30, aside=[{**self.ITEM, "said": i} for i in range(30)])
        self.assertIn("Voir les 22 autres", html)
        self.assertNotIn("Non retenus", html)


if __name__ == "__main__":
    unittest.main()
