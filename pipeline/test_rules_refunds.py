"""Money given back to a client, or taken back by a payment service, without a credit note: the box keeps its amount, one question names the
movement and says what it would change. As much is tested on what must stay silent. Seams: rules.compute and report.render. Everything is fictitious."""
import itertools
import tempfile
import time
import unittest
from pathlib import Path
from pipeline import extract_csv, report, rules
from pipeline.schema import Document, InvoiceLine, Issuer
from pipeline.test_rules_money import FEES, ME, Money, bank, inv, year_of

PAID = ("2026-03-22", "VIR AGENCE LUMEN F-1", 1000.0)
ABOUT = ("Argent rendu", "Argent envoyé")


class Refunds(Money):
    def asked(self, res, *words):
        """One question, and only one, about the money that went back."""
        hits = [f for f in res.flags if f.startswith(ABOUT)]
        self.assertEqual(len(hits), 1, res.flags)
        for w in (*words, "à vérifier"):
            self.assertIn(w, hits[0])
        return hits[0]

    def silent(self, res):
        self.assertEqual([f for f in res.flags if f.startswith(ABOUT)], [])

    def lumen(self, *lines, vat=0.0, box=1000.0, others=(), paid=PAID, iss=ME):
        return self.counts(box, inv("F-1", "2026-03-05", "Agence Lumen", 1000.0, vat, iss=iss), *others, bank(paid, *lines, *FEES, iss=ME))


