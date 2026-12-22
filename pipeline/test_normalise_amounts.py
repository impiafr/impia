"""Amounts as real invoices and statements print them, rewritten for the model as '1250.00 EUR'.

The rule of the normaliser: rewrite only what has one possible reading. A wrong rewrite is a silent
factor-1000 error in a tax box; an untouched amount is still read by the model.
"""
import unittest

from pipeline.extract_mistral import normalise_amounts as n

NBSP, NNBSP = "\u00a0", "\u202f"


class FrenchFormat(unittest.TestCase):
    def test_space_thousands_comma_decimals(self):
        self.assertEqual(n("Total 2 250,00 €"), "Total 2250.00 EUR")

    def test_non_breaking_spaces(self):
        self.assertEqual(n(f"2{NBSP}250,00{NBSP}€"), "2250.00 EUR")
        self.assertEqual(n(f"2{NNBSP}250,00{NNBSP}€"), "2250.00 EUR")

    def test_no_thousands(self):
        self.assertEqual(n("240,00 €"), "240.00 EUR")

    def test_negative(self):
        self.assertEqual(n("-240,00 €"), "-240.00 EUR")
        self.assertEqual(n("\u2212240,00 €"), "-240.00 EUR")

    def test_millions(self):
        self.assertEqual(n("1 250 000,00 €"), "1250000.00 EUR")

    def test_one_decimal_is_padded(self):
        self.assertEqual(n("12,5 €"), "12.50 EUR")


class DotThousands(unittest.TestCase):
    def test_dot_thousands_comma_decimals(self):
        self.assertEqual(n("Net à payer 2.250,00 €"), "Net à payer 2250.00 EUR")
        self.assertEqual(n("1.250.000,00 €"), "1250000.00 EUR")

    def test_apostrophe_thousands(self):
        self.assertEqual(n("2'250,00 €"), "2250.00 EUR")
        self.assertEqual(n("2’250.00 €"), "2250.00 EUR")

    def test_two_dot_groups_without_decimals(self):
        self.assertEqual(n("1.250.000 €"), "1250000.00 EUR")

    def test_one_dot_group_without_decimals_is_left_alone(self):
        # 1.250 € is 1250 in a German-style layout and 1,25 with three decimals elsewhere: not ours to decide
        self.assertEqual(n("1.250 €"), "1.250 €")


class EnglishFormat(unittest.TestCase):
    def test_comma_thousands_dot_decimals(self):
        self.assertEqual(n("Total 2,250.00 €"), "Total 2250.00 EUR")
        self.assertEqual(n("€2,250.00"), "2250.00 EUR")

    def test_plain_dot_decimals(self):
        self.assertEqual(n("240.00 €"), "240.00 EUR")

    def test_one_comma_group_without_decimals_is_left_alone(self):
        self.assertEqual(n("1,250 €"), "1,250 €")

    def test_three_decimals_is_a_unit_price_left_alone(self):
        self.assertEqual(n("0,085 € le mot"), "0,085 € le mot")
        self.assertEqual(n("0.085 € per word"), "0.085 € per word")


class CurrencyMarker(unittest.TestCase):
    def test_eur_after(self):
        self.assertEqual(n("2 250,00 EUR"), "2250.00 EUR")
        self.assertEqual(n("2.250,00 eur"), "2250.00 EUR")

    def test_euros_word(self):
        self.assertEqual(n("2 250,00 euros"), "2250.00 EUR")
        self.assertEqual(n("240,00 euro"), "240.00 EUR")

    def test_marker_before(self):
        self.assertEqual(n("€ 2 250,00"), "2250.00 EUR")
        self.assertEqual(n("EUR 2.250,00"), "2250.00 EUR")
        self.assertEqual(n("Montant : EUR 240,00"), "Montant : 240.00 EUR")

    def test_marker_glued(self):
        self.assertEqual(n("240,00€"), "240.00 EUR")

    def test_eur_inside_a_word_is_not_a_marker(self):
        self.assertEqual(n("12 EUROPE"), "12 EUROPE")
        self.assertEqual(n("VENDEUR 12"), "VENDEUR 12")

    def test_already_normalised_text_is_unchanged(self):
        once = n("Total 2 250,00 €\nAcompte 1.200,50 EUR\nSolde 1 049 €")
        self.assertEqual(n(once), once)


class WholeEuros(unittest.TestCase):
    def test_no_thousands(self):
        self.assertEqual(n("Total : 240 €"), "Total : 240.00 EUR")
        self.assertEqual(n("1200 €"), "1200.00 EUR")
        self.assertEqual(n("1200 euros"), "1200.00 EUR")

    def test_typographic_thousands(self):
        self.assertEqual(n(f"1{NBSP}200 €"), "1200.00 EUR")
        self.assertEqual(n(f"1{NNBSP}200{NNBSP}€"), "1200.00 EUR")
        self.assertEqual(n("1'200 €"), "1200.00 EUR")

    def test_plain_space_joined_after_a_total_word(self):
        self.assertEqual(n("Total : 1 200 €"), "Total : 1200.00 EUR")
        self.assertEqual(n("Net à payer 1 200 €"), "Net à payer 1200.00 EUR")
        self.assertEqual(n("Total HT 12 500 euros"), "Total HT 12500.00 EUR")

    def test_plain_space_elsewhere_is_left_alone(self):
        # quantity 2, unit price 150 € in a table row: joining would invent 2 150 €
        self.assertEqual(n("Développement 2 150 € 300 €"), "Développement 2 150 € 300.00 EUR")


class NotAnAmount(unittest.TestCase):
    def test_invoice_number_before_the_amount(self):
        self.assertEqual(n("FAC-2026-012 250,00 €"), "FAC-2026-012 250.00 EUR")

    def test_date_before_the_amount(self):
        self.assertEqual(n("12/03/2026 250,00 €"), "12/03/2026 250.00 EUR")
        self.assertEqual(n("12.03.2026 250,00 €"), "12.03.2026 250.00 EUR")

    def test_a_group_starting_with_zero_is_not_thousands(self):
        self.assertEqual(n("Réf 012 250,00 €"), "Réf 012 250.00 EUR")

    def test_percentages_and_plain_numbers_untouched(self):
        self.assertEqual(n("TVA 20,00 % - 75 001 Paris - SIRET 123 456 789 00012"),
                         "TVA 20,00 % - 75 001 Paris - SIRET 123 456 789 00012")

    def test_iban_untouched(self):
        s = "IBAN FR76 3000 4000 0312 3456 7890 143"
        self.assertEqual(n(s), s)


class NoCurrencySign(unittest.TestCase):
    """Statement columns carry no € sign. Only the thousands that cannot be anything else are joined."""

    def test_dot_thousands_comma_decimals(self):
        self.assertEqual(n("VIR SEPA DUPONT 1.250,00"), "VIR SEPA DUPONT 1250.00")

    def test_non_breaking_thousands(self):
        self.assertEqual(n(f"VIR SEPA DUPONT 1{NBSP}250,00"), "VIR SEPA DUPONT 1250.00")

    def test_comma_thousands_dot_decimals(self):
        self.assertEqual(n("TRANSFER 1,250.00"), "TRANSFER 1250.00")

    def test_negative(self):
        self.assertEqual(n("PRLV URSSAF -1.250,00"), "PRLV URSSAF -1250.00")

    def test_plain_space_and_plain_numbers_are_left_alone(self):
        for s in ("VIR SEPA DUPONT 1 250,00", "CB CARREFOUR 42,10", "FACTURE 12 250,00", "1.250", "3,5"):
            self.assertEqual(n(s), s)


if __name__ == "__main__":
    unittest.main()
