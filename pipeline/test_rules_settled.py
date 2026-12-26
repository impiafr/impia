"""An invoice against the money that settles it, whatever the wording: what an agency kept, two halves, one cheque for two invoices, an outlay; then the box of a credit without an invoice.
Seam: rules.compute. The boxes were worked out on paper first. Names, numbers and amounts are fictitious."""
import itertools
import unittest
from pipeline import rules
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer

ME = Issuer("Clara EXEMPLAIRE", "Consultante (BNC)", "")
NOBODY = Issuer("Clara EXEMPLAIRE", "", "")
EVERY_DOSSIER = ("Case 5HY", "Aucun document URSSAF", "Versement libératoire")      # said whatever the money looks like
FEES = [("2026-01-02", "FRAIS TENUE DE COMPTE", -3.0), ("2026-12-28", "FRAIS TENUE DE COMPTE", -3.0)]      # a statement of the whole year


def inv(number, date, client, *amounts, cat="BNC", label="Mission", vat=0.0, iss=ME, credit=False):
    """`amounts`: a number, or (label, amount) and (label, amount, category) for each line."""
    lines = [InvoiceLine(label, a, cat) if not isinstance(a, tuple) else InvoiceLine(a[0], a[1], a[2] if len(a) > 2 else cat) for a in amounts]
    ht = sum(l.amount_ht for l in lines)
    return Document(f"{number}.pdf", "credit_note" if credit else "invoice", iss, invoice=Invoice(number, date, client, lines, ht, vat, round(ht * (1 + vat / 100), 2), credit))


def bill(number, date, issuer, label, ht, vat=0.0):
    return Document(f"{number}.pdf", "expense", Issuer(issuer, "", ""), invoice=Invoice(number, date, "Clara EXEMPLAIRE", [InvoiceLine(label, ht, "UNKNOWN")], ht, vat, round(ht * (1 + vat / 100), 2)))


def bank(*lines):
    return Document("releve.pdf", "bank_statement", Issuer(), bank=BankStatement(2026, [BankLine(*l) for l in (*lines, *FEES)]))


class Case(unittest.TestCase):
    def boxes(self, want, *docs, activity="Consultante (BNC)"):
        """The same boxes and the same sentences whatever the order of the files."""
        said = []
        for order in (docs, docs[::-1], (*docs[1:], docs[0])):
            res = rules.compute(list(order), 2026, activity=activity, vl=False)
            self.assertEqual({k: round(v, 2) for k, v in res.boxes.items()}, want, res.flags + res.info + res.excluded)
            said.append((sorted(res.flags), sorted(res.info)))
        self.assertTrue(all(s == said[0] for s in said), said)
        return res

    def asked(self, res, *words):
        hits = [f for f in res.flags if all(w in f for w in words)]
        self.assertEqual(len(hits), 1, f"{words} in {res.flags}")
        return hits[0]

    def told(self, res, *words):
        hits = [f for f in res.info if all(w in f for w in words)]
        self.assertEqual(len(hits), 1, f"{words} in {res.info}")
        return hits[0]

    def quiet(self, res):
        self.assertEqual([f for f in res.flags if not f.startswith(EVERY_DOSSIER)], [])


