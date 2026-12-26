"""What the person does, once it is known only by a word: which box, which bodies pay for the work, which words name a sale.
Seam: rules.compute. All names are invented."""
import unittest
from pipeline.test_rules_calme import Calm, bank, inv
from pipeline.test_rules_defaut import Base, NAME, monthly, year
from pipeline.schema import BankLine, BankStatement, Document, Issuer
from pipeline import rules


def statement(*credits, activity=None, name=""):
    """A statement and nothing else; `activity`: what the user answered on the page."""
    return rules.compute([Document("releve.pdf", "bank_statement", Issuer(name, "", ""), bank=BankStatement(2026, [BankLine(*l) for l in sorted(credits)]))], 2026, vl=False, activity=activity)


class Trade(Base):
    """What the person does decides, also when it is only said once."""

    def test_a_liberal_trade_and_nothing_else(self):
        """No invoice says BNC or BIC: the trade does, and it stays a point to check, unless it only carries or cleans (test_rules_credits)."""
        for activity, box in (("Sophrologue", "5HQ"), ("Psychologue", "5HQ"), ("Traductrice", "5HQ"), ("Coiffeuse à domicile", "5KP"), ("Photographe", "5KP"), ("", "5KP")):
            res = statement(("2026-03-12", "VIR SEPA MME VERVEINE ALIX SEANCE", 60.0), activity=activity)
            self.assertEqual(res.boxes, {box: 60.0}, activity)
            self.assertTrue(any("Choisissez en haut de la page l'activité" in f for f in res.flags), res.flags)

    def test_a_present_sold_to_somebody_when_the_label_names_the_receiver(self):
        for label, counted in (("VIR INST RE 608 DE: M BASILIC NOUR VERS: CLARA EXEMPLAIRE MOTIF: COLLIER CADEAU NOEL REF: NOTPROVIDED", 300.0), ("VIR INST DE: M LUC EXEMPLAIRE VERS: CLARA EXEMPLAIRE MOTIF: CADEAU NOEL", 0.0)):
            self.total(statement(("2026-02-01", label, 300.0), activity="Vente de marchandises (BIC ventes)", name=NAME), counted)

    def test_a_sale_named_when_the_trade_is_not_known(self):
        for label in ("VIR SEPA MME VERVEINE ALIX GATEAU ANNIVERSAIRE LEA", "VIR COMITE DU LAVOIR INDEMNITE ATELIER", "VIR PME ATLAS FORMATION PAIE", "VIR PME ATLAS AUDIT REMUNERATION", "VIR PME ATLAS COMMISSION APPORT"):
            res = statement(("2026-06-15", label, 600.0), activity="Activité libérale (BNC)")
            self.total(res, 600.0)
        for label in ("VIR SEPA MME VERVEINE ALIX ANNIVERSAIRE LEA", "VIR FRANCE TRAVAIL INDEMNITE FORMATION", "VIR HYPER VALBRUNE INDEMNITE FIN DE MISSION", "VIR HYPER VALBRUNE INDEMNITE DE STAGE", "VIR MACIF INDEMNITE SINISTRE AUTO",
                      "VIR ATELIER VELO REMBOURSEMENT"):
            res = statement(("2026-06-15", label, 600.0), activity="Activité libérale (BNC)")
            self.total(res, 0.0)
            self.assertTrue(any(label in f for f in res.flags), res.flags)

    def test_a_shop_is_not_a_flatmate(self):
        self.total(year(("2026-07-02", "VIR SEPA LA CANTINE BLEUE COURSES EN LIGNE", 450.0)), 3450.0)
        for label in ("VIR SEPA M ACHARD SIMON COURSES", "VIR INST SIMON ACHARD COURSES", "VIR SEPA COURSES"):
            self.total(year(("2026-07-02", label, 45.0)), 3000.0)


    def test_a_party_for_a_dj_and_a_pane_for_a_glazier(self):
        """The label names what this trade sells; the same words stay private for another trade."""
        party, pane = "VIR M PAUL GARNIER SOIREE ANNIVERSAIRE", "VIR MME INES HAMEL SINISTRE VITRE CASSEE"
        for activity, label, more in (("DJ", party, 600.0), ("Vitrier", pane, 600.0), ("DJ", pane, 0.0), ("Vitrier", party, 0.0)):
            with self.subTest(activity=activity, label=label):
                self.total(year(("2026-06-15", label, 600.0), activity=activity, label="Prestation"), 3000.0 + more)

    def test_one_ordinary_word_of_an_invoice_is_not_the_trade(self):
        """A town, a first name or the house of a customer, on one line: the refunds of that town and the rent of that person stay private."""
        for activity, line, label, amount in (("Consultant RH", "Mission à Rennes", "VIR CAF RENNES 7654321", 187.2), ("Graphiste", "Affiche festival de Lyon", "VIR CPAM LYON 69123456", 23.5), ("Graphiste", "Portrait de Bastien", "VIR BASTIEN ROUX LOYER", 420.0),
                                              ("Graphiste", "Affiche maison de quartier", "VIR SEPA RECU /DE M BASTIEN ROUX /MOTIF LOYER MAISON", 420.0), ("Développeuse web", "Site de la mutuelle generale", "VIR MUTUELLE GENERALE PRESTATIONS", 43.5)):
            self.total(year(*monthly(label, amount), activity=activity, label=line), 3000.0)
        self.total(year(*monthly("VIR INST MME ROSE BASILIC MAISON", 420.0, range(7, 9)), activity="Gardiennage de maison", label="Garde", category="BIC_SERVICES"), 3840.0)      # the header says it


