import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from calculadora_precificacao import (
    Client,
    ExpenseItem,
    Filament,
    PricingInputs,
    SavedBudget,
    SaleRecord,
    build_budgets_pdf,
    calculate_pricing,
    available_sales_report_periods,
    build_sales_report_pdf,
    budget_display_order,
    budget_quantity_after_edit,
    calculate_total_expenses,
    calculate_sales_profit_report,
    client_purchase_history,
    client_display_order,
    client_record_from_dict,
    client_record_to_dict,
    create_client_record,
    create_sale_record,
    delete_sale_record,
    find_budget_by_name,
    expense_display_order,
    format_currency,
    format_piece_dimensions,
    format_quantity,
    _next_table_item,
    normalize_piece_dimensions,
    filament_display_order,
    parse_decimal,
    saved_budget_from_dict,
    saved_budget_to_dict,
    sale_record_from_dict,
    sale_record_to_dict,
    update_expense_item,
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


class TableNavigationTests(unittest.TestCase):
    def test_moves_to_adjacent_visible_row_and_stops_at_boundaries(self) -> None:
        rows = ["a", "b", "c"]

        self.assertEqual(_next_table_item(rows, None, 1), "a")
        self.assertEqual(_next_table_item(rows, None, -1), "c")
        self.assertEqual(_next_table_item(rows, "a", 1), "b")
        self.assertEqual(_next_table_item(rows, "c", 1), "c")
        self.assertEqual(_next_table_item(rows, "a", -1), "a")
        self.assertIsNone(_next_table_item([], None, 1))


class TableDisplayOrderTests(unittest.TestCase):
    def test_sorts_clients_and_expenses_alphabetically(self) -> None:
        clients = [
            Client("Zebra", "", "", ""),
            Client("Ágata", "", "", ""),
            Client("Beta", "", "", ""),
            Client("abacaxi", "", "", ""),
        ]
        expenses = [
            ExpenseItem("Zebra", Decimal(1), 1, 1),
            ExpenseItem("Água", Decimal(1), 1, 1),
            ExpenseItem("Beta", Decimal(1), 1, 1),
            ExpenseItem("abacaxi", Decimal(1), 1, 1),
        ]

        self.assertEqual(client_display_order(clients), [3, 1, 2, 0])
        self.assertEqual(expense_display_order(expenses), [3, 1, 2, 0])


class ExpenseTotalTests(unittest.TestCase):
    def test_sums_registered_expense_values_even_when_stock_is_used(self) -> None:
        items = [
            ExpenseItem("Filamento", Decimal("80.00"), 0, 2),
            ExpenseItem("Embalagem", Decimal("25.50"), 3, 3),
        ]

        self.assertEqual(calculate_total_expenses(items), Decimal("105.50"))
        self.assertEqual(calculate_total_expenses([]), Decimal(0))


class ExpenseItemEditTests(unittest.TestCase):
    def test_edits_exhausted_item_and_preserves_original_unit_quantity(self) -> None:
        original = ExpenseItem("Filamento", Decimal("60"), 0, 3)

        updated = update_expense_item(
            original,
            "  Filamento novo  ",
            "75,00",
            "0",
        )

        self.assertEqual(updated.product_name, "Filamento novo")
        self.assertEqual(updated.stock_quantity, 0)
        self.assertEqual(updated.initial_quantity, 3)
        self.assertEqual(updated.unit_value, Decimal("25"))

    def test_expanding_stock_updates_initial_quantity(self) -> None:
        original = ExpenseItem("Filamento", Decimal("60"), 2, 3)

        updated = update_expense_item(
            original,
            "Filamento",
            "60",
            "5",
        )

        self.assertEqual(updated.initial_quantity, 5)
        self.assertEqual(updated.unit_value, Decimal("12"))


class CalculatePricingTests(unittest.TestCase):
    def test_filament_with_zero_quantity_is_inactive(self) -> None:
        exhausted = Filament("Preto", "Marca", Decimal("0"), active=True)
        available = Filament("Azul", "Marca", Decimal("0.5"), active=True)

        self.assertFalse(exhausted.active)
        self.assertTrue(available.active)

    def test_filament_can_be_reactivated_by_positive_quantity(self) -> None:
        reactivated = Filament("Verde", "Marca", Decimal("1"), active=True)

        self.assertTrue(reactivated.active)

    def test_inactive_filaments_are_sorted_at_the_end(self) -> None:
        filaments = [
            Filament("Preto", "Marca A", Decimal("100"), active=True),
            Filament("Azul", "Marca B", Decimal("0"), active=False),
            Filament("Branco", "Marca C", Decimal("50"), active=True),
            Filament("Vermelho", "Marca D", Decimal("0"), active=False),
        ]

        self.assertEqual(
            filament_display_order(filaments),
            [0, 2, 1, 3],
        )

    def test_calculates_total_and_cost_per_piece(self) -> None:
        values = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )

        result = calculate_pricing(values)

        self.assertEqual(result.filament_cost, Decimal("25"))
        self.assertEqual(result.energy_cost, Decimal("5.0"))
        self.assertEqual(result.maintenance_cost, Decimal("2.5"))
        self.assertEqual(result.failure_reserve_cost, Decimal("4.25"))
        self.assertEqual(result.subtotal, Decimal("46.75"))
        self.assertEqual(result.tax_cost, Decimal("4.675"))
        self.assertEqual(result.total_cost, Decimal("51.425"))
        self.assertEqual(result.cost_per_piece, Decimal("10.285"))
        self.assertEqual(result.total_profit, result.profit_per_piece * 5)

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
            pricing_inputs=inputs,
            dimensions="10 x 20 x 30",
        )

        restored = saved_budget_from_dict(saved_budget_to_dict(budget))

        self.assertEqual(restored, budget)

    def test_reads_legacy_sold_quantity_as_all_pieces_for_total_profit(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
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
            pricing_inputs=inputs,
        )
        stored_budget = saved_budget_to_dict(budget)
        pricing_data = stored_budget["pricing_inputs"]
        result_data = stored_budget["result"]
        self.assertIsInstance(pricing_data, dict)
        self.assertIsInstance(result_data, dict)
        pricing_data["quantity_sold"] = 2
        result_data["total_profit"] = str(
            calculate_pricing(inputs).profit_per_piece * 2
        )

        restored = saved_budget_from_dict(stored_budget)

        self.assertEqual(
            restored.result.total_profit,
            restored.result.profit_per_piece * inputs.quantity,
        )
        self.assertNotIn("quantity_sold", saved_budget_to_dict(restored)["pricing_inputs"])

    def test_round_trips_sale_price_and_piece_quantity(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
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

    def test_finds_duplicate_budget_names_case_insensitively(self) -> None:
        result = calculate_pricing(
            PricingInputs(
                filament_price_per_kg=Decimal("100"),
                energy_cost_per_hour=Decimal("2"),
                filament_grams=Decimal("250"),
                quantity=5,
                sale_price_per_piece=Decimal("20"),
                hours=2,
                minutes=30,
                extra_cost=Decimal("10"),
                tax_percent=Decimal("10"),
            )
        )
        budget = SavedBudget("Vaso", result)

        self.assertEqual(find_budget_by_name([budget], " vaso "), 0)
        self.assertIsNone(
            find_budget_by_name([budget], "VASO", exclude_budget_id=budget.budget_id)
        )

    def test_reads_saved_budget_without_product_image(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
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

    def test_reads_legacy_budget_without_pricing_inputs(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        budget_data = saved_budget_to_dict(
            SavedBudget("Vaso", calculate_pricing(inputs))
        )
        budget_data.pop("pricing_inputs")
        budget_data.pop("dimensions")

        restored = saved_budget_from_dict(budget_data)

        self.assertIsNone(restored.pricing_inputs)
        self.assertIsNone(restored.dimensions)

    def test_normalizes_dimensions_in_width_length_height_order(self) -> None:
        self.assertEqual(normalize_piece_dimensions("10 X 20 x 30"), "10 x 20 x 30")
        self.assertEqual(
            normalize_piece_dimensions(" 10 cm × 20 cm × 30 cm "),
            "10 cm x 20 cm x 30 cm",
        )
        with self.assertRaisesRegex(ValueError, "largura x comprimento x altura"):
            normalize_piece_dimensions("10 x 20")

    def test_formats_dimensions_with_centimeters_without_duplicating_unit(self) -> None:
        self.assertEqual(
            format_piece_dimensions("10 x 20 x 30"),
            "10 cm x 20 cm x 30 cm",
        )
        self.assertEqual(
            format_piece_dimensions("10 cm x 20 CM x 30 cm"),
            "10 cm x 20 cm x 30 cm",
        )

    def test_preserves_sold_quantity_when_editing_budget_stock(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        budget = SavedBudget(
            "Vaso",
            calculate_pricing(inputs),
            quantity=3,
            pricing_inputs=inputs,
        )

        self.assertEqual(budget_quantity_after_edit(budget, 8), 6)
        self.assertEqual(budget_quantity_after_edit(budget, 2), 0)
        with self.assertRaisesRegex(ValueError, "menor que a quantidade já vendida"):
            budget_quantity_after_edit(budget, 1)

    def test_registers_sale_and_decreases_available_quantity(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=5,
            sale_price_per_piece=Decimal("20"),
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
            sale_price_per_piece=Decimal("18.50"),
        )
        restored_sale = sale_record_from_dict(sale_record_to_dict(sale))

        self.assertEqual(updated_budget.quantity, 3)
        self.assertEqual(sale.sale_price_per_piece, Decimal("18.50"))
        self.assertEqual(sale.total_value, Decimal("37.00"))
        self.assertEqual(
            sale.production_cost_per_piece,
            budget.result.cost_per_piece,
        )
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
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
            packaging_cost=Decimal("5"),
        )

        result = calculate_pricing(values)

        self.assertEqual(result.packaging_cost, Decimal("5"))
        self.assertEqual(result.maintenance_cost, Decimal("2.5"))
        self.assertEqual(result.failure_reserve_cost, Decimal("4.75"))
        self.assertEqual(result.subtotal, Decimal("52.25"))
        self.assertEqual(result.tax_cost, Decimal("5.225"))
        self.assertEqual(result.total_cost, Decimal("57.475"))

    def test_rejects_zero_quantity(self) -> None:
        values = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("1"),
            filament_grams=Decimal("10"),
            quantity=0,
            sale_price_per_piece=Decimal("20"),
            hours=0,
            minutes=0,
            extra_cost=Decimal("0"),
            tax_percent=Decimal("0"),
        )

        with self.assertRaisesRegex(ValueError, "quantidade"):
            calculate_pricing(values)


class SalesProfitReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sales = [
            SaleRecord(
                "Vaso",
                2,
                Decimal("10"),
                Decimal("20"),
                3,
                "2026-03-15T12:00:00-03:00",
                production_cost_per_piece=Decimal("5"),
            ),
            SaleRecord(
                "Cachepô",
                3,
                Decimal("15"),
                Decimal("45"),
                2,
                "2026-11-10T12:00:00-03:00",
                production_cost_per_piece=Decimal("7"),
            ),
        ]

    def test_lists_only_months_and_years_with_sales(self) -> None:
        available_periods = {
            (period_type, period_value)
            for period_type, period_value, _label in available_sales_report_periods(
                self.sales
            )
        }

        self.assertEqual(
            available_periods,
            {
                ("year", "2026"),
                ("month", "2026-03"),
                ("month", "2026-11"),
            },
        )

    def test_calculates_profit_for_selected_month_and_year(self) -> None:
        month_report = calculate_sales_profit_report(
            self.sales,
            [],
            "month",
            "2026-03",
        )
        year_report = calculate_sales_profit_report(
            self.sales,
            [],
            "year",
            "2026",
        )

        self.assertEqual(month_report.revenue, Decimal("20"))
        self.assertEqual(month_report.production_cost, Decimal("10"))
        self.assertEqual(month_report.profit, Decimal("10"))
        self.assertEqual(year_report.revenue, Decimal("65"))
        self.assertEqual(year_report.production_cost, Decimal("31"))
        self.assertEqual(year_report.profit, Decimal("34"))
        self.assertEqual(len(year_report.monthly_breakdown), 12)
        march_report = year_report.monthly_breakdown[2]
        self.assertEqual(march_report.revenue, Decimal("20"))
        self.assertEqual(march_report.production_cost, Decimal("10"))
        self.assertEqual(march_report.profit, Decimal("10"))
        self.assertEqual(year_report.monthly_breakdown[0].revenue, Decimal(0))

    def test_exports_selected_sales_report_as_pdf(self) -> None:
        report = calculate_sales_profit_report(
            self.sales,
            [],
            "month",
            "2026-03",
        )

        pdf = build_sales_report_pdf(report, "Março de 2026")

        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertTrue(pdf.endswith(b"%%EOF\n"))
        self.assertIn(b"FORJA NOBRE", pdf)
        self.assertIn(b"(3D) Tj", pdf)
        self.assertIn(b"/Logo Do", pdf)
        self.assertIn(b"/Subtype /Image", pdf)
        self.assertIn(b"/DCTDecode", pdf)
        self.assertIn(b"0 0 0.5451 rg", pdf)
        self.assertIn(b"0 0 0 rg", pdf)
        self.assertNotIn(b"PRECIFICA", pdf)
        self.assertIn(b"Mar\xe7o de 2026", pdf)
        self.assertIn(b"Lucro: R$ 10,00", pdf)

        annual_report = calculate_sales_profit_report(
            self.sales,
            [],
            "year",
            "2026",
        )
        annual_pdf = build_sales_report_pdf(annual_report, "Ano 2026")

        self.assertIn(b"Total anual vendido: R$ 65,00", annual_pdf)
        self.assertIn(b"Janeiro: vendido R$ 0,00", annual_pdf)
        self.assertIn(b"Novembro: vendido R$ 45,00", annual_pdf)

    def test_exports_all_budgets_and_sale_prices_across_pages(self) -> None:
        result = calculate_pricing(
            PricingInputs(
                filament_price_per_kg=Decimal("100"),
                energy_cost_per_hour=Decimal("2"),
                filament_grams=Decimal("100"),
                quantity=1,
                sale_price_per_piece=Decimal("20"),
                hours=1,
                minutes=0,
                extra_cost=Decimal(0),
                tax_percent=Decimal(0),
            )
        )
        budgets = [
            SavedBudget(
                f"Peça {index}",
                result,
                sale_price_per_piece=(
                    None if index == 2 else Decimal(index * 10)
                ),
                quantity=index,
                dimensions=f"{index} x {index + 1} x {index + 2}",
            )
            for index in range(40)
        ]

        pdf = build_budgets_pdf(budgets)

        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertIn(b"TABELA DE PRE\xc7OS", pdf)
        self.assertIn(b"Pe\xe7a 0", pdf)
        self.assertIn(b"Pe\xe7a 39", pdf)
        self.assertIn(b"R$ 10,00", pdf)
        self.assertIn(
            r"Medidas\(Largura x Comprimento x Altura".encode("cp1252"),
            pdf,
        )
        self.assertIn(b"0 cm x 1 cm x 2 cm", pdf)
        self.assertIn(b"N\xe3o informado", pdf)
        self.assertNotIn(b"Quantidade", pdf)
        self.assertGreater(pdf.count(b"/Type /Page /Parent 2 0 R"), 1)

    def test_embeds_budget_photo_below_piece_name_with_original_aspect_ratio(
        self,
    ) -> None:
        result = calculate_pricing(
            PricingInputs(
                filament_price_per_kg=Decimal("100"),
                energy_cost_per_hour=Decimal("2"),
                filament_grams=Decimal("100"),
                quantity=1,
                sale_price_per_piece=Decimal("20"),
                hours=1,
                minutes=0,
                extra_cost=Decimal(0),
                tax_percent=Decimal(0),
            )
        )
        with TemporaryDirectory() as directory:
            Image.new("RGB", (40, 20), color=(200, 30, 40)).save(
                Path(directory) / "product.png"
            )
            budget = SavedBudget(
                "Vaso",
                result,
                image_filename="product.png",
                dimensions="10 x 20 x 30",
            )

            pdf = build_budgets_pdf([budget], Path(directory))

        self.assertIn(b"/Subtype /Image /Width 500 /Height 250", pdf)
        self.assertIn(b"/ProductImage0 Do", pdf)
        self.assertLess(pdf.index(b"(Vaso) Tj"), pdf.index(b"/ProductImage0 Do"))
        self.assertIn(b"q 500 0 0 250 47.5 416 cm /ProductImage0 Do Q", pdf)
        self.assertIn(b"50 404 m 545 404 l S", pdf)
        self.assertIn(b"/DCTDecode", pdf)

    def test_uses_linked_budget_cost_for_older_sales(self) -> None:
        inputs = PricingInputs(
            filament_price_per_kg=Decimal("100"),
            energy_cost_per_hour=Decimal("2"),
            filament_grams=Decimal("250"),
            quantity=1,
            sale_price_per_piece=Decimal("20"),
            hours=2,
            minutes=30,
            extra_cost=Decimal("10"),
            tax_percent=Decimal("10"),
        )
        budget = SavedBudget(
            "Vaso",
            calculate_pricing(inputs),
            sale_price_per_piece=Decimal("20"),
            quantity=0,
            budget_id="legacy-budget",
        )
        older_sale = SaleRecord(
            "Vaso",
            1,
            Decimal("20"),
            Decimal("20"),
            0,
            "2026-03-15T12:00:00-03:00",
            budget_id=budget.budget_id,
        )

        report = calculate_sales_profit_report(
            [older_sale],
            [budget],
            "month",
            "2026-03",
        )

        self.assertEqual(report.production_cost, budget.result.cost_per_piece)
        self.assertEqual(
            report.profit,
            Decimal("20") - budget.result.cost_per_piece,
        )
        self.assertEqual(report.sales_without_cost, 0)


if __name__ == "__main__":
    unittest.main()