class WhatAnAgencyKept(Case):
    """Who cashes for the user pays the sum less their share, and bills this share: the invoice is settled in full."""
    PAID = [("RICOCHET TALENTS SARL", "VIR SEPA RECU /DE RICOCHET TALENTS SARL /MOTIF REVERSEMENT F-1 NET COMMISSION", "Commission d'agence 20 %"),
            ("Alma SAS", "VIR ALMA SAS ALMA PAYOUT F-1", "Paiement en 3 fois : commission marchand"),
            ("Crédit Relais", "VIR INST CREDIT RELAIS VERSEMENT F-1", "Frais de service, paiement en 4 fois"),
            ("Office de tourisme du Vexin", "VIR OFFICE DE TOURISME DU VEXIN FACT F-1", "Part de l'office, visites guidées"),
            ("Affacturage Lys", "AFFACTURAGE LYS CESSION F-1", "Commission d'affacturage")]

    def test_the_payer_bills_the_exact_difference(self):
        for issuer, label, what in self.PAID:
            with self.subTest(label):
                res = self.boxes({"5HQ": 1500.0}, inv("F-1", "2026-03-01", "Graines Bourrache", 1500.0), bill("C-77", "2026-03-18", issuer, what, 300.0), bank(("2026-03-20", label, 1200.0)))
                self.told(res, issuer, "300,00 €", "F-1")
                self.quiet(res)

    def test_the_number_is_only_in_the_bill_or_nowhere(self):
        for (issuer, label, _), what in itertools.product(self.PAID, ("Commission sur facture F-1 encaissée pour votre compte (1 500,00 EUR)", "Commission de mars")):
            with self.subTest(label, what=what):
                res = self.boxes({"5HQ": 1500.0}, inv("F-1", "2026-03-01", "Graines Bourrache", 1500.0), bill("C-77", "2026-03-18", issuer, what, 300.0), bank(("2026-03-20", label.replace(" F-1", " MARS"), 1200.0)))
                self.told(res, issuer, "300,00 €", "F-1")
                self.quiet(res)

    def test_a_deposit_from_the_client_first_or_vat(self):
        self.quiet(self.boxes({"5HQ": 1500.0}, inv("F-1", "2026-03-01", "Graines Bourrache", 1500.0), bill("C-77", "2026-04-18", "Ricochet Talents", "Commission d'agence", 300.0),
                              bank(("2026-03-05", "VIR GRAINES BOURRACHE ACOMPTE F-1", 400.0), ("2026-04-20", "VIR RICOCHET TALENTS SOLDE F-1", 800.0))))
        self.quiet(self.boxes({"5HQ": 1500.0}, inv("F-1", "2026-03-01", "Graines Bourrache", 1500.0, vat=20.0), bill("C-77", "2026-04-18", "Ricochet Talents", "Commission d'agence", 300.0, vat=20.0),
                              bank(("2026-04-20", "VIR RICOCHET TALENTS F-1", 1440.0))))

    def test_what_is_not_kept_back(self):
        """Another supplier, a bill paid apart, a difference that is not theirs to the cent: what came in counts, and the rest is asked."""
        paid, f1 = ("2026-03-20", "VIR RICOCHET TALENTS F-1", 1200.0), inv("F-1", "2026-03-01", "Graines Bourrache", 1500.0)
        for other, lines in ((bill("C-77", "2026-03-18", "Bureaux du Lac", "Loyer de mars", 300.0), [paid]), (bill("C-77", "2026-03-18", "Ricochet Talents", "Commission d'agence", 290.0), [paid]),
                             (bill("C-77", "2026-03-18", "Ricochet Talents", "Commission d'agence", 300.0), [paid, ("2026-03-25", "PRLV RICOCHET TALENTS C-77", -300.0)]),
                             (bill("C-77", "2027-06-18", "Ricochet Talents", "Commission d'agence", 300.0), [paid])):
            with self.subTest(other.issuer.name, lines=len(lines)):
                self.asked(self.boxes({"5HQ": 1200.0}, f1, other, bank(*lines)), "F-1", "1 500,00 €", "1 200,00 €", "à vérifier")
        res = self.boxes({"5HQ": 1200.0}, f1, bill("C-77", "2026-03-18", "Ricochet Talents", "Location du bureau", 300.0), bank(("2026-03-20", "VIR RICOCHET TALENTS MARS", 1200.0)))
        self.asked(res, "sans encaissement trouvé", "F-1", "à vérifier")          # neither the label nor the bill says which invoice


    def test_a_payout_without_an_invoice_when_the_bill_gives_what_was_sold(self):
        """What was sold and what was kept are written, what was paid is on the account: to the cent, in one payout or several."""
        for issuer, label, what in (("Lydia Solutions", "VIR LYDIA SOLUTIONS LYDIA PRO VERSEMENT", "Relevé Lydia Pro, versement d'avril : encaissé 230,00 EUR, frais 3,45 EUR"), ("PayPal (Zettle)", "VIR ZETTLE BY PAYPAL", "Frais de carte avril, ventes 230,00 EUR"),
                                    ("Dépôt Vintage", "VIR SARL DEPOT VINTAGE VENTES", "Commission 1,5 % sur ventes du mois : 230,00 €")):
            for parts in ((226.55,), (120.0, 106.55)):
                with self.subTest(issuer, parts=parts):
                    res = self.boxes({"5HQ": 1230.0}, inv("F-1", "2026-03-01", "Studio Pavot", 1000.0), bill("R-4", "2026-04-30", issuer, what, 3.45),
                                     bank(("2026-03-20", "VIR STUDIO PAVOT F-1", 1000.0), *[(f"2026-04-{20 + k}", label, a) for k, a in enumerate(parts)]))
                    self.told(res, "230,00 €", "3,45 €")
        res = self.boxes({"5HQ": 1226.0}, inv("F-1", "2026-03-01", "Studio Pavot", 1000.0), bill("R-4", "2026-04-30", "Dépôt Vintage", "Portant et cintres, 230,00 €", 3.45),
                         bank(("2026-03-20", "VIR STUDIO PAVOT F-1", 1000.0), ("2026-04-20", "VIR SARL DEPOT VINTAGE VENTES", 226.0)))
        self.assertFalse([i for i in res.info if "gardés" in i], "another sum, and no share")


