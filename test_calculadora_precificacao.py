import unittest
from decimal import Decimal

from calculadora_precificacao import PricingInputs, calculate_pricing, format_currency, parse_decimal


class CalculatePricingTests(unittest.TestCase):
    def test_calculates_total_and_cost_per_piece(self) -> None:
        values = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )

        result = calculate_pricing(values)

        self.assertEqual(result.filament_cost, Decimal("25"))
        self.assertEqual(result.energy_cost, Decimal("5.0"))
        self.assertEqual(result.subtotal, Decimal("40.0"))
        self.assertEqual(result.tax_cost, Decimal("4.00"))
        self.assertEqual(result.total_cost, Decimal("44.00"))
        self.assertEqual(result.cost_per_piece, Decimal("8.8"))

    def test_accepts_brazilian_decimal_format(self) -> None:
        self.assertEqual(parse_decimal("1.234,56", "valor"), Decimal("1234.56"))
        self.assertEqual(format_currency(Decimal("1234.56")), "R$ 1.234,56")

    def test_rejects_zero_quantity(self) -> None:
        values = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("1"),
            filament_grams=Decimal("10"),
            quantity=0,
            hours=0,
            minutes=0,
            extra_cost=Decimal("0"),
            tax_percent=Decimal("0"),
        )

        with self.assertRaisesRegex(ValueError, "quantidade"):
            calculate_pricing(values)


if __name__ == "__main__":
    unittest.main()
