import unittest
from decimal import Decimal

from calculadora_precificacao import (
    Client,
    PricingInputs,
    SavedBudget,
    SaleRecord,
    calculate_pricing,
    budget_display_order,
    client_purchase_history,
    client_record_from_dict,
    client_record_to_dict,
    create_client_record,
    create_sale_record,
    delete_sale_record,
    format_currency,
    format_quantity,
    parse_decimal,
    saved_budget_from_dict,
    saved_budget_to_dict,
    sale_record_from_dict,
    sale_record_to_dict,
)


class ClientRecordTests(unittest.TestCase):
    def test_creates_and_round_trips_client(self) -> None:
        client = create_client_record(
            "  Maria Silva  ",
            "  MARIA@EXEMPLO.COM ",
            "(11) 99999-1234",
            "22/03/1990",
        )

        restored = client_record_from_dict(client_record_to_dict(client))

        self.assertEqual(restored, Client(
            "Maria Silva",
            "maria@exemplo.com",
            "(11)99999-1234",
            "1990-03-22",
            client.client_id,
        ))

    def test_loads_legacy_client_phone_without_losing_record(self) -> None:
        client = create_client_record(
            "Maria Silva",
            "maria@example.com",
            "(11) 99999-1234",
            "22/03/1990",
        )
        stored_data = client_record_to_dict(client)
        stored_data["phone"] = "123"

        restored = client_record_from_dict(stored_data)

        self.assertEqual(restored.phone, "123")

    def test_formats_phone_and_two_digit_birthday_year(self) -> None:
        client = create_client_record(
            "Maria Silva",
            "maria@example.com",
            "31993885664",
            "05/10/89",
        )

        self.assertEqual(client.phone, "(31)99388-5664")
        self.assertEqual(client.birthday, "1989-10-05")

    def test_rejects_missing_contact_fields_and_invalid_birthday(self) -> None:
        for values in (
            ("", "maria@exemplo.com", "11999991234", "22/03/1990"),
            ("Maria Silva", "email-invalido", "11999991234", "22/03/1990"),
            ("Maria Silva", "@exemplo.com", "11999991234", "22/03/1990"),
            ("Maria Silva", "maria@exemplo.com", "", "22/03/1990"),
            ("Maria Silva", "maria@example.com", "3199388566", "22/03/1990"),
            ("Maria Silva", "maria@example.com", "31193885664", "22/03/1990"),
            ("Maria Silva", "maria@exemplo.com", "11999991234", "31/02/1990"),
            ("Maria Silva", "maria@exemplo.com", "11999991234", "01/01/2099"),
        ):
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    create_client_record(*values)