class PaidInParts(Case):
    """The credits of one client that add up to their open invoice, to the cent, pay it, however the bank cut the name and whatever the motive says."""
    CLIENTS = [("M. Da Silva Nogueira Paulo", "VIR M DA SILVA NOGUEIRA P"), ("Camille Rousselin et Hugo Prat", "VIR MLLE ROUSSELIN CAMILLE"), ("Agence Val de Brenne Gestion (copropriété Les Acacias)", "VIR SEPA AG VAL DE BRENNE GESTIO"),
               ("Mme Sylvie Le Goff-Marchand", "VIR INST LE GOFF MARCHAND S"), ("SARL Ferronnerie du Vexin", "VIR FERRONNERIE DU VEX")]

    def test_two_halves_or_six_instalments_whatever_the_motive(self):
        ways = (("MOITIE DES TRAVAUX", "FIN DE CHANTIER"), ("ACOMPTE", "SOLDE MARIAGE 23 MAI"), tuple(f"TABLE {k}/6" for k in range(1, 7)), ("", "", ""))
        for (client, label), motives in itertools.product(self.CLIENTS, ways):
            with self.subTest(label, motives=motives):
                res = self.boxes({"5HQ": 2400.0}, inv("F-1", "2026-02-01", client, 2400.0), bank(*[(f"2026-0{k}-05", f"{label} {m}".strip(), 2400.0 / len(motives)) for k, m in enumerate(motives, 3)]))
                self.told(res, "payée en plusieurs fois", "F-1")
                self.quiet(res)

    def test_each_of_a_couple_pays_a_part(self):
        for client in ("Camille Jégo et Rémi Tanguy", "Mme Camille Jégo & M. Rémi Tanguy", "Mlle Jégo Camille / M. Tanguy Rémi"):
            with self.subTest(client):
                self.quiet(self.boxes({"5HQ": 608.0}, inv("F-1", "2026-04-22", client, 608.0), bank(("2026-04-24", "VIR MLE JEGO CAMILLE ACOMPTE FLEURS", 200.0), ("2026-06-15", "VIR INST M TANGUY REMI SOLDE FLEURS", 408.0))))

    def test_the_rest_of_a_deposit_that_named_the_invoice(self):
        for client, label in self.CLIENTS:
            with self.subTest(label):
                self.quiet(self.boxes({"5HQ": 700.0}, inv("F-1", "2026-02-01", client, 700.0), bank(("2026-02-05", f"{label} ACOMPTE F-1", 210.0), ("2026-05-18", f"{label} SOLDE", 300.0), ("2026-06-18", f"{label}", 190.0))))

    def test_one_transfer_for_several_invoices_of_a_name_cut_short(self):
        for client, label in self.CLIENTS:
            with self.subTest(label):
                res = self.boxes({"5HQ": 870.0}, *[inv(f"F-{k}", f"2026-0{k}-28", client, 290.0) for k in (1, 2, 3)], bank(("2026-04-17", f"{label} FACTURES", 870.0)))
                self.told(res, "règle 3 factures", "F-1", "F-2", "F-3")
                self.quiet(res)

    def test_the_boxes_of_the_lines_follow(self):
        self.boxes({"5KP": 1400.0, "5KO": 764.0}, inv("F-1", "2026-10-19", "M. Da Silva Nogueira Paulo", ("Enduit décoratif et peinture", 1400.0, "BIC_SERVICES"), ("Enduit à la chaux", 764.0, "BIC_VENTES"), iss=NOBODY),
                   bank(("2026-10-29", "VIR M DA SILVA NOGUEIRA P MOITIE", 1082.0), ("2026-11-27", "VIR M DA SILVA NOGUEIRA P FIN", 1082.0)), activity=BOTH)

    def test_who_quoted_the_invoice_once_pays_the_rest(self):
        """Nadia pays for Lea: the instalment that quotes the number says who pays, and the two others are hers."""
        for motives in (("", "2/3 F-1", ""), ("1/3 F-1", "", "ECHEANCE 3"), ("ACOMPTE", "SUITE", "FACTURE F-1 SOLDE")):
            for payer in ("VIR RECU NADIA ROYER", "Virement de Remy Vasseur -", "VIR SEPA RECU /DE HOLDING BRUME /MOTIF"):
                with self.subTest(payer, motives=motives):
                    self.quiet(self.boxes({"5HQ": 1000.0}, inv("F-1", "2026-05-19", "Mme Lea Royer", 1000.0), bank(*[(f"2026-0{k}-22", f"{payer} {m}".strip(" -"), a) for k, (m, a) in enumerate(zip(motives, (333.33, 333.33, 333.34)), 5)])))

    def test_two_clients_who_share_a_first_name(self):
        """The deposit of Remy and Marc Morvan, and the balance of Marc Ferrand: each pays a part of their own invoice."""
        res = self.boxes({"5HQ": 2130.0}, inv("F-11", "2026-07-18", "Mme Marc Ferrand", 2400.0), inv("F-2", "2026-08-15", "Remy et Marc Morvan", 1500.0),
                         bank(("2026-08-19", "VIR REMY ET MARC MORVAN ACOMPTE MARIAGE", 450.0), ("2026-09-16", "VIR MME MARC FERRAND SOLDE MARIAGE", 1680.0)))
        self.asked(res, "encaissées en partie", "F-11", "F-2")
        self.assertFalse([f for f in res.flags if "sans facture" in f or "sans encaissement" in f], res.flags)

    def test_an_invoice_of_nothing_and_a_name_that_says_nothing(self):
        """A free first session, an invoice without a client: nothing to settle, and nothing breaks."""
        for client in ("Mme Lea Royer", "", "H&M", "42"):
            with self.subTest(client):
                self.boxes({"5HQ": 500.0}, inv("F-0", "2026-02-19", client, 0.0), inv("F-1", "2026-05-19", client, 500.0), bank(("2026-06-02", f"VIR {client or 'INCONNU'} F-1", 500.0)))
                self.boxes({"5HQ": 300.0}, inv("F-0", "2026-02-19", client, 0.4), inv("F-1", "2026-05-19", client, 500.0), bank(("2026-06-02", f"VIR RECU {client or 'INCONNU'}", 150.0), ("2026-07-02", f"VIR RECU {client or 'INCONNU'}", 150.0)))

    def test_what_does_not_pay_it(self):
        """Another person of the same last name, a sum that is not the invoice, a deposit given back, two invoices that these credits would pay as well in two boxes."""
        f1 = inv("F-1", "2026-02-01", "M. Paulo Da Silva", 600.0)
        for lines in ([("2026-03-05", "VIR MME DA SILVA MARIE", 300.0), ("2026-04-05", "VIR MME DA SILVA MARIE", 300.0)], [("2026-03-05", "VIR M SILVESTRE PAUL", 300.0), ("2026-04-05", "VIR M SILVESTRE PAUL", 300.0)]):
            with self.subTest(lines):
                self.asked(self.boxes({"5HQ": 600.0}, f1, bank(*lines)), "sans encaissement trouvé", "F-1")
        self.asked(self.boxes({"5HQ": 300.0}, f1, bank(("2026-03-05", "VIR M DA SILVA P", 300.0), ("2026-04-08", "VIR M DA SILVA P CAUTION", 300.0), ("2026-04-28", "VIR EMIS M DA SILVA P RESTITUTION CAUTION", -300.0))), "300,00 €")
        two = inv("F-1", "2026-02-01", "M. Paulo Da Silva", ("Vase", 600.0, "BIC_VENTES")), inv("F-2", "2026-02-02", "M. Paulo Da Silva", ("Cours", 600.0, "BIC_SERVICES"))
        res = rules.compute([*two, bank(("2026-03-05", "VIR M DA SILVA P", 250.0), ("2026-04-05", "VIR M DA SILVA P", 350.0))], 2026, activity=BOTH, vl=False)
        self.assertEqual(sum(res.boxes.values()), 600.0)
        self.assertTrue([f for f in res.flags if "F-1" in f or "F-2" in f], res.flags)