class GivenBackToAClient(Refunds):
    def test_with_the_words_of_a_refund(self):
        for words in ("TROP PERCU", "TROP-PERÇU", "TROP VERSE", "REMBOURSEMENT", "REFUND", "LITIGE", "RBT", "DISPUTE", "REVERSAL", "CHARGEBACK"):
            for label in (f"VIR EMIS AGENCE LUMEN {words}", f"VIR SEPA {words} LUMEN", f"VIR SORTANT {words} FACTURE F-1"):
                with self.subTest(label):
                    self.asked(self.lumen(("2026-04-02", label, -200.0)), f"« {label} » du 02/04/2026 (200,00 €", "baisse de 200,00 €")

    def test_with_the_name_alone_however_the_bank_writes_it(self):
        for label in ("VIR EMIS AGENCE LUMEN", "VIR SEPA AGENCE LUMEN", "Virement à Agence Lumen", "VIR INST VERS LUMEN", "VIRT EMIS /AGENCE LUMEN SAS/ REF NOTPROVIDED 88A12", "To Agence Lumen",
                      "Virement émis Lumen Agence", "VIR AGENCE LUMEN GESTE POUR LE RETARD", "VIR EMIS CLARA EXEMPLAIRE VERS AGENCE LUMEN", "VIR AGENCE LUMEN DEPUIS COMPTE 00123"):
            with self.subTest(label):
                self.asked(self.lumen(("2026-04-02", label, -200.0)), f"« {label} » du 02/04/2026 (200,00 €)", "baisse de 200,00 €", "achat")

    def test_other_names_and_other_wordings(self):
        """(client of the invoice or "" without an invoice, label of the payment, label of the transfer out)"""
        for client, paid, label in (("SARL Lumen Conseil & Associés", "VIR F-1", "VIR EMIS LUMEN CONSEIL ET ASSOCIES"), ("Agence Lumen Paris", "VIR F-1", "VIR EMIS AGENCE LUMEN ERREUR DE MONTANT"),
                                    ("Café Émeraude", "VIR F-1", "VIR SEPA CAFE EMERAUDE"), ("PME Atlas", "VIR F-1", "VIR EMIS PME ATLAS SAS"), ("Agence Lumen Paris", "VIR F-1", "VIR REMBOURSEMENT LUMEN SITE"), ("Startup Kiwi", "VIR F-1", "VIREMENT EMIS WEB STARTUP KIWI 0987123"),
                                    ("Studio 54", "VIR F-1", "VIR EMIS STUDIO 54"), ("Uber France", "VIR F-1", "VIR EMIS UBER FRANCE"), ("Brasserie du Malt", "VIR F-1", "VIR BRASSERIE DU MALT"),
                                    ("Paie Express", "VIR PAIE EXPRESS F-1", "VIR EMIS PAIE EXPRESS"), ("CPAM du Port", "VIR F-1", "VIR CPAM DU PORT TROP PERCU"),
                                    ("", "VIR SEPA RECU MME SOPHIE AUBIN COURS PIANO", "VIR EMIS AUBIN SOPHIE"), ("", "Paiement Mme Aubin", "Refund")):
            with self.subTest(label):
                docs = [inv("F-1", "2026-03-05", client, 300.0)] if client else []
                self.asked(self.counts(300.0, *docs, bank(("2026-03-22", paid, 300.0), ("2026-04-02", label, -50.0), *FEES, iss=ME), activity="BNC"), label, "baisse de 50,00 €")

    def test_the_csv_of_a_bank(self):
        text = "Date;Libellé;Débit;Crédit\n02/01/2026;FRAIS;3,00;\n22/03/2026;VIR SEPA AGENCE LUMEN F-1;;1000,00\n02/04/2026;VIR EMIS AGENCE LUMEN TROP PERCU;200,00;\n28/12/2026;FRAIS;3,00;\n"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "releve.csv"
            path.write_text(text, encoding="utf-8")
            self.asked(self.counts(1000.0, inv("F-1", "2026-03-05", "Agence Lumen", 1000.0), extract_csv.extract(str(path))), "« VIR EMIS AGENCE LUMEN TROP PERCU » du 02/04/2026 (200,00 €)")

    def test_the_same_day_and_the_whole_amount(self):
        self.asked(self.lumen(("2026-03-22", "VIR EMIS AGENCE LUMEN", -1000.0)), "baisse de 1 000,00 €")

    def test_a_client_who_paid_through_a_service_had_paid_the_whole_invoice(self):
        self.asked(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN", -1000.0), paid=("2026-03-22", "VIR STRIPE F-1", 985.0)), "baisse de 1 000,00 €")

    def test_a_person_whatever_the_order_of_the_names(self):
        for label in ("VIR EMIS MME AUBIN SOPHIE", "VIR SEPA SOPHIE AUBIN", "VIR AUBIN"):
            with self.subTest(label):
                res = self.counts(300.0, inv("F-1", "2026-03-05", "Mme Sophie Aubin", 300.0), bank(("2026-03-22", "VIR F-1", 300.0), ("2026-04-02", label, -50.0), *FEES, iss=ME))
                self.asked(res, label, "baisse de 50,00 €")

    def test_the_payer_named_by_the_statement_only(self):
        """No invoice, or an invoice to somebody else than the payer."""
        for docs in ([], [inv("F-1", "2026-03-05", "Studio Pavot", 1000.0)]):
            lines = bank(("2026-03-22", "VIR SEPA RECU /DE AGENCE LUMEN /MOTIF F-1 SITE", 1000.0), ("2026-04-02", "VIR EMIS AGENCE LUMEN", -200.0), *FEES, iss=ME)
            self.asked(self.counts(1000.0, *docs, lines, activity="BNC"), "« VIR EMIS AGENCE LUMEN »", "baisse de 200,00 €")

    def test_the_vat_of_the_payment_is_not_turnover(self):
        self.asked(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN", -240.0), vat=20.0, paid=("2026-03-22", "VIR AGENCE LUMEN F-1", 1200.0)), "(240,00 €)", "baisse de 200,00 €")
        self.asked(self.lumen(("2026-04-02", "PRLV STRIPE REFUND F-1", -60.0), vat=20.0, paid=("2026-03-22", "VIR STRIPE F-1", 1182.0)), "(60,00 €", "baisse de 50,00 €")

    def test_every_order_of_the_files(self):
        docs = [inv("F-1", "2026-03-05", "Agence Lumen", 1000.0), inv("F-2", "2026-03-06", "Studio Pavot", 700.0), bank(PAID, ("2026-03-23", "VIR STUDIO PAVOT F-2", 700.0), *FEES, iss=ME),
                bank(("2026-04-02", "VIR EMIS STUDIO PAVOT", -70.0), ("2026-04-05", "FRAIS", -1.0), file="b.pdf")]
        said = {self.asked(self.counts(1700.0, *some)) for some in itertools.permutations(docs)}
        self.assertEqual(len(said), 1)

    def test_a_client_who_is_also_a_supplier_is_one_question(self):
        each = lambda amount: [(d, l, -amount - k) for k, (d, l, _) in enumerate(year_of("VIR AGENCE LUMEN HEBERGEMENT {m:02d}", 0.0))]
        flag = self.asked(self.lumen(*each(100.0)), "9 virements", "963,00 €", "achat")
        self.assertLess(len(flag), 400)
        flag = self.asked(self.lumen(*each(300.0)), "baisse")
        self.assertIn("baisse de 1 000,00 € au plus", flag, "never more than what they paid")

    def test_two_clients_are_one_sentence_too(self):
        res = self.counts(1700.0, inv("F-1", "2026-03-05", "Agence Lumen", 1000.0), inv("F-2", "2026-03-06", "Studio Pavot", 700.0),
                          bank(PAID, ("2026-03-23", "VIR STUDIO PAVOT F-2", 700.0), ("2026-04-02", "VIR EMIS STUDIO PAVOT", -70.0), ("2026-04-03", "VIR EMIS AGENCE LUMEN", -30.0), *FEES, iss=ME))
        self.asked(res, "VIR EMIS STUDIO PAVOT", "VIR EMIS AGENCE LUMEN", "baisse", "100,00 €")

    def test_a_refund_and_ordinary_transfers_to_one_client_are_one_question(self):
        self.asked(self.lumen(("2026-04-02", "VIR AGENCE LUMEN TROP PERCU", -200.0), *[(f"2026-{m:02d}-20", "VIR AGENCE LUMEN HEBERGEMENT", -15.0 - m) for m in range(5, 11)]), "TROP PERCU", "200,00 €", "6 autres virements", "135,00 €")

    def test_the_other_transfers_are_named_and_added(self):
        """A direct debit sent back, paid again, and a true refund: 745 € or 375 €, the sentence gives both falls."""
        res = self.counts(1490.0, inv("F-1", "2026-07-01", "Mme Lea Bonnefoy", 375.0), inv("F-2", "2026-08-01", "Mme Lea Bonnefoy", 740.0),
                          bank(("2026-07-09", "VIR SEPA MME LEA BONNEFOY F-1", 375.0), ("2026-07-11", "REJET VIR SEPA MME LEA BONNEFOY F-1", -375.0), ("2026-07-23", "VIR SEPA MME LEA BONNEFOY F-1", 375.0),
                               ("2026-08-30", "VIR SEPA MME LEA BONNEFOY F-2", 740.0), ("2026-09-23", "VIR SEPA EMIS MME LEA BONNEFOY", -370.0), *FEES, iss=ME))
        self.asked(res, "« VIR SEPA EMIS MME LEA BONNEFOY » du 23/09/2026 (370,00 €)", "baisse de 375,00 €", "ou de 745,00 €")

    def test_somebody_when_the_payments_name_nobody(self):
        """A card terminal, cheques, cash: nobody can say that the money did not come from them."""
        terminal = year_of("REMISE CB TPE 4587 {m:02d}", 300.0)
        for label in ("VIR EMIS MME LEA BONNEFOY REMBOURSEMENT COUPE", "VIR SEPA EMIS /MOTIF REMBOURSEMENT /BEN MME LEA BONNEFOY", "VIR EMIS LEA BONNEFOY TROP PERCU"):
            self.asked(self.counts(3600.0, bank(*terminal, ("2026-06-29", label, -40.0), *FEES, iss=ME)), label, "baisse de 40,00 €")
        for label in ("VIR EMIS MME LEA BONNEFOY", "VIR CAF TROP PERCU", "REMBOURSEMENT PRET 8123", "VIR MAMAN REMBOURSEMENT", "VIR CLARA EXEMPLAIRE REMBOURSEMENT"):
            self.silent(self.counts(3600.0, bank(*terminal, ("2026-06-29", label, -40.0), *FEES, iss=ME)))
        self.silent(self.lumen(("2026-06-29", "VIR EMIS MME LEA BONNEFOY REMBOURSEMENT COUPE", -40.0)))

    def test_a_refund_that_says_client_order_or_invoice(self):
        for label in ("VIR EMIS TROP PERCU CLIENT", "VIR EMIS REMBOURSEMENT CLIENT", "VIR EMIS REMBOURSEMENT COMMANDE 88", "VIR EMIS REMBOURSEMENT F1", "PRLV STRIPE REMBOURSEMENT CLIENT ET FRAIS", "PRLV STRIPE REMBOURSEMENT + FRAIS"):
            paid = ("2026-03-22", "VIR STRIPE F-1", 985.0) if "STRIPE" in label else PAID
            self.asked(self.lumen(("2026-04-02", label, -200.0), paid=paid), label, "baisse de 200,00 €")
        self.silent(self.lumen(("2026-04-02", "VIR PAUL REMBOURSEMENT FACTURE RESTO", -200.0)))

    def test_one_cheque_of_a_deposit_comes_back(self):
        for paid, amount, label, back in (("REMISE 3 CHEQUES 0012345", 240.0, "CHEQUE IMPAYE 0098765", -80.0), ("REMISE CHEQUE 12", 240.0, "CHEQUE IMPAYE FRAIS INCLUS", -255.0), ("REMISE CB TPE 4587", 240.0, "IMPAYE CB TPE 4587", -80.0),
                                          ("REMISE CHEQUES", 240.0, "CONTREPASSATION CHEQUE IMPAYE", -80.0), ("VIR GOCARDLESS", 240.0, "PRLV GOCARDLESS IMPAYE", -250.0)):
            self.asked(self.counts(240.0, bank(("2026-05-04", paid, amount), ("2026-05-20", label, back), *FEES, iss=ME)), label)
        for label in ("FRAIS REJET CHEQUE", "PRLV TELECOM ALPHA REJETE", "FRAIS IMPAYE"):
            self.silent(self.counts(240.0, bank(("2026-05-04", "REMISE CHEQUES", 240.0), ("2026-05-20", label, -20.0), *FEES, iss=ME)))
        self.silent(self.lumen(("2026-05-20", "CHEQUE IMPAYE 0098765", -80.0)))

    def test_an_export_cut_into_months(self):
        lines = [("2026-01-20", "Payment F-1", 1000.0), ("2026-02-03", "REFUND", -200.0)]
        for files in ([bank(*lines)], [bank(lines[0], file="01.csv"), bank(lines[1], file="02.csv")]):
            self.asked(self.counts(1000.0, inv("F-1", "2026-01-10", "Agence Lumen", 1000.0), *files), "« REFUND »", "baisse de 200,00 €")

    def test_a_name_of_single_letters(self):
        for label in ("VIR EMIS H&M", "VIR H&M REMBOURSEMENT"):
            self.asked(self.counts(1000.0, inv("F-1", "2026-03-05", "H&M", 1000.0), bank(("2026-03-22", "VIR H&M F-1", 1000.0), ("2026-04-02", label, -200.0), *FEES, iss=ME)), label, "baisse de 200,00 €")
        self.silent(self.counts(1000.0, inv("F-1", "2026-03-05", "H&M", 1000.0), bank(("2026-03-22", "VIR H&M F-1", 1000.0), ("2026-04-02", "VIR EMIS B&M", -200.0), *FEES, iss=ME)))

    def test_the_box_that_falls(self):
        shop = Issuer("Tom MODELE", "Réparateur vélos : vente pièces + main-d'œuvre", "")
        docs = [inv("F-1", "2026-02-01", "Agence Lumen", 500.0, iss=shop, cat="BIC_VENTES"), inv("F-2", "2026-02-01", "Studio Pavot", 1000.0, iss=shop, cat="BIC_SERVICES")]
        paid = [("2026-02-05", "VIR AGENCE LUMEN F-1", 500.0), ("2026-03-05", "VIR STUDIO PAVOT F-2", 1000.0)]
        for label, box in (("VIR EMIS AGENCE LUMEN REMBOURSEMENT", "5KO"), ("VIR EMIS STUDIO PAVOT", "5KP")):
            res = self.counts_both(*docs, bank(*paid, ("2026-03-09", label, -200.0), *FEES, iss=shop))
            self.asked(res, label, f"baisse de 200,00 € en {box}")

    def counts_both(self, *docs):
        res = rules.compute(list(docs), 2026, vl=False)
        self.assertEqual(res.boxes, {"5KO": 500.0, "5KP": 1000.0})
        return res

    def test_a_sale_of_another_year(self):
        """The URSSAF corrects the period of the sale, the general income tax rule takes the year of the refund: both are said."""
        old = [inv("F-0", "2025-11-01", "Beta Conseil", 400.0)]
        for label in ("VIR EMIS BETA CONSEIL TROP PERCU", "VIR EMIS BETA CONSEIL"):
            self.asked(self.lumen(("2025-11-20", "VIR BETA CONSEIL F-0", 400.0), ("2026-01-20", label, -200.0), others=old), label, "2025", "Urssaf", "impôt", "baisse de 200,00 €")
        late = ("2027-01-08", "VIR EMIS AGENCE LUMEN REMBOURSEMENT F-1", -1000.0)
        self.asked(self.lumen(late), "en 2027", "a payé en 2026", "Urssaf", "impôt", "baisse de 1 000,00 €")
        self.silent(self.lumen(("2027-01-08", "VIR EMIS AGENCE LUMEN", -200.0)))
        note = inv("A-1", "2026-12-28", "Agence Lumen", 1000.0, credit=True)
        self.told(self.lumen(("2027-01-08", "VIR EMIS AGENCE LUMEN A-1", -1000.0), others=[note]), "A-1", "08/01/2027", "Urssaf", "impôt", "1 000,00 €", "à vérifier")

    def test_a_discount_paid_to_a_client(self):
        """BOI-BNC-DECLA-20-10 § 80: discounts granted to clients do not lower the receipts of a micro-BNC."""
        self.asked(self.lumen(("2026-06-10", "VIR EMIS AGENCE LUMEN RISTOURNE", -200.0)), "RISTOURNE", "BNC", "ne se déduit pas")
        paid = ("2026-06-10", "VIR EMIS AGENCE LUMEN A-1", -200.0)
        note = lambda label: inv("A-1", "2026-06-05", "Agence Lumen", -200.0, credit=True, lines=[(label, -200.0)])
        self.told(self.lumen(paid, others=[note("Ristourne annuelle")], box=800.0), "A-1", "« Ristourne annuelle »", "BNC", "200,00 €", "à vérifier")
        self.quiet(self.lumen(paid, others=[note("Annulation partielle F-1")], box=800.0))

    def test_the_refund_names_an_invoice_and_the_other_transfers_the_client(self):
        """The later invoice of the same client is still the same client."""
        for refund, box in (("VIR AGENCE LUMEN REMBOURSEMENT F-2", 1450.0), ("VIR SORTANT REMBOURSEMENT F-2", 1500.0)):
            res = self.counts(box, inv("F-1", "2026-03-05", "Agence Lumen", 1000.0), inv("F-2", "2026-04-05", "Agence Lumen", 500.0),
                              bank(PAID, ("2026-04-22", "VIR AGENCE LUMEN F-2", 500.0), ("2026-05-02", refund, -50.0), ("2026-05-03", "VIR AGENCE LUMEN", -20.0), *FEES, iss=ME))
            self.told(res, refund, "facture F-2", "baisse de 50,00 €")
            self.asked(res, "« VIR AGENCE LUMEN » du 03/05/2026 (20,00 €)", *(["1 autre virement"] if box == 1500.0 else ["baisse de 20,00 €"]))          # proved, or one question about one client

    def test_two_payments_with_a_different_vat(self):
        """Nobody knows which one was given back: the most it can be."""
        res = self.counts(1500.0, inv("F-1", "2026-03-05", "Agence Lumen", 1000.0), inv("F-2", "2026-03-06", "Agence Lumen", 500.0, 20.0),
                          bank(PAID, ("2026-03-25", "VIR AGENCE LUMEN F-2", 600.0), ("2026-04-02", "VIR EMIS AGENCE LUMEN", -120.0), *FEES, iss=ME))
        self.asked(res, "baisse de 120,00 € au plus")
        self.asked(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN", -120.0), ("2026-05-02", "VIR AGENCE LUMEN F-2", 600.0), others=[inv("F-2", "2026-04-20", "Agence Lumen", 500.0, 20.0)], box=1500.0),
                   "baisse de 120,00 € ;")                                  # the second payment came later

    def test_the_page_shows_it_among_the_points_to_check(self):
        page = report.render(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN TROP PERCU", -200.0)).to_dict(), generated="02/02/2027")
        self.assertRegex(page.split("Points à vérifier avant de déclarer")[1], r"flag warn.><i></i><div>Argent rendu[^/]*VIR EMIS AGENCE LUMEN TROP PERCU")


class ProvedByTheDocuments(Refunds):
    """The client, the number of the invoice, a word that says refund, and no more than what they paid this year: the box goes down, and a point says so."""
    def glycines(self, *lines, box, second=(), iss=ME, **kw):
        docs = [inv("F-1", "2026-03-02", "Agence Lumen", 900.0, iss=iss), inv("F-2", "2026-04-02", "SCI Les Glycines", 2900.0, iss=iss, **kw)]
        paid = [("2026-03-12", "VIR AGENCE LUMEN F-1", 900.0), ("2026-04-12", "VIR SCI LES GLYCINES F-2", docs[1].invoice.total_ttc)]
        return self.counts(box, *docs, bank(*paid, *second, *lines, *FEES, iss=iss))

    def test_the_whole_or_a_part(self):
        for label in ("VIR SCI LES GLYCINES REMBOURSEMENT F-2", "VIR SEPA EMIS /MOTIF TROP PERCU FACTURE F-2 /BEN LES GLYCINES", "Virement à SCI Les Glycines - Annulation F-2"):
            for amount, box in ((2900.0, 900.0), (500.0, 3300.0)):
                with self.subTest(label, amount=amount):
                    res = self.glycines(("2026-05-29", label, -amount), box=box)
                    self.told(res, "Rendu à un client, déduit", f"« {label} » du 29/05/2026", "facture F-2", f"baisse de {rules._eur(amount)}", "à vérifier")
                    self.silent(res)
        self.assertEqual(sum(r.amount_ht for r in res.receipts), 3300.0)

    def test_without_the_vat(self):
        self.told(self.glycines(("2026-05-29", "VIR SCI LES GLYCINES REMBOURSEMENT F-2", -600.0), box=3300.0, vat=20.0), "(600,00 €, facture F-2)", "baisse de 500,00 €")

    def test_the_page_lists_it_with_the_receipts(self):
        page = report.render(self.glycines(("2026-05-29", "VIR SCI LES GLYCINES REMBOURSEMENT F-2", -500.0), box=3300.0).to_dict(), generated="02/02/2027")
        self.assertIn("remboursement F-2 · virement 2026-05-29", page)
        self.assertNotIn("hors TVA pour les lignes avec facture", page)

    def test_two_parts_never_more_than_what_was_paid(self):
        two = [("2026-05-29", "VIR SCI LES GLYCINES REMBOURSEMENT F-2", -1500.0), ("2026-06-29", "VIR SCI LES GLYCINES REMBOURSEMENT F-2 SOLDE", -1400.0)]
        self.told(self.glycines(*two, box=900.0), "Rendu à un client, déduit", "29/05/2026", "29/06/2026", "baisse de 2 900,00 €")
        res = self.glycines(two[0], ("2026-06-29", "VIR SCI LES GLYCINES REMBOURSEMENT F-2", -1600.0), box=2300.0)
        self.asked(res, "du 29/06/2026 (1 600,00 €")

    def test_what_proves_nothing_stays_a_question(self):
        for label, amount, day in (("VIR SCI LES GLYCINES REMBOURSEMENT", 500.0, "2026-05-29"), ("VIR SCI LES GLYCINES F-2", 500.0, "2026-05-29"), ("VIR EMIS REMBOURSEMENT F-2", 500.0, "2026-05-29"), ("VIR SCI LES GLYCINES", 500.0, "2026-05-29"),
                                   ("VIR SCI LES GLYCINES REMBOURSEMENT F-2", 3000.0, "2026-05-29"), ("VIR SCI LES GLYCINES REMISE COMMERCIALE AVOIR F-2", 500.0, "2026-05-29"), ("VIR SCI LES GLYCINES REMBOURSEMENT FRAIS F-2", 500.0, "2026-05-29"),
                                   ("VIR SCI LES GLYCINES REMBOURSEMENT F-2", 500.0, "2027-01-09"), ("VIR AGENCE LUMEN REMBOURSEMENT F-2", 500.0, "2026-05-29")):
            with self.subTest(label, amount=amount, day=day):
                self.asked(self.glycines((day, label, -amount), box=3800.0), label)

    def test_a_credit_note_is_deducted_once(self):
        note = inv("A-1", "2026-05-20", "SCI Les Glycines", 500.0, credit=True)
        docs = [inv("F-2", "2026-04-02", "SCI Les Glycines", 2900.0), note, bank(("2026-04-12", "VIR SCI LES GLYCINES F-2", 2900.0), ("2026-05-29", "VIR SCI LES GLYCINES REMBOURSEMENT F-2", -500.0), *FEES, iss=ME)]
        self.quiet(self.counts(2400.0, *docs))

    def test_an_invoice_paid_twice(self):
        again = ("2026-04-20", "VIR SCI LES GLYCINES F-2", 2900.0)
        for label in ("VIR SCI LES GLYCINES REMBOURSEMENT DOUBLE PAIEMENT F-2", "VIR SCI LES GLYCINES REMBOURSEMENT F-2"):
            res = self.glycines(("2026-04-28", label, -2900.0), box=3800.0, second=[again])
            self.told(res, "F-2", "deux fois", "20/04/2026", "28/04/2026", "2 900,00 €", "à vérifier")
            self.assertEqual(([f for f in res.flags if "sans facture" in f], [a["label"] for a in res.aside]), ([], [again[1]]))
            self.silent(res)
        self.told(self.glycines(box=6700.0, second=[again]), "sans facture correspondante", "à confirmer")          # never given back: it may be another sale

    def test_a_client_whose_name_holds_a_word_of_a_purchase(self):
        for client in ("Paie Facile SARL", "Loyers du Port", "Commission Alpha"):
            res = self.counts(500.0, inv("F-1", "2026-03-02", client, 900.0), bank(("2026-03-12", f"VIR {client.upper()} F-1", 900.0), ("2026-05-29", f"VIR EMIS {client.upper()} REMBOURSEMENT F-1", -400.0), *FEES, iss=ME))
            self.told(res, "Rendu à un client, déduit", "400,00 €")

    def test_the_box_of_what_was_billed(self):
        shop = Issuer("Tom MODELE", "Réparateur vélos : vente pièces + main-d'œuvre", "")
        bill = inv("F-1", "2026-02-01", "Agence Lumen", 1000.0, iss=shop)
        bill.invoice.lines = [InvoiceLine("Cadre", 800.0, "BIC_VENTES"), InvoiceLine("Main-d'œuvre", 200.0, "BIC_SERVICES")]
        for back, boxes in ((1000.0, {}), (200.0, {"5KO": 800.0}), (500.0, {"5KO": 400.0, "5KP": 100.0})):
            res = rules.compute([bill, bank(("2026-02-05", "VIR AGENCE LUMEN F-1", 1000.0), ("2026-03-09", "VIR AGENCE LUMEN REMBOURSEMENT F-1", -back), *FEES, iss=shop)], 2026, vl=False)
            self.assertEqual(res.boxes, boxes)
            self.told(res, "Rendu à un client, déduit", "5KP", f"baisse de {rules._eur(back)}")

    def test_every_order_of_the_files(self):
        docs = [inv("F-1", "2026-03-02", "Agence Lumen", 900.0), inv("F-2", "2026-04-02", "SCI Les Glycines", 2900.0), bank(("2026-03-12", "VIR AGENCE LUMEN F-1", 900.0), ("2026-04-12", "VIR SCI LES GLYCINES F-2", 2900.0), *FEES, iss=ME),
                bank(("2026-04-20", "VIR SCI LES GLYCINES F-2", 2900.0), ("2026-04-28", "VIR SCI LES GLYCINES REMBOURSEMENT F-2", -2900.0), file="b.pdf")]
        self.assertEqual(len({tuple(self.counts(3800.0, *some).flags) for some in itertools.permutations(docs)}), 1)


class HoweverItIsWritten(Refunds):
    """Mme Dupont paid 600 €: what goes back to her is asked about, whatever the words around her name."""
    def dupont(self, *lines, others=(), first=("2026-03-10", "VIR MME JULIE DUPONT", 600.0), box=600.0):
        return self.counts(box, inv("F-2026-004", "2026-03-01", "Mme Julie Dupont", 600.0), *others, bank(first, *lines, *FEES, iss=ME))

    def test_our_own_invoice_a_date_or_a_reference_of_the_bank_is_not_the_bill_of_a_supplier(self):
        for label in ("VIR JULIE DUPONT FACTURE 2026-004 ANNULEE", "VIR JULIE DUPONT FACTURE 2026-004", "VIR JULIE DUPONT FACTURE N 4", "VIR JULIE DUPONT ERREUR FACTURE DU 12/03/2026", "VIR SEPA EMIS /MOTIF FACTURE ANNULEE /BEN JULIE DUPONT /REFDO 88123",
                      "VIR JULIE DUPONT FACTURE MARS 2026"):
            self.asked(self.dupont(("2026-06-10", label, -300.0)), label, "300,00 €", "baisse de 300,00 €")
        self.silent(self.dupont(("2026-06-10", "VIR JULIE DUPONT FACTURE 2026-118", -300.0)))

    def test_the_bank_of_the_client_is_not_somebody_else(self):
        for label in ("VIR SEPA MME JULIE DUPONT BQ 30004 CPT 00020312345", "VIR EMIS /BEN JULIE DUPONT /CHEZ: BNPAFRPP", "WERO ENVOYE A JULIE DUPONT", "PAYLIB ENVOYE DUPONT", "Sent to Julie Dupont", "VIR DUPONT RBST ACOMPTE"):
            with self.subTest(label):
                self.asked(self.dupont(("2026-06-10", label, -300.0)), label, "baisse de 300,00 €")

    def test_a_client_with_the_first_name_of_the_user(self):
        me = Issuer("Luc MODELE", "Professeur de musique (BNC)", "")
        royer = lambda *lines, client="Mme Luc Royer": self.counts(300.0, inv("F-1", "2026-03-05", client, 300.0, iss=me), bank(("2026-03-22", f"VIR SEPA {client.upper()} F-1", 300.0), *lines, *FEES, iss=me))
        for label in ("VIR SEPA MME LUC ROYER", "VIR SEPA EMIS /MOTIF ECHANGE TAILLE /BEN MME LUC ROYER"):
            self.asked(royer(("2026-06-10", label, -110.0)), label, "baisse de 110,00 €")
        self.silent(royer(("2026-06-10", "VIR LUC MODELE", -110.0), ("2026-06-11", "VIR L MODELE EPARGNE", -50.0)))      # the user, and nobody else

    def test_a_client_of_one_word_and_a_reason(self):
        paid = lambda client, *lines: self.counts(300.0, inv("F-1", "2026-03-05", client, 300.0), bank(("2026-03-22", f"VIR SEPA {client.upper()} F-1", 300.0), *lines, *FEES, iss=ME))
        for client in ("H&M", "O2", "Aubade", "M. Li", "3M France"):
            for why in ("RETOUR MARCHANDISE", "RETOUR COLIS", "INDEMNITE", "CORRECTION FACTURE", "REPRISE MATERIEL", "RETROCESSION"):
                label = f"VIR EMIS {client.upper()} {why}"
                with self.subTest(label):
                    self.asked(paid(client, ("2026-06-10", label, -50.0)), label, "50,00 €")
        self.silent(paid("Aubade", ("2026-06-10", "VIR EDF REGULARISATION", -50.0), ("2026-06-11", "VIR MAIF INDEMNITE", -40.0), ("2026-06-12", "VIR LEROY RETOUR COLIS", -30.0)))
        self.silent(paid("M. Paul Martin", ("2026-06-10", "VIR MARTIN IMMOBILIER LOYER", -250.0)))

    def test_the_words_of_a_refund(self):
        for label in ("VIR DUPONT TROP PAYE", "VIR MME DUPONT RESTITUTION ACOMPTE", "VIR JULIE DUPONT ACHAT ANNULE", "VIR JULIE DUPONT ABONNEMENT ANNULE", "VIR DUPONT ACOMPTE RENDU"):
            self.asked(self.dupont(("2026-06-10", label, -300.0)), label, "baisse de 300,00 €")
        self.silent(self.dupont(("2026-06-10", "VIR CABINET NORD COMPTE RENDU", -300.0), ("2026-06-11", "VIR DUPONT ECHEANCE PRET ANNULE", -30.0)))

    def test_the_client_after_the_word(self):
        for label in ("VIR COURS ANNULE REMBOURSEMENT MME DUPONT", "VIR STAGE REMBOURSEMENT DUPONT", "VIR SEANCE DU 12/03 REMBOURSEMENT DUPONT"):
            res = self.dupont(("2026-06-10", label, -300.0), box=300.0)          # the lesson is named: deducted
            self.told(res, "Rendu à un client, déduit", label, "baisse de 300,00 €", "à vérifier")
            self.silent(res)

    def test_in_three_equal_parts(self):
        for label, asks in (("VIR JULIE DUPONT RESTITUTION ACOMPTE", True), ("VIR JULIE DUPONT COURS DE YOGA", False)):
            res = self.dupont(*[(f"2026-0{m}-05", label, -100.0) for m in (5, 6, 7)])
            self.asked(res, "300,00 €") if asks else self.silent(res)

    def test_transfers_of_a_bank_that_does_not_write_vir(self):
        paid = ("2026-03-10", "Payment from Julie Dupont", 600.0)
        for label in ("Transfer to Julie Dupont", "To Julie Dupont", "Payment to Julie Dupont", "Virement à Julie Dupont", "JULIE DUPONT"):
            for more in ([], [("2026-06-02", "VIR SEPA PAPETERIE FICTIVE", -12.0)] if label != "JULIE DUPONT" else []):
                self.asked(self.dupont(("2026-06-10", label, -250.0), ("2026-06-20", label, -250.0), *more, first=paid), label, "baisse de 500,00 €")

    def test_a_receipt_without_an_amount_proves_nothing(self):
        receipt = Document("recu.pdf", "expense", Issuer("Julie Dupont", "", ""))
        self.asked(self.dupont(("2026-06-10", "VIR JULIE DUPONT", -500.0), others=[receipt]), "500,00 €", "« recu.pdf »", "montant non lu")

    def test_nothing_but_the_statement(self):
        """Paid, then given back, and no invoice: the box counts neither, and one point names both."""
        for paid, back in itertools.product(("VIR INST RE 543210 DE: MME LEA BONNEFOY DATE: 03/06/2026 14H02 MOTIF: SEANCE REF: NOTPROVIDED", "VIR SCT INST RECU /DE MME LEA BONNEFOY /MOTIF SEANCE /ID 4417", "VIR SEPA RECU /DE MME LEA BONNEFOY /MOTIF SEANCE"),
                                            ("VIR EUROPEEN EMIS LOGITEL POUR: MME LEA BONNEFOY REF: REMBOURSEMENT SEANCE", "VIR SEPA EMIS MME LEA BONNEFOY REMBOURSEMENT", "VIR INTERNET MME LEA BONNEFOY", "VIREMENT OCCASIONNEL MME LEA BONNEFOY", "VIR EMIS EN LIGNE BONNEFOY REMBOURSEMENT")):
            with self.subTest(paid, back=back):
                self.told(self.counts(0, bank(("2026-06-03", paid, 300.0), ("2026-06-12", back, -300.0), *FEES, iss=Issuer()), activity="BNC"), paid, back, "à vérifier")

    def test_a_client_whose_name_holds_a_figure(self):
        for client in ("O2", "M6", "3M", "L214", "A2Z", "Web2Com", "42"):
            for label in (f"VIR {client.upper()} REMBOURSEMENT", f"VIR EMIS {client.upper()}"):
                with self.subTest(label):
                    pile = inv("F-1", "2026-03-05", client, 1000.0), ("2026-03-22", f"VIR {client.upper()} F-1", 1000.0)
                    self.asked(self.counts(1000.0, pile[0], bank(pile[1], ("2026-04-02", label, -200.0), *FEES, iss=ME)), label, "baisse de 200,00 €")
                    self.silent(self.counts(1000.0, pile[0], bank(pile[1], ("2026-04-02", "VIR EMIS B12 LOCATION", -200.0), *FEES, iss=ME)))

    def test_a_sale_billed_before_the_year_whose_payment_is_not_in_the_pile(self):
        old = inv("F-0", "2025-11-01", "Beta Conseil", 400.0, 20.0)
        flag = self.asked(self.lumen(("2026-01-20", "VIR BETA CONSEIL REMBOURSEMENT F-0", -240.0), others=[old]), "facture de 2025", "Urssaf", "rectifier", "impôt", "baisse de 200,00 €")
        self.assertNotIn("a payé en", flag)

    def test_the_fee_of_a_bounced_cheque_is_a_cost(self):
        lines = ("2026-03-11", "REMISE CHEQUE MME ROYER", 60.0), ("2026-03-20", "IMPAYE CHEQUE 554", -60.0), ("2026-03-20", "COMMISSION IMPAYE CHEQUE 554", -15.0)
        flag = self.told(self.counts(0, inv("F-1", "2026-03-01", "Mme Royer", 60.0), bank(*lines, *FEES, iss=ME)), "IMPAYE CHEQUE 554", "60,00 €")
        self.assertNotIn("COMMISSION", flag)
        for label in ("COMMISSION IMPAYE CHEQUE 554", "FRAIS BANCAIRES REJET CHEQUE", "FRAIS DOSSIER CHEQUE IMPAYE"):
            self.silent(self.counts(60.0, bank(lines[0], ("2026-03-20", label, -15.0), *FEES, iss=ME)))

    def test_the_sixth_refund_is_named(self):
        paid = [(f"2026-02-{k:02d}", f"VIR MME {name} F-{k}", 500.0) for k, name in enumerate(("AUBIN", "BONNET", "CARLIER", "DELMAS", "EVRARD", "FABRE"), 1)]
        res = self.counts(3000.0, *[inv(f"F-{k}", "2026-01-15", l.split()[2].title(), 500.0) for k, (_, l, _) in enumerate(paid, 1)], bank(*paid, *[("2026-05-05", l.split(" F-")[0] + " REMBOURSEMENT", -100.0 - k) for k, (_, l, _) in enumerate(paid)], *FEES, iss=ME))
        self.asked(res, *[l.split()[2] for _, l, _ in paid], "615,00 € au total")


class TakenByAPaymentService(Refunds):
    def test_the_invoice_is_named(self):
        for service, word in itertools.product(("STRIPE", "PAYPAL", "SUMUP"), ("REFUND", "REMBOURSEMENT", "CHARGEBACK", "LITIGE", "DISPUTE", "REVERSAL")):
            label = f"PRLV {service} {word} F-1"
            with self.subTest(label):
                self.asked(self.lumen(("2026-04-02", label, -60.0), paid=("2026-03-22", f"VIR {service} F-1", 985.0)), label, "60,00 €, facture F-1", "baisse de 60,00 €")

    def test_without_the_invoice(self):
        self.asked(self.lumen(("2026-04-02", "PRLV STRIPE REFUND", -60.0), paid=("2026-03-22", "VIR STRIPE F-1", 985.0)), "« PRLV STRIPE REFUND » du 02/04/2026 (60,00 €)", "baisse de 60,00 €")
        self.asked(self.counts(200.0, bank(("2026-03-22", "VIR STRIPE PAYMENTS", 200.0), ("2026-04-02", "PRLV STRIPE REFUND", -60.0), *FEES, iss=ME)), "baisse de 60,00 €")

    def test_several_are_one_sentence_with_the_total(self):
        flag = self.asked(self.lumen(*[(f"2026-{m:02d}-02", "PRLV STRIPE REFUND", -10.0 * m) for m in range(4, 12)], paid=("2026-03-22", "VIR STRIPE F-1", 985.0)), "8 mouvements", "600,00 € au total", "et 3 autres", "baisse de 600,00 €")
        self.assertLess(len(flag), 700)

    def test_what_a_service_takes_for_itself_or_for_a_purchase_is_not_a_refund(self):
        for label in ("PRLV STRIPE", "STRIPE DISPUTE FEE", "PRLV STRIPE FRAIS LITIGE", "VIR EMIS STRIPE", "PRLV PAYPAL REMBOURSEMENT", "CB PAYPAL PAPETERIE"):
            with self.subTest(label):
                self.silent(self.lumen(("2026-04-02", label, -20.0), paid=("2026-03-22", "VIR STRIPE F-1", 985.0)))


class StaysSilent(Refunds):
    def test_an_ordinary_year(self):
        year = [*year_of("VIR LOYER SCI DU PORT", -700.0), *year_of("PRLV EDF", -61.0), *year_of("VIR SEPA PAPETERIE CENTRALE", -40.0), *year_of("VIR SEPA URSSAF", -212.0), *year_of("VIR VERS LIVRET A", -100.0),
                *year_of("VIR SEPA MME CLARA EXEMPLAIRE", -500.0), *year_of("REMBOURSEMENT PRET 8123", -210.0), *year_of("VIR DGFIP IMPOT", -90.0), *year_of("VIR EMIS CENTRE NORD MENAGE", -30.0),
                *year_of("CB CARREFOUR {m:02d}", -80.0), ("2026-05-02", "REMBOURSEMENT CB BOUTIQUE EN LIGNE", 49.0), ("2026-06-02", "CB BOUTIQUE EN LIGNE", -49.0)]
        self.quiet(self.lumen(*year))

    def test_a_supplier_who_never_paid(self):
        for label in ("VIR STUDIO PAVOT", "VIR AGENCE NORD", "VIR AGENCE PAVOT FACTURE F-1", "VIR EMIS LUMENTIS PEINTURE", "VIR GARAGE LUMEN"):
            with self.subTest(label):
                self.quiet(self.lumen(("2026-04-02", label, -200.0)))

    def test_another_person_with_the_same_last_name(self):
        for label in ("VIR PAUL AUBIN", "VIR GARAGE AUBIN", "VIR AUBIN PLOMBERIE"):
            with self.subTest(label):
                self.quiet(self.counts(300.0, inv("F-1", "2026-03-05", "Mme Aubin", 300.0), bank(("2026-03-22", "VIR F-1", 300.0), ("2026-04-02", label, -50.0), *FEES, iss=ME)))

    def test_nobody_known_or_a_word_in_common(self):
        for client, paid, label in (("Studio Nord", "VIR STUDIO NORD F-1", "VIR SYNDIC NORD IMMO"), ("Studio Nord", "VIR STUDIO NORD F-1", "VIR CABINET NORD"), ("Marie Clair", "VIR F-1", "VIR MARIE DUPONT"),
                                    ("Galerie du Port", "VIR F-1", "VIR REMBOURSEMENT TRANSPORT LEA"), ("Clara Pavot", "VIR F-1", "VIR CLARA EXEMPLAIRE REMBOURSEMENT"), ("Mairie de Pavot", "VIR DGFIP F-1", "VIR DGFIP"),
                                    ("Mme Aubin", "VIR F-1", "VIR CAF TROP PERCU"), ("Mme Aubin", "VIR F-1", "REMBOURSEMENT"), ("Mme Aubin", "VIR F-1", "VIR EMIS")):
            with self.subTest(label):
                self.quiet(self.counts(300.0, inv("F-1", "2026-03-05", client, 300.0), bank(("2026-03-22", paid, 300.0), ("2026-04-02", label, -50.0), *FEES, iss=ME)))
        for paid, label in (("VIR MME AUBIN COURS PIANO", "VIR ECOLE COURS PIANO"), ("VIR MME AUBIN COURS PIANO", "VIR COURS PIANO"), ("VIREMENT RECU", "VIREMENT EMIS")):
            with self.subTest(label):
                self.silent(self.counts(300.0, bank(("2026-03-22", paid, 300.0), ("2026-04-02", label, -50.0), *FEES, iss=ME), activity="BNC"))

    def test_an_employer(self):
        self.silent(self.lumen(*year_of("VIR SALAIRE PME ATLAS", 1500.0), ("2026-04-02", "VIR EMIS PME ATLAS", -40.0)))

    def test_a_client_paid_for_something_else(self):
        for label in ("CB AGENCE LUMEN 02/04", "PRLV SEPA AGENCE LUMEN", "PAIEMENT CB AGENCE LUMEN", "VIR LOYER AVRIL AGENCE LUMEN", "VIR PERMANENT AGENCE LUMEN", "VIR AGENCE LUMEN ECHEANCE PRET", "VIR AGENCE LUMEN COTISATION 2026"):
            with self.subTest(label):
                self.quiet(self.lumen(("2026-04-02", label, -200.0)))

    def test_a_purchase_from_a_client(self):
        for label in ("VIR EMIS AGENCE LUMEN FACT 2026-118", "ACHAT AGENCE LUMEN LYON", "PAIEMENT SANS CONTACT AGENCE LUMEN", "CARD PAYMENT AGENCE LUMEN", "VIR AGENCE LUMEN HONORAIRES AVRIL"):
            with self.subTest(label):
                self.quiet(self.lumen(("2026-04-02", label, -140.0)))
        self.quiet(self.lumen(*year_of("VIR AGENCE LUMEN HEBERGEMENT {m:02d}", -96.0)))
        self.quiet(self.lumen(("2026-04-02", "Agence Lumen", -4.2), ("2026-04-09", "Agence Lumen", -4.2)))      # a card, in a bank that writes « VIR » for a transfer

    def test_the_bills_of_the_supplier(self):
        clara, lumen = "Clara Exemplaire", Issuer("Agence Lumen", "Agence web", "")
        bill = lambda n, ttc: inv(n, "2026-04-01", clara, ttc, iss=lumen)
        self.silent(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN", -290.0), others=[bill("118", 140.0), bill("119", 150.0)]))
        expense = bill("118", 140.0)
        expense.doc_type = "expense"
        self.silent(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN", -140.0), others=[expense]))
        self.asked(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN", -140.0), ("2026-04-09", "VIR EMIS AGENCE LUMEN", -61.0), others=[expense]), "61,00 €")
        self.asked(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN", -99.0), others=[expense]), "99,00 €")

    def test_a_friend_and_a_word_of_a_client(self):
        self.quiet(self.counts(300.0, inv("F-1", "2026-03-05", "Restaurant du Port", 300.0), bank(("2026-03-22", "VIR RESTAURANT DU PORT F-1", 300.0), ("2026-04-02", "VIR SOPHIE REMBOURSEMENT RESTAURANT", -45.0), *FEES, iss=ME)))
        for label in ("VIR REMBOURSEMENT RESTAURANT DU PORT", "VIR RESTAURANT REMBOURSEMENT"):
            self.asked(self.counts(300.0, inv("F-1", "2026-03-05", "Restaurant du Port", 300.0), bank(("2026-03-22", "VIR F-1", 300.0), ("2026-04-02", label, -45.0), *FEES, iss=ME)), label)

    def test_own_savings_and_a_client_named_like_them(self):
        for client, label in (("Théâtre du Livret", "VIR VERS LIVRET A CLARA EXEMPLAIRE"), ("Epargne et Patrimoine Conseil", "VIR EPARGNE"), ("BNP Paribas", "VIR EMIS CLARA EXEMPLAIRE BNP PARIBAS")):
            self.quiet(self.counts(900.0, inv("F-1", "2026-03-05", client, 900.0), bank(("2026-03-22", f"VIR {client.upper()} F-1", 900.0), ("2026-09-14", label, -100.0), *FEES, iss=ME)))
        self.asked(self.counts(900.0, inv("F-1", "2026-03-05", "Théâtre du Livret", 900.0), bank(("2026-03-22", "VIR THEATRE DU LIVRET F-1", 900.0), ("2026-09-14", "VIR EMIS THEATRE DU LIVRET", -100.0), *FEES, iss=ME)), "THEATRE DU LIVRET")

    def test_more_than_they_paid_or_before_they_paid(self):
        self.quiet(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN", -1000.6)))
        self.quiet(self.lumen(("2026-03-21", "VIR EMIS AGENCE LUMEN", -200.0)))

    def test_a_relative_with_the_name_of_the_user(self):
        res = self.counts(300.0, inv("F-1", "2026-03-05", "Marie Exemplaire", 300.0), bank(("2026-03-22", "VIR F-1", 300.0), ("2026-04-02", "VIR C EXEMPLAIRE", -50.0), ("2026-04-03", "VIR CLARA EXEMPLAIRE", -50.0), *FEES, iss=ME))
        self.quiet(res)

    def test_a_credit_note_explains_it(self):
        note = inv("AV-1", "2026-04-01", "Agence Lumen", 200.0, credit=True)
        for label in ("VIR EMIS AGENCE LUMEN", "VIR EMIS AGENCE LUMEN TROP PERCU", "VIR SORTANT AV-1"):
            with self.subTest(label):
                self.quiet(self.lumen(("2026-04-02", label, -200.0), others=[note], box=800.0))
        self.quiet(self.lumen(("2026-04-02", "PRLV STRIPE REFUND AV-1", -200.0), others=[note], box=800.0, paid=("2026-03-22", "VIR STRIPE F-1", 985.0)))

    def test_the_invoice_of_the_supplier_explains_it(self):
        bill = inv("L-77", "2026-04-01", "Clara Exemplaire", 200.0, 20.0, iss=Issuer("Agence Lumen SARL", "Agence web", ""))
        self.silent(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN", -240.0), others=[bill]))
        self.asked(self.lumen(("2026-04-02", "VIR EMIS AGENCE LUMEN", -240.0), ("2026-05-02", "VIR EMIS AGENCE LUMEN", -240.0), others=[bill]), "02/05/2026", "baisse de 240,00 €")

    def test_a_refund_received_on_a_card(self):
        self.quiet(self.lumen(("2026-04-02", "REMBOURSEMENT CB AGENCE LUMEN", 200.0)))


class Speed(Refunds):
    def test_a_long_statement(self):
        word = lambda k: "".join(chr(97 + k // 26 ** p % 26) for p in range(5))
        lines = [(f"2026-{k % 12 + 1:02d}-{k % 28 + 1:02d}", f"VIR {'EMIS ' if k % 2 else ''}{word(k * 7919)} {word(k // 2)}", -50.0 if k % 2 else 60.0) for k in range(3000)]
        docs, start = [inv("F-1", "2026-03-05", "Agence Lumen", 1000.0), bank(PAID, *lines, iss=ME)], time.process_time()
        self.counts(91000.0, *docs)
        self.assertLess(time.process_time() - start, 3.0)


if __name__ == "__main__":
    unittest.main()