class Bodies(Calm):
    def test_the_subject_of_the_work_is_not_a_carer(self):
        """The refunds of a carrier, or of who writes about health, are their own: the word names the goods or the subject."""
        for activity, category in (("Transport de colis", "BIC_SERVICES"), ("Rédactrice santé", "BNC"), ("Maquettiste, édition médicale", "BNC")):
            bill, paid = self.pile(activity, category)
            res = self.compute(bill, bank(paid, *monthly("VIR CPAM DE L ISERE", 46.5)))
            self.assertEqual(sum(res.boxes.values()), 40.0, activity)
        for activity in ("Transport de personnes malades", "Vente de matériel médical", "Opticien", "Infirmière libérale", "Profession de santé"):
            bill, paid = self.pile(activity)
            self.assertEqual(sum(self.compute(bill, bank(paid, *monthly("VIR CPAM DE L ISERE", 460.5))).boxes.values()), 5566.0, activity)

    def pile(self, activity, category="BIC_SERVICES"):
        return inv("F-1", "2026-03-02", "Agence Lumen", ("Course du 2 mars" if category == "BIC_SERVICES" else "Prestation", 40.0, category), activity=activity), ("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 40.0)

    def test_the_health_insurance_pays_for_the_rides_of_patients(self):
        for activity in ("Taxi", "Transport sanitaire, ambulance"):
            bill, paid = self.pile(activity)
            res = self.compute(bill, bank(paid, *monthly("VIR CPAM RHONE 201872", 1450.0)))
            self.assertEqual(res.boxes, {"5KP": 17440.0}, activity)
            self.asked(res, "VIR CPAM RHONE 201872", "à confirmer")
        for activity, credit in (("Taxi", ("2026-04-12", "VIR CPAM RHONE 201872", 46.8)), ("Taxi", ("2026-04-12", "VIR CPAM INDEMNITES JOURNALIERES", 1450.0)), ("Graphisme", ("2026-04-12", "VIR CPAM RHONE 201872", 1450.0))):
            bill, paid = self.pile(activity)
            self.assertEqual(sum(self.compute(bill, bank(paid, credit)).boxes.values()), 40.0, (activity, credit))

    def test_a_body_written_with_dots_or_cut(self):
        bill, paid = self.pile("Graphisme et identité visuelle", "BNC")
        for label in ("VIR C.P.A.M. DU RHONE", "VIR MACIF MUTUELLE PRESTATION 0098", "VIR HARMONIE MUTUELLE PREST DU 02/03"):
            res = self.compute(bill, bank(paid, ("2026-04-12", label, 46.8)))
            self.assertEqual(res.boxes, {"5HQ": 40.0}, label)
            self.quiet(res)

    def test_a_body_that_names_the_work_is_a_client(self):
        bill, paid = self.pile("Rédaction web (BNC)", "BNC")
        for label, counted in (("VIR MUTUELLE DU PHARE PRESTATIONS REDACTION", 640.0), ("VIR CPAM RHONE REDACTION", 640.0), ("VIR CAF AIDE REDACTION", 40.0), ("VIR CPAM REMB REDACTION", 40.0)):
            self.assertEqual(sum(self.compute(bill, bank(paid, ("2026-04-12", label, 600.0))).boxes.values()), counted, label)

    def test_a_florist_sells_and_serves(self):
        self.quiet(self.compute(inv("F-1", "2026-03-02", "Agence Lumen", ("Bouquets", 300.0, "BIC_VENTES"), ("Atelier floral", 200.0, "BIC_SERVICES"), activity="Fleuriste"), bank(("2026-03-20", "VIR SEPA AGENCE LUMEN F-1", 500.0))))


if __name__ == "__main__":
    unittest.main()