class ThePackageBoughtTwice(Case):
    def test_the_two_halves_of_the_first_and_the_whole_of_the_second(self):
        """The payment of September is the invoice of September: the two halves of spring paid the one of March."""
        for client, label in (("Mme Zanotti Lucia", "VIR SEPA ZANOTTI LUCIA"), ("École de yoga Prana des Lacs", "VIR ECOLE YOGA PRANA DES LACS")):
            for halves in ((120.0, 120.0), (100.0, 140.0), (80.0, 80.0, 80.0)):
                with self.subTest(client, halves=halves):
                    res = self.boxes({"5HQ": 480.0}, inv("N7", "2026-03-27", client, 240.0, label="Forfait 4 séances"), inv("N18", "2026-09-24", client, 240.0, label="Forfait 4 séances"),
                                     bank(*[(f"2026-0{k}-30", f"{label} FORFAIT {k - 2}", a) for k, a in enumerate(halves, 3)], ("2026-09-28", f"{label} FORFAIT NATUROPATHIE", 240.0)))
                    self.told(res, "payée en plusieurs fois", "N7")
                    self.quiet(res)

    def test_only_one_was_paid(self):
        """Halves that make another sum, or nothing else in the account: the second one is still said unpaid."""
        two = [inv(n, day, "Mme Zanotti Lucia", 240.0) for n, day in (("N7", "2026-03-27"), ("N18", "2026-09-24"))]
        self.asked(self.boxes({"5HQ": 240.0}, *two, bank(("2026-09-28", "VIR SEPA ZANOTTI LUCIA", 240.0))), "sans encaissement trouvé")
        self.asked(self.boxes({"5HQ": 470.0}, *two, bank(("2026-03-30", "VIR SEPA ZANOTTI LUCIA", 110.0), ("2026-04-30", "VIR SEPA ZANOTTI LUCIA", 120.0), ("2026-09-28", "VIR SEPA ZANOTTI LUCIA", 240.0))), "sans encaissement trouvé")


