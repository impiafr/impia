"""What is masked before a text leaves the server, and above all what is not."""
import time, unittest
from pipeline.redact import redact


class Masked(unittest.TestCase):
    def test_iban_with_and_without_spaces(self):
        for iban in ("FR14 2004 1010 0505 0001 3M02 606", "FR1420041010050500013M02606", "DE89 3704 0044 0532 0130 00", "BE68 5390 0754 7034",
                     "FR14\u00a02004\u00a01010\u00a00505\u00a00001\u00a03M02\u00a0606"):
            self.assertEqual(redact(f"IBAN : {iban} BIC PSSTFRPPPAR"), "IBAN : [IBAN] BIC PSSTFRPPPAR", iban)

    def test_an_iban_announced_as_such_is_masked_even_with_a_wrong_key(self):
        self.assertEqual(redact("Iban FR76 0000 0000 0000 0000 0000 000 solde 12,00"), "Iban [IBAN] solde 12,00")

    def test_what_follows_the_iban_is_kept(self):
        self.assertEqual(redact("FR14 2004 1010 0505 0001 3M02 606 1 234,56 EUR"), "[IBAN] 1 234,56 EUR")

    def test_bank_details_the_french_way(self):
        self.assertEqual(redact("RIB : 20041 01005 0500013M026 06 Titulaire"), "RIB : [IBAN] Titulaire")
        self.assertEqual(redact("ANCIEN SOLDE CRÉDITEURRIB 19906 00974 99999999999 50, IBAN"), "ANCIEN SOLDE CRÉDITEURRIB [IBAN], IBAN")

    def test_card_number(self):
        self.assertEqual(redact("CARTE 4111 1111 1111 1111 du 03/03"), "CARTE [carte] du 03/03")

    def test_social_security_number(self):
        self.assertEqual(redact("N° SS 2 55 08 14 168 025 38"), "N° SS [n° de sécurité sociale]")

    def test_a_phone_number_before_another_number_or_a_full_stop(self):
        self.assertEqual(redact("Tel. 06 12 34 56 78 69001 Lyon. Ou 06 12 34 56 78."), "Tel. [téléphone] 69001 Lyon. Ou [téléphone].")

    def test_email_and_phone(self):
        self.assertEqual(redact("camille.exemple@atelier-fictif.example · 06 12 34 56 78 · +33 6 12 34 56 78 · 01.23.45.67.89 · Tél : 0612345678"),
                         "[e-mail] · [téléphone] · [téléphone] · [téléphone] · Tél : [téléphone]")


class Kept(unittest.TestCase):
    """Everything the reading, the matching with the bank and the checks rely on."""

    def test_nothing_that_counts_is_touched(self):
        for text in ("Facture n° 2026-031 du 12/03/2026 : 1 234,56 € HT, 1 481,47 € TTC",
                     "SIRET 732 829 320 00074 · TVA FR44732829320 · Commande 2026031200012345",       # 14 and 16 digits, not a card, not an IBAN
                     "VIR SEPA ATELIER FICTIF FA-2026-0031 REF NOTPROVIDED 0612345678",                # a bare number may be an invoice number
                     "05.01 05.01 VIREMENT 01 02 03 04 1 500,00", "Total 12 345 678,90 EUR", "2026-03-12", "Facture 0102030405",
                     "FR20 2600 0114 FACTURE", "4111 1111 1111 1112", "05 01 05 01 12 345,00", "05 01 05 01 12,50", "05 01 05 01 12.50", "05 01 05 01 12 €", "05 01 05 01 12 EUR", "CB*1234 CARREFOUR", "Remise 10 % sur 06 12 2026"):
            self.assertEqual(redact(text), text)

    def test_a_hostile_text_stays_fast(self):
        for text in ("FR14 " * 60_000, "1" * 300_000, "4111 " * 60_000, "a." * 150_000, "a@" * 150_000, "06 " * 100_000, "FR14 2004 1010 0505 0001 3M02 60" * 9_000):
            started = time.perf_counter()
            redact(text)
            self.assertLess(time.perf_counter() - started, 1.5, text[:20])


if __name__ == "__main__":
    unittest.main()