class CalculatePricingTests(unittest.TestCase):
    def test_calculates_total_and_cost_per_piece(self) -> None:
        values = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=5,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )

        result = calculate_pricing(values)

        self.assertEqual(result.filament_cost, Decimal("25"))
        self.assertEqual(result.energy_cost, Decimal("5.0"))
        self.assertEqual(result.maintenance_cost, Decimal("2.5"))
        self.assertEqual(result.failure_reserve_cost, Decimal("1.275"))
        self.assertEqual(result.subtotal, Decimal("43.775"))
        self.assertEqual(result.tax_cost, Decimal("4.3775"))
        self.assertEqual(result.total_cost, Decimal("48.1525"))
        self.assertEqual(result.cost_per_piece, Decimal("9.6305"))

    def test_accepts_brazilian_decimal_format(self) -> None:
        self.assertEqual(parse_decimal("1.234,56", "valor"), Decimal("1234.56"))
        self.assertEqual(format_currency(Decimal("1234.56")), "R$ 1.234,56")

    def test_formats_fractional_filament_quantities(self) -> None:
        self.assertEqual(parse_decimal("0,75", "Quantidade"), Decimal("0.75"))
        self.assertEqual(format_quantity(Decimal("0.750")), "0,75")
        self.assertEqual(format_quantity(Decimal("2")), "2")

    def test_round_trips_saved_budget(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=5,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        budget = SavedBudget(
            "Vaso",
            calculate_pricing(inputs),
            image_filename="imagem-vaso.png",
            sale_price_per_piece=inputs.sale_price_per_piece,
            quantity=inputs.quantity,
        )

        restored = saved_budget_from_dict(saved_budget_to_dict(budget))

        self.assertEqual(restored, budget)

    def test_round_trips_sale_price_and_piece_quantity(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=5,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        budget = SavedBudget(
            "Vaso",
            calculate_pricing(inputs),
            sale_price_per_piece=inputs.sale_price_per_piece,
            quantity=inputs.quantity,
        )

        restored = saved_budget_from_dict(saved_budget_to_dict(budget))

        self.assertEqual(restored.sale_price_per_piece, Decimal("20"))
        self.assertEqual(restored.quantity, 5)

    def test_reads_saved_budget_without_product_image(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=5,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        budget_data = saved_budget_to_dict(
            SavedBudget("Vaso", calculate_pricing(inputs))
        )
        budget_data.pop("image_filename")

        restored = saved_budget_from_dict(budget_data)

        self.assertIsNone(restored.image_filename)

    def test_registers_sale_and_decreases_available_quantity(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=5,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        budget = SavedBudget(
            "Vaso",
            calculate_pricing(inputs),
            sale_price_per_piece=inputs.sale_price_per_piece,
            quantity=inputs.quantity,
        )

        client = Client(
            "Maria Silva",
            "maria@example.com",
            "(11)99999-1234",
            "1990-03-22",
            "client-id",
        )
        updated_budget, sale = create_sale_record(
            budget,
            2,
            "2026-11-21T19:00:00-03:00",
            client=client,
        )
        restored_sale = sale_record_from_dict(sale_record_to_dict(sale))

        self.assertEqual(updated_budget.quantity, 3)
        self.assertEqual(sale.total_value, Decimal("40"))
        self.assertEqual(sale.remaining_quantity, 3)
        self.assertEqual(sale.customer_name, "Maria Silva")
        self.assertEqual(sale.customer_email, "maria@example.com")
        self.assertEqual(client_purchase_history(client, [sale]), [sale])
        self.assertEqual(restored_sale, sale)

    def test_purchase_history_finds_sales_saved_before_client_ids(self) -> None:
        client = Client(
            "Maria Silva",
            "maria@example.com",
            "(11)99999-1234",
            "1990-03-22",
            "client-id",
        )
        sale = SaleRecord(
            "Vaso",
            1,
            Decimal("20"),
            Decimal("20"),
            4,
            "2026-11-21T19:00:00-03:00",
            customer_name=client.full_name,
            customer_email=client.email,
        )

        self.assertEqual(client_purchase_history(client, [sale]), [sale])

    def test_loads_older_sale_records_without_customer_fields(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=5,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        budget = SavedBudget(
            "Vaso",
            calculate_pricing(inputs),
            sale_price_per_piece=inputs.sale_price_per_piece,
            quantity=inputs.quantity,
        )
        _, sale = create_sale_record(budget, 1, "2026-11-21T19:00:00-03:00")
        sale_data = sale_record_to_dict(sale)
        sale_data.pop("customer_name")
        sale_data.pop("customer_email")
        sale_data.pop("customer_id")

        restored_sale = sale_record_from_dict(sale_data)

        self.assertIsNone(restored_sale.customer_name)
        self.assertIsNone(restored_sale.customer_email)

    def test_rejects_sale_exceeding_available_quantity(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=2,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=2,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        budget = SavedBudget(
            "Vaso",
            calculate_pricing(inputs),
            sale_price_per_piece=inputs.sale_price_per_piece,
            quantity=2,
        )

        with self.assertRaisesRegex(ValueError, "exceder"):
            create_sale_record(budget, 3)

    def test_deleting_sale_can_restore_stock_or_only_remove_history(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=5,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        budget = SavedBudget(
            "Vaso",
            calculate_pricing(inputs),
            sale_price_per_piece=inputs.sale_price_per_piece,
            quantity=inputs.quantity,
        )
        sold_budget, sale = create_sale_record(budget, 2, "2026-11-21T19:00:00-03:00")

        restored_budgets, empty_sales = delete_sale_record(
            [sold_budget], [sale], 0, restore_stock=True
        )
        unchanged_budgets, removed_sales = delete_sale_record(
            [sold_budget], [sale], 0, restore_stock=False
        )

        self.assertEqual(restored_budgets[0].quantity, 5)
        self.assertEqual(empty_sales, [])
        self.assertEqual(unchanged_budgets[0].quantity, 3)
        self.assertEqual(removed_sales, [])

    def test_zero_quantity_budgets_are_sorted_last(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=5,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        result = calculate_pricing(inputs)
        budgets = [
            SavedBudget("Esgotado", result, quantity=0),
            SavedBudget("Disponível", result, quantity=2),
            SavedBudget("Sem estoque", result, quantity=None),
        ]

        self.assertEqual(budget_display_order(budgets), [1, 0, 2])

    def test_adds_packaging_cost_to_subtotal_and_tax(self) -> None:
        values = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=5,
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
            packaging_cost=Decimal("5"),
        )

        result = calculate_pricing(values)

        self.assertEqual(result.packaging_cost, Decimal("5"))
        self.assertEqual(result.maintenance_cost, Decimal("2.5"))
        self.assertEqual(result.failure_reserve_cost, Decimal("1.425"))
        self.assertEqual(result.subtotal, Decimal("48.925"))
        self.assertEqual(result.tax_cost, Decimal("4.8925"))
        self.assertEqual(result.total_cost, Decimal("53.8175"))

    def test_rejects_zero_quantity(self) -> None:
        values = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("1"),
            filament_grams=Decimal("10"),
            quantity=0,
            sale_price_per_piece=Decimal("20"),
            quantity_sold=0,
            hours=0,
            minutes=0,
            extra_cost=Decimal("0"),
            tax_percent=Decimal("0"),
        )

        with self.assertRaisesRegex(ValueError, "quantidade"):
            calculate_pricing(values)


if __name__ == "__main__":
    unittest.main()