class EveryMonthForEverybody(Case):
    def test_who_the_monthly_invoice_is_made_out_to(self):
        """One invoice a month for all those who paid by card: the payouts of the terminal settle them together."""
        sold = [455.0, 520.0, 650.0, 390.0, 715.0, 975.0]
        for client in ("Patients, règlements par carte", "Patientes du cabinet", "Mes patients, juin", "Les patients (CB)", "Clients du cabinet"):
            with self.subTest(client):
                res = self.boxes({"5HQ": sum(sold)}, *[inv(f"N{m}", f"2026-0{m}-28", client, a, label="Consultations") for m, a in enumerate(sold, 1)],
                                 bank(*[(f"2026-0{m}-{day}", "VIR SEPA SUMUP PAYMENTS SUMUP PID41", round(a / 2 * 0.9825 + 1e-9, 2)) for m, a in enumerate(sold, 1) for day in (13, 27)]))
                self.assertFalse([f for f in res.flags if "sans encaissement" in f or "sans facture" in f], res.flags)


class OneChequeForTwoInvoices(Case):
    def test_the_sum_of_two_invoices_of_one_client(self):
        some = lambda number, day, client, *lines: inv(number, day, client, *lines, iss=NOBODY)
        two = some("S-8", "2026-05-12", "M. Christophe Vallet", ("Pose", 380.0, "BIC_SERVICES"), ("Kit blindage", 460.0, "BIC_VENTES")), some("S-9", "2026-05-20", "M. Christophe Vallet", ("Cylindre", 45.0, "BIC_VENTES"))
        for label in ("REMISE CHEQUE 0004438", "REM CHQ 0004438", "REMISE DE CHEQUES N 0004438 (1 CHQ)", "VERSEMENT CHEQUE 0004438"):
            for others in ((), (some("S-7", "2026-05-02", "Mme Odile Perrin", ("Pose", 300.0, "BIC_SERVICES")), some("S-6", "2026-05-03", "Mme Anne Roux", ("Pose", 130.0, "BIC_SERVICES")))):
                with self.subTest(label, others=len(others)):
                    res = self.boxes({"5KP": 380.0, "5KO": 505.0}, *two, *others, bank(("2026-05-27", label, 885.0)), activity=BOTH)
                    self.told(res, label, "règle 2 factures", "S-8", "S-9")
                    self.assertFalse([f for f in res.flags if "S-8" in f or "S-9" in f or "0004438" in f], res.flags)

    def test_two_clients_who_do_it_as_well_or_none(self):
        one = lambda n, client, a: inv(n, "2026-05-12", client, a)
        res = self.boxes({"5HQ": 885.0}, one("S-8", "M. Christophe Vallet", 840.0), one("S-9", "M. Christophe Vallet", 45.0), one("S-6", "Mme Anne Roux", 800.0), one("S-7", "Mme Anne Roux", 85.0), bank(("2026-05-27", "REMISE CHEQUE 0004438", 885.0)))
        self.asked(res, "REMISE CHEQUE 0004438", "confirmer")
        res = self.boxes({"5HQ": 885.0}, one("S-8", "M. Christophe Vallet", 840.0), one("S-9", "Mme Anne Roux", 45.0), bank(("2026-05-27", "REMISE CHEQUE 0004438", 885.0)))
        self.asked(res, "REMISE CHEQUE 0004438", "à confirmer")          # one cheque has one payer


