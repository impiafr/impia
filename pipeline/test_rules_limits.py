"""What each rule must leave alone: the case next to the one it was written for. Seam: rules.compute. All names are invented."""
import unittest
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer
from pipeline.test_rules_defaut import Base, FAMILIES, FIRMS, NAME, inv, monthly, year
from pipeline import rules

PERSON = ("2026-07-02", "VIR MME VERVEINE ALIX", 300.0)


def bill(number, date, client, amount, credit=False, label="Rédaction d'articles", activity="Rédaction web (BNC)"):
    return Document(f"{number}.pdf", "credit_note" if credit else "invoice", Issuer(NAME, activity, ""), invoice=Invoice(number, date, client, [InvoiceLine(label, amount, "BNC")], amount, 0.0, amount, credit))


def bank(*lines, file="releve.pdf"):
    return Document(file, "bank_statement", Issuer(NAME, "", ""), bank=BankStatement(2026, [BankLine(*l) for l in sorted(lines)]))


def bought(issuer, date, amount):
    return Document("achat.pdf", "expense", Issuer(issuer, "", ""), invoice=Invoice("88", date, NAME, [InvoiceLine("Achat", amount, "UNKNOWN")], amount, 0.0, amount, False))


class Limits(Base):
    def compute(self, *docs):
        return rules.compute(list(docs), 2026, vl=False)

    def test_the_lines_say_the_trade_when_no_header_does(self):
        self.total(year(PERSON, activity=""), 3000.0)
        self.total(year(PERSON, activity="", label="Cours de guitare"), 3300.0)

    def test_half_of_the_invoices_are_paid(self):
        """Two invoices paid out of six do not explain the year: the unknown person may have paid one of the others."""
        docs = [inv(k, f"2026-{k:02d}-05", FIRMS[k % 3], 500.0 + k, "Rédaction d'articles") for k in range(1, 7)]
        paid = [(f"2026-{k:02d}-15", f"VIR {FIRMS[k % 3].upper()} 2026-{k:02d}", 500.0 + k) for k in range(1, 7)]
        self.total(self.compute(*docs, bank(*paid[:2], PERSON)), 1303.0)
        self.total(self.compute(*docs, bank(*paid[:4], PERSON)), 2010.0)

    def test_the_house_is_a_name_when_it_comes_first(self):
        self.total(year(("2026-07-02", "VIR MAISON VERVEINE", 100.0)), 3100.0)
        self.total(year(("2026-07-02", "VIR M ACHARD SIMON MAISON", 100.0)), 3000.0)

    def test_a_bounced_debit_is_not_a_bounced_cheque(self):
        """The bank refused the telephone bill, not the cheque of the client."""
        cheque = ("2026-07-02", "REMISE CHEQUE 7780021", 480.0)
        self.total(year(cheque, ("2026-07-12", "PRLV TELECOM ALPHA REJETE", -480.0)), 3480.0)
        self.total(year(cheque, ("2026-07-12", "CHEQUE IMPAYE 7780021", -480.0)), 3000.0)

    def test_received_then_paid_for_something(self):
        """A client who also sold something for the price of the work: the bill is in the pile, nothing was given back."""
        moves = [("2026-07-02", "VIR SARL LES GLYCINES", 640.0), ("2026-08-02", "VIR SARL LES GLYCINES", 640.0), ("2026-08-20", "VIR SARL LES GLYCINES", -640.0)]
        self.total(year(*moves), 3640.0)
        self.total(year(*moves, more=[bought("SARL Les Glycines", "2026-08-15", 640.0)]), 4280.0)

    def test_received_this_year_and_given_back_the_next(self):
        self.total(year(("2026-12-20", "VIR SARL LES GLYCINES", 640.0), ("2027-01-10", "VIR SARL LES GLYCINES", -640.0)), 3640.0)

    def test_a_credit_of_another_year_is_not_asked(self):
        res = self.compute(bill("F-1", "2026-01-05", FIRMS[0], 500.0), bank(("2026-01-15", "VIR STUDIO PAVOT SARL F-1", 500.0), ("2025-12-20", "VIREMENT RECU", 300.0), ("2026-01-20", "PRLV EDF", -40.0)),
                           bank(("2025-12-19", "VIR VERS COMPTE PRO", -300.0), ("2026-01-08", "CB MARCHE", -20.0), ("2025-12-10", "CB MARCHE", -21.0), file="perso.pdf"))
        self.assertFalse([f for f in res.flags if "300,00" in f], res.flags)

    def test_a_gift_to_the_user_is_no_question_and_a_gift_of_a_company_is(self):
        self.assertFalse([f for f in year(("2026-07-02", "VIR MME LEA AUBIN JOYEUX ANNIVERSAIRE CLARA", 50.0)).flags if "ANNIVERSAIRE" in f])
        self.assertTrue([f for f in year(("2026-07-02", "VIR AUBIN SARL ANNIVERSAIRE CLARA", 50.0)).flags if "AUBIN" in f])

    def test_a_document_without_a_date_stops_nothing(self):
        self.total(year(PERSON, more=[bought("SARL Les Glycines", "", 640.0)]), 3000.0)
        undated = self.compute(bill("F-1", "2026-01-05", FIRMS[0], 500.0), bill("F-2", "", FIRMS[1], 500.0), bank(("2026-01-15", "VIR STUDIO PAVOT SARL F-1", 500.0)))
        self.total(undated, 500.0)

    def test_a_client_called_like_a_bank_word(self):
        """« CB CONSEIL » and « CARTE BLANCHE » are clients once an invoice names them: their transfer is no card payment."""
        for client in ("CB Conseil", "Carte Blanche"):
            res = self.compute(bill("F-1", "2026-01-05", client, 500.0), bank(("2026-01-15", client.upper(), 500.0), ("2026-06-15", client.upper(), 230.0)))
            self.total(res, 730.0)

    def test_one_figure_is_not_an_invoice_number(self):
        """The invoice « 7 » is not quoted by any 7 of a label."""
        docs = [bill("7", "2026-03-05", FIRMS[0], 500.0), bill("8", "2026-03-05", FIRMS[1], 500.0)]
        res = self.compute(*docs, bank(("2026-03-20", "VIR ZORGLUB SARL LOT 7", 500.0)))
        self.assertTrue(res.flags)

    def test_the_urssaf_gives_back_a_contribution(self):
        """A refund of contributions is no advance on the hours of a family."""
        res = self.compute(bill("F-1", "2026-01-05", "Mme Alix Verveine", 200.0, label="Ménage", activity="Services à la personne"), bank(("2026-01-15", "VIR MME ALIX VERVEINE", 100.0), ("2026-02-15", "VIR URSSAF REMBOURSEMENT TROP PERCU", 100.0)))
        self.total(res, 100.0)

    def test_a_discount_given_back_in_bnc(self):
        """In BNC a discount given back is not deducted: the question says so, for a transfer as for a credit note."""
        docs = [bill("F-1", "2026-01-05", FIRMS[0], 500.0)]
        res = self.compute(*docs, bank(("2026-01-15", "VIR STUDIO PAVOT SARL F-1", 500.0), ("2026-02-15", "VIR STUDIO PAVOT SARL REMBOURSEMENT RISTOURNE", -50.0)))
        self.assertTrue([f for f in res.flags if "ristourne accordée" in f], res.flags)

    def test_declared_without_the_petrol_of_a_company(self):
        """The Urssaf total is reached without it, and a company does not share the petrol: it is asked."""
        for text, asked in (("VIR AUBIN SARL ESSENCE", True), ("VIR LEA AUBIN ESSENCE", False)):
            with self.subTest(text):
                res = year(("2026-02-02", text, 40.0), urssaf=[("T1", 1500.0), ("T2", 1500.0)])
                self.total(res, 3000.0)
                self.assertEqual(any("ESSENCE" in f for f in res.flags), asked, res.flags)


if __name__ == "__main__":
    unittest.main()