class ANumberWithASpace(Case):
    def test_the_dash_left_out(self):
        for number, said in (("26-015", "FACT 26 015"), ("BT-110", "BT 110"), ("2026/15", "FACTURE 2026 15"), ("F-26-015", "F 26 015")):
            with self.subTest(said):
                self.quiet(self.boxes({"5HQ": 640.0}, inv(number, "2026-06-12", "Association Wazemmes en Fête", 640.0), bank(("2026-06-19", f"VIR SEPA ASS WAZEMMES EN FETE {said}", 640.0))))
                self.asked(self.boxes({"5HQ": 300.0}, inv(number, "2026-06-12", "Association Wazemmes en Fête", 640.0), bank(("2026-06-19", f"VIR SEPA ASS WAZEMMES EN FETE {said}", 300.0))), number, "300,00 €")


class AnOutlayThatTheBankProves(Case):
    """Paid in the name and for the account of the client, at its exact price, and the account shows it: not turnover. The invoice alone does not prove it."""
    PIPES = "Débours : facture Plomberie Santoni n° 1187 à votre nom, chauffe-eau, réglée pour votre compte"
    PROVED = [(PIPES, "VIR SEPA EMIS /DE MME EXEMPLAIRE /POUR PLOMBERIE SANTONI /MOTIF F1187 KELLER"), (PIPES, "CB SANTONI PLOMBERIE 07/05"), (PIPES, "VIR EMIS F1187"),
              ("Débours au nom du client, greffe du tribunal de commerce", "PAIEMENT CB GREFFE TRIBUNAL COMMERCE 0605"), ("Billets de train SNCF avancés pour votre compte, à votre nom", "CB SNCF INTERNET 06/05"),
              ("Frais d'annonce légale Affiches du Vexin, payés au nom et pour le compte du client", "PRLV SEPA AFFICHES DU VEXIN")]

    def paid(self, line, debit, amount=-486.0, *more, client="M. Stefan Keller (Villa Alivi)", day="2026-05-07"):
        return (inv("26-06", "2026-05-12", client, ("Mise en service de la piscine", 310.0), (line, 486.0, "UNKNOWN")), *more,
                bank((day, debit, amount), ("2026-05-20", "VIR SEPA RECU /DE KELLER STEFAN /MOTIF 26-06", 796.0)))

    def test_it_is_left_out_and_said_once(self):
        for line, debit in self.PROVED:
            for day in ("2026-05-07", "2026-05-28"):
                with self.subTest(line, debit=debit, day=day):
                    res = self.boxes({"5HQ": 310.0}, *self.paid(line, debit, day=day))
                    self.told(res, "26-06", "486,00 €", debit, "au nom et pour le compte du client")
                    self.quiet(res)

    def test_the_bill_of_the_supplier_does_not_change_it(self):
        named = bill("1187", "2026-05-06", "Plomberie Santoni", "Facture adressée à M. Stefan Keller, chauffe-eau", 441.82, 10.0)
        self.quiet(self.boxes({"5HQ": 310.0}, *self.paid(self.PIPES, self.PROVED[0][1], -486.0, named)))
        mine = bill("1187", "2026-05-06", "Plomberie Santoni", "Remplacement du chauffe-eau", 441.82, 10.0)          # made out to the user: a cost of theirs, billed again
        self.asked(self.boxes({"5HQ": 796.0}, *self.paid(self.PIPES, self.PROVED[0][1], -486.0, mine)), "26-06", "486,00 €", "comptée")

    def test_without_the_proof_it_is_counted_and_asked(self):
        for line, debit, amount in ((self.PIPES, "VIR SEPA EMIS PLOMBERIE SANTONI", -441.82), (self.PIPES, "VIR SEPA EMIS GARAGE DU PORT", -486.0), (self.PIPES, "CHEQUE 0000412", -486.0), (self.PIPES, "VIR SEPA RECU PLOMBERIE SANTONI", 486.0),
                                    ("Débours : timbres et photocopies", "CB LA POSTE TIMBRES", -486.0), (self.PIPES, "VIR SEPA EMIS KELLER STEFAN FACTURE", -486.0)):
            with self.subTest(line, debit=debit):
                res = rules.compute([*self.paid(line, debit, amount)], 2026, activity="Consultante (BNC)", vl=False)
                self.assertGreaterEqual(res.boxes["5HQ"], 796.0)
                self.asked(res, "26-06", line, "486,00 €", "comptée", "à vérifier")

    def test_one_payment_proves_one_outlay_and_several_make_one_sentence(self):
        two = [inv(f"26-0{k}", f"2026-05-1{k}", client, ("Visite", 100.0), (self.PIPES, 486.0, "UNKNOWN")) for k, client in ((6, "M. Stefan Keller"), (7, "Mme Anna Vogt"))]
        paid = [("2026-05-20", "VIR SEPA RECU /DE KELLER STEFAN /MOTIF 26-06", 586.0), ("2026-05-21", "VIR SEPA RECU /DE VOGT ANNA /MOTIF 26-07", 586.0)]
        res = self.boxes({"5HQ": 686.0}, *two, bank(("2026-05-07", "VIR SEPA EMIS PLOMBERIE SANTONI", -486.0), *paid))
        self.told(res, "486,00 €", "PLOMBERIE SANTONI")
        self.asked(res, "comptée")
        res = self.boxes({"5HQ": 200.0}, *two, bank(("2026-05-07", "VIR SEPA EMIS PLOMBERIE SANTONI", -486.0), ("2026-05-09", "VIR SEPA EMIS PLOMBERIE SANTONI", -486.0), *paid))
        self.told(res, "26-06", "26-07")
        self.quiet(res)
        self.asked(self.boxes({"5HQ": 1172.0}, *two, bank(*paid)), "26-06", "26-07", "comptées", "à vérifier")


class ARefundOfWorkPaidThroughAPlatform(Case):
    """The bank never named who paid: the payout of a platform or of a terminal did it. Work called off and paid back is a refund of it."""
    PAID = ["VIR ZETTLE BY PAYPAL ZETTLE 9162022", "VIR TREATWELL FRANCE SAS PAIEMENT PARTENAIRE 9024", "VIR STRIPE PAYOUT", "REMISE CB TPE 0412", "VERSEMENT ESPECES"]
    WORK = [("Institut de beauté", ("SOIN ANNULE", "ANNULATION SOIN DU 12/09", "EPILATION ANNULEE")), ("Cours de yoga", ("COURS ANNULE", "ANNULATION YOGA SAMEDI")), ("Coiffure à domicile", ("COUPE ANNULEE", "COIFFURE ANNULEE"))]
    TO = ["VIR VERS MME BOURDIN SYLVIE", "VIR SEPA EMIS M PAUL REY", "VIREMENT EMIS MLLE LEA NOEL"]

    def year(self, activity, debit, amount=-65.0, paid="VIR STRIPE PAYOUT"):
        res = rules.compute([inv("F-1", "2026-02-01", "CSE Verveine", 100.0, label="Prestation du 1er février", iss=Issuer("Clara EXEMPLAIRE", activity, "")),
                             bank(("2026-02-09", "VIR CSE VERVEINE F-1", 100.0), *[(f"2026-0{m}-12", paid, 300.0) for m in range(1, 10)], ("2026-09-18", debit, amount))], 2026, activity="Prestations de services (BIC prestations)", vl=False)
        return res, round(sum(res.boxes.values()), 2)

    def test_it_is_deducted_and_said(self):
        for (activity, motives), to, paid in itertools.product(self.WORK, self.TO, self.PAID):
            for motive in motives:
                with self.subTest(activity, motive=motive, to=to, paid=paid):
                    res, total = self.year(activity, f"{to} REMB {motive}", paid=paid)
                    self.assertEqual(total, 2735.0, res.flags)
                    self.asked(res, "Rendu à un client, déduit", motive, "65,00 €")

    def test_what_is_not_a_refund_of_work(self):
        """A friend paid back for something else, a shop, more than was ever received, work that nobody called off (it may be a treatment that a friend had paid)."""
        for activity, debit, amount in (("Institut de beauté", "VIR VERS MME BOURDIN SYLVIE REMB WEEKEND ANNULE", -65.0), ("Institut de beauté", "VIR VERS MME BOURDIN SYLVIE REMB SOIN KINE", -65.0),
                                        ("Cours de yoga", "VIR VERS MME BOURDIN SYLVIE REMB RESTO", -65.0), ("Cours de yoga", "VIR VERS MME BOURDIN SYLVIE REMB COURS ANNULE", -6500.0), ("Coiffure à domicile", "PRLV ASSURANCE ANNULATION COUPE DU MONDE", -65.0)):
            with self.subTest(debit):
                self.assertEqual(self.year(activity, debit, amount)[1], 2800.0)


BOTH = "Ventes + prestations de services (activité mixte)"
WORK = ["RETOUCHE MANTEAU", "OURLETS MARS", "OURLET 3 PANTALONS", "POSE 2 RIDEAUX", "REPARATION SAC CUIR", "COURS DE POTERIE", "ATELIER BOUGIES", "STAGE TOURNAGE 7 MARS", "REPASSAGE NAPPES", "CARTE 10 COURS", "5 SEANCES", "3 HEURES DE MENAGE",
        "REMPLACEMENT ECRAN IPHONE", "NETTOYAGE TAPIS", "RELIURE LIVRE ANCIEN SOIN"]
GOODS = ["SAC WAX BLEU", "2 COUSSINS WAX", "NAPPE", "10 SACS WAX BAPTEME", "TISSU 6 YARDS", "VASE BLEU", "SERVICE A CAFE GRES", "SERVICE DE TABLE PORCELAINE", "6 BOLS", "3 TABLIERS LIN", "COLLIER PERLES", "BOUGIES X4", "SAVONS", "4 BOCAUX MIEL"]


class TheBoxOfACredit(Case):
    """Ventes et prestations, a credit without an invoice: a word of work made from a verb says the work, else a thing says a sale."""
    def one(self, want, label, *docs, activity=BOTH, amount=60.0):
        res = self.boxes(want, *docs, bank(("2026-05-05", label, amount)), activity=activity)
        return res

    def test_the_wording_says_it_without_any_invoice(self):
        for box, some in (("5KP", WORK), ("5KO", GOODS)):
            for what, who in itertools.product(some, ("VIR INST MME KONE ASSETOU {}", "Virement recu CLEMENCE ARNOULT {}", "VIR SEPA RECU /DE LEMAITRE CHARLOTTE /MOTIF {} /REF NOTPROVIDED")):
                with self.subTest(who.format(what)):
                    self.one({box: 60.0}, who.format(what))

    def test_with_invoices_that_name_other_things(self):
        docs = inv("F-1", "2026-03-01", "Studio Pavot", 700.0, cat="BNC", label="Cours collectifs de yoga"), inv("F-2", "2026-03-02", "Le Comptoir", 300.0, cat="BIC_VENTES", label="Assiettes en grès")
        paid = bank(("2026-03-20", "VIR STUDIO PAVOT F-1", 700.0), ("2026-03-22", "VIR LE COMPTOIR F-2", 300.0))
        for label in ("VIR INST LEMAITRE CHARLOTTE VASE BLEU", "VIR INST M GERVAIS ALAIN SERVICE A CAFE GRES", "VIR INST M GERVAIS ALAIN 4 ASSIETTES GRES"):
            with self.subTest(label):
                self.one({"5HQ": 700.0, "5KO": 360.0}, label, *docs, paid)
        self.one({"5HQ": 760.0, "5KO": 300.0}, "VIR INST ROUSSET CAMILLE CARTE 10 COURS YOGA", *docs, paid)

    def test_a_wording_that_says_nothing_goes_where_the_others_weigh_most(self):
        for some, box in ((("SAC WAX", "RETOUCHE ROBE"), "5KO"), (("RETOUCHE ROBE", "SAC WAX"), "5KP")):
            with self.subTest(some):
                res = rules.compute([bank(("2026-04-05", f"VIR INST MME KONE ASSETOU {some[0]}", 200.0), ("2026-05-05", f"VIR INST SARAH BENAMOU {some[1]}", 50.0), ("2026-06-05", "VIR INST MME DIALLO FATOUMATA", 30.0))], 2026, activity=BOTH, vl=False)
                self.assertEqual(res.boxes[box], 230.0, res.flags)
                self.asked(res, "Activité mixte", "1 mouvement (30,00 €)", "à vérifier")

    def test_a_thing_that_the_work_is_done_on_says_nothing(self):
        for label, box in (("MANTEAU", "5KP"), ("SAC WAX", "5KO")):
            res = self.one({box: 60.0}, f"VIR INST MME KONE ASSETOU {label}", activity="Prestations de retouche et vente d'accessoires")
            self.assertEqual(sum("1 mouvement (60,00 €) sans catégorie lisible" in f for f in res.flags), box == "5KP", res.flags)

    def test_a_name_is_not_a_thing_and_one_activity_has_one_box(self):
        for label in ("VIR INST MME ROSE CHANTAL", "VIR M POULET ALBERT", "VIR SEPA MME PERLE FLEURY", "VIR INST M BOIS JEAN MARIE", "VIR INST MME DIALLO FATOUMATA 2 PERSONNES"):
            with self.subTest(label):
                self.one({"5KP": 60.0}, label)
        self.one({"5HQ": 60.0}, "VIR INST M DUMAS PAUL VASE BLEU", activity="Consultante (BNC)")


if __name__ == "__main__":
    unittest.main()
