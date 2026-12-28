from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import textwrap
import unicodedata
import uuid
import webbrowser
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
from tkinter import ttk
from typing import TypeVar

from updater import UpdateError, UpdateRelease, download_update, find_update


try:
    APP_VERSION = Path(__file__).resolve().with_name("VERSION").read_text(
        encoding="ascii"
    ).strip()
except OSError as error:
    raise RuntimeError("Não foi possível carregar a versão do aplicativo.") from error


BG = "#081321"
SURFACE = "#102033"
SURFACE_LIGHT = "#14263a"
TEXT = "#e7ebf5"
MUTED = "#9aaec2"
ACCENT = "#62b6ff"
ACCENT_DARK = "#0b1c2f"
BUDGET_PDF_IMAGE_SIZE = 500
BUDGET_PDF_IMAGE_GAP = 12
TABLE_SCROLL_INCREMENT = 32
PROFIT_DARK = "#102a43"
PROFIT_ACCENT = "#b7e0ff"
DANGER = "#ff7d86"
BORDER = "#26384b"
ENTRY_BG = "#ffffff"
ENTRY_FG = "#111111"
ADD_FILAMENT_BRAND_OPTION = "Adicionar nova marca..."
TableItem = TypeVar("TableItem", int, str)


def _resource_path(filename: str) -> Path:
    bundle_directory = getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)
    return Path(bundle_directory) / filename


def _matches_selected_filters(
    values: tuple[str, ...],
    filters: dict[int, set[str]],
) -> bool:
    if any(column < 0 or column >= len(values) for column in filters):
        raise ValueError("Índice de coluna de filtro inválido.")
    return all(values[column] in selected for column, selected in filters.items())


def _next_table_item(
    items: list[TableItem],
    selected_item: TableItem | None,
    direction: int,
) -> TableItem | None:
    if not items:
        return None
    if selected_item not in items:
        return items[0] if direction > 0 else items[-1]
    current_index = items.index(selected_item)
    next_index = max(0, min(len(items) - 1, current_index + direction))
    return items[next_index]


def _alphabetical_sort_key(value: str) -> str:
    normalized = unicodedata.normalize(
        "NFKD",
        value.strip().casefold(),
    )
    return "".join(
        character
        for character in normalized
        if not unicodedata.combining(character)
    )


@dataclass(frozen=True)
class PricingInputs:
    filament_price_per_kg: Decimal
    energy_cost_per_hour: Decimal
    filament_grams: Decimal
    quantity: int
    sale_price_per_piece: Decimal
    hours: int
    minutes: int
    extra_cost: Decimal
    tax_percent: Decimal
    packaging_cost: Decimal = Decimal(0)


@dataclass(frozen=True)
class PricingResult:
    filament_cost: Decimal
    energy_cost: Decimal
    maintenance_cost: Decimal
    extra_cost: Decimal
    packaging_cost: Decimal
    failure_reserve_cost: Decimal
    subtotal: Decimal
    tax_cost: Decimal
    total_cost: Decimal
    cost_per_piece: Decimal
    profit_per_piece: Decimal
    total_profit: Decimal


@dataclass(frozen=True)
class Filament:
    color: str
    brand: str
    quantity: Decimal
    active: bool = True

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            object.__setattr__(self, "active", False)


@dataclass(frozen=True)
class ExpenseItem:
    product_name: str
    total_value: Decimal
    stock_quantity: int
    initial_quantity: int

    @property
    def unit_value(self) -> Decimal | None:
        if self.initial_quantity == 0:
            return None
        return self.total_value / Decimal(self.initial_quantity)


def calculate_total_expenses(items: list[ExpenseItem]) -> Decimal:
    return sum((item.total_value for item in items), Decimal(0))


@dataclass(frozen=True)
class SavedBudget:
    piece_name: str
    result: PricingResult
    image_filename: str | None = None
    sale_price_per_piece: Decimal | None = None
    quantity: int | None = None
    budget_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    pricing_inputs: PricingInputs | None = None
    dimensions: str | None = None


@dataclass(frozen=True)
class SaleRecord:
    piece_name: str
    quantity_sold: int
    sale_price_per_piece: Decimal
    total_value: Decimal
    remaining_quantity: int
    sold_at: str
    budget_id: str | None = None
    customer_name: str | None = None
    customer_email: str | None = None
    customer_id: str | None = None
    production_cost_per_piece: Decimal | None = None


@dataclass(frozen=True)
class MonthlySalesProfitReport:
    month: int
    revenue: Decimal
    production_cost: Decimal
    profit: Decimal
    sales_without_cost: int


@dataclass(frozen=True)
class SalesProfitReport:
    revenue: Decimal
    production_cost: Decimal
    profit: Decimal
    sales_without_cost: int
    monthly_breakdown: tuple[MonthlySalesProfitReport, ...] = ()


SALES_REPORT_MONTH_NAMES = (
    "Janeiro",
    "Fevereiro",
    "Março",
    "Abril",
    "Maio",
    "Junho",
    "Julho",
    "Agosto",
    "Setembro",
    "Outubro",
    "Novembro",
    "Dezembro",
)


@dataclass(frozen=True)
class Client:
    full_name: str
    email: str
    phone: str
    birthday: str
    client_id: str = field(default_factory=lambda: uuid.uuid4().hex)


def format_client_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 11 and digits[2] == "9":
        return f"({digits[:2]}){digits[2:7]}-{digits[7:]}"
    return phone.strip()


def format_client_birthday(birthday: str) -> str:
    digits = re.sub(r"\D", "", birthday)
    date_format = {6: "%d%m%y", 8: "%d%m%Y"}.get(len(digits))
    if date_format is None:
        return birthday.strip()
    try:
        parsed_date = datetime.strptime(digits, date_format).date()
    except ValueError:
        return birthday.strip()
    return parsed_date.strftime("%d/%m/%Y")


def create_client_record(
    full_name: str,
    email: str,
    phone: str,
    birthday: str,
    client_id: str | None = None,
    *,
    allow_legacy_phone: bool = False,
) -> Client:
    full_name = full_name.strip()
    email = email.strip().casefold()
    phone = format_client_phone(phone)
    birthday = format_client_birthday(birthday)
    if not full_name:
        raise ValueError("Preencha o nome completo do cliente.")
    email_parts = email.partition("@")
    if not email or (
        email.count("@") != 1
        or not email_parts[0]
        or any(character.isspace() for character in email)
        or "." not in email_parts[2]
        or email_parts[2].startswith(".")
        or email_parts[2].endswith(".")
    ):
        raise ValueError("Informe um e-mail válido.")
    if not phone:
        raise ValueError("Preencha o telefone do cliente.")
    if (
        not allow_legacy_phone
        and re.fullmatch(r"\([0-9]{2}\)9[0-9]{4}-[0-9]{4}", phone) is None
    ):
        raise ValueError("Informe um telefone celular com DDD e 11 dígitos.")
    if not birthday:
        raise ValueError("Preencha a data de aniversário.")
    try:
        birthday_date = datetime.strptime(birthday, "%d/%m/%Y").date()
    except ValueError as error:
        raise ValueError("Informe a data de aniversário no formato DD/MM/AAAA.") from error
    if birthday_date > date.today():
        raise ValueError("A data de aniversário não pode ser futura.")
    if client_id is not None and not client_id:
        raise ValueError("Identificador de cliente inválido.")
    return Client(
        full_name,
        email,
        phone,
        birthday_date.isoformat(),
        client_id or uuid.uuid4().hex,
    )


def client_record_to_dict(client: Client) -> dict[str, str]:
    return {
        "full_name": client.full_name,
        "email": client.email,
        "phone": client.phone,
        "birthday": client.birthday,
        "client_id": client.client_id,
    }


def client_record_from_dict(data: object) -> Client:
    if not isinstance(data, dict):
        raise ValueError("Registro de cliente inválido.")
    values = (data.get("full_name"), data.get("email"), data.get("phone"), data.get("birthday"))
    client_id = data.get("client_id")
    if (
        any(not isinstance(value, str) for value in values)
        or not isinstance(client_id, str)
        or not client_id
    ):
        raise ValueError("Dados do cliente inválidos.")
    full_name, email, phone, birthday = values
    try:
        birthday_date = date.fromisoformat(birthday)
    except ValueError as error:
        raise ValueError("Data de aniversário salva inválida.") from error
    return create_client_record(
        full_name,
        email,
        phone,
        birthday_date.strftime("%d/%m/%Y"),
        client_id,
        allow_legacy_phone=True,
    )


def saved_budget_to_dict(budget: SavedBudget) -> dict[str, object]:
    return {
        "piece_name": budget.piece_name,
        "result": {key: str(value) for key, value in asdict(budget.result).items()},
        "image_filename": budget.image_filename,
        "sale_price_per_piece": (
            str(budget.sale_price_per_piece)
            if budget.sale_price_per_piece is not None
            else None
        ),
        "quantity": budget.quantity,
        "budget_id": budget.budget_id,
        "dimensions": budget.dimensions,
        "pricing_inputs": (
            {
                key: str(value) if isinstance(value, Decimal) else value
                for key, value in asdict(budget.pricing_inputs).items()
            }
            if budget.pricing_inputs is not None
            else None
        ),
    }


def normalize_piece_dimensions(value: str) -> str:
    parts = value.lower().replace("×", "x").split("x")
    if len(parts) != 3 or any(not part.strip() for part in parts):
        raise ValueError(
            "Informe as medidas no formato largura x comprimento x altura."
        )
    return " x ".join(part.strip() for part in parts)


def format_piece_dimensions(value: str) -> str:
    parts = value.split("x")
    formatted_parts = []
    for part in parts:
        measurement = part.strip()
        if measurement.casefold().endswith("cm"):
            measurement = measurement[:-2].rstrip()
        formatted_parts.append(f"{measurement} cm")
    return " x ".join(formatted_parts)


def has_valid_piece_dimensions(value: str | None) -> bool:
    if not value:
        return False
    normalized = value.lower().replace("×", "x")
    parts = normalized.split("x")
    if len(parts) != 3:
        return False
    measurements: list[Decimal] = []
    for part in parts:
        measurement = re.sub(r"[^\d,.\-]", "", part.strip())
        measurement = measurement.replace(".", "").replace(",", ".")
        try:
            parsed = Decimal(measurement)
        except InvalidOperation:
            return False
        if not parsed.is_finite() or parsed <= 0:
            return False
        measurements.append(parsed)
    return all(measurement > 0 for measurement in measurements)


def find_budget_by_name(
    budgets: list[SavedBudget],
    piece_name: str,
    exclude_budget_id: str | None = None,
) -> int | None:
    normalized_name = piece_name.strip().casefold()
    return next(
        (
            index
            for index, budget in enumerate(budgets)
            if budget.budget_id != exclude_budget_id
            and budget.piece_name.strip().casefold() == normalized_name
        ),
        None,
    )


def pricing_inputs_from_dict(data: object) -> PricingInputs | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("Dados de precificação do orçamento inválidos.")

    decimal_fields = (
        "filament_price_per_kg",
        "energy_cost_per_hour",
        "filament_grams",
        "sale_price_per_piece",
        "extra_cost",
        "tax_percent",
        "packaging_cost",
    )
    decimal_values: dict[str, Decimal] = {}
    try:
        for key in decimal_fields:
            value = Decimal(str(data.get(key, "0" if key == "packaging_cost" else "")))
            if not value.is_finite():
                raise ValueError("Dados de precificação do orçamento inválidos.")
            decimal_values[key] = value
    except InvalidOperation as error:
        raise ValueError("Dados de precificação do orçamento inválidos.") from error

    legacy_quantity_sold = data.get("quantity_sold")
    if "quantity_sold" in data and (
        not isinstance(legacy_quantity_sold, int)
        or isinstance(legacy_quantity_sold, bool)
        or legacy_quantity_sold < 0
    ):
        raise ValueError("Dados de precificação do orçamento inválidos.")

    integer_fields = ("quantity", "hours", "minutes")
    integer_values: dict[str, int] = {}
    for key in integer_fields:
        value = data.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError("Dados de precificação do orçamento inválidos.")
        integer_values[key] = value

    inputs = PricingInputs(**decimal_values, **integer_values)
    try:
        calculate_pricing(inputs)
    except ValueError as error:
        raise ValueError("Dados de precificação do orçamento inválidos.") from error
    return inputs


def saved_budget_from_dict(data: object) -> SavedBudget:
    if not isinstance(data, dict) or not isinstance(data.get("piece_name"), str):
        raise ValueError("Registro de orçamento inválido.")
    result_data = data.get("result")
    if not isinstance(result_data, dict):
        raise ValueError("Resumo do orçamento inválido.")
    result = PricingResult(
        **{
            key: Decimal(str(result_data[key]))
            for key in PricingResult.__dataclass_fields__
        }
    )
    if any(not value.is_finite() for value in asdict(result).values()):
        raise ValueError("O resumo do orçamento contém valores inválidos.")
    image_filename = data.get("image_filename")
    if image_filename is not None and (
        not isinstance(image_filename, str)
        or Path(image_filename).name != image_filename
    ):
        raise ValueError("Nome de arquivo da imagem inválido.")
    sale_price_value = data.get("sale_price_per_piece")
    sale_price_per_piece = (
        Decimal(str(sale_price_value)) if sale_price_value is not None else None
    )
    if sale_price_per_piece is not None and not sale_price_per_piece.is_finite():
        raise ValueError("Valor de venda por unidade inválido.")
    quantity_value = data.get("quantity")
    if quantity_value is not None and (
        not isinstance(quantity_value, int) or isinstance(quantity_value, bool) or quantity_value < 0
    ):
        raise ValueError("Quantidade de peças inválida.")
    budget_id = data.get("budget_id")
    if budget_id is None:
        budget_id = uuid.uuid4().hex
    if not isinstance(budget_id, str) or not budget_id:
        raise ValueError("Identificador de orçamento inválido.")
    dimensions_value = data.get("dimensions")
    if dimensions_value is not None and not isinstance(dimensions_value, str):
        raise ValueError("Medidas da peça inválidas.")
    dimensions = dimensions_value.strip() if isinstance(dimensions_value, str) else None
    pricing_inputs = pricing_inputs_from_dict(data.get("pricing_inputs"))
    if pricing_inputs is not None:
        result = replace(
            result,
            total_profit=(
                result.profit_per_piece * Decimal(pricing_inputs.quantity)
            ),
        )

    return SavedBudget(
        piece_name=data["piece_name"],
        result=result,
        image_filename=image_filename,
        sale_price_per_piece=sale_price_per_piece,
        quantity=quantity_value,
        budget_id=budget_id,
        pricing_inputs=pricing_inputs,
        dimensions=dimensions or None,
    )


def budget_quantity_after_edit(budget: SavedBudget, new_quantity: int) -> int | None:
    if budget.quantity is None:
        return None
    if budget.pricing_inputs is None:
        raise ValueError("Este orçamento não possui os dados originais de precificação.")
    sold_quantity = max(0, budget.pricing_inputs.quantity - budget.quantity)
    if new_quantity < sold_quantity:
        raise ValueError(
            "A quantidade do lote não pode ser menor que a quantidade já vendida."
        )
    return new_quantity - sold_quantity


def sale_record_to_dict(sale: SaleRecord) -> dict[str, object]:
    return {
        "piece_name": sale.piece_name,
        "quantity_sold": sale.quantity_sold,
        "sale_price_per_piece": str(sale.sale_price_per_piece),
        "total_value": str(sale.total_value),
        "remaining_quantity": sale.remaining_quantity,
        "sold_at": sale.sold_at,
        "budget_id": sale.budget_id,
        "customer_name": sale.customer_name,
        "customer_email": sale.customer_email,
        "customer_id": sale.customer_id,
        "production_cost_per_piece": (
            str(sale.production_cost_per_piece)
            if sale.production_cost_per_piece is not None
            else None
        ),
    }


def sale_record_from_dict(data: object) -> SaleRecord:
    if not isinstance(data, dict) or not isinstance(data.get("piece_name"), str):
        raise ValueError("Registro de venda inválido.")
    quantity_sold = data.get("quantity_sold")
    remaining_quantity = data.get("remaining_quantity")
    if (
        not isinstance(quantity_sold, int)
        or isinstance(quantity_sold, bool)
        or quantity_sold <= 0
        or not isinstance(remaining_quantity, int)
        or isinstance(remaining_quantity, bool)
        or remaining_quantity < 0
    ):
        raise ValueError("Quantidade do registro de venda inválida.")
    sale_price = Decimal(str(data.get("sale_price_per_piece")))
    total_value = Decimal(str(data.get("total_value")))
    production_cost_value = data.get("production_cost_per_piece")
    production_cost_per_piece = (
        Decimal(str(production_cost_value))
        if production_cost_value is not None
        else None
    )
    sold_at = data.get("sold_at")
    if (
        not sale_price.is_finite()
        or not total_value.is_finite()
        or sale_price < 0
        or total_value < 0
        or (
            production_cost_per_piece is not None
            and (
                not production_cost_per_piece.is_finite()
                or production_cost_per_piece < 0
            )
        )
        or not isinstance(sold_at, str)
    ):
        raise ValueError("Valores do registro de venda inválidos.")
    datetime.fromisoformat(sold_at)
    if total_value != sale_price * quantity_sold:
        raise ValueError("Total do registro de venda inválido.")
    budget_id = data.get("budget_id")
    if budget_id is not None and (not isinstance(budget_id, str) or not budget_id):
        raise ValueError("Identificador do orçamento da venda inválido.")
    customer_name = data.get("customer_name")
    customer_email = data.get("customer_email")
    customer_id = data.get("customer_id")
    if (
        (customer_name is not None and (
            not isinstance(customer_name, str) or not customer_name.strip()
        ))
        or (customer_email is not None and (
            not isinstance(customer_email, str) or not customer_email.strip()
        ))
        or ((customer_name is None) != (customer_email is None))
        or (customer_id is not None and customer_name is None)
        or (customer_id is not None and (
            not isinstance(customer_id, str) or not customer_id
        ))
    ):
        raise ValueError("Cliente do registro de venda inválido.")
    return SaleRecord(
        data["piece_name"],
        quantity_sold,
        sale_price,
        total_value,
        remaining_quantity,
        sold_at,
        budget_id,
        customer_name,
        customer_email,
        customer_id,
        production_cost_per_piece,
    )


def create_sale_record(
    budget: SavedBudget,
    quantity_sold: int,
    sold_at: str | None = None,
    client: Client | None = None,
    sale_price_per_piece: Decimal | None = None,
) -> tuple[SavedBudget, SaleRecord]:
    if not isinstance(quantity_sold, int) or isinstance(quantity_sold, bool):
        raise ValueError("Informe uma quantidade inteira.")
    if quantity_sold <= 0:
        raise ValueError("A quantidade vendida deve ser maior que zero.")
    if budget.quantity is None:
        raise ValueError("Este orçamento não possui quantidade cadastrada.")
    if quantity_sold > budget.quantity:
        raise ValueError("A quantidade vendida não pode exceder o estoque disponível.")
    if budget.sale_price_per_piece is None:
        raise ValueError("Este orçamento não possui valor de venda por unidade.")
    actual_sale_price = (
        budget.sale_price_per_piece
        if sale_price_per_piece is None
        else sale_price_per_piece
    )
    if not isinstance(actual_sale_price, Decimal) or not actual_sale_price.is_finite():
        raise ValueError("Informe um valor real de venda válido.")
    if actual_sale_price < 0:
        raise ValueError("O valor real de venda não pode ser negativo.")

    remaining_quantity = budget.quantity - quantity_sold
    sale = SaleRecord(
        piece_name=budget.piece_name,
        quantity_sold=quantity_sold,
        sale_price_per_piece=actual_sale_price,
        total_value=actual_sale_price * quantity_sold,
        remaining_quantity=remaining_quantity,
        sold_at=sold_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        budget_id=budget.budget_id,
        customer_name=client.full_name if client is not None else None,
        customer_email=client.email if client is not None else None,
        customer_id=client.client_id if client is not None else None,
        production_cost_per_piece=budget.result.cost_per_piece,
    )
    return replace(budget, quantity=remaining_quantity), sale


def available_sales_report_periods(
    sales: list[SaleRecord],
) -> list[tuple[str, str, str]]:
    months: set[str] = set()
    years: set[str] = set()
    for sale in sales:
        sold_at = datetime.fromisoformat(sale.sold_at).astimezone()
        year = f"{sold_at.year:04d}"
        years.add(year)
        months.add(f"{year}-{sold_at.month:02d}")

    periods = [
        ("year", year, f"Ano {year}")
        for year in years
    ]
    periods.extend(
        (
            "month",
            month,
            f"{SALES_REPORT_MONTH_NAMES[int(month[5:]) - 1]} de {month[:4]}",
        )
        for month in months
    )
    return sorted(
        periods,
        key=lambda period: (
            period[1][:4],
            period[1][5:7] if period[0] == "month" else "00",
        ),
        reverse=True,
    )


def calculate_sales_profit_report(
    sales: list[SaleRecord],
    budgets: list[SavedBudget],
    period_type: str,
    period_value: str,
) -> SalesProfitReport:
    if period_type not in {"month", "year"}:
        raise ValueError("Selecione um período válido para o relatório.")

    budget_costs = {
        budget.budget_id: budget.result.cost_per_piece
        for budget in budgets
    }

    def calculate_period(period_sales: list[SaleRecord]) -> SalesProfitReport:
        revenue = Decimal(0)
        production_cost = Decimal(0)
        sales_without_cost = 0
        for sale in period_sales:
            revenue += sale.total_value
            cost_per_piece = sale.production_cost_per_piece
            if cost_per_piece is None and sale.budget_id is not None:
                cost_per_piece = budget_costs.get(sale.budget_id)
            if cost_per_piece is None:
                sales_without_cost += 1
                continue
            production_cost += cost_per_piece * sale.quantity_sold
        return SalesProfitReport(
            revenue=revenue,
            production_cost=production_cost,
            profit=revenue - production_cost,
            sales_without_cost=sales_without_cost,
        )

    def sales_for_month(month_value: str) -> list[SaleRecord]:
        return [
            sale
            for sale in sales
            if datetime.fromisoformat(sale.sold_at).astimezone().strftime("%Y-%m")
            == month_value
        ]

    if period_type == "month":
        return calculate_period(sales_for_month(period_value))

    try:
        selected_year = int(period_value)
    except ValueError as error:
        raise ValueError("Selecione um ano válido para o relatório.") from error
    if len(period_value) != 4 or selected_year < 1:
        raise ValueError("Selecione um ano válido para o relatório.")

    monthly_reports = []
    for month in range(1, 13):
        monthly_report = calculate_period(
            sales_for_month(f"{selected_year:04d}-{month:02d}")
        )
        monthly_reports.append(
            MonthlySalesProfitReport(
                month,
                monthly_report.revenue,
                monthly_report.production_cost,
                monthly_report.profit,
                monthly_report.sales_without_cost,
            )
        )
    monthly_breakdown = tuple(monthly_reports)
    return SalesProfitReport(
        revenue=sum(
            (month.revenue for month in monthly_breakdown),
            Decimal(0),
        ),
        production_cost=sum(
            (month.production_cost for month in monthly_breakdown),
            Decimal(0),
        ),
        profit=sum(
            (month.profit for month in monthly_breakdown),
            Decimal(0),
        ),
        sales_without_cost=sum(
            month.sales_without_cost for month in monthly_breakdown
        ),
        monthly_breakdown=monthly_breakdown,
    )


def build_sales_report_pdf(
    report: SalesProfitReport,
    period_title: str,
) -> bytes:
    lines = [
        ("RELATÓRIO DE FATURAMENTO", "F2", 18, 0),
        (f"Período: {period_title}", "F1", 12, 34),
        (
            f"{'Total anual vendido' if report.monthly_breakdown else 'Total vendido'}: "
            f"{format_currency(report.revenue)}",
            "F1",
            12,
            28,
        ),
        (
            f"{'Custo de produção anual' if report.monthly_breakdown else 'Custo de produção'}: "
            f"{format_currency(report.production_cost)}",
            "F1",
            12,
            24,
        ),
        (
            f"{'Lucro anual' if report.monthly_breakdown else 'Lucro'}: "
            f"{format_currency(report.profit)}",
            "F2",
            14,
            30,
        ),
    ]
    if report.monthly_breakdown:
        lines.append(("Detalhamento mensal", "F2", 11, 26))
        lines.extend(
            (
                (
                    f"{SALES_REPORT_MONTH_NAMES[month.month - 1]}: vendido "
                    f"{format_currency(month.revenue)} | custo "
                    f"{format_currency(month.production_cost)} | lucro "
                    f"{format_currency(month.profit)}",
                    "F1",
                    8,
                    18,
                )
                for month in report.monthly_breakdown
            )
        )
    if report.sales_without_cost:
        lines.append(
            (
                f"Lucro parcial: custo indisponível em "
                f"{report.sales_without_cost} venda(s) antiga(s).",
                "F1",
                10,
                24,
            )
        )

    logo_data = _resource_path("forja_nobre_logo_pdf.jpg").read_bytes()
    text_commands = [
        "q 52 0 0 52 50 780 cm /Logo Do Q",
        "BT /F2 17 Tf 0 0 0.5451 rg 118 807 Td (FORJA NOBRE) Tj ET",
        "BT /F2 17 Tf 0 0 0 rg 244 807 Td (3D) Tj ET",
        (
            "BT /F1 8 Tf 0 0 0 rg 118 789 Td "
            "(IMPRESS\\303O 3D) Tj ET"
        ),
        "0 0 0 RG 1 w 50 772 m 545 772 l S",
        "0 0 0 rg",
        "BT",
        "50 744 Td",
    ]
    for text, font, size, vertical_spacing in lines:
        if vertical_spacing:
            text_commands.append(f"0 -{vertical_spacing} Td")
        escaped_text = (
            text.replace("\\", "\\\\")
            .replace("(", "\\(")
            .replace(")", "\\)")
            .encode("cp1252")
        )
        text_commands.extend(
            (
                f"/{font} {size} Tf",
                f"({escaped_text.decode('cp1252')}) Tj",
            )
        )
    text_commands.append("ET")
    stream = "\n".join(text_commands).encode("cp1252")

    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> "
            b"/XObject << /Logo 7 0 R >> >> "
            b"/Contents 6 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
        b"/Encoding /WinAnsiEncoding >>",
        (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream"
        ),
        (
            f"<< /Type /XObject /Subtype /Image /Width 256 /Height 256 "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
            f"/Length {len(logo_data)} >>\nstream\n".encode("ascii")
            + logo_data
            + b"\nendstream"
        ),
    )

    return _serialize_pdf_objects(objects)


def _pdf_product_image(image_path: Path) -> tuple[bytes, int, int]:
    try:
        from PIL import Image, ImageOps
    except ImportError as error:
        raise RuntimeError(
            "Para exportar fotos no PDF, instale as dependências com "
            "`python -m pip install -r requirements.txt`."
        ) from error

    with Image.open(image_path) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
    image = ImageOps.contain(
        image,
        (BUDGET_PDF_IMAGE_SIZE, BUDGET_PDF_IMAGE_SIZE),
        method=Image.Resampling.LANCZOS,
    )
    image_width, image_height = image.size
    canvas = Image.new(
        "RGBA",
        (image_width, image_height),
        (255, 255, 255, 255),
    )
    canvas.alpha_composite(image)
    output = BytesIO()
    canvas.convert("RGB").save(output, format="JPEG", quality=85)
    return output.getvalue(), image_width, image_height


def build_budgets_pdf(
    budgets: list[SavedBudget],
    image_directory: Path | None = None,
) -> bytes:
    logo_data = _resource_path("forja_nobre_logo_pdf.jpg").read_bytes()
    ordered_budgets = list(budgets)
    image_directory = image_directory or (
        Path.home() / ".forja_nobre_3d" / "imagens_orcamentos"
    )
    product_image_data: dict[str, tuple[bytes, int, int]] = {}
    for budget in ordered_budgets:
        if budget.image_filename is None or budget.image_filename in product_image_data:
            continue
        if Path(budget.image_filename).name != budget.image_filename:
            raise ValueError("Nome de arquivo da imagem inválido.")
        product_image_data[budget.image_filename] = _pdf_product_image(
            image_directory / budget.image_filename
        )
    product_image_names = {
        filename: f"ProductImage{index}"
        for index, filename in enumerate(product_image_data)
    }

    def text_command(
        text: str,
        font: str,
        size: int,
        x: int,
        y: int,
    ) -> str:
        escaped_text = (
            text.replace("\\", "\\\\")
            .replace("(", "\\(")
            .replace(")", "\\)")
            .encode("cp1252")
            .decode("cp1252")
        )
        return (
            f"BT /{font} {size} Tf {x} {y} Td "
            f"({escaped_text}) Tj ET"
        )

    def new_page() -> tuple[list[str], int]:
        commands = [
            "q 52 0 0 52 50 780 cm /Logo Do Q",
            "0 0 0.5451 rg",
            text_command("FORJA NOBRE", "F2", 17, 118, 807),
            "0 0 0 rg",
            text_command("3D", "F2", 17, 244, 807),
            text_command("IMPRESSÃO 3D", "F1", 8, 118, 789),
            "0 0 0 RG 1 w 50 772 m 545 772 l S",
            text_command("TABELA DE PREÇOS", "F2", 15, 50, 746),
            "0 0 0 RG 0.6 w 50 722 m 545 722 l S",
            "0 0 0 rg",
            text_command("Peça", "F2", 8, 58, 706),
            text_command(
                "Medidas(Largura x Comprimento x Altura",
                "F2",
                7,
                235,
                706,
            ),
            text_command("Valor de venda unitário", "F2", 7, 405, 706),
            "0 0 0 RG 0.6 w 50 698 m 545 698 l S",
        ]
        return commands, 698

    page_commands, current_y = new_page()
    pages: list[list[str]] = []
    for budget in ordered_budgets:
        name_lines = textwrap.wrap(budget.piece_name, width=25) or [""]
        dimensions_lines = (
            textwrap.wrap(format_piece_dimensions(budget.dimensions), width=24)
            if budget.dimensions
            else ["—"]
        )
        image_name = (
            product_image_names.get(budget.image_filename)
            if budget.image_filename is not None
            else None
        )
        image_dimensions = (
            product_image_data[budget.image_filename][1:]
            if budget.image_filename is not None
            else None
        )
        image_width, image_height = image_dimensions or (0, 0)
        metadata_height = max(
            len(name_lines),
            len(dimensions_lines),
            1,
        ) * 12 + 8
        image_column_height = (
            metadata_height
            + 2 * BUDGET_PDF_IMAGE_GAP
            + image_height
        )
        row_height = max(
            23,
            image_column_height if image_name is not None else metadata_height,
        )
        if current_y - row_height < 60:
            pages.append(page_commands)
            page_commands, current_y = new_page()

        row_bottom = current_y - row_height
        if image_name is None:
            for column_x in (50, 225, 395, 545):
                page_commands.append(
                    f"0 0 0 RG 0.4 w {column_x} {current_y} m "
                    f"{column_x} {row_bottom} l S"
                )
        page_commands.append(
            f"0 0 0 RG 0.4 w 50 {row_bottom} m 545 {row_bottom} l S"
        )
        for line_index, line in enumerate(name_lines):
            page_commands.append(
                text_command(line, "F1", 9, 58, current_y - 15 - 12 * line_index)
            )
        if image_name is not None:
            image_y = (
                current_y
                - metadata_height
                - BUDGET_PDF_IMAGE_GAP
                - image_height
            )
            page_commands.append(
                f"q {image_width} 0 0 {image_height} "
                f"{(595 - image_width) / 2} {image_y} cm /{image_name} Do Q"
            )
        for line_index, line in enumerate(dimensions_lines):
            page_commands.append(
                text_command(line, "F1", 8, 233, current_y - 15 - 12 * line_index)
            )

        value_y = current_y - metadata_height // 2 - 4
        sale_price = (
            format_currency(budget.sale_price_per_piece)
            if budget.sale_price_per_piece is not None
            else "Não informado"
        )
        page_commands.append(
            text_command(sale_price, "F1", 8, 403, value_y)
        )
        current_y = row_bottom

    if not ordered_budgets:
        page_commands.append(
            text_command("Nenhum orçamento cadastrado.", "F1", 10, 58, 680)
        )
    pages.append(page_commands)

    page_objects = []
    page_object_numbers = []
    first_page_object_number = 6 + len(product_image_data)
    xobject_resources = " /Logo 5 0 R" + "".join(
        f" /{name} {6 + index} 0 R"
        for index, name in enumerate(product_image_names.values())
    )
    for page_index, commands in enumerate(pages):
        page_number = first_page_object_number + page_index * 2
        content_number = page_number + 1
        page_object_numbers.append(f"{page_number} 0 R")
        commands.append(
            text_command(
                f"Página {page_index + 1}/{len(pages)}",
                "F1",
                8,
                490,
                30,
            )
        )
        stream = "\n".join(commands).encode("cp1252")
        page_objects.extend(
            (
                (
                    f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                    f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> "
                    f"/XObject <<{xobject_resources} >> >> "
                    f"/Contents {content_number} 0 R >>"
                ).encode("ascii"),
                (
                    f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
                    + stream
                    + b"\nendstream"
                ),
            )
        )

    image_objects = tuple(
        (
            f"<< /Type /XObject /Subtype /Image "
            f"/Width {image_width} /Height {image_height} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
            f"/Length {len(image_data)} >>\nstream\n".encode("ascii")
            + image_data
            + b"\nendstream"
        )
        for image_data, image_width, image_height in product_image_data.values()
    )
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        (
            f"<< /Type /Pages /Kids [{' '.join(page_object_numbers)}] "
            f"/Count {len(pages)} >>"
        ).encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
        b"/Encoding /WinAnsiEncoding >>",
        (
            f"<< /Type /XObject /Subtype /Image /Width 256 /Height 256 "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
            f"/Length {len(logo_data)} >>\nstream\n".encode("ascii")
            + logo_data
            + b"\nendstream"
        ),
        *image_objects,
        *page_objects,
    )
    return _serialize_pdf_objects(objects)


def _serialize_pdf_objects(objects: tuple[bytes, ...]) -> bytes:
    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for object_number, content in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{object_number} 0 obj\n".encode("ascii"))
        pdf.extend(content)
        pdf.extend(b"\nendobj\n")

    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(pdf)


def client_purchase_history(
    client: Client,
    sales: list[SaleRecord],
) -> list[SaleRecord]:
    history = []
    for sale in sales:
        if sale.customer_id is not None:
            matches_client = sale.customer_id == client.client_id
        else:
            matches_client = (
                sale.customer_email is not None
                and sale.customer_email.casefold() == client.email.casefold()
            )
        if matches_client:
            history.append(sale)
    return history


def delete_sale_record(
    budgets: list[SavedBudget],
    sales: list[SaleRecord],
    sale_index: int,
    restore_stock: bool,
) -> tuple[list[SavedBudget], list[SaleRecord]]:
    if sale_index < 0 or sale_index >= len(sales):
        raise ValueError("Selecione uma venda válida para excluir.")

    sale = sales[sale_index]
    updated_budgets = list(budgets)
    if restore_stock:
        if sale.budget_id is None:
            raise ValueError(
                "Esta venda antiga não está vinculada a um orçamento específico; "
                "não é possível devolver as peças com segurança."
            )
        matching_indexes = [
            index
            for index, budget in enumerate(updated_budgets)
            if budget.budget_id == sale.budget_id
        ]
        if len(matching_indexes) != 1:
            raise ValueError(
                "O orçamento desta venda não está mais disponível para receber as peças."
            )
        budget_index = matching_indexes[0]
        budget = updated_budgets[budget_index]
        if budget.quantity is None:
            raise ValueError("O orçamento vinculado não possui quantidade cadastrada.")
        updated_budgets[budget_index] = replace(
            budget,
            quantity=budget.quantity + sale.quantity_sold,
        )

    updated_sales = [sale for index, sale in enumerate(sales) if index != sale_index]
    return updated_budgets, updated_sales


def budget_display_order(budgets: list[SavedBudget]) -> list[int]:
    return sorted(
        range(len(budgets)),
        key=lambda index: (
            budgets[index].quantity is None or budgets[index].quantity == 0,
            index,
        ),
    )


def filament_display_order(filaments: list[Filament]) -> list[int]:
    return sorted(
        range(len(filaments)),
        key=lambda index: (
            not filaments[index].active,
            index,
        ),
    )


def client_display_order(clients: list[Client]) -> list[int]:
    return sorted(
        range(len(clients)),
        key=lambda index: _alphabetical_sort_key(clients[index].full_name),
    )


def expense_display_order(items: list[ExpenseItem]) -> list[int]:
    return sorted(
        range(len(items)),
        key=lambda index: _alphabetical_sort_key(items[index].product_name),
    )


FILAMENT_COLOR_NAMES = {
    "água": "#00ffff",
    "amarelo": "#ffff00",
    "amarelo claro": "#ffffe0",
    "amarelo ouro": "#ffd700",
    "amarelo ouro velho": "#cfb53b",
    "areia": "#c2b280",
    "azul aço": "#4682b4",
    "azul": "#0000ff",
    "azul bebê": "#89cff0",
    "azul claro": "#add8e6",
    "azul escuro": "#00008b",
    "azul marinho": "#000080",
    "azul petróleo": "#004953",
    "azul royal": "#4169e1",
    "bege": "#f5f5dc",
    "branco": "#ffffff",
    "bronze": "#cd7f32",
    "caramelo": "#af6e4d",
    "ciano": "#00ffff",
    "coral": "#ff7f50",
    "creme": "#fffdd0",
    "cinza": "#808080",
    "cinza chumbo": "#36454f",
    "cinza escuro": "#404040",
    "cinza claro": "#d3d3d3",
    "cobre": "#b87333",
    "fúcsia": "#ff00ff",
    "gelo": "#e8f4f8",
    "dourado": "#ffd700",
    "lavanda": "#e6e6fa",
    "lilás": "#c8a2c8",
    "laranja": "#ffa500",
    "laranja claro": "#ffcc99",
    "laranja escuro": "#ff8c00",
    "magenta": "#ff00ff",
    "marrom": "#8b4513",
    "marrom claro": "#c4a484",
    "marrom escuro": "#654321",
    "mostarda": "#ffdb58",
    "oliva": "#808000",
    "ouro rosa": "#b76e79",
    "pêssego": "#ffdab9",
    "preto": "#000000",
    "prata": "#c0c0c0",
    "rosa antigo": "#c08081",
    "rosa claro": "#ffc0cb",
    "rosa choque": "#ff1493",
    "rosa": "#ffc0cb",
    "roxo claro": "#b19cd9",
    "roxo escuro": "#301934",
    "roxo": "#800080",
    "salmão": "#fa8072",
    "turquesa": "#40e0d0",
    "verde água": "#7fffd4",
    "verde bandeira": "#009739",
    "verde claro": "#90ee90",
    "verde escuro": "#006400",
    "verde limão": "#32cd32",
    "verde menta": "#98ff98",
    "verde musgo": "#8a9a5b",
    "verde oliva": "#808000",
    "verde petróleo": "#355e3b",
    "verde": "#008000",
    "vermelho claro": "#ff6666",
    "vermelho escuro": "#8b0000",
    "vermelho": "#ff0000",
    "vinho": "#722f37",
}


def calculate_pricing(values: PricingInputs) -> PricingResult:
    """Calcula os custos totais de um lote e o custo médio por peça."""
    monetary_inputs = (
        values.filament_price_per_kg,
        values.energy_cost_per_hour,
        values.filament_grams,
        values.sale_price_per_piece,
        values.extra_cost,
        values.packaging_cost,
        values.tax_percent,
    )
    if any(value < 0 for value in monetary_inputs):
        raise ValueError("Os valores não podem ser negativos.")
    if values.quantity < 1:
        raise ValueError("A quantidade de peças deve ser pelo menos 1.")
    if values.hours < 0 or not 0 <= values.minutes <= 59:
        raise ValueError("Informe um tempo válido em horas e minutos.")

    filament_cost = values.filament_price_per_kg * values.filament_grams / Decimal(1000)
    elapsed_hours = Decimal(values.hours) + Decimal(values.minutes) / Decimal(60)
    energy_cost = values.energy_cost_per_hour * elapsed_hours
    maintenance_cost = elapsed_hours
    costs_before_reserve = (
        filament_cost
        + energy_cost
        + maintenance_cost
        + values.extra_cost
        + values.packaging_cost
    )
    failure_reserve_cost = costs_before_reserve * Decimal("0.10")
    subtotal = costs_before_reserve + failure_reserve_cost
    tax_cost = subtotal * values.tax_percent / Decimal(100)
    total_cost = subtotal + tax_cost
    cost_per_piece = total_cost / Decimal(values.quantity)
    profit_per_piece = values.sale_price_per_piece - cost_per_piece

    return PricingResult(
        filament_cost=filament_cost,
        energy_cost=energy_cost,
        maintenance_cost=maintenance_cost,
        extra_cost=values.extra_cost,
        packaging_cost=values.packaging_cost,
        failure_reserve_cost=failure_reserve_cost,
        subtotal=subtotal,
        tax_cost=tax_cost,
        total_cost=total_cost,
        cost_per_piece=cost_per_piece,
        profit_per_piece=profit_per_piece,
        total_profit=profit_per_piece * Decimal(values.quantity),
    )


def parse_decimal(text: str, field_name: str, optional: bool = False) -> Decimal:
    normalized = text.strip().replace("R$", "").replace("%", "").replace(" ", "")
    if not normalized:
        if optional:
            return Decimal(0)
        raise ValueError(f"Preencha o campo “{field_name}”.")
    if "," in normalized:
        normalized = normalized.replace(".", "").replace(",", ".")
    try:
        value = Decimal(normalized)
    except InvalidOperation as error:
        raise ValueError(f"Informe um número válido em “{field_name}”.") from error
    if not value.is_finite():
        raise ValueError(f"Informe um número válido em “{field_name}”.")
    return value


def create_expense_item(
    product_name: str,
    total_value_text: str,
    stock_quantity_text: str,
) -> ExpenseItem:
    product_name, total_value, stock_quantity = _parse_expense_item_fields(
        product_name,
        total_value_text,
        stock_quantity_text,
        allow_zero_stock=False,
    )
    return ExpenseItem(
        product_name,
        total_value,
        stock_quantity,
        stock_quantity,
    )


def update_expense_item(
    item: ExpenseItem,
    product_name: str,
    total_value_text: str,
    stock_quantity_text: str,
) -> ExpenseItem:
    product_name, total_value, stock_quantity = _parse_expense_item_fields(
        product_name,
        total_value_text,
        stock_quantity_text,
        allow_zero_stock=True,
    )
    return ExpenseItem(
        product_name,
        total_value,
        stock_quantity,
        max(item.initial_quantity, stock_quantity),
    )


def _parse_expense_item_fields(
    product_name: str,
    total_value_text: str,
    stock_quantity_text: str,
    *,
    allow_zero_stock: bool,
) -> tuple[str, Decimal, int]:
    product_name = product_name.strip()
    if not product_name:
        raise ValueError("Preencha o nome do produto.")

    total_value = parse_decimal(total_value_text, "Valor total")
    if total_value < 0:
        raise ValueError("O valor total não pode ser negativo.")

    try:
        stock_quantity = int(stock_quantity_text.strip())
    except ValueError as error:
        raise ValueError("Informe uma quantidade inteira em estoque.") from error
    if stock_quantity < 0 and allow_zero_stock:
        raise ValueError("A quantidade em estoque não pode ser negativa.")
    if stock_quantity <= 0 and not allow_zero_stock:
        raise ValueError(
            "Informe uma quantidade em estoque maior que zero para calcular o valor por unidade."
        )

    return product_name, total_value, stock_quantity


def expense_item_to_dict(item: ExpenseItem) -> dict[str, object]:
    return {
        "product_name": item.product_name,
        "total_value": str(item.total_value),
        "stock_quantity": item.stock_quantity,
        "initial_quantity": item.initial_quantity,
    }


def expense_item_from_dict(data: object) -> ExpenseItem:
    if not isinstance(data, dict):
        raise ValueError("Registro de produto inválido.")
    product_name = data.get("product_name")
    total_value = data.get("total_value")
    stock_quantity = data.get("stock_quantity")
    initial_quantity = data.get("initial_quantity", stock_quantity)
    if (
        not isinstance(product_name, str)
        or not product_name.strip()
        or not isinstance(stock_quantity, int)
        or isinstance(stock_quantity, bool)
        or stock_quantity < 0
        or not isinstance(initial_quantity, int)
        or isinstance(initial_quantity, bool)
        or initial_quantity < stock_quantity
    ):
        raise ValueError("Dados do produto inválidos.")
    parsed_total = Decimal(str(total_value))
    if not parsed_total.is_finite() or parsed_total < 0:
        raise ValueError("Os valores do produto são inválidos.")
    return ExpenseItem(
        product_name.strip(),
        parsed_total,
        stock_quantity,
        initial_quantity,
    )


def format_currency(value: Decimal) -> str:
    formatted = f"{value:,.2f}"
    formatted = formatted.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {formatted}"


def format_currency_input(value: Decimal) -> str:
    return format_currency(value)


def format_quantity(value: Decimal) -> str:
    formatted = format(value, "f")
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted.replace(".", ",")


class PricingApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Forja Nobre 3D")
        self.root.geometry("1100x760")
        self.root.minsize(820, 560)
        self.root.configure(bg=BG)
        self.logo_image = tk.PhotoImage(
            file=str(_resource_path("forja_nobre_logo.png"))
        )
        self.header_logo_image = tk.PhotoImage(
            file=str(_resource_path("forja_nobre_logo_small.png"))
        )
        self.root.iconphoto(True, self.logo_image)
        self.entries: dict[str, tk.Entry] = {}
        self.result_labels: dict[str, ttk.Label] = {}
        self.filaments: list[Filament] = []
        self.saved_budgets: list[SavedBudget] = []
        self.saved_sales: list[SaleRecord] = []
        self.expense_items: list[ExpenseItem] = []
        self.clients: list[Client] = []
        self.filament_entries: dict[str, tk.Entry | ttk.Combobox] = {}
        self.previous_filament_brand = ""
        self.expense_entries: dict[str, tk.Entry] = {}
        self.client_entries: dict[str, tk.Entry] = {}
        self.selected_client_id: str | None = None
        self.selected_filament_index: int | None = None
        self.editing_filament_index: int | None = None
        self.editing_budget_id: str | None = None
        self.selected_expense_index: int | None = None
        self.editing_expense_index: int | None = None
        self._update_results: queue.Queue[
            tuple[str, UpdateRelease | Path | UpdateError | None]
        ] = queue.Queue()
        self._update_in_progress = False
        self.filament_file = Path.home() / ".forja_nobre_3d" / "filamentos.json"
        self.expense_file = Path.home() / ".forja_nobre_3d" / "meus_gastos.json"
        self.budget_file = Path.home() / ".forja_nobre_3d" / "orcamentos.json"
        self.client_file = Path.home() / ".forja_nobre_3d" / "clientes.json"
        self.budget_image_dir = Path.home() / ".forja_nobre_3d" / "imagens_orcamentos"
        self.pricing_settings_file = Path.home() / ".forja_nobre_3d" / "preferencias.json"
        self.pricing_cost_settings = self._load_pricing_cost_settings()
        self.selected_budget_index: int | None = None
        self.selected_sale_index: int | None = None
        self.visible_sales_indexes: list[int] = []
        self.sales_table_refresh_after_id: str | None = None
        self.budget_column_filters: dict[int, set[str]] = {}
        self.sales_column_filters: dict[int, set[str]] = {}
        self.client_column_filters: dict[int, set[str]] = {}
        self.filament_column_filters: dict[int, set[str]] = {}
        self.filament_column_sorts: dict[int, str] = {}
        self.budget_column_sorts: dict[int, str] = {}
        self.sales_column_sorts: dict[int, str] = {}
        self.client_column_sorts: dict[int, str] = {}
        self.expense_column_sorts: dict[int, str] = {}
        self.table_scroll_canvases: list[tk.Canvas] = []
        self.filament_table_header: tk.Frame
        self.budget_table_canvas: tk.Canvas
        self.budget_table_header: tk.Frame
        self.budget_table_body: tk.Frame
        self.expense_table_canvas: tk.Canvas
        self.expense_table_header: tk.Frame
        self.expense_table_body: tk.Frame
        self.expense_table_window: int
        self.expense_total_label: ttk.Label
        self.sales_table_canvas: tk.Canvas
        self.sales_table_body: tk.Frame
        self.sales_table_header: tk.Frame
        self.sales_table_window: int
        self.sales_table_column_weights = (145, 180, 180, 105, 140, 135, 125)
        self.clients_table_canvas: tk.Canvas
        self.clients_table_header: tk.Frame
        self.clients_table_body: tk.Frame
        self.clients_table_window: int
        self.clients_table_column_weights = (2, 2, 1, 1, 0)
        self.clients_table_minimum_widths = (130, 130, 130, 130, 100)
        self._clients_column_sync_pending = False
        self.editing_client_id: str | None = None
        self.budget_metric_labels: list[tk.Label] = []
        self.budget_cost_value_labels: list[tk.Label] = []
        self.budget_summary_content: ttk.Frame
        self._configure_styles()
        self._load_filaments()
        self._load_budgets()
        self._load_clients()
        self._load_expense_items()
        self._build_interface()
        self.root.protocol("WM_DELETE_WINDOW", self._close_app)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=SURFACE, borderwidth=0, relief="flat")
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 10))
        style.configure("BrandSubtitle.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 8))
        style.configure("CardTitle.TLabel", background=SURFACE, foreground=TEXT, font=("Segoe UI Semibold", 14))
        style.configure("PricingCardTitle.TLabel", background=SURFACE, foreground=TEXT, font=("Segoe UI Semibold", 15))
        style.configure("Field.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI Semibold", 11))
        style.configure("FieldHint.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("CompactField.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI Semibold", 9))
        style.configure("CompactFieldHint.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI", 8))
        style.configure("CompactSection.TLabel", background=SURFACE, foreground=TEXT, font=("Segoe UI Semibold", 10))
        style.configure("CompactBreakdown.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("CompactValue.TLabel", background=SURFACE, foreground=TEXT, font=("Segoe UI Semibold", 10))
        style.configure("PricingField.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI Semibold", 10))
        style.configure("PricingFieldHint.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("PricingSection.TLabel", background=SURFACE, foreground=TEXT, font=("Segoe UI Semibold", 11))
        style.configure("PricingBreakdown.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI", 10))
        style.configure("PricingValue.TLabel", background=SURFACE, foreground=TEXT, font=("Segoe UI Semibold", 11))
        style.configure("Value.TLabel", background=SURFACE, foreground=TEXT, font=("Segoe UI Semibold", 11))
        style.configure("Breakdown.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI", 10))
        style.configure(
            "BudgetEmpty.TLabel",
            background=SURFACE,
            foreground=MUTED,
            font=("Segoe UI Semibold", 14),
        )
        style.configure(
            "TableEmpty.TLabel",
            background=ENTRY_BG,
            foreground="#1b1b1b",
            font=("Segoe UI Semibold", 14),
        )
        style.configure("PopupTitle.TLabel", background=SURFACE, foreground=TEXT, font=("Segoe UI Semibold", 15))
        style.configure("PopupMessage.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI", 10))
        style.configure(
            "Primary.TButton",
            background=ACCENT,
            foreground=BG,
            font=("Segoe UI Semibold", 10),
            padding=(16, 9),
            borderwidth=0,
        )
        style.configure(
            "PricingPrimary.TButton",
            background=ACCENT,
            foreground=BG,
            font=("Segoe UI Semibold", 11),
            padding=(16, 9),
            borderwidth=0,
        )
        style.map(
            "PricingPrimary.TButton",
            background=[("active", "#8acbff"), ("pressed", "#4c9fea")],
            foreground=[("disabled", MUTED)],
        )
        style.map(
            "Primary.TButton",
            background=[("active", "#8acbff"), ("pressed", "#4c9fea")],
            foreground=[("disabled", MUTED)],
        )
        style.configure(
            "Secondary.TButton",
            background=SURFACE_LIGHT,
            foreground=TEXT,
            font=("Segoe UI Semibold", 10),
            padding=(14, 9),
            borderwidth=0,
        )
        style.configure(
            "PricingSecondary.TButton",
            background=SURFACE_LIGHT,
            foreground=TEXT,
            font=("Segoe UI Semibold", 11),
            padding=(14, 9),
            borderwidth=0,
        )
        style.map("PricingSecondary.TButton", background=[("active", "#1c3046")])
        style.map("Secondary.TButton", background=[("active", "#1c3046")])
        style.configure(
            "TNotebook",
            background=BG,
            borderwidth=0,
        )
        style.configure(
            "TNotebook.Tab",
            background=SURFACE,
            foreground=MUTED,
            padding=(10, 6),
            font=("Segoe UI Semibold", 9),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", SURFACE_LIGHT), ("active", "#1c3046")],
            foreground=[("selected", TEXT)],
            padding=[("selected", (16, 10))],
            font=[("selected", ("Segoe UI Semibold", 11))],
        )

    def _enable_table_mouse_wheel(self) -> None:
        canvases = tuple(self.table_scroll_canvases)

        def find_scroll_canvas(widget: tk.Widget | None) -> tk.Canvas | None:
            while widget is not None:
                if any(widget is canvas for canvas in canvases):
                    return widget
                widget = getattr(widget, "master", None)
            return None

        def on_mouse_wheel(event: tk.Event) -> str:
            widget = self.root.winfo_containing(event.x_root, event.y_root)
            canvas = find_scroll_canvas(widget)
            if canvas is not None:
                units = -1 * (event.delta // 120) if event.delta >= 0 else 1
                self._scroll_table_if_overflow(canvas, units)
            return "break"

        def on_mouse_wheel_linux_up(_event: tk.Event) -> str:
            widget = self.root.winfo_containing(
                self.root.winfo_pointerx(),
                self.root.winfo_pointery(),
            )
            canvas = find_scroll_canvas(widget)
            if canvas is not None:
                self._scroll_table_if_overflow(canvas, -1)
            return "break"

        def on_mouse_wheel_linux_down(_event: tk.Event) -> str:
            widget = self.root.winfo_containing(
                self.root.winfo_pointerx(),
                self.root.winfo_pointery(),
            )
            canvas = find_scroll_canvas(widget)
            if canvas is not None:
                self._scroll_table_if_overflow(canvas, 1)
            return "break"

        self.root.bind_all("<MouseWheel>", on_mouse_wheel, add="+")
        self.root.bind_all("<Button-4>", on_mouse_wheel_linux_up, add="+")
        self.root.bind_all("<Button-5>", on_mouse_wheel_linux_down, add="+")

    def _bind_table_keyboard_navigation(
        self,
        canvas: tk.Canvas,
        body: tk.Frame,
        get_items: Callable[[], list[TableItem]],
        get_selected_item: Callable[[], TableItem | None],
        select_item: Callable[[TableItem], None],
        first_data_row: int = 0,
    ) -> None:
        canvas.configure(takefocus=True)
        canvas.bind(
            "<Up>",
            lambda _event: self._navigate_table_selection(
                canvas,
                body,
                get_items,
                get_selected_item,
                select_item,
                -1,
                first_data_row,
            ),
            add="+",
        )
        canvas.bind(
            "<Down>",
            lambda _event: self._navigate_table_selection(
                canvas,
                body,
                get_items,
                get_selected_item,
                select_item,
                1,
                first_data_row,
            ),
            add="+",
        )

    def _navigate_table_selection(
        self,
        canvas: tk.Canvas,
        body: tk.Frame,
        get_items: Callable[[], list[TableItem]],
        get_selected_item: Callable[[], TableItem | None],
        select_item: Callable[[TableItem], None],
        direction: int,
        first_data_row: int,
    ) -> str:
        items = get_items()
        next_item = _next_table_item(items, get_selected_item(), direction)
        if next_item is None:
            return "break"

        select_item(next_item)
        canvas.update_idletasks()
        region = canvas.bbox("all")
        row_bounds = body.grid_bbox(
            0,
            first_data_row + items.index(next_item),
        )
        if region is not None and row_bounds[3] > 0:
            _x, row_y, _width, row_height = row_bounds
            visible_top = canvas.canvasy(0)
            visible_bottom = canvas.canvasy(canvas.winfo_height())
            region_height = max(1, region[3] - region[1])
            if row_y < visible_top:
                canvas.yview_moveto(
                    max(0, (row_y - region[1]) / region_height)
                )
            elif row_y + row_height > visible_bottom:
                canvas.yview_moveto(
                    max(
                        0,
                        (
                            row_y
                            + row_height
                            - canvas.winfo_height()
                            - region[1]
                        )
                        / region_height,
                    )
                )
        return "break"

    @staticmethod
    def _scroll_table_if_overflow(canvas: tk.Canvas, units: int) -> None:
        first, last = canvas.yview()
        if first <= 0 and last >= 1:
            return
        canvas.yview_scroll(units, "units")

    @staticmethod
    def _update_scrollbar_visibility(
        scrollbar: ttk.Scrollbar,
        first: str,
        last: str,
    ) -> None:
        scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            scrollbar.grid_remove()
        else:
            scrollbar.grid()

    @staticmethod
    def _update_table_canvas_scrollregion(
        canvas: tk.Canvas,
        body: tk.Frame,
        window: int,
        row_count: int,
    ) -> None:
        body.update_idletasks()
        content_height = 1
        if row_count:
            _x, row_y, _width, row_height = body.grid_bbox(0, row_count - 1)
            content_height = row_y + row_height
        canvas.itemconfigure(window, height=content_height)
        canvas.configure(scrollregion=canvas.bbox("all"))

    @staticmethod
    def _bind_widget_mouse_wheel(widget: tk.Widget, scroll_target: tk.Misc) -> None:
        def on_mouse_wheel(event: tk.Event) -> str:
            units = -1 * (event.delta // 120) if event.delta >= 0 else 1
            scroll_target.yview_scroll(units, "units")
            return "break"

        def on_up(_event: tk.Event) -> str:
            scroll_target.yview_scroll(-1, "units")
            return "break"

        def on_down(_event: tk.Event) -> str:
            scroll_target.yview_scroll(1, "units")
            return "break"

        widget.bind("<MouseWheel>", on_mouse_wheel, add="+")
        widget.bind("<Button-4>", on_up, add="+")
        widget.bind("<Button-5>", on_down, add="+")

    def _create_table_filter_header(
        self,
        parent: tk.Frame,
        column: int,
        heading: str,
        anchor: str,
        get_values: Callable[[], list[str]],
        filters: dict[int, set[str]],
        refresh: Callable[[], None],
        sorts: dict[int, str] | None = None,
    ) -> tk.Menubutton:
        header = tk.Menubutton(
            parent,
            text=heading,
            bg="#244b70" if sorts is not None and column in sorts else ACCENT_DARK,
            fg=TEXT,
            activebackground="#244b70",
            activeforeground=TEXT,
            font=("Segoe UI Semibold", 10),
            anchor=anchor,
            padx=8,
            pady=7,
            indicatoron=True,
            direction="below",
            relief="solid",
            borderwidth=1,
        )
        menu = tk.Menu(
            header,
            tearoff=False,
            bg=ENTRY_BG,
            fg=ENTRY_FG,
            activebackground="#d9efff",
            activeforeground=ENTRY_FG,
        )

        def populate_menu() -> None:
            values = sorted(
                set(get_values()),
                key=_alphabetical_sort_key,
            )
            menu.delete(0, tk.END)
            if sorts is None:
                sorts_active: dict[int, str] = {}
            else:
                sorts_active = sorts

            def apply_sort(mode: str) -> None:
                if mode == "original":
                    sorts_active.pop(column, None)
                    header.configure(bg=ACCENT_DARK)
                else:
                    sorts_active[column] = mode
                    header.configure(bg="#244b70")
                refresh()

            numeric_values = bool(values) and all(
                self._parse_table_sort_value(value) is not None
                for value in values
                if value != "—"
            )
            menu.add_command(
                label="Ordenação original",
                command=lambda: apply_sort("original"),
            )
            menu.add_separator()
            if numeric_values:
                menu.add_command(
                    label="Menor para maior",
                    command=lambda: apply_sort("asc"),
                )
                menu.add_command(
                    label="Maior para menor",
                    command=lambda: apply_sort("desc"),
                )
            else:
                menu.add_command(
                    label="A - Z",
                    command=lambda: apply_sort("asc"),
                )
                menu.add_command(
                    label="Z - A",
                    command=lambda: apply_sort("desc"),
                )

        menu.configure(postcommand=populate_menu)
        header.configure(menu=menu)
        header.grid(row=0, column=column, sticky="nsew")
        return header

    @staticmethod
    def _parse_table_sort_value(value: str) -> Decimal | None:
        cleaned = value.strip()
        if not cleaned or cleaned == "—":
            return None

        date_match = re.fullmatch(r"(\d{2}/\d{2}/\d{4})(?:\s+(\d{2}:\d{2}))?", cleaned)
        if date_match:
            try:
                parsed = datetime.strptime(
                    cleaned,
                    "%d/%m/%Y %H:%M" if date_match.group(2) else "%d/%m/%Y",
                )
                return Decimal(str(parsed.timestamp()))
            except (ValueError, OverflowError):
                pass

        currency_match = re.fullmatch(
            r"(?:R\$\s*)?([+\-]?\d[\d.]*(?:,\d+)?)",
            cleaned,
        )
        if currency_match:
            number = currency_match.group(1).replace(".", "").replace(",", ".")
            try:
                return Decimal(number)
            except InvalidOperation:
                pass
        return None

    def _sort_table_indexes(
        self,
        indexes: list[int],
        column: int,
        sorts: dict[int, str],
        get_value: Callable[[int], str],
    ) -> list[int]:
        mode = sorts.get(column)
        if not mode:
            return indexes

        def sort_key(index: int) -> tuple[int, object]:
            value = get_value(index)
            parsed = self._parse_table_sort_value(value)
            if parsed is not None:
                return (0, parsed)
            if value == "—":
                return (2, "")
            return (1, _alphabetical_sort_key(value))

        return sorted(
            indexes,
            key=sort_key,
            reverse=mode == "desc",
        )

    def _budget_table_display_indexes(self) -> list[int]:
        if not self.budget_column_sorts:
            return budget_display_order(self.saved_budgets)

        base_indexes = list(range(len(self.saved_budgets)))
        for column in sorted(self.budget_column_sorts, reverse=True):
            base_indexes = self._sort_table_indexes(
                base_indexes,
                column,
                self.budget_column_sorts,
                lambda index, column=column: self._budget_table_values(
                    self.saved_budgets[index]
                )[column],
            )

        available_indexes = [
            index
            for index in base_indexes
            if self.saved_budgets[index].quantity is not None
            and self.saved_budgets[index].quantity != 0
        ]
        unavailable_indexes = [
            index
            for index in base_indexes
            if self.saved_budgets[index].quantity is None
            or self.saved_budgets[index].quantity == 0
        ]
        return available_indexes + unavailable_indexes

    def _filament_table_display_indexes(self) -> list[int]:
        base_indexes = list(range(len(self.filaments)))
        if self.filament_column_sorts:
            for column in sorted(self.filament_column_sorts, reverse=True):
                base_indexes = self._sort_table_indexes(
                    base_indexes,
                    column,
                    self.filament_column_sorts,
                    lambda index, column=column: self._filament_table_values(
                        self.filaments[index]
                    )[column],
                )
        else:
            base_indexes = filament_display_order(self.filaments)

        available_indexes = [
            index
            for index in base_indexes
            if self.filaments[index].active
        ]
        unavailable_indexes = [
            index
            for index in base_indexes
            if not self.filaments[index].active
        ]
        return available_indexes + unavailable_indexes

    def _expense_table_display_indexes(self) -> list[int]:
        base_indexes = list(range(len(self.expense_items)))
        if self.expense_column_sorts:
            for column in sorted(self.expense_column_sorts, reverse=True):
                base_indexes = self._sort_table_indexes(
                    base_indexes,
                    column,
                    self.expense_column_sorts,
                    lambda index, column=column: (
                        self.expense_items[index].product_name,
                        format_currency(self.expense_items[index].total_value),
                        (
                            format_currency(self.expense_items[index].unit_value)
                            if self.expense_items[index].unit_value is not None
                            else "—"
                        ),
                        str(self.expense_items[index].stock_quantity),
                    )[column],
                )
        else:
            base_indexes = expense_display_order(self.expense_items)

        available_indexes = [
            index
            for index in base_indexes
            if self.expense_items[index].stock_quantity != 0
        ]
        unavailable_indexes = [
            index
            for index in base_indexes
            if self.expense_items[index].stock_quantity == 0
        ]
        return available_indexes + unavailable_indexes

    @staticmethod
    def _budget_table_values(budget: SavedBudget) -> tuple[str, ...]:
        return (
            budget.piece_name,
            format_piece_dimensions(budget.dimensions) if budget.dimensions else "—",
            (
                format_currency(budget.sale_price_per_piece)
                if budget.sale_price_per_piece is not None
                else "—"
            ),
            str(budget.quantity) if budget.quantity is not None else "—",
        )

    @staticmethod
    def _filament_table_values(filament: Filament) -> tuple[str, ...]:
        return (
            filament.color,
            filament.brand,
            format_quantity(filament.quantity),
        )

    @staticmethod
    def _sale_table_values(sale: SaleRecord) -> tuple[str, ...]:
        sold_at = datetime.fromisoformat(sale.sold_at).astimezone()
        return (
            sold_at.strftime("%d/%m/%Y %H:%M"),
            sale.piece_name,
            sale.customer_name or "—",
            str(sale.quantity_sold),
            format_currency(sale.sale_price_per_piece),
            format_currency(sale.total_value),
            str(sale.remaining_quantity),
        )

    @staticmethod
    def _client_table_values(client: Client) -> tuple[str, ...]:
        return (
            client.full_name,
            client.email,
            client.phone,
            date.fromisoformat(client.birthday).strftime("%d/%m/%Y"),
        )

    def _build_interface(self) -> None:
        container = ttk.Frame(self.root, padding=(24, 14, 24, 14))
        container.pack(fill="both", expand=True)

        header = ttk.Frame(container)
        header.pack(fill="x", pady=(0, 10))
        logo = tk.Canvas(
            header,
            width=56,
            height=56,
            bg=BG,
            highlightthickness=0,
        )
        logo.pack(side="left", padx=(0, 12))
        logo.create_image(28, 28, image=self.header_logo_image)

        heading = ttk.Frame(header)
        heading.pack(side="left", fill="x", expand=True)
        brand_name = ttk.Frame(heading)
        brand_name.pack(anchor="w")
        tk.Label(
            brand_name,
            text="FORJA NOBRE",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 15),
        ).pack(side="left")
        tk.Label(
            brand_name,
            text=" 3D",
            bg=BG,
            fg=ACCENT,
            font=("Segoe UI Semibold", 15),
        ).pack(side="left")
        ttk.Label(
            heading,
            text="IMPRESSÃO 3D",
            style="BrandSubtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))
        self.update_button = ttk.Button(
            header,
            text="Verificar atualizações",
            style="Secondary.TButton",
            command=self._check_for_updates,
        )
        self.update_button.pack(side="right", padx=(12, 0))
        self.notebook = ttk.Notebook(container)
        self.notebook.pack(fill="both", expand=True)

        self.pricing_tab = ttk.Frame(self.notebook)
        filament_tab = ttk.Frame(self.notebook)
        self.budgets_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.pricing_tab, text="  Precificação  ")
        self.notebook.add(self.budgets_tab, text="  Orçamentos Salvos  ")

        self.pricing_tab.columnconfigure(0, weight=1)
        self.pricing_tab.rowconfigure(0, weight=1)
        pricing_view = ttk.Frame(self.pricing_tab)
        pricing_view.grid(row=0, column=0, sticky="nsew")
        pricing_view.columnconfigure(0, weight=1)
        pricing_view.rowconfigure(0, weight=1)
        self.pricing_canvas = tk.Canvas(
            pricing_view,
            bg=BG,
            highlightthickness=0,
            yscrollincrement=18,
        )
        self.pricing_canvas.grid(row=0, column=0, sticky="nsew")
        self.pricing_scrollbar = ttk.Scrollbar(
            pricing_view,
            orient="vertical",
            command=self.pricing_canvas.yview,
        )
        self.pricing_scrollbar.grid(row=0, column=1, sticky="ns")
        self.pricing_canvas.configure(
            yscrollcommand=lambda first, last: self._update_scrollbar_visibility(
                self.pricing_scrollbar,
                first,
                last,
            )
        )
        self.pricing_content = ttk.Frame(self.pricing_canvas)
        self.pricing_content.columnconfigure(0, weight=6, uniform="pricing_columns")
        self.pricing_content.columnconfigure(1, weight=5, uniform="pricing_columns")
        self.pricing_content.rowconfigure(0, weight=1)
        self.pricing_content_window = self.pricing_canvas.create_window(
            (0, 0),
            window=self.pricing_content,
            anchor="nw",
        )
        self.pricing_content.bind(
            "<Configure>",
            lambda _event: self.pricing_canvas.configure(
                scrollregion=self.pricing_canvas.bbox("all")
            ),
        )
        self.pricing_canvas.bind("<Configure>", self._resize_pricing_content)

        input_card = ttk.Frame(self.pricing_content, style="Card.TFrame", padding=8)
        input_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        results_card = ttk.Frame(self.pricing_content, style="Card.TFrame", padding=8)
        results_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        self._build_inputs(input_card)
        self._build_results(results_card)
        self._build_filament_tab(filament_tab)
        self._build_budgets_tab(self.budgets_tab)
        self.sales_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.sales_tab, text="  Vendas  ")
        self._build_sales_tab(self.sales_tab)
        clients_tab = ttk.Frame(self.notebook)
        self.notebook.add(clients_tab, text="  Clientes  ")
        self._build_clients_tab(clients_tab)
        self.notebook.add(filament_tab, text="  Controle de Filamento  ")
        expenses_tab = ttk.Frame(self.notebook)
        self.notebook.add(expenses_tab, text="  Meus Gastos  ")
        self._build_expenses_tab(expenses_tab)

        self.table_scroll_canvases = [
            self.pricing_canvas,
            self.filament_table_canvas,
            self.budget_table_canvas,
            self.clients_table_canvas,
            self.expense_table_canvas,
        ]
        self._enable_table_mouse_wheel()
        self._bind_table_keyboard_navigation(
            self.filament_table_canvas,
            self.filament_table_body,
            lambda: [
                index
                for index in self._filament_table_display_indexes()
                if self.filaments[index].active
                and _matches_selected_filters(
                    self._filament_table_values(self.filaments[index]),
                    self.filament_column_filters,
                )
            ],
            lambda: self.selected_filament_index,
            self._select_filament_index,
            first_data_row=0,
        )
        self._bind_table_keyboard_navigation(
            self.budget_table_canvas,
            self.budget_table_body,
            lambda: [
                index
                for index in self._budget_table_display_indexes()
                if _matches_selected_filters(
                    self._budget_table_values(self.saved_budgets[index]),
                    self.budget_column_filters,
                )
            ],
            lambda: self.selected_budget_index,
            self._select_budget_index,
            first_data_row=0,
        )
        self._bind_table_keyboard_navigation(
            self.sales_table_canvas,
            self.sales_table_body,
            lambda: self.visible_sales_indexes,
            lambda: self.selected_sale_index,
            self._select_sale,
        )
        self._bind_table_keyboard_navigation(
            self.clients_table_canvas,
            self.clients_table_body,
            lambda: [
                self.clients[index].client_id
                for index in client_display_order(self.clients)
                if _matches_selected_filters(
                    self._client_table_values(self.clients[index]),
                    self.client_column_filters,
                )
            ],
            lambda: self.selected_client_id,
            self._select_client_row,
        )
        self._bind_table_keyboard_navigation(
            self.expense_table_canvas,
            self.expense_table_body,
            lambda: self._expense_table_display_indexes(),
            lambda: self.selected_expense_index,
            self._select_expense_row,
        )

    def _resize_pricing_content(self, event: tk.Event) -> None:
        self.pricing_canvas.itemconfigure(
            self.pricing_content_window,
            width=event.width,
            height=max(event.height, self.pricing_content.winfo_reqheight()),
        )

    def _build_filament_tab(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)

        form_card = ttk.Frame(tab, style="Card.TFrame", padding=16)
        form_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))

        ttk.Label(
            form_card,
            text="Controle de filamentos",
            style="CardTitle.TLabel",
        ).pack(anchor="w", pady=(0, 10))

        fields = ttk.Frame(form_card, style="Card.TFrame")
        fields.pack(fill="x")
        fields.columnconfigure((0, 1, 2), weight=1, uniform="filament_fields")

        self._add_filament_field(fields, "color", "Cor do filamento", 0)
        self._add_filament_field(fields, "brand", "Marca", 1)
        self._add_filament_field(fields, "quantity", "Quantidade", 2)

        actions = ttk.Frame(form_card, style="Card.TFrame")
        actions.pack(fill="x", pady=(10, 0))
        self.filament_error = tk.Label(
            actions,
            text="",
            bg=SURFACE,
            fg=DANGER,
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.filament_error.pack(side="left", fill="x", expand=True)
        self.add_filament_button = ttk.Button(
            actions,
            text="Adicionar",
            style="Primary.TButton",
            command=self._add_filament,
        )
        self.add_filament_button.pack(side="right")
        self.use_filament_button = ttk.Button(
            actions,
            text="Filamento gasto",
            style="Secondary.TButton",
            command=self._use_filament,
        )
        self.use_filament_button.pack(side="right", padx=(0, 8))
        self.save_filament_edit_button = ttk.Button(
            actions,
            text="Salvar edição",
            style="Primary.TButton",
            command=self._edit_selected_filament,
        )
        self.cancel_filament_edit_button = ttk.Button(
            actions,
            text="Cancelar edição",
            style="Secondary.TButton",
            command=self._cancel_filament_edit,
        )

        list_card = ttk.Frame(tab, style="Card.TFrame", padding=16)
        list_card.grid(row=1, column=0, sticky="nsew")
        list_card.rowconfigure(1, weight=1)
        list_card.columnconfigure(0, weight=1)

        ttk.Label(list_card, text="Filamentos Disponíveis", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 10)
        )

        table_frame = tk.Frame(list_card, bg=SURFACE)
        table_frame.grid(row=1, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(1, weight=1)
        self.filament_table_header = tk.Frame(table_frame, bg="#ffffff")
        self.filament_table_header.grid(row=0, column=0, sticky="ew")

        self.filament_table_canvas = tk.Canvas(
            table_frame,
            bg="#ffffff",
            highlightthickness=0,
            borderwidth=0,
        )
        self.filament_table_canvas.grid(row=1, column=0, sticky="nsew")
        self.filament_table_body = tk.Frame(self.filament_table_canvas, bg="#ffffff")
        self.filament_table_window = self.filament_table_canvas.create_window(
            (0, 0), window=self.filament_table_body, anchor="nw"
        )
        self.filament_table_body.bind(
            "<Configure>",
            lambda event: self.filament_table_canvas.configure(
                scrollregion=self.filament_table_canvas.bbox("all")
            ),
        )
        self.filament_table_canvas.bind(
            "<Configure>",
            self._resize_filament_table_canvas,
        )
        for parent in (self.filament_table_header, self.filament_table_body):
            parent.grid_columnconfigure(0, weight=2, minsize=160)
            parent.grid_columnconfigure(1, weight=2, minsize=160)
            parent.grid_columnconfigure(2, weight=1, minsize=100)
        for column, heading in enumerate(("Cor", "Marca", "Quantidade")):
            self._create_table_filter_header(
                self.filament_table_header,
                column=column,
                heading=heading,
                anchor="w" if column < 2 else "center",
                get_values=lambda column=column: [
                    self._filament_table_values(filament)[column]
                    for filament in self.filaments
                ],
                filters=self.filament_column_filters,
                refresh=self._refresh_filament_tree,
                sorts=self.filament_column_sorts,
            )

        scrollbar = ttk.Scrollbar(
            table_frame,
            orient="vertical",
            command=self.filament_table_canvas.yview,
        )
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.filament_table_canvas.configure(yscrollcommand=scrollbar.set)
        self.filaments_empty_label = ttk.Label(
            self.filament_table_canvas,
            text="Nenhum filamento cadastrado.",
            style="TLabel",
        )

        self.filament_table_actions = ttk.Frame(list_card, style="Card.TFrame")
        self.filament_table_actions.grid(row=2, column=0, sticky="e", pady=(10, 0))
        self.edit_filament_button = ttk.Button(
            self.filament_table_actions,
            text="Editar filamento selecionado",
            style="Secondary.TButton",
            command=self._edit_selected_filament,
        )
        self.edit_filament_button.pack(side="left", padx=(0, 8))
        self.remove_filament_button = ttk.Button(
            self.filament_table_actions,
            text="Excluir filamento selecionado",
            style="Secondary.TButton",
            command=self._remove_selected_filament,
        )
        self.remove_filament_button.pack(side="left")

        self.root.bind_all("<Button-1>", self._clear_filament_selection_on_click, add="+")
        self._refresh_filament_tree()

    def _build_budgets_tab(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        tab.rowconfigure(3, weight=3, minsize=250)
        title_bar = ttk.Frame(tab)
        title_bar.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        ttk.Label(title_bar, text="Orçamentos salvos", style="CardTitle.TLabel").pack(
            side="left"
        )
        self.budget_image_button = tk.Button(
            title_bar,
            text="▧ +",
            command=self._handle_selected_budget_image,
            state="disabled",
            bg=SURFACE_LIGHT,
            fg=TEXT,
            activebackground="#1c3046",
            activeforeground=TEXT,
            disabledforeground=MUTED,
            font=("Segoe UI Symbol", 10),
            padx=10,
            pady=4,
            borderwidth=0,
            relief="flat",
            highlightthickness=0,
            cursor="hand2",
        )
        self.budget_image_button.pack(side="left", padx=(10, 0))
        self.change_budget_image_button = tk.Button(
            title_bar,
            text="Trocar imagem",
            command=self._change_selected_budget_image,
            state="disabled",
            bg=SURFACE_LIGHT,
            fg=TEXT,
            activebackground="#1c3046",
            activeforeground=TEXT,
            disabledforeground=MUTED,
            font=("Segoe UI", 9),
            padx=10,
            pady=4,
            borderwidth=0,
            relief="flat",
            highlightthickness=0,
            cursor="hand2",
        )
        self.change_budget_image_button.pack(side="left", padx=(6, 0))

        list_card = ttk.Frame(tab, style="Card.TFrame", padding=12)
        list_card.grid(row=1, column=0, sticky="nsew", padx=8)
        list_card.columnconfigure(0, weight=1)
        list_card.rowconfigure(1, weight=1, minsize=33)
        self.budget_table_header = tk.Frame(list_card, bg=ENTRY_BG)
        self.budget_table_header.grid(row=0, column=0, sticky="ew")
        self.budget_table_canvas = tk.Canvas(
            list_card,
            bg=ENTRY_BG,
            highlightthickness=0,
            borderwidth=0,
        )
        self.budget_table_canvas.grid(row=1, column=0, sticky="nsew")
        self.budget_table_body = tk.Frame(
            self.budget_table_canvas,
            bg=ENTRY_BG,
            highlightthickness=0,
        )
        self.budget_table_window = self.budget_table_canvas.create_window(
            (0, 0),
            window=self.budget_table_body,
            anchor="nw",
        )
        for parent in (self.budget_table_header, self.budget_table_body):
            parent.grid_columnconfigure(0, weight=3, minsize=220)
            parent.grid_columnconfigure(1, weight=2, minsize=130)
            parent.grid_columnconfigure(2, weight=2, minsize=190)
            parent.grid_columnconfigure(3, weight=1, minsize=120)
        for column, heading in enumerate(
            (
                "Nome da peça",
                "Medidas (L x C x A)",
                "Valor de venda por unidade",
                "Quantidade de peças",
            )
        ):
            self._create_table_filter_header(
                self.budget_table_header,
                column=column,
                heading=heading,
                anchor="w" if column == 0 else "center",
                get_values=lambda column=column: [
                    self._budget_table_values(budget)[column]
                    for budget in self.saved_budgets
                ],
                filters=self.budget_column_filters,
                refresh=self._refresh_saved_budgets,
                sorts=self.budget_column_sorts,
            )
        self.budgets_empty_label = ttk.Label(
            self.budget_table_canvas,
            text="Nenhum orçamento cadastrado.",
            style="TableEmpty.TLabel",
            anchor="center",
        )
        self.budgets_empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self.budget_table_body.bind(
            "<Configure>",
            lambda event: self.budget_table_canvas.configure(
                scrollregion=self.budget_table_canvas.bbox("all")
            ),
        )
        self.budget_table_canvas.bind(
            "<Configure>",
            self._resize_budget_table_canvas,
        )
        self.root.bind_all(
            "<Button-1>",
            self._clear_budget_selection_on_click,
            add="+",
        )
        budget_actions = ttk.Frame(list_card, style="Card.TFrame")
        budget_actions.grid(row=2, column=0, sticky="e", pady=(8, 0))
        self.export_budgets_button = ttk.Button(
            budget_actions,
            text="Exportar PDF",
            style="Secondary.TButton",
            command=self._export_budgets_pdf,
            state="disabled",
        )
        self.export_budgets_button.pack(side="left", padx=(0, 8))
        self.edit_budget_button = ttk.Button(
            budget_actions,
            text="Editar orçamento",
            style="Secondary.TButton",
            command=self._edit_selected_budget,
            state="disabled",
        )
        self.edit_budget_button.pack(side="left", padx=(0, 8))
        self.delete_budget_button = ttk.Button(
            budget_actions,
            text="Excluir orçamento selecionado",
            style="Secondary.TButton",
            command=self._remove_selected_budget,
            state="disabled",
        )
        self.delete_budget_button.pack(side="left", padx=(0, 8))
        self.register_sale_button = ttk.Button(
            budget_actions,
            text="Cadastrar venda",
            style="Primary.TButton",
            command=self._register_selected_sale,
            state="disabled",
        )
        self.register_sale_button.pack(side="left")
        scrollbar = ttk.Scrollbar(list_card, orient="vertical", command=self.budget_table_canvas.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.budget_table_canvas.configure(yscrollcommand=scrollbar.set)

        detail_card = ttk.Frame(tab, style="Card.TFrame", padding=12)
        detail_card.grid(row=3, column=0, sticky="nsew", padx=8, pady=(8, 8))
        detail_card.columnconfigure(0, weight=1)
        detail_card.rowconfigure(0, weight=1)
        self.empty_budget_details_label = ttk.Label(
            detail_card,
            text="Selecione um orçamento para ver os detalhes.",
            style="BudgetEmpty.TLabel",
            anchor="center",
            justify="center",
        )
        self.empty_budget_details_label.grid(
            row=0,
            column=0,
            sticky="nsew",
            padx=8,
            pady=8,
        )
        self.budget_summary_content = ttk.Frame(
            detail_card,
            style="Card.TFrame",
        )
        self.budget_summary_content.grid(row=0, column=0, sticky="nsew")
        self.budget_summary_content.columnconfigure(0, weight=1)
        self.budget_summary_content.grid_remove()

        self.budget_piece_label = ttk.Label(
            self.budget_summary_content,
            text="",
            style="CardTitle.TLabel",
        )
        self.budget_piece_label.grid(row=0, column=0, sticky="w", pady=(0, 6))

        metrics = ttk.Frame(self.budget_summary_content, style="Card.TFrame")
        metrics.grid(row=1, column=0, sticky="ew")
        metrics.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="budget_metrics")
        for column, (title, background, border, title_color, value_color) in enumerate(
            (
                ("CUSTO TOTAL", ACCENT_DARK, "#244b70", "#b7e0ff", ACCENT),
                ("CUSTO POR PEÇA", ACCENT_DARK, "#244b70", "#b7e0ff", ACCENT),
                ("LUCRO TOTAL", PROFIT_DARK, "#294966", "#c8bef5", PROFIT_ACCENT),
                ("LUCRO POR PEÇA", PROFIT_DARK, "#294966", "#c8bef5", PROFIT_ACCENT),
            )
        ):
            box = self._build_highlight_card(metrics, background, border, 0, column)
            self.budget_metric_labels.append(
                self._add_highlight_value(
                    box,
                    title,
                    background,
                    title_color,
                    value_color,
                    12,
                )
            )
        cost_grid = ttk.Frame(self.budget_summary_content, style="Card.TFrame")
        cost_grid.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        cost_grid.grid_columnconfigure((0, 1, 2), weight=1, uniform="budget_costs")
        for index, title in enumerate(
            (
                "Filamento",
                "Energia",
                "Desgaste e manutenção",
                "Gastos adicionais",
                "Embalagem",
                "Reserva para falhas",
                "Taxa",
            )
        ):
            row, column = divmod(index, 3)
            cell = tk.Frame(
                cost_grid,
                bg=SURFACE_LIGHT,
                padx=5,
                pady=3,
                highlightthickness=1,
                highlightbackground=BORDER,
            )
            cell.grid(
                row=row,
                column=column,
                sticky="ew",
                padx=(0, 2) if column == 0 else (2, 0),
                pady=1,
            )
            cell.grid_columnconfigure(0, weight=1)
            title_label = tk.Label(
                cell,
                text=title,
                bg=SURFACE_LIGHT,
                fg=MUTED,
                font=("Segoe UI", 8),
                anchor="w",
            )
            title_label.grid(row=0, column=0, sticky="ew")
            value_label = tk.Label(
                cell,
                text="",
                bg=SURFACE_LIGHT,
                fg=TEXT,
                font=("Segoe UI Semibold", 9),
                anchor="e",
            )
            value_label.grid(row=0, column=1, sticky="e", padx=(6, 0))
            self.budget_cost_value_labels.append(value_label)
        self._refresh_saved_budgets()

    def _build_sales_tab(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        ttk.Label(tab, text="Vendas registradas", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w", padx=12, pady=(12, 8)
        )
        sales_card = ttk.Frame(tab, style="Card.TFrame", padding=12)
        sales_card.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        sales_card.columnconfigure(0, weight=1)
        sales_card.rowconfigure(1, weight=1)
        self.sales_table_header = tk.Frame(sales_card, bg=ENTRY_BG)
        self.sales_table_header.grid(row=0, column=0, sticky="ew")
        self.sales_table_canvas = tk.Canvas(
            sales_card,
            bg=ENTRY_BG,
            highlightthickness=0,
            borderwidth=0,
            yscrollincrement=TABLE_SCROLL_INCREMENT,
        )
        self.sales_table_canvas.grid(row=1, column=0, sticky="nsew")
        self.sales_table_body = tk.Frame(
            self.sales_table_canvas,
            bg=ENTRY_BG,
        )
        self.sales_table_window = self.sales_table_canvas.create_window(
            (0, 0),
            window=self.sales_table_body,
            anchor="nw",
        )
        for column_index, (heading, weight, anchor) in enumerate(
            (
                ("Data/hora", 145, "w"),
                ("Peça", 180, "w"),
                ("Cliente", 180, "w"),
                ("Qtd. vendida", 105, "e"),
                ("R$/unid.", 140, "e"),
                ("Total venda", 135, "e"),
                ("Estoque", 125, "e"),
            )
        ):
            self.sales_table_header.grid_columnconfigure(
                column_index,
                weight=weight,
                minsize=80,
            )
            self.sales_table_body.grid_columnconfigure(
                column_index,
                weight=weight,
                minsize=80,
            )
            header_cell = self._create_table_filter_header(
                self.sales_table_header,
                column=column_index,
                heading=heading,
                anchor=anchor,
                get_values=lambda column=column_index: [
                    self._sale_table_values(sale)[column]
                    for sale in self.saved_sales
                ],
                filters=self.sales_column_filters,
                refresh=self._refresh_sales_table,
                sorts=self.sales_column_sorts,
            )
            header_cell.configure(
                font=("Segoe UI Semibold", 8),
                padx=3,
                pady=4,
            )
        self.sales_table_body.bind(
            "<Configure>",
            lambda _event: self.sales_table_canvas.configure(
                scrollregion=self.sales_table_canvas.bbox("all")
            ),
        )
        self.sales_table_canvas.bind(
            "<Configure>",
            self._resize_sales_table_canvas,
        )
        sales_actions = ttk.Frame(sales_card, style="Card.TFrame")
        sales_actions.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.sales_count_label = tk.Label(
            sales_actions,
            text="",
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.sales_count_label.pack(side="left", fill="x", expand=True)
        self.delete_sale_button = ttk.Button(
            sales_actions,
            text="Excluir venda selecionada",
            style="Secondary.TButton",
            command=self._delete_selected_sale,
            state="disabled",
        )
        self.delete_sale_button.pack(side="right")
        self.sales_report_button = ttk.Button(
            sales_actions,
            text="Faturamento",
            style="Secondary.TButton",
            command=self._show_sales_profit_report,
            state="disabled",
        )
        self.sales_report_button.pack(side="right", padx=(0, 8))
        self.sales_empty_label = ttk.Label(
            sales_card,
            text="Nenhuma venda cadastrada.",
            style="TableEmpty.TLabel",
            anchor="center",
        )
        self.sales_empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self._refresh_sales_table()

    def _build_clients_tab(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)

        form_card = ttk.Frame(tab, style="Card.TFrame", padding=16)
        form_card.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 12))
        ttk.Label(form_card, text="Cadastro de clientes", style="CardTitle.TLabel").pack(
            anchor="w", pady=(0, 10)
        )

        fields = ttk.Frame(form_card, style="Card.TFrame")
        fields.pack(fill="x")
        fields.columnconfigure((0, 1, 2, 3), weight=1, uniform="client_fields")
        for column, (key, label) in enumerate(
            (
                ("full_name", "Nome completo"),
                ("email", "E-mail"),
                ("phone", "Telefone"),
                ("birthday", "Aniversário"),
            )
        ):
            field_frame = ttk.Frame(fields, style="Card.TFrame")
            field_frame.grid(
                row=0,
                column=column,
                sticky="ew",
                padx=(0, 8) if column < 3 else 0,
            )
            ttk.Label(field_frame, text=label, style="Field.TLabel").pack(anchor="w")
            entry = tk.Entry(
                field_frame,
                bg=ENTRY_BG,
                fg=ENTRY_FG,
                insertbackground=ENTRY_FG,
                relief="flat",
                font=("Segoe UI", 10),
                highlightthickness=1,
                highlightbackground=BORDER,
                highlightcolor=ACCENT,
            )
            entry.pack(fill="x", ipady=5, pady=(4, 2))
            self.client_entries[key] = entry
            if key in ("phone", "birthday"):
                entry.bind(
                    "<FocusOut>",
                    lambda _event, field_key=key: self._format_client_entry(field_key),
                )
                entry.bind(
                    "<Return>",
                    lambda _event, field_key=key: self._format_client_entry(field_key),
                )

        actions = ttk.Frame(form_card, style="Card.TFrame")
        actions.pack(fill="x", pady=(10, 0))
        self.client_error = tk.Label(
            actions,
            text="",
            bg=SURFACE,
            fg=DANGER,
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.client_error.pack(side="left", fill="x", expand=True)
        self.save_client_button = ttk.Button(
            actions,
            text="Cadastrar cliente",
            style="Primary.TButton",
            command=self._save_client_form,
        )
        self.save_client_button.pack(side="right")
        self.cancel_client_edit_button = ttk.Button(
            actions,
            text="Cancelar edição",
            style="Secondary.TButton",
            command=self._cancel_client_edit,
        )

        list_card = ttk.Frame(tab, style="Card.TFrame", padding=12)
        list_card.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        list_card.columnconfigure(0, weight=1)
        list_card.rowconfigure(1, weight=1)
        ttk.Label(list_card, text="Clientes cadastrados", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 10)
        )
        clients_table_frame = ttk.Frame(list_card, style="Card.TFrame")
        clients_table_frame.grid(row=1, column=0, sticky="nsew")
        clients_table_frame.columnconfigure(0, weight=1)
        clients_table_frame.rowconfigure(1, weight=1)
        self.clients_table_header = tk.Frame(
            clients_table_frame,
            bg="#ffffff",
        )
        self.clients_table_header.grid(row=0, column=0, sticky="ew")
        self.clients_table_canvas = tk.Canvas(
            clients_table_frame,
            bg="#ffffff",
            highlightthickness=0,
            borderwidth=0,
            yscrollincrement=TABLE_SCROLL_INCREMENT,
        )
        self.clients_table_canvas.grid(row=1, column=0, sticky="nsew")
        self.clients_table_body = tk.Frame(
            self.clients_table_canvas,
            bg="#ffffff",
        )
        self.clients_table_window = self.clients_table_canvas.create_window(
            (0, 0),
            window=self.clients_table_body,
            anchor="nw",
        )
        client_columns = (
            ("Nome completo", 2),
            ("E-mail", 2),
            ("Telefone", 1),
            ("Aniversário", 1),
            ("", 0),
        )
        for column, (heading, weight) in enumerate(client_columns):
            self.clients_table_header.grid_columnconfigure(
                column,
                weight=weight,
                minsize=(100 if column == 4 else 130),
            )
            self.clients_table_body.grid_columnconfigure(
                column,
                weight=weight,
                minsize=(100 if column == 4 else 130),
            )
            if column < 4:
                self._create_table_filter_header(
                    self.clients_table_header,
                    column=column,
                    heading=heading,
                    anchor="w",
                    get_values=lambda column=column: [
                        self._client_table_values(client)[column]
                        for client in self.clients
                    ],
                    filters=self.client_column_filters,
                    refresh=self._refresh_clients_tree,
                    sorts=self.client_column_sorts,
                )
            else:
                tk.Label(
                    self.clients_table_header,
                    text=heading,
                    bg=ACCENT_DARK,
                    fg=TEXT,
                    font=("Segoe UI Semibold", 10),
                    anchor="w",
                    padx=8,
                    pady=7,
                    relief="solid",
                    borderwidth=1,
                ).grid(row=0, column=column, sticky="nsew")
        self.clients_table_header.bind(
            "<Configure>",
            self._schedule_clients_table_column_sync,
            add="+",
        )
        self.clients_table_body.bind(
            "<Configure>",
            self._on_clients_table_body_configure,
        )
        self.clients_table_canvas.bind(
            "<Configure>",
            self._resize_clients_table_canvas,
        )
        scrollbar = ttk.Scrollbar(
            clients_table_frame,
            orient="vertical",
            command=self.clients_table_canvas.yview,
        )
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.clients_table_canvas.configure(
            yscrollcommand=lambda first, last: self._update_scrollbar_visibility(
                scrollbar,
                first,
                last,
            )
        )
        client_actions = ttk.Frame(list_card, style="Card.TFrame")
        client_actions.grid(row=2, column=0, sticky="e", pady=(8, 0))
        self.edit_client_button = ttk.Button(
            client_actions,
            text="Editar cliente selecionado",
            style="Secondary.TButton",
            command=self._begin_client_edit,
            state="disabled",
        )
        self.edit_client_button.pack(side="left", padx=(0, 8))
        self.delete_client_button = ttk.Button(
            client_actions,
            text="Excluir cliente selecionado",
            style="Secondary.TButton",
            command=self._delete_selected_client,
            state="disabled",
        )
        self.delete_client_button.pack(side="left")
        self.clients_empty_label = ttk.Label(
            list_card,
            text="Nenhum cliente cadastrado.",
            style="TableEmpty.TLabel",
            anchor="center",
        )
        self.clients_empty_label.place(relx=0.5, rely=0.55, anchor="center")
        self._refresh_clients_tree()

    def _build_expenses_tab(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)

        form_card = ttk.Frame(tab, style="Card.TFrame", padding=16)
        form_card.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 12))
        ttk.Label(form_card, text="Cadastro de produtos", style="CardTitle.TLabel").pack(
            anchor="w", pady=(0, 10)
        )
        fields = ttk.Frame(form_card, style="Card.TFrame")
        fields.pack(fill="x")
        fields.columnconfigure((0, 1, 2), weight=1, uniform="expense_fields")
        for column, (key, label) in enumerate(
            (
                ("product_name", "Nome do produto"),
                ("total_value", "Valor total"),
                ("stock_quantity", "Quantidade"),
            )
        ):
            self._add_expense_field(fields, key, label, column)

        actions = ttk.Frame(form_card, style="Card.TFrame")
        actions.pack(fill="x", pady=(10, 0))
        self.expense_error = tk.Label(
            actions,
            text="",
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.expense_error.pack(side="left", fill="x", expand=True)
        self.add_expense_button = ttk.Button(
            actions,
            text="Cadastrar produto",
            style="Primary.TButton",
            command=self._register_expense,
        )
        self.add_expense_button.pack(side="right")
        self.use_expense_button = ttk.Button(
            actions,
            text="Produto gasto",
            style="Secondary.TButton",
            command=self._use_selected_expense,
        )
        self.use_expense_button.pack(side="right", padx=(0, 8))
        self.save_expense_edit_button = ttk.Button(
            actions,
            text="Salvar edição",
            style="Primary.TButton",
            command=self._edit_selected_expense,
        )
        self.cancel_expense_edit_button = ttk.Button(
            actions,
            text="Cancelar edição",
            style="Secondary.TButton",
            command=self._cancel_expense_edit,
        )

        list_card = ttk.Frame(tab, style="Card.TFrame", padding=12)
        list_card.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        list_card.columnconfigure(0, weight=1)
        list_card.rowconfigure(1, weight=1)
        expense_heading = ttk.Frame(list_card, style="Card.TFrame")
        expense_heading.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        expense_heading.columnconfigure(0, weight=1)
        ttk.Label(
            expense_heading,
            text="Produtos cadastrados",
            style="CardTitle.TLabel",
        ).grid(row=0, column=0, sticky="w")
        table_frame = ttk.Frame(list_card, style="Card.TFrame")
        table_frame.grid(row=1, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(1, weight=1)
        self.expense_table_header = tk.Frame(table_frame, bg=ENTRY_BG)
        self.expense_table_header.grid(row=0, column=0, sticky="ew")
        self.expense_table_canvas = tk.Canvas(
            table_frame,
            bg=ENTRY_BG,
            highlightthickness=0,
            borderwidth=0,
        )
        self.expense_table_canvas.grid(row=1, column=0, sticky="nsew")
        self.expense_table_body = tk.Frame(
            self.expense_table_canvas,
            bg=ENTRY_BG,
        )
        self.expense_table_window = self.expense_table_canvas.create_window(
            (0, 0),
            window=self.expense_table_body,
            anchor="nw",
        )
        for column, (heading, weight, minsize) in enumerate(
            (
                ("Nome do produto", 3, 180),
                ("Valor total", 1, 140),
                ("Valor por unidade", 1, 160),
                ("Quantidade", 1, 170),
            )
        ):
            for parent in (self.expense_table_header, self.expense_table_body):
                parent.grid_columnconfigure(
                    column,
                    weight=weight,
                    minsize=minsize,
                )
            self._create_table_filter_header(
                self.expense_table_header,
                column=column,
                heading=heading,
                anchor="w" if column == 0 else "center",
                get_values=lambda column=column: [
                    (
                        item.product_name,
                        format_currency(item.total_value),
                        format_currency(item.unit_value) if item.unit_value is not None else "—",
                        str(item.stock_quantity),
                    )[column]
                    for item in self.expense_items
                ],
                filters={},
                refresh=self._refresh_expenses_table,
                sorts=self.expense_column_sorts,
            )
        self.expense_table_body.bind(
            "<Configure>",
            lambda _event: self.expense_table_canvas.configure(
                scrollregion=self.expense_table_canvas.bbox("all")
            ),
        )
        self.expense_table_canvas.bind(
            "<Configure>",
            self._resize_expense_table_canvas,
        )
        scrollbar = ttk.Scrollbar(
            table_frame,
            orient="vertical",
            command=self.expense_table_canvas.yview,
        )
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.expense_table_canvas.configure(yscrollcommand=scrollbar.set)
        table_actions = ttk.Frame(list_card, style="Card.TFrame")
        table_actions.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.expense_total_label = ttk.Label(
            table_actions,
            text="Total gasto: R$ 0,00",
            style="Breakdown.TLabel",
        )
        self.expense_total_label.pack(side="left")
        self.delete_expense_button = ttk.Button(
            table_actions,
            text="Excluir produto selecionado",
            style="Secondary.TButton",
            command=self._delete_selected_expense,
            state="disabled",
        )
        self.delete_expense_button.pack(side="right")
        self.edit_expense_button = ttk.Button(
            table_actions,
            text="Editar produto selecionado",
            style="Secondary.TButton",
            command=self._edit_selected_expense,
            state="disabled",
        )
        self.edit_expense_button.pack(side="right", padx=(0, 8))
        self.expenses_empty_label = ttk.Label(
            self.expense_table_canvas,
            text="Nenhum produto cadastrado.",
            style="TableEmpty.TLabel",
            anchor="center",
        )
        self.expenses_empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self._refresh_expenses_table()

    def _add_expense_field(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        column: int,
    ) -> None:
        field_frame = ttk.Frame(parent, style="Card.TFrame")
        field_frame.grid(
            row=0,
            column=column,
            sticky="ew",
            padx=(0, 8) if column < 2 else 0,
        )
        ttk.Label(field_frame, text=label, style="Field.TLabel").pack(anchor="w")
        entry = tk.Entry(
            field_frame,
            bg=ENTRY_BG,
            fg=ENTRY_FG,
            insertbackground=ENTRY_FG,
            relief="flat",
            font=("Segoe UI", 10),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        entry.pack(fill="x", ipady=5, pady=(4, 2))
        self.expense_entries[key] = entry

    def _load_expense_items(self) -> None:
        if not self.expense_file.exists():
            return
        try:
            data = json.loads(self.expense_file.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError("Os dados de produtos devem ser uma lista.")
            self.expense_items = [expense_item_from_dict(item) for item in data]
        except (
            OSError,
            json.JSONDecodeError,
            InvalidOperation,
            TypeError,
            ValueError,
        ) as error:
            self.expense_items = []
            messagebox.showerror(
                "Erro ao carregar produtos",
                f"Não foi possível carregar os produtos cadastrados: {error}",
                parent=self.root,
            )

    def _save_expense_items(self, items: list[ExpenseItem]) -> bool:
        temporary_file = self.expense_file.with_name(
            f"{self.expense_file.name}.{uuid.uuid4().hex}.tmp"
        )
        try:
            self.expense_file.parent.mkdir(parents=True, exist_ok=True)
            temporary_file.write_text(
                json.dumps(
                    [expense_item_to_dict(item) for item in items],
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            temporary_file.replace(self.expense_file)
            return True
        except OSError as error:
            self.expense_error.configure(
                text=f"Não foi possível salvar o produto: {error}",
                fg=DANGER,
            )
            messagebox.showerror(
                "Erro ao salvar produto",
                f"Não foi possível salvar os produtos cadastrados: {error}",
                parent=self.root,
            )
            try:
                temporary_file.unlink(missing_ok=True)
            except OSError as cleanup_error:
                messagebox.showwarning(
                    "Falha na limpeza temporária",
                    f"Não foi possível remover um arquivo temporário: {cleanup_error}",
                    parent=self.root,
                )
            return False

    def _register_expense(self) -> None:
        try:
            item = create_expense_item(
                self.expense_entries["product_name"].get(),
                self.expense_entries["total_value"].get(),
                self.expense_entries["stock_quantity"].get(),
            )
        except ValueError as error:
            self.expense_error.configure(text=str(error), fg=DANGER)
            return

        updated_items = [*self.expense_items, item]
        if not self._save_expense_items(updated_items):
            return
        self.expense_items = updated_items
        self.selected_expense_index = None
        for entry in self.expense_entries.values():
            entry.delete(0, tk.END)
        self._refresh_expenses_table()
        self.expense_error.configure(
            text="Produto cadastrado com sucesso.",
            fg=PROFIT_ACCENT,
        )

    def _use_selected_expense(self) -> None:
        index = self.selected_expense_index
        if index is None:
            self.expense_error.configure(
                text="Erro: selecione um produto da lista para registrar o consumo.",
                fg=DANGER,
            )
            return

        quantity_text = self.expense_entries["stock_quantity"].get().strip()
        if not quantity_text:
            self.expense_error.configure(
                text="Erro: informe a quantidade consumida.",
                fg=DANGER,
            )
            return
        try:
            quantity_used = int(quantity_text)
        except ValueError:
            self.expense_error.configure(
                text="Erro: informe uma quantidade inteira válida.",
                fg=DANGER,
            )
            return
        if quantity_used <= 0:
            self.expense_error.configure(
                text="Erro: a quantidade consumida deve ser maior que zero.",
                fg=DANGER,
            )
            return
        if index < 0 or index >= len(self.expense_items):
            self.expense_error.configure(
                text="Erro: o produto selecionado não existe na lista.",
                fg=DANGER,
            )
            self.selected_expense_index = None
            self._refresh_expenses_table()
            return

        item = self.expense_items[index]
        if quantity_used > item.stock_quantity:
            self.expense_error.configure(
                text=(
                    "Erro: quantidade insuficiente."
                    f" Disponível: {item.stock_quantity}."
                ),
                fg=DANGER,
            )
            return

        remaining_quantity = item.stock_quantity - quantity_used
        updated_items = list(self.expense_items)
        updated_items[index] = replace(item, stock_quantity=remaining_quantity)
        if not self._save_expense_items(updated_items):
            return
        self.expense_items = updated_items
        self.expense_entries["stock_quantity"].delete(0, tk.END)
        self._refresh_expenses_table()
        self.expense_error.configure(
            text=(
                "Consumo registrado. Quantidade restante: "
                f"{remaining_quantity}."
            ),
            fg=PROFIT_ACCENT,
        )

    def _refresh_expenses_table(self) -> None:
        if not hasattr(self, "expense_table_body"):
            return
        self.expense_total_label.configure(
            text=(
                "Total gasto: "
                f"{format_currency(calculate_total_expenses(self.expense_items))}"
            )
        )
        for widget in self.expense_table_body.grid_slaves():
            widget.destroy()
        if self.selected_expense_index is not None and not (
            0 <= self.selected_expense_index < len(self.expense_items)
        ):
            self.selected_expense_index = None
        has_selection = self.selected_expense_index is not None
        action_state = (
            "normal"
            if has_selection and self.editing_expense_index is None
            else "disabled"
        )
        self.edit_expense_button.configure(state=action_state)
        self.delete_expense_button.configure(state=action_state)

        for row, index in enumerate(self._expense_table_display_indexes()):
            item = self.expense_items[index]
            if item.stock_quantity == 0:
                background = "#ff8f8f"
            elif index == self.selected_expense_index:
                background = "#d9efff"
            else:
                background = ENTRY_BG
            unit_value = item.unit_value
            values = (
                item.product_name,
                format_currency(item.total_value),
                (
                    format_currency(unit_value)
                    if unit_value is not None
                    else "—"
                ),
                str(item.stock_quantity),
            )
            for column, value in enumerate(values):
                cell = tk.Label(
                    self.expense_table_body,
                    text=value,
                    bg=background,
                    fg="#1b1b1b",
                    font=("Segoe UI", 10),
                    anchor="w" if column in (0, 1) else "e",
                    padx=8,
                    pady=7,
                    relief="solid",
                    borderwidth=1,
                    cursor="hand2",
                )
                cell.grid(row=row, column=column, sticky="nsew")
                cell.bind(
                    "<Button-1>",
                    lambda _event, index=index: self._select_expense_row(index),
                )
        self.expense_table_body.update_idletasks()
        self._sync_expense_table_columns()
        self.expense_table_canvas.configure(
            scrollregion=self.expense_table_canvas.bbox("all")
        )
        if self.expense_items:
            self.expenses_empty_label.place_forget()
        else:
            self.expenses_empty_label.place(relx=0.5, rely=0.5, anchor="center")

    def _select_expense_row(self, index: int) -> None:
        if (
            self.editing_expense_index is not None
            or index < 0
            or index >= len(self.expense_items)
        ):
            return
        self.expense_table_canvas.focus_set()
        self.selected_expense_index = index
        product_name_entry = self.expense_entries["product_name"]
        product_name_entry.delete(0, tk.END)
        product_name_entry.insert(0, self.expense_items[index].product_name)
        self._refresh_expenses_table()

    def _edit_selected_expense(self) -> None:
        if self.editing_expense_index is None:
            index = self.selected_expense_index
            if index is None or index < 0 or index >= len(self.expense_items):
                self.expense_error.configure(
                    text="Selecione um produto para editar.",
                    fg=DANGER,
                )
                return
            item = self.expense_items[index]
            for key, value in (
                ("product_name", item.product_name),
                ("total_value", format_currency(item.total_value)),
                ("stock_quantity", str(item.stock_quantity)),
            ):
                entry = self.expense_entries[key]
                entry.delete(0, tk.END)
                entry.insert(0, value)
            self.editing_expense_index = index
            self.add_expense_button.pack_forget()
            self.use_expense_button.pack_forget()
            self.edit_expense_button.pack_forget()
            self.delete_expense_button.pack_forget()
            self.save_expense_edit_button.pack(side="right")
            self.cancel_expense_edit_button.pack(side="right", padx=(0, 8))
            self._refresh_expenses_table()
            self.expense_error.configure(
                text="Edite os campos e clique em “Salvar edição”.",
                fg=MUTED,
            )
            return

        index = self.editing_expense_index
        if index < 0 or index >= len(self.expense_items):
            self.expense_error.configure(
                text="O produto selecionado não está mais disponível.",
                fg=DANGER,
            )
            return
        try:
            updated_item = update_expense_item(
                self.expense_items[index],
                self.expense_entries["product_name"].get(),
                self.expense_entries["total_value"].get(),
                self.expense_entries["stock_quantity"].get(),
            )
        except ValueError as error:
            self.expense_error.configure(text=str(error), fg=DANGER)
            return

        updated_items = list(self.expense_items)
        updated_items[index] = updated_item
        if not self._save_expense_items(updated_items):
            return
        self.expense_items = updated_items
        self.editing_expense_index = None
        self.selected_expense_index = index
        self.save_expense_edit_button.pack_forget()
        self.cancel_expense_edit_button.pack_forget()
        self.add_expense_button.pack(side="right")
        self.use_expense_button.pack(side="right", padx=(0, 8))
        self.delete_expense_button.pack(side="right")
        self.edit_expense_button.pack(side="right", padx=(0, 8))
        for entry in self.expense_entries.values():
            entry.delete(0, tk.END)
        self._refresh_expenses_table()
        self.expense_error.configure(
            text="Produto atualizado com sucesso.",
            fg=PROFIT_ACCENT,
        )

    def _cancel_expense_edit(self) -> None:
        self.editing_expense_index = None
        self.save_expense_edit_button.pack_forget()
        self.cancel_expense_edit_button.pack_forget()
        self.add_expense_button.pack(side="right")
        self.use_expense_button.pack(side="right", padx=(0, 8))
        self.delete_expense_button.pack(side="right")
        self.edit_expense_button.pack(side="right", padx=(0, 8))
        for entry in self.expense_entries.values():
            entry.delete(0, tk.END)
        self._refresh_expenses_table()
        self.expense_error.configure(text="", fg=MUTED)

    def _delete_selected_expense(self) -> None:
        if self.editing_expense_index is not None:
            self.expense_error.configure(
                text="Salve a edição antes de excluir o produto.",
                fg=DANGER,
            )
            return
        index = self.selected_expense_index
        if index is None or index < 0 or index >= len(self.expense_items):
            self.expense_error.configure(
                text="Selecione um produto para excluir.",
                fg=DANGER,
            )
            self.selected_expense_index = None
            self._refresh_expenses_table()
            return
        item = self.expense_items[index]
        if not self._show_centered_confirmation(
            "Confirmar exclusão",
            f"Deseja realmente excluir o produto “{item.product_name}”?",
        ):
            return
        updated_items = [
            current
            for item_index, current in enumerate(self.expense_items)
            if item_index != index
        ]
        if not self._save_expense_items(updated_items):
            return
        self.expense_items = updated_items
        self.selected_expense_index = None
        self._refresh_expenses_table()
        self.expense_error.configure(
            text="Produto excluído com sucesso.",
            fg=PROFIT_ACCENT,
        )

    def _load_clients(self) -> None:
        if not self.client_file.exists():
            return
        try:
            data = json.loads(self.client_file.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError("Os dados de clientes devem ser uma lista.")
            clients = [client_record_from_dict(item) for item in data]
            if len({client.client_id for client in clients}) != len(clients):
                raise ValueError("Há identificadores de cliente duplicados.")
            self.clients = clients
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
            self.clients = []
            messagebox.showerror(
                "Erro ao carregar clientes",
                f"Não foi possível carregar os clientes cadastrados: {error}",
                parent=self.root,
            )

    def _save_clients(self, clients: list[Client]) -> bool:
        temporary_file = self.client_file.with_name(
            f"{self.client_file.name}.{uuid.uuid4().hex}.tmp"
        )
        try:
            self.client_file.parent.mkdir(parents=True, exist_ok=True)
            temporary_file.write_text(
                json.dumps(
                    [client_record_to_dict(client) for client in clients],
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            temporary_file.replace(self.client_file)
            return True
        except OSError as error:
            self.client_error.configure(text=f"Não foi possível salvar o cliente: {error}")
            messagebox.showerror(
                "Erro ao salvar cliente",
                f"Não foi possível salvar os dados do cliente: {error}",
                parent=self.root,
            )
            try:
                temporary_file.unlink(missing_ok=True)
            except OSError as cleanup_error:
                messagebox.showwarning(
                    "Falha na limpeza temporária",
                    f"Não foi possível remover um arquivo temporário: {cleanup_error}",
                    parent=self.root,
                )
            return False

    def _refresh_clients_tree(self) -> None:
        if not hasattr(self, "clients_table_body"):
            return
        for widget in self.clients_table_body.winfo_children():
            widget.destroy()
        visible_clients = []
        base_indexes = list(range(len(self.clients)))
        if not self.client_column_sorts:
            base_indexes = client_display_order(self.clients)
        else:
            for column in sorted(self.client_column_sorts, reverse=True):
                base_indexes = self._sort_table_indexes(
                    base_indexes,
                    column,
                    self.client_column_sorts,
                    lambda index, column=column: self._client_table_values(
                        self.clients[index]
                    )[column],
                )
        for index in base_indexes:
            client = self.clients[index]
            values = self._client_table_values(client)
            if _matches_selected_filters(values, self.client_column_filters):
                visible_clients.append((client, values))

        visible_client_ids = {
            client.client_id for client, _values in visible_clients
        }
        if self.selected_client_id not in visible_client_ids:
            self.selected_client_id = None

        for index, (client, values) in enumerate(visible_clients):
            background = "#d9efff" if client.client_id == self.selected_client_id else "#ffffff"
            for column, value in enumerate(values):
                cell = tk.Label(
                    self.clients_table_body,
                    text=value,
                    bg=background,
                    fg="#1b1b1b",
                    font=("Segoe UI", 10),
                    anchor="w",
                    padx=8,
                    pady=7,
                    relief="solid",
                    borderwidth=1,
                    cursor="hand2",
                )
                cell.grid(row=index, column=column, sticky="nsew")
                cell.bind(
                    "<Button-1>",
                    lambda _event, client_id=client.client_id: self._select_client_row(
                        client_id
                    ),
                )
            ttk.Button(
                self.clients_table_body,
                text="Histórico",
                style="Secondary.TButton",
                command=lambda client_id=client.client_id: self._show_client_purchase_history(
                    client_id
                ),
            ).grid(row=index, column=4, sticky="ew", padx=4, pady=3)
        self.clients_table_body.update_idletasks()
        self._sync_clients_table_columns()
        self._update_table_canvas_scrollregion(
            self.clients_table_canvas,
            self.clients_table_body,
            self.clients_table_window,
            len(visible_clients),
        )
        if visible_clients:
            self.clients_empty_label.place_forget()
        else:
            self.clients_empty_label.configure(
                text=(
                    "Nenhum cliente encontrado."
                    if self.client_column_filters
                    else "Nenhum cliente cadastrado."
                )
            )
            self.clients_empty_label.place(relx=0.5, rely=0.55, anchor="center")
        self._update_client_actions()

    def _select_client_row(self, client_id: str) -> None:
        self.clients_table_canvas.focus_set()
        self.selected_client_id = client_id
        self._refresh_clients_tree()

    def _update_client_actions(self) -> None:
        has_selection = self._selected_client() is not None
        selection_enabled = has_selection and self.editing_client_id is None
        state = "normal" if selection_enabled else "disabled"
        self.edit_client_button.configure(state=state)
        self.delete_client_button.configure(state=state)

    def _selected_client(self) -> Client | None:
        return next(
            (
                client
                for client in self.clients
                if client.client_id == self.selected_client_id
            ),
            None,
        )

    def _show_client_purchase_history(self, client_id: str) -> None:
        client = next(
            (item for item in self.clients if item.client_id == client_id),
            None,
        )
        if client is None:
            return
        sales = client_purchase_history(client, self.saved_sales)
        dialog, content = self._create_centered_dialog(
            "Histórico de compras",
            820,
            480,
        )
        self._add_popup_heading(
            content,
            "H",
            "Histórico de compras",
            f"Vendas registradas para {client.full_name}.",
        )

        history_frame = ttk.Frame(content, style="Card.TFrame")
        history_frame.pack(fill="both", expand=True)
        history_frame.columnconfigure(0, weight=1)
        history_frame.rowconfigure(0, weight=1)
        if sales:
            history_tree = ttk.Treeview(
                history_frame,
                columns=("date", "piece", "quantity", "unit_price", "total"),
                show="headings",
            )
            for column, heading, width, anchor in (
                ("date", "Data e hora", 150, "w"),
                ("piece", "Peça", 220, "w"),
                ("quantity", "Quantidade", 100, "e"),
                ("unit_price", "Valor por unidade", 150, "e"),
                ("total", "Total", 150, "e"),
            ):
                history_tree.heading(column, text=heading)
                history_tree.column(column, width=width, anchor=anchor)
            for index, sale in enumerate(sales):
                sold_at = datetime.fromisoformat(sale.sold_at).astimezone()
                history_tree.insert(
                    "",
                    "end",
                    iid=str(index),
                    values=(
                        sold_at.strftime("%d/%m/%Y %H:%M"),
                        sale.piece_name,
                        sale.quantity_sold,
                        format_currency(sale.sale_price_per_piece),
                        format_currency(sale.total_value),
                    ),
                )
            history_tree.grid(row=0, column=0, sticky="nsew")
            scrollbar = ttk.Scrollbar(
                history_frame,
                orient="vertical",
                command=history_tree.yview,
            )
            scrollbar.grid(row=0, column=1, sticky="ns")
            history_tree.configure(yscrollcommand=scrollbar.set)
            self._bind_widget_mouse_wheel(history_tree, history_tree)
        else:
            ttk.Label(
                history_frame,
                text="Nenhuma compra registrada para este cliente.",
                style="BudgetEmpty.TLabel",
                anchor="center",
            ).grid(row=0, column=0, sticky="nsew")

        close_button = ttk.Button(
            content,
            text="Fechar",
            style="Secondary.TButton",
            command=dialog.destroy,
        )
        close_button.pack(anchor="e", pady=(10, 0))
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        self.root.wait_window(dialog)

    def _begin_client_edit(self) -> None:
        client = self._selected_client()
        if client is None:
            self.client_error.configure(text="Selecione um cliente para editar.")
            return
        self.editing_client_id = client.client_id
        for key, value in (
            ("full_name", client.full_name),
            ("email", client.email),
            ("phone", client.phone),
            (
                "birthday",
                date.fromisoformat(client.birthday).strftime("%d/%m/%Y"),
            ),
        ):
            entry = self.client_entries[key]
            entry.delete(0, tk.END)
            entry.insert(0, value)
        self.save_client_button.configure(text="Salvar edição")
        self.cancel_client_edit_button.pack(side="right", padx=(0, 8))
        self.client_error.configure(text="Edite os dados e salve as alterações.")
        self._update_client_actions()

    def _cancel_client_edit(self) -> None:
        self.editing_client_id = None
        self._clear_client_form()
        self.save_client_button.configure(text="Cadastrar cliente")
        self.cancel_client_edit_button.pack_forget()
        self.client_error.configure(text="")
        self._update_client_actions()

    def _clear_client_form(self) -> None:
        for entry in self.client_entries.values():
            entry.delete(0, tk.END)

    def _format_client_entry(self, key: str) -> None:
        entry = self.client_entries[key]
        value = entry.get()
        formatted_value = (
            format_client_phone(value)
            if key == "phone"
            else format_client_birthday(value)
        )
        if formatted_value != value:
            entry.delete(0, tk.END)
            entry.insert(0, formatted_value)

    def _save_client_form(self) -> None:
        self._format_client_entry("phone")
        self._format_client_entry("birthday")
        try:
            client = create_client_record(
                self.client_entries["full_name"].get(),
                self.client_entries["email"].get(),
                self.client_entries["phone"].get(),
                self.client_entries["birthday"].get(),
                self.editing_client_id,
            )
        except ValueError as error:
            self.client_error.configure(text=str(error))
            return

        if self.editing_client_id is None:
            updated_clients = [*self.clients, client]
        else:
            if not any(
                current.client_id == self.editing_client_id
                for current in self.clients
            ):
                self.client_error.configure(text="O cliente selecionado não existe mais.")
                return
            updated_clients = [
                client if current.client_id == self.editing_client_id else current
                for current in self.clients
            ]
        if not self._save_clients(updated_clients):
            return
        self.clients = updated_clients
        self.editing_client_id = None
        self._clear_client_form()
        self.save_client_button.configure(text="Cadastrar cliente")
        self.cancel_client_edit_button.pack_forget()
        self._refresh_clients_tree()
        self.client_error.configure(text="Cliente cadastrado com sucesso.")

    def _delete_selected_client(self) -> None:
        client = self._selected_client()
        if client is None:
            self.client_error.configure(text="Selecione um cliente para excluir.")
            return
        confirmed = self._show_centered_confirmation(
            "Confirmar exclusão",
            f"Deseja realmente excluir o cadastro de {client.full_name}?",
        )
        if not confirmed:
            return
        updated_clients = [
            current
            for current in self.clients
            if current.client_id != client.client_id
        ]
        if not self._save_clients(updated_clients):
            return
        self.clients = updated_clients
        self.selected_client_id = None
        self._refresh_clients_tree()
        self.client_error.configure(text="Cliente excluído com sucesso.")

    def _load_budgets(self) -> None:
        if not self.budget_file.exists():
            return
        try:
            data = json.loads(self.budget_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                self.saved_budgets = [saved_budget_from_dict(item) for item in data]
                self.saved_sales = []
            elif isinstance(data, dict):
                budgets_data = data.get("budgets")
                sales_data = data.get("sales", [])
                if not isinstance(budgets_data, list) or not isinstance(sales_data, list):
                    raise ValueError("Os dados de orçamentos e vendas são inválidos.")
                self.saved_budgets = [
                    saved_budget_from_dict(item) for item in budgets_data
                ]
                self.saved_sales = [sale_record_from_dict(item) for item in sales_data]
            else:
                raise ValueError("Os dados salvos devem ser uma lista ou objeto.")
        except (OSError, json.JSONDecodeError, InvalidOperation, KeyError, TypeError, ValueError) as error:
            self.saved_budgets = []
            self.saved_sales = []
            messagebox.showerror(
                "Erro ao carregar orçamentos",
                f"Não foi possível carregar os orçamentos salvos: {error}",
                parent=self.root,
            )

    def _load_pricing_cost_settings(self) -> dict[str, str]:
        settings = {
            "filament_price_per_kg": "",
            "energy_cost_per_hour": "",
        }
        if not self.pricing_settings_file.exists():
            return settings
        try:
            data = json.loads(self.pricing_settings_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("As preferências devem estar em um objeto JSON.")
            for key in settings:
                value = data.get(key, "")
                if not isinstance(value, str):
                    raise ValueError(f"O valor de “{key}” é inválido.")
                if value:
                    settings[key] = format_currency_input(
                        parse_decimal(value, key)
                    )
            return settings
        except (OSError, json.JSONDecodeError, InvalidOperation, TypeError, ValueError) as error:
            messagebox.showerror(
                "Erro ao carregar preferências",
                f"Não foi possível carregar os valores de filamento e energia: {error}",
                parent=self.root,
            )
            return settings

    def _save_pricing_cost_settings(self) -> bool:
        settings: dict[str, str] = {}
        try:
            for key in ("filament_price_per_kg", "energy_cost_per_hour"):
                value = self.entries[key].get().strip()
                if value:
                    parsed_value = parse_decimal(value, key)
                    settings[key] = format_currency_input(parsed_value)
                else:
                    settings[key] = ""
            self.pricing_settings_file.parent.mkdir(parents=True, exist_ok=True)
            self.pricing_settings_file.write_text(
                json.dumps(settings, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self.pricing_cost_settings = settings
            return True
        except (OSError, ValueError) as error:
            self.error_label.configure(
                text=f"Não foi possível salvar valor do filamento e energia: {error}"
            )
            return False

    def _close_app(self) -> None:
        if self._save_pricing_cost_settings():
            self.root.destroy()

    def _check_for_updates(self) -> None:
        if self._update_in_progress:
            return
        self._update_in_progress = True
        self.update_button.configure(text="Verificando...", state="disabled")
        threading.Thread(
            target=self._check_for_updates_worker,
            daemon=True,
        ).start()
        self.root.after(100, self._poll_update_results)

    def _check_for_updates_worker(self) -> None:
        try:
            release = find_update(APP_VERSION)
        except UpdateError as error:
            self._update_results.put(("check", error))
        else:
            self._update_results.put(("check", release))

    def _start_update_download(self, release: UpdateRelease) -> None:
        self._update_in_progress = True
        self.update_button.configure(text="Baixando...", state="disabled")
        threading.Thread(
            target=self._download_update_worker,
            args=(release,),
            daemon=True,
        ).start()
        self.root.after(100, self._poll_update_results)

    def _download_update_worker(self, release: UpdateRelease) -> None:
        try:
            installer_path = download_update(release)
        except UpdateError as error:
            self._update_results.put(("download", error))
        else:
            self._update_results.put(("download", installer_path))

    def _poll_update_results(self) -> None:
        try:
            action, result = self._update_results.get_nowait()
        except queue.Empty:
            self.root.after(100, self._poll_update_results)
            return

        if action == "check":
            self._update_in_progress = False
            self.update_button.configure(
                text="Verificar atualizações",
                state="normal",
            )
            if isinstance(result, UpdateError):
                messagebox.showerror("Atualizações", str(result), parent=self.root)
            elif result is None:
                messagebox.showinfo(
                    "Atualizações",
                    f"O aplicativo já está atualizado (versão {APP_VERSION}).",
                    parent=self.root,
                )
            elif isinstance(result, UpdateRelease):
                if messagebox.askyesno(
                    "Atualização disponível",
                    (
                        f"A versão {result.version} está disponível. "
                        "Deseja baixar e instalar agora?"
                    ),
                    parent=self.root,
                ):
                    self._start_update_download(result)
            else:
                raise RuntimeError("Resposta inesperada ao verificar atualizações.")
        elif action == "download":
            if isinstance(result, UpdateError):
                self._update_in_progress = False
                self.update_button.configure(
                    text="Verificar atualizações",
                    state="normal",
                )
                messagebox.showerror("Atualização", str(result), parent=self.root)
            elif isinstance(result, Path):
                self._install_downloaded_update(result)
            else:
                raise RuntimeError("Resposta inesperada ao baixar atualização.")
        else:
            raise RuntimeError(f"Ação de atualização desconhecida: {action}")

    def _install_downloaded_update(self, installer_path: Path) -> None:
        if not self._save_pricing_cost_settings():
            self._update_in_progress = False
            self.update_button.configure(
                text="Verificar atualizações",
                state="normal",
            )
            messagebox.showerror(
                "Atualização",
                "Corrija os campos inválidos antes de instalar a atualização.",
                parent=self.root,
            )
            return
        try:
            subprocess.Popen(
                [
                    str(installer_path),
                    "/VERYSILENT",
                    "/SUPPRESSMSGBOXES",
                    "/NORESTART",
                    "/CLOSEAPPLICATIONS",
                ],
                close_fds=True,
            )
        except OSError as error:
            self._update_in_progress = False
            self.update_button.configure(
                text="Verificar atualizações",
                state="normal",
            )
            messagebox.showerror(
                "Atualização",
                f"Não foi possível iniciar o instalador: {error}",
                parent=self.root,
            )
            return
        self.root.destroy()

    def _write_budgets(
        self,
        budgets: list[SavedBudget],
        sales: list[SaleRecord] | None = None,
    ) -> bool:
        temporary_file = self.budget_file.with_name(
            f"{self.budget_file.name}.{uuid.uuid4().hex}.tmp"
        )
        try:
            self.budget_file.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "budgets": [saved_budget_to_dict(budget) for budget in budgets],
                "sales": [
                    sale_record_to_dict(sale)
                    for sale in (self.saved_sales if sales is None else sales)
                ],
            }
            temporary_file.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temporary_file.replace(self.budget_file)
            return True
        except OSError as error:
            self.error_label.configure(text=f"Não foi possível salvar os dados: {error}")
            messagebox.showerror(
                "Erro ao salvar dados",
                f"Não foi possível salvar os orçamentos e as vendas: {error}",
                parent=self.root,
            )
            try:
                temporary_file.unlink(missing_ok=True)
            except OSError as cleanup_error:
                messagebox.showwarning(
                    "Falha na limpeza temporária",
                    f"Não foi possível remover um arquivo temporário: {cleanup_error}",
                    parent=self.root,
                )
            return False

    def _refresh_saved_budgets(self) -> None:
        if not hasattr(self, "budget_table_body"):
            return
        self.export_budgets_button.configure(
            state="normal" if self.saved_budgets else "disabled"
        )
        for widget in self.budget_table_body.grid_slaves():
            widget.destroy()
        if (
            self.selected_budget_index is not None
            and self.selected_budget_index >= len(self.saved_budgets)
        ):
            self.selected_budget_index = None

        visible_budgets = []
        for index in self._budget_table_display_indexes():
            budget = self.saved_budgets[index]
            values = self._budget_table_values(budget)
            if _matches_selected_filters(values, self.budget_column_filters):
                visible_budgets.append((index, budget, values))

        visible_indexes = {index for index, _budget, _values in visible_budgets}
        selection_hidden = (
            self.selected_budget_index is not None
            and self.selected_budget_index not in visible_indexes
        )
        if selection_hidden:
            self.selected_budget_index = None

        for row, (index, budget, values) in enumerate(visible_budgets):
            selected = index == self.selected_budget_index
            if budget.quantity == 0:
                background = "#ff8f8f"
            elif selected:
                background = "#d9efff"
            else:
                background = ENTRY_BG
            for column, value in enumerate(values):
                cell = tk.Label(
                    self.budget_table_body,
                    text=value,
                    bg=background,
                    fg="#1b1b1b",
                    font=("Segoe UI", 10),
                    anchor="w" if column == 0 else "e",
                    padx=8,
                    pady=7,
                    relief="solid",
                    borderwidth=1,
                    cursor="hand2",
                )
                cell.budget_index = index
                cell.grid(row=row, column=column, sticky="nsew")
        self.budget_table_body.update_idletasks()
        self._sync_budget_table_columns()
        self.budget_table_canvas.configure(
            scrollregion=self.budget_table_canvas.bbox("all")
        )
        if visible_budgets:
            self.budgets_empty_label.place_forget()
        else:
            self.budgets_empty_label.configure(
                text=(
                    "Nenhum orçamento encontrado."
                    if self.budget_column_filters
                    else "Nenhum orçamento cadastrado."
                )
            )
            self.budgets_empty_label.place(relx=0.5, rely=0.5, anchor="center")
        if selection_hidden:
            self._show_empty_budget_details()

    def _ask_budgets_to_export(self) -> list[SavedBudget] | None:
        ordered_budgets = [
            self.saved_budgets[index]
            for index in self._budget_table_display_indexes()
            if has_valid_piece_dimensions(self.saved_budgets[index].dimensions)
            and _matches_selected_filters(
                self._budget_table_values(self.saved_budgets[index]),
                self.budget_column_filters,
            )
        ]
        if not ordered_budgets:
            messagebox.showwarning(
                "Nenhum produto disponível",
                "Não há orçamentos com medidas válidas para exportar.",
                parent=self.root,
            )
            return None
        dialog, content = self._create_centered_dialog(
            "Selecionar produtos para exportar",
            560,
            540,
        )
        self._add_popup_heading(
            content,
            "PDF",
            "Produtos para exportar",
            "Escolha quais produtos devem aparecer na tabela de preços.",
        )

        selection_actions = ttk.Frame(content, style="Card.TFrame")
        selection_actions.pack(fill="x", pady=(0, 8))
        canvas_frame = ttk.Frame(content, style="Card.TFrame")
        canvas_frame.pack(fill="both", expand=True)
        canvas_frame.columnconfigure(0, weight=1)
        canvas_frame.rowconfigure(0, weight=1)
        canvas = tk.Canvas(
            canvas_frame,
            bg=SURFACE_LIGHT,
            highlightthickness=0,
            borderwidth=0,
        )
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            canvas_frame,
            orient="vertical",
            command=canvas.yview,
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scrollbar.set)
        items_frame = tk.Frame(canvas, bg=SURFACE_LIGHT)
        items_window = canvas.create_window(
            (0, 0),
            window=items_frame,
            anchor="nw",
        )
        items_frame.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(items_window, width=event.width),
        )
        self._bind_widget_mouse_wheel(canvas, canvas)
        self._bind_widget_mouse_wheel(items_frame, canvas)

        variables: list[tk.BooleanVar] = []
        for budget in ordered_budgets:
            variable = tk.BooleanVar(master=dialog, value=True)
            variables.append(variable)
            label = budget.piece_name
            if budget.dimensions and budget.dimensions.strip():
                label += f" — {format_piece_dimensions(budget.dimensions)}"
            else:
                label += " — Medidas não informadas"
            checkbox = tk.Checkbutton(
                items_frame,
                text=label,
                variable=variable,
                anchor="w",
                justify="left",
                wraplength=460,
                bg=SURFACE_LIGHT,
                fg=TEXT,
                activebackground=SURFACE_LIGHT,
                activeforeground=TEXT,
                selectcolor=SURFACE,
                font=("Segoe UI", 10),
                padx=10,
                pady=5,
                highlightthickness=0,
            )
            checkbox.pack(fill="x", anchor="w")
            self._bind_widget_mouse_wheel(checkbox, canvas)

        def set_all(selected: bool) -> None:
            for variable in variables:
                variable.set(selected)

        ttk.Button(
            selection_actions,
            text="Selecionar todos",
            style="Secondary.TButton",
            command=lambda: set_all(True),
        ).pack(side="left", padx=(0, 8))
        ttk.Button(
            selection_actions,
            text="Limpar seleção",
            style="Secondary.TButton",
            command=lambda: set_all(False),
        ).pack(side="left")

        result: list[SavedBudget] | None = None

        def finish() -> None:
            nonlocal result
            selected_budgets = [
                budget
                for budget, variable in zip(ordered_budgets, variables)
                if variable.get()
            ]
            if not selected_budgets:
                messagebox.showwarning(
                    "Nenhum produto selecionado",
                    "Selecione pelo menos um produto para exportar.",
                    parent=dialog,
                )
                return
            result = selected_budgets
            dialog.destroy()

        actions = ttk.Frame(content, style="Card.TFrame")
        actions.pack(fill="x", pady=(12, 0))
        ttk.Button(
            actions,
            text="Cancelar",
            style="Secondary.TButton",
            command=dialog.destroy,
        ).pack(side="right", padx=(0, 8))
        ttk.Button(
            actions,
            text="Continuar",
            style="Primary.TButton",
            command=finish,
        ).pack(side="right", padx=(0, 8))
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        self.root.wait_window(dialog)
        return result

    def _export_budgets_pdf(self) -> None:
        if not self.saved_budgets:
            return
        selected_budgets = self._ask_budgets_to_export()
        if selected_budgets is None:
            return
        selected_path = filedialog.asksaveasfilename(
            title="Exportar tabela de orçamentos",
            parent=self.root,
            defaultextension=".pdf",
            initialfile=f"tabela-orcamentos-{date.today().isoformat()}.pdf",
            filetypes=(("Arquivo PDF", "*.pdf"),),
        )
        if not selected_path:
            return
        try:
            Path(selected_path).write_bytes(
                build_budgets_pdf(
                    selected_budgets,
                    image_directory=self.budget_image_dir,
                )
            )
        except (OSError, UnicodeEncodeError, ValueError, RuntimeError) as error:
            messagebox.showerror(
                "Erro ao exportar PDF",
                f"Não foi possível salvar a tabela de orçamentos em PDF: {error}",
                parent=self.root,
            )
            return
        messagebox.showinfo(
            "PDF exportado",
            "A tabela de orçamentos foi salva com sucesso.",
            parent=self.root,
        )

    def _refresh_sales_table(
        self,
        selected_sale_index: int | None = None,
    ) -> None:
        if not hasattr(self, "sales_table_body"):
            return
        canvas_height = self.sales_table_canvas.winfo_height()
        if canvas_height <= 1:
            return
        matching_sales = []
        for index, sale in enumerate(self.saved_sales):
            values = self._sale_table_values(sale)
            if _matches_selected_filters(values, self.sales_column_filters):
                matching_sales.append((index, values))

        if self.sales_column_sorts:
            base_indexes = [index for index, _values in matching_sales]
            for column in sorted(self.sales_column_sorts, reverse=True):
                base_indexes = self._sort_table_indexes(
                    base_indexes,
                    column,
                    self.sales_column_sorts,
                    lambda index, column=column: self._sale_table_values(
                        self.saved_sales[index]
                    )[column],
                )
            matching_sales = [
                (index, self._sale_table_values(self.saved_sales[index]))
                for index in base_indexes
            ]

        available_height = canvas_height
        max_rows = max(1, available_height // 23)
        visible_sales = (
            matching_sales[:max_rows]
            if self.sales_column_sorts
            else matching_sales[-max_rows:]
        )

        def render_visible_sales() -> None:
            self.sales_table_canvas.itemconfigure(
                self.sales_table_window,
                height=0,
            )
            for widget in self.sales_table_body.grid_slaves():
                widget.destroy()
            visible_indexes = {index for index, _values in visible_sales}
            self.selected_sale_index = (
                selected_sale_index
                if selected_sale_index in visible_indexes
                else None
            )
            for row, (index, values) in enumerate(visible_sales):
                background = (
                    "#d9efff"
                    if index == self.selected_sale_index
                    else ENTRY_BG
                )
                for column, value in enumerate(values):
                    cell = tk.Label(
                        self.sales_table_body,
                        text=value,
                        bg=background,
                        fg="#1b1b1b",
                        font=("Segoe UI", 10),
                        anchor="w" if column < 3 else "e",
                        padx=8,
                        pady=7,
                        width=1,
                        relief="solid",
                        borderwidth=1,
                        cursor="hand2",
                    )
                    cell.grid(row=row, column=column, sticky="nsew")
                    cell.bind(
                        "<Button-1>",
                        lambda _event, sale_index=index: self._select_sale(
                            sale_index
                        ),
                    )
            self.sales_table_body.update_idletasks()
            self._sync_sales_table_columns()
            self.sales_table_body.update_idletasks()

        def requested_rows_height() -> int:
            return sum(
                max(
                    (
                        cell.winfo_reqheight()
                        for cell in self.sales_table_body.grid_slaves(row=row)
                    ),
                    default=0,
                )
                for row in range(len(visible_sales))
            )

        render_visible_sales()
        while (
            len(visible_sales) > 1
            and requested_rows_height() > available_height
        ):
            visible_sales = (
                visible_sales[:-1]
                if self.sales_column_sorts
                else visible_sales[1:]
            )
            render_visible_sales()

        self.visible_sales_indexes = [
            index for index, _values in visible_sales
        ]
        displayed_count = len(visible_sales)
        if displayed_count < len(matching_sales) and not self.sales_column_sorts:
            self.sales_count_label.configure(
                text=(
                    f"Exibindo as {displayed_count} vendas mais recentes "
                    f"de {len(matching_sales)}"
                )
            )
        elif self.sales_column_filters:
            self.sales_count_label.configure(
                text=f"{displayed_count} de {len(self.saved_sales)} vendas"
            )
        else:
            noun = "venda registrada" if displayed_count == 1 else "vendas registradas"
            self.sales_count_label.configure(text=f"{displayed_count} {noun}")

        self.delete_sale_button.configure(
            state="normal" if self.selected_sale_index is not None else "disabled"
        )
        self.sales_report_button.configure(
            state="normal" if self.saved_sales else "disabled"
        )
        if matching_sales:
            self.sales_empty_label.place_forget()
        else:
            self.sales_empty_label.configure(
                text=(
                    "Nenhuma venda encontrada."
                    if self.sales_column_filters
                    else "Nenhuma venda cadastrada."
                )
            )
            self.sales_empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self._update_table_canvas_scrollregion(
            self.sales_table_canvas,
            self.sales_table_body,
            self.sales_table_window,
            displayed_count,
        )

    def _show_sales_profit_report(self) -> None:
        periods = available_sales_report_periods(self.saved_sales)
        if not periods:
            messagebox.showinfo(
                "Faturamento",
                "Não há vendas registradas para gerar o relatório.",
                parent=self.root,
            )
            return

        dialog, content = self._create_centered_dialog(
            "Relatório de faturamento",
            720,
            650,
        )
        self._add_popup_heading(
            content,
            "R$",
            "Lucro das vendas",
            "Selecione um mês ou ano disponível nos registros de vendas.",
        )
        period_selector = ttk.Combobox(
            content,
            values=[label for _kind, _value, label in periods],
            state="readonly",
        )
        period_selector.current(0)
        period_selector.pack(fill="x", pady=(0, 12))

        monthly_frame = ttk.Frame(content, style="Card.TFrame")
        monthly_tree = ttk.Treeview(
            monthly_frame,
            columns=("month", "revenue", "cost", "profit"),
            show="headings",
            height=12,
        )
        for column, heading, width, anchor in (
            ("month", "Mês", 120, "w"),
            ("revenue", "Vendido", 150, "e"),
            ("cost", "Custo de produção", 170, "e"),
            ("profit", "Lucro", 150, "e"),
        ):
            monthly_tree.heading(column, text=heading)
            monthly_tree.column(column, width=width, anchor=anchor, stretch=True)
        monthly_tree.grid(row=0, column=0, sticky="nsew")
        monthly_scrollbar = ttk.Scrollbar(
            monthly_frame,
            orient="vertical",
            command=monthly_tree.yview,
        )
        monthly_scrollbar.grid(row=0, column=1, sticky="ns")
        monthly_tree.configure(yscrollcommand=monthly_scrollbar.set)
        monthly_frame.grid_columnconfigure(0, weight=1)
        monthly_frame.grid_rowconfigure(0, weight=1)

        period_label = ttk.Label(content, style="Field.TLabel")
        revenue_label = ttk.Label(content, style="Field.TLabel")
        production_cost_label = ttk.Label(content, style="Field.TLabel")
        profit_label = ttk.Label(content, style="CardTitle.TLabel")
        monthly_frame.pack(fill="both", expand=True, pady=(0, 8))
        for label in (
            period_label,
            revenue_label,
            production_cost_label,
            profit_label,
        ):
            label.pack(anchor="w", pady=4)
        missing_cost_label = ttk.Label(
            content,
            text="",
            style="Muted.TLabel",
            wraplength=480,
        )
        missing_cost_label.pack(anchor="w", pady=(8, 0))

        def update_report(_event: tk.Event | None = None) -> None:
            period_index = period_selector.current()
            if not 0 <= period_index < len(periods):
                raise ValueError("Selecione um período disponível.")
            period_type, period_value, period_title = periods[period_index]
            report = calculate_sales_profit_report(
                self.saved_sales,
                self.saved_budgets,
                period_type,
                period_value,
            )
            period_label.configure(text=period_title)
            revenue_label.configure(
                text=(
                    f"{'Total anual vendido' if report.monthly_breakdown else 'Total vendido'}: "
                    f"{format_currency(report.revenue)}"
                )
            )
            production_cost_label.configure(
                text=(
                    f"{'Custo de produção anual' if report.monthly_breakdown else 'Custo de produção'}: "
                    f"{format_currency(report.production_cost)}"
                )
            )
            for item in monthly_tree.get_children():
                monthly_tree.delete(item)
            if report.monthly_breakdown:
                monthly_frame.pack(
                    fill="both",
                    expand=True,
                    pady=(0, 8),
                    before=period_label,
                )
                for month in report.monthly_breakdown:
                    monthly_tree.insert(
                        "",
                        "end",
                        values=(
                            SALES_REPORT_MONTH_NAMES[month.month - 1],
                            format_currency(month.revenue),
                            format_currency(month.production_cost),
                            format_currency(month.profit),
                        ),
                    )
            else:
                monthly_frame.pack_forget()
            profit_label.configure(
                text=(
                    f"{'Lucro anual' if report.monthly_breakdown else 'Lucro'}: "
                    f"{format_currency(report.profit)}"
                ),
                foreground=PROFIT_ACCENT if report.profit >= 0 else DANGER,
            )
            missing_cost_label.configure(
                text=(
                    f"Não foi possível apurar o custo de produção de "
                    f"{report.sales_without_cost} venda(s) antiga(s); "
                    "o lucro é parcial."
                    if report.sales_without_cost
                    else ""
                )
            )

        period_selector.bind("<<ComboboxSelected>>", update_report)
        update_report()
        ttk.Separator(content, orient="horizontal").pack(
            side="bottom",
            fill="x",
            pady=(12, 12),
        )
        buttons = ttk.Frame(content, style="Card.TFrame")
        buttons.pack(side="bottom", fill="x")

        def export_pdf() -> None:
            period_index = period_selector.current()
            if not 0 <= period_index < len(periods):
                raise ValueError("Selecione um período disponível.")
            period_type, period_value, period_title = periods[period_index]
            report = calculate_sales_profit_report(
                self.saved_sales,
                self.saved_budgets,
                period_type,
                period_value,
            )
            selected_path = filedialog.asksaveasfilename(
                title="Exportar relatório de faturamento",
                parent=dialog,
                defaultextension=".pdf",
                initialfile=f"faturamento-{period_value}.pdf",
                filetypes=(("Arquivo PDF", "*.pdf"),),
            )
            if not selected_path:
                return
            try:
                Path(selected_path).write_bytes(
                    build_sales_report_pdf(report, period_title)
                )
            except (OSError, UnicodeEncodeError) as error:
                messagebox.showerror(
                    "Erro ao exportar PDF",
                    f"Não foi possível salvar o relatório em PDF: {error}",
                    parent=dialog,
                )
                return
            messagebox.showinfo(
                "PDF exportado",
                "O relatório foi salvo com sucesso.",
                parent=dialog,
            )

        ttk.Button(
            buttons,
            text="Exportar PDF",
            style="Secondary.TButton",
            command=export_pdf,
        ).pack(side="left")
        ttk.Button(
            buttons,
            text="Fechar",
            style="Primary.TButton",
            command=dialog.destroy,
        ).pack(side="right")
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        self.root.wait_window(dialog)

    def _resize_filament_table_canvas(self, event: tk.Event) -> None:
        self.filament_table_canvas.itemconfigure(
            self.filament_table_window,
            width=event.width,
        )
        self.root.after_idle(self._sync_filament_table_columns)

    def _sync_filament_table_columns(self) -> None:
        self._sync_table_columns(
            self.filament_table_header,
            self.filament_table_body,
            (2, 2, 1),
            (160, 160, 100),
        )

    def _resize_budget_table_canvas(self, event: tk.Event) -> None:
        self.budget_table_canvas.itemconfigure(
            self.budget_table_window,
            width=max(event.width, 600),
        )
        self.root.after_idle(self._sync_budget_table_columns)

    def _sync_budget_table_columns(self) -> None:
        self._sync_table_columns(
            self.budget_table_header,
            self.budget_table_body,
            (3, 2, 2, 1),
            (220, 130, 190, 120),
        )

    def _resize_expense_table_canvas(self, event: tk.Event) -> None:
        self.expense_table_canvas.itemconfigure(
            self.expense_table_window,
            width=event.width,
        )
        self.root.after_idle(self._sync_expense_table_columns)

    def _sync_expense_table_columns(self) -> None:
        self._sync_table_columns(
            self.expense_table_header,
            self.expense_table_body,
            (3, 1, 1, 1),
            (180, 140, 160, 170),
        )

    def _sync_sales_table_columns(self) -> None:
        self._sync_table_columns(
            self.sales_table_header,
            self.sales_table_body,
            self.sales_table_column_weights,
            (80,) * len(self.sales_table_column_weights),
        )

    def _resize_sales_table_canvas(self, event: tk.Event) -> None:
        self.sales_table_canvas.itemconfigure(
            self.sales_table_window,
            width=event.width,
        )
        if self.sales_table_refresh_after_id is not None:
            self.root.after_cancel(self.sales_table_refresh_after_id)
        self.sales_table_refresh_after_id = self.root.after(
            40,
            self._refresh_sales_table_after_resize,
        )

    def _refresh_sales_table_after_resize(self) -> None:
        self.sales_table_refresh_after_id = None
        self._refresh_sales_table()

    @staticmethod
    def _sync_table_columns(
        header: tk.Frame,
        body: tk.Frame,
        column_weights: tuple[int, ...],
        minimum_widths: tuple[int, ...],
    ) -> None:
        header.update_idletasks()
        body.update_idletasks()
        widths = list(minimum_widths)
        for parent in (header, body):
            for widget in parent.winfo_children():
                grid_info = widget.grid_info()
                if grid_info:
                    column = int(grid_info["column"])
                    widths[column] = max(widths[column], widget.winfo_reqwidth())

        for column, (weight, width) in enumerate(
            zip(column_weights, widths)
        ):
            for parent in (header, body):
                parent.grid_columnconfigure(
                    column,
                    weight=weight,
                    minsize=width,
                )
        header.update_idletasks()
        body.update_idletasks()

    def _sync_clients_table_columns(self) -> None:
        self.clients_table_body.update_idletasks()
        self.clients_table_header.update_idletasks()
        for column in range(len(self.clients_table_column_weights)):
            width = self.clients_table_body.grid_bbox(column, 0)[2]
            if width <= 0:
                width = self.clients_table_header.grid_bbox(column, 0)[2]
            if width <= 0:
                width = self.clients_table_minimum_widths[column]
            if width > 0:
                self.clients_table_header.grid_columnconfigure(
                    column,
                    weight=0,
                    minsize=width,
                )
        self.clients_table_header.update_idletasks()

    def _on_clients_table_body_configure(self, _event: tk.Event) -> None:
        self.clients_table_canvas.configure(
            scrollregion=self.clients_table_canvas.bbox("all")
        )
        self._schedule_clients_table_column_sync(_event)

    def _schedule_clients_table_column_sync(self, _event: tk.Event) -> None:
        if self._clients_column_sync_pending:
            return
        self._clients_column_sync_pending = True
        self.root.after_idle(self._sync_clients_table_columns_after_layout)

    def _sync_clients_table_columns_after_layout(self) -> None:
        self._clients_column_sync_pending = False
        self._sync_clients_table_columns()

    def _resize_clients_table_canvas(self, event: tk.Event) -> None:
        self.clients_table_canvas.itemconfigure(
            self.clients_table_window,
            width=event.width,
        )
        self._schedule_clients_table_column_sync(event)

    def _select_sale(self, sale_index: int) -> None:
        self.sales_table_canvas.focus_set()
        self._refresh_sales_table(selected_sale_index=sale_index)

    def _delete_selected_sale(self) -> None:
        sale_index = self.selected_sale_index
        if sale_index is None:
            self.delete_sale_button.configure(state="disabled")
            return
        if sale_index < 0 or sale_index >= len(self.saved_sales):
            self.delete_sale_button.configure(state="disabled")
            return

        sale = self.saved_sales[sale_index]
        restore_stock = self._ask_sale_deletion_action(sale)
        if restore_stock is None:
            return
        try:
            updated_budgets, updated_sales = delete_sale_record(
                self.saved_budgets,
                self.saved_sales,
                sale_index,
                restore_stock,
            )
        except ValueError as error:
            messagebox.showerror(
                "Venda não excluída",
                str(error),
                parent=self.root,
            )
            return

        if not self._write_budgets(updated_budgets, updated_sales):
            return
        self.saved_budgets = updated_budgets
        self.saved_sales = updated_sales
        self._refresh_saved_budgets()
        self._refresh_sales_table()
        if restore_stock and self.selected_budget_index is not None:
            self._select_saved_budget()

    def _ask_sale_deletion_action(self, sale: SaleRecord) -> bool | None:
        dialog, content = self._create_centered_dialog("Excluir venda", 580, 280)
        self._add_popup_heading(
            content,
            "?",
            "Excluir venda",
            (
                f"Como deseja excluir a venda de {sale.quantity_sold} peça(s) "
                f"“{sale.piece_name}”?"
            ),
            DANGER,
        )
        result: bool | None = None

        def finish(restore_stock: bool | None) -> None:
            nonlocal result
            result = restore_stock
            dialog.destroy()

        ttk.Separator(content, orient="horizontal").pack(
            side="bottom", fill="x", pady=(0, 12)
        )
        actions = ttk.Frame(content, style="Card.TFrame")
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        tk.Button(
            actions,
            text="Cancelar",
            command=lambda: finish(None),
            bg=SURFACE_LIGHT,
            fg=TEXT,
            activebackground="#1c3046",
            activeforeground=TEXT,
            font=("Segoe UI Semibold", 10),
            padx=14,
            pady=9,
            borderwidth=0,
            relief="flat",
            highlightthickness=0,
            cursor="hand2",
        ).pack(side="right")
        tk.Button(
            actions,
            text="Excluir sem devolver",
            command=lambda: finish(False),
            bg=SURFACE_LIGHT,
            fg=TEXT,
            activebackground="#1c3046",
            activeforeground=TEXT,
            font=("Segoe UI Semibold", 10),
            padx=14,
            pady=9,
            borderwidth=0,
            relief="flat",
            highlightthickness=0,
            cursor="hand2",
        ).pack(side="right", padx=(0, 8))
        tk.Button(
            actions,
            text="Excluir e devolver peças",
            command=lambda: finish(True),
            bg=ACCENT,
            fg=BG,
            activebackground="#8acbff",
            activeforeground=BG,
            font=("Segoe UI Semibold", 10),
            padx=14,
            pady=9,
            borderwidth=0,
            relief="flat",
            highlightthickness=0,
            cursor="hand2",
        ).pack(side="right", padx=(0, 8))
        dialog.bind("<Escape>", lambda event: finish(None))
        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(None))
        self.root.wait_window(dialog)
        return result

    def _select_saved_budget(self, event: tk.Event | None = None) -> None:
        index = self.selected_budget_index
        if index is None:
            self._show_empty_budget_details()
            return
        if index < 0 or index >= len(self.saved_budgets):
            self._show_empty_budget_details()
            return
        self.edit_budget_button.configure(state="normal")
        self.delete_budget_button.configure(state="normal")
        budget = self.saved_budgets[index]
        can_register_sale = (
            budget.quantity is not None
            and budget.quantity > 0
            and budget.sale_price_per_piece is not None
        )
        self.register_sale_button.configure(
            state="normal" if can_register_sale else "disabled"
        )
        self.budget_image_button.configure(
            state="normal",
            text="▧ Ver" if budget.image_filename else "▧ +",
        )
        self.change_budget_image_button.configure(state="normal")
        self.empty_budget_details_label.grid_remove()
        self.budget_summary_content.grid()
        result = budget.result
        self.budget_piece_label.configure(text=budget.piece_name)
        metric_values = (
            result.total_cost,
            result.cost_per_piece,
            result.total_profit,
            result.profit_per_piece,
        )
        for label, value in zip(self.budget_metric_labels, metric_values):
            label.configure(text=format_currency(value))
        cost_values = (
            result.filament_cost,
            result.energy_cost,
            result.maintenance_cost,
            result.extra_cost,
            result.packaging_cost,
            result.failure_reserve_cost,
            result.tax_cost,
        )
        for label, value in zip(self.budget_cost_value_labels, cost_values):
            label.configure(text=format_currency(value))

    def _select_budget_index(self, index: int) -> None:
        if index < 0 or index >= len(self.saved_budgets):
            return
        self.budget_table_canvas.focus_set()
        self.selected_budget_index = index
        self._refresh_saved_budgets()
        self._select_saved_budget()

    def _show_empty_budget_details(self) -> None:
        self.selected_budget_index = None
        self._refresh_saved_budgets()
        self.edit_budget_button.configure(state="disabled")
        self.delete_budget_button.configure(state="disabled")
        self.register_sale_button.configure(state="disabled")
        self.budget_image_button.configure(state="disabled", text="▧ +")
        self.change_budget_image_button.configure(state="disabled")
        self.budget_summary_content.grid_remove()
        self.empty_budget_details_label.grid()

    def _clear_budget_selection_on_click(self, event: tk.Event) -> None:
        if self.notebook.select() != str(self.budgets_tab):
            return
        if event.widget.winfo_toplevel() is not self.root:
            return
        if event.widget in (
            self.delete_budget_button,
            self.edit_budget_button,
            self.register_sale_button,
            self.export_budgets_button,
            self.budget_image_button,
            self.change_budget_image_button,
        ):
            return

        clicked_budget_index = getattr(event.widget, "budget_index", None)
        if isinstance(clicked_budget_index, int):
            self._select_budget_index(clicked_budget_index)
            return
        if self.selected_budget_index is None:
            return

        self._show_empty_budget_details()

    def _edit_selected_budget(self) -> None:
        index = self.selected_budget_index
        if index is None or index < 0 or index >= len(self.saved_budgets):
            self._show_empty_budget_details()
            return

        budget = self.saved_budgets[index]
        inputs = budget.pricing_inputs
        if inputs is None:
            messagebox.showwarning(
                "Edição indisponível",
                "Este orçamento foi salvo antes de os dados originais de precificação "
                "serem armazenados. Não é possível restaurar os campos sem inventar valores.",
                parent=self.root,
            )
            return

        values = {
            "filament_price_per_kg": format_currency_input(inputs.filament_price_per_kg),
            "energy_cost_per_hour": format_currency_input(inputs.energy_cost_per_hour),
            "filament_grams": format_quantity(inputs.filament_grams),
            "quantity": str(inputs.quantity),
            "sale_price_per_piece": format_currency_input(inputs.sale_price_per_piece),
            "duration": f"{inputs.hours:02d}:{inputs.minutes:02d}",
            "extra_cost": format_currency_input(inputs.extra_cost),
            "tax_percent": f"{inputs.tax_percent:.1f}".replace(".", ",") + "%",
            "packaging_cost": format_currency_input(inputs.packaging_cost),
        }
        for key, value in values.items():
            self._format_entry_value(key, value)

        self.editing_budget_id = budget.budget_id
        self.save_budget_button.configure(text="Salvar alterações")
        self.error_label.configure(text="")
        self._display_result(budget.result)
        self.notebook.select(self.pricing_tab)

    def _remove_selected_budget(self) -> None:
        index = self.selected_budget_index
        if index is None:
            self._show_empty_budget_details()
            return
        if index < 0 or index >= len(self.saved_budgets):
            self._show_empty_budget_details()
            return

        budget = self.saved_budgets[index]
        if not self._show_centered_confirmation(
            "Confirmar exclusão",
            f"Deseja realmente excluir o orçamento de “{budget.piece_name}”?",
        ):
            return

        updated_budgets = [
            item for item_index, item in enumerate(self.saved_budgets)
            if item_index != index
        ]
        if not self._write_budgets(updated_budgets):
            return
        self.saved_budgets = updated_budgets
        self._refresh_saved_budgets()
        self._show_empty_budget_details()
        self._remove_unused_budget_image(budget.image_filename)

    def _register_selected_sale(self) -> None:
        index = self.selected_budget_index
        if index is None:
            self._show_empty_budget_details()
            return
        if index < 0 or index >= len(self.saved_budgets):
            self._show_empty_budget_details()
            return

        budget = self.saved_budgets[index]
        if budget.quantity is None or budget.quantity <= 0:
            messagebox.showwarning(
                "Estoque indisponível",
                "Este orçamento não possui peças disponíveis para venda.",
                parent=self.root,
            )
            return
        if budget.sale_price_per_piece is None:
            messagebox.showwarning(
                "Valor de venda indisponível",
                "Este orçamento não possui valor de venda por unidade.",
                parent=self.root,
            )
            return

        sale_details = self._ask_sale_quantity(
            budget.quantity,
            budget.sale_price_per_piece,
        )
        if sale_details is None:
            return
        quantity_sold, sale_price_per_piece, client = sale_details
        try:
            updated_budget, sale = create_sale_record(
                budget,
                quantity_sold,
                client=client,
                sale_price_per_piece=sale_price_per_piece,
            )
        except ValueError as error:
            messagebox.showerror("Venda não cadastrada", str(error), parent=self.root)
            return

        updated_budgets = list(self.saved_budgets)
        updated_budgets[index] = updated_budget
        updated_sales = [*self.saved_sales, sale]
        if not self._write_budgets(updated_budgets, updated_sales):
            return

        self.saved_budgets = updated_budgets
        self.saved_sales = updated_sales
        self.selected_budget_index = index
        self._refresh_saved_budgets()
        self._refresh_sales_table()
        self._select_saved_budget()
        self.notebook.select(self.sales_tab)

    def _ask_sale_quantity(
        self,
        available_quantity: int,
        suggested_sale_price: Decimal,
    ) -> tuple[int, Decimal, Client | None] | None:
        dialog, content = self._create_centered_dialog("Cadastrar venda", 520, 390)
        self._add_popup_heading(
            content,
            "V",
            "Cadastrar venda",
            f"Informe a quantidade e o valor real por unidade. Disponíveis: {available_quantity}.",
        )
        ttk.Label(
            content,
            text="Quantidade vendida",
            style="Field.TLabel",
        ).pack(anchor="w", pady=(8, 4))
        quantity_entry = tk.Entry(
            content,
            bg=ENTRY_BG,
            fg=ENTRY_FG,
            insertbackground=ENTRY_FG,
            relief="flat",
            font=("Segoe UI", 11),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        quantity_entry.pack(fill="x", ipady=9, pady=(0, 4))
        ttk.Label(
            content,
            text="Valor real por unidade",
            style="Field.TLabel",
        ).pack(anchor="w", pady=(8, 4))
        sale_price_entry = tk.Entry(
            content,
            bg=ENTRY_BG,
            fg=ENTRY_FG,
            insertbackground=ENTRY_FG,
            relief="flat",
            font=("Segoe UI", 11),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        sale_price_entry.insert(0, format_currency(suggested_sale_price))
        sale_price_entry.pack(fill="x", ipady=9, pady=(0, 4))
        ttk.Label(
            content,
            text="Cliente da compra",
            style="Field.TLabel",
        ).pack(anchor="w", pady=(8, 4))
        client_options = ["Sem cliente informado"] + [
            client.full_name for client in self.clients
        ]
        client_selector = ttk.Combobox(
            content,
            values=client_options,
            state="readonly",
        )
        client_selector.current(0)
        client_selector.pack(fill="x")
        error_label = tk.Label(
            content,
            text="",
            bg=SURFACE,
            fg=DANGER,
            font=("Segoe UI", 9),
            anchor="w",
        )
        error_label.pack(fill="x", pady=(6, 0))

        result: tuple[int, Client | None] | None = None

        def confirm() -> None:
            nonlocal result
            quantity_text = quantity_entry.get().strip()
            if not quantity_text.isdigit():
                error_label.configure(text="Informe um número inteiro de peças.")
                quantity_entry.focus_set()
                return
            quantity = int(quantity_text)
            if quantity <= 0:
                error_label.configure(text="A quantidade deve ser maior que zero.")
                quantity_entry.focus_set()
                return
            if quantity > available_quantity:
                error_label.configure(
                    text=f"A quantidade não pode exceder as {available_quantity} peças disponíveis."
                )
                quantity_entry.focus_set()
                return
            try:
                sale_price = parse_decimal(
                    sale_price_entry.get(),
                    "Valor real por unidade",
                )
            except ValueError:
                error_label.configure(text="Informe um valor real por unidade válido.")
                sale_price_entry.focus_set()
                return
            if sale_price < 0:
                error_label.configure(
                    text="O valor real por unidade não pode ser negativo."
                )
                sale_price_entry.focus_set()
                return
            selected_client_index = client_selector.current()
            client = (
                self.clients[selected_client_index - 1]
                if 1 <= selected_client_index <= len(self.clients)
                else None
            )
            result = (quantity, sale_price, client)
            dialog.destroy()

        buttons = ttk.Frame(content, style="Card.TFrame")
        buttons.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Separator(content, orient="horizontal").pack(
            side="bottom", fill="x", pady=(0, 12)
        )
        tk.Button(
            buttons,
            text="Cancelar",
            command=dialog.destroy,
            bg=SURFACE_LIGHT,
            fg=TEXT,
            activebackground="#1c3046",
            activeforeground=TEXT,
            font=("Segoe UI Semibold", 10),
            padx=14,
            pady=9,
            borderwidth=0,
            relief="flat",
            highlightthickness=0,
            cursor="hand2",
        ).pack(side="right")
        tk.Button(
            buttons,
            text="Confirmar",
            command=confirm,
            bg=ACCENT,
            fg=BG,
            activebackground="#8acbff",
            activeforeground=BG,
            font=("Segoe UI Semibold", 10),
            padx=16,
            pady=9,
            borderwidth=0,
            relief="flat",
            highlightthickness=0,
            cursor="hand2",
        ).pack(side="right", padx=(0, 8))
        dialog.bind("<Return>", lambda event: confirm())
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        quantity_entry.focus_set()
        self.root.wait_window(dialog)
        return result

    def _handle_selected_budget_image(self) -> None:
        index = self.selected_budget_index
        if index is None:
            self._show_empty_budget_details()
            return
        if index < 0 or index >= len(self.saved_budgets):
            self._show_empty_budget_details()
            return

        budget = self.saved_budgets[index]
        if budget.image_filename:
            image_path = self.budget_image_dir / budget.image_filename
            if image_path.is_file():
                try:
                    if sys.platform == "win32":
                        os.startfile(str(image_path))
                    elif not webbrowser.open(image_path.resolve().as_uri()):
                        raise OSError("Não foi possível abrir o visualizador de imagens.")
                    return
                except OSError as error:
                    messagebox.showerror(
                        "Erro ao abrir imagem",
                        f"Não foi possível abrir a imagem do produto: {error}",
                        parent=self.root,
                    )
                    return
            messagebox.showwarning(
                "Imagem não encontrada",
                "O arquivo salvo não foi encontrado. Selecione a imagem do produto novamente.",
                parent=self.root,
            )

        self._choose_and_save_budget_image(index, budget, "Selecionar imagem do produto")

    def _change_selected_budget_image(self) -> None:
        index = self.selected_budget_index
        if index is None:
            self._show_empty_budget_details()
            return
        if index < 0 or index >= len(self.saved_budgets):
            self._show_empty_budget_details()
            return
        self._choose_and_save_budget_image(
            index,
            self.saved_budgets[index],
            "Trocar imagem do produto",
        )

    def _choose_and_save_budget_image(
        self,
        index: int,
        budget: SavedBudget,
        dialog_title: str,
    ) -> None:
        selected_path = filedialog.askopenfilename(
            title=dialog_title,
            parent=self.root,
            filetypes=(
                ("Imagens", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"),
                ("Todos os arquivos", "*.*"),
            ),
        )
        if not selected_path:
            return

        source_path = Path(selected_path)
        if source_path.suffix.casefold() not in {
            ".png",
            ".jpg",
            ".jpeg",
            ".bmp",
            ".gif",
            ".webp",
        }:
            messagebox.showerror(
                "Formato inválido",
                "Selecione uma imagem PNG, JPG, BMP, GIF ou WEBP.",
                parent=self.root,
            )
            return

        image_filename = f"{uuid.uuid4().hex}{source_path.suffix.lower()}"
        destination = self.budget_image_dir / image_filename
        try:
            self.budget_image_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, destination)
        except OSError as error:
            messagebox.showerror(
                "Erro ao copiar imagem",
                f"Não foi possível salvar uma cópia da imagem: {error}",
                parent=self.root,
            )
            return

        updated_budget = replace(budget, image_filename=image_filename)
        updated_budgets = list(self.saved_budgets)
        updated_budgets[index] = updated_budget
        if not self._write_budgets(updated_budgets):
            try:
                destination.unlink()
            except OSError as error:
                messagebox.showwarning(
                    "Imagem não vinculada",
                    f"O orçamento não foi atualizado e a cópia da imagem não pôde ser removida: {error}",
                    parent=self.root,
                )
            return

        self.saved_budgets = updated_budgets
        self.selected_budget_index = index
        self._refresh_saved_budgets()
        self._select_saved_budget()
        self._remove_unused_budget_image(budget.image_filename)

    def _remove_unused_budget_image(self, image_filename: str | None) -> None:
        if image_filename is None or any(
            budget.image_filename == image_filename for budget in self.saved_budgets
        ):
            return
        image_path = self.budget_image_dir / image_filename
        try:
            image_path.unlink(missing_ok=True)
        except OSError as error:
            messagebox.showwarning(
                "Não foi possível remover a imagem",
                f"O orçamento foi atualizado, mas o arquivo de imagem não pôde ser removido: {error}",
                parent=self.root,
            )

    def _select_filament(self, event: tk.Event) -> None:
        index = getattr(event.widget, "filament_index", None)
        if not isinstance(index, int):
            return
        self._select_filament_index(index)

    def _select_filament_index(self, index: int) -> None:
        if index < 0 or index >= len(self.filaments):
            return
        if self.editing_filament_index is not None:
            return
        self.filament_table_canvas.focus_set()
        self.selected_filament_index = index
        filament = self.filaments[index]
        if not filament.active:
            self.selected_filament_index = None
            self._clear_filament_entries()
            self._refresh_filament_tree()
            return
        self.filament_entries["color"].delete(0, tk.END)
        self.filament_entries["color"].insert(0, filament.color)
        brand_entry = self.filament_entries["brand"]
        if isinstance(brand_entry, ttk.Combobox):
            brand_entry.set(filament.brand)
        self.previous_filament_brand = filament.brand
        self.root.after_idle(self._refresh_filament_tree)

    def _clear_filament_selection_on_click(self, event: tk.Event) -> None:
        if self.selected_filament_index is None or self.editing_filament_index is not None:
            return
        widget = event.widget
        protected_widgets = (
            *self.filament_entries.values(),
            self.add_filament_button,
            self.use_filament_button,
            self.save_filament_edit_button,
            self.cancel_filament_edit_button,
            self.edit_filament_button,
            self.remove_filament_button,
        )
        if hasattr(widget, "filament_index") or widget in protected_widgets:
            return

        self.selected_filament_index = None
        self._clear_filament_entries()
        self._refresh_filament_tree()

    def _add_filament_field(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        column: int,
    ) -> None:
        field = ttk.Frame(parent, style="Card.TFrame")
        field.grid(
            row=0,
            column=column,
            sticky="ew",
            padx=(0, 8) if column < 2 else 0,
        )
        ttk.Label(field, text=label, style="Field.TLabel").pack(anchor="w")
        if key == "brand":
            entry: tk.Entry | ttk.Combobox = ttk.Combobox(
                field,
                values=self._filament_brand_options(),
                state="readonly",
            )
            entry.bind("<<ComboboxSelected>>", self._handle_filament_brand_selection)
        else:
            entry = tk.Entry(
                field,
                bg=ENTRY_BG,
                fg=ENTRY_FG,
                insertbackground=ENTRY_FG,
                relief="flat",
                font=("Segoe UI", 10),
                highlightthickness=1,
                highlightbackground=BORDER,
                highlightcolor=ACCENT,
            )
        entry.pack(fill="x", ipady=5, pady=(4, 2))
        self.filament_entries[key] = entry

    def _filament_brand_options(self, additional_brand: str | None = None) -> tuple[str, ...]:
        brands = {
            filament.brand.casefold(): filament.brand
            for filament in self.filaments
        }
        if additional_brand:
            brands.setdefault(additional_brand.casefold(), additional_brand)
        return (
            *sorted(brands.values(), key=_alphabetical_sort_key),
            ADD_FILAMENT_BRAND_OPTION,
        )

    def _refresh_filament_brand_options(self, additional_brand: str | None = None) -> None:
        brand_entry = self.filament_entries.get("brand")
        if isinstance(brand_entry, ttk.Combobox):
            brand_entry.configure(values=self._filament_brand_options(additional_brand))

    def _handle_filament_brand_selection(self, _event: tk.Event) -> None:
        brand_entry = self.filament_entries["brand"]
        if not isinstance(brand_entry, ttk.Combobox):
            return
        if brand_entry.get() != ADD_FILAMENT_BRAND_OPTION:
            self.previous_filament_brand = brand_entry.get()
            return

        brand = simpledialog.askstring(
            "Adicionar marca",
            "Informe o nome da nova marca:",
            parent=self.root,
        )
        if brand is None:
            brand_entry.set(self.previous_filament_brand)
            return
        brand = brand.strip()
        if not brand:
            self.filament_error.configure(text="Informe o nome da marca.")
            brand_entry.set(self.previous_filament_brand)
            return

        existing_brand = next(
            (
                existing
                for existing in (filament.brand for filament in self.filaments)
                if existing.casefold() == brand.casefold()
            ),
            brand,
        )
        self._refresh_filament_brand_options(existing_brand)
        brand_entry.set(existing_brand)
        self.previous_filament_brand = existing_brand

    def _clear_filament_entries(self) -> None:
        for key, entry in self.filament_entries.items():
            if key == "brand" and isinstance(entry, ttk.Combobox):
                entry.set("")
            else:
                entry.delete(0, tk.END)
        self.previous_filament_brand = ""

    def _load_filaments(self) -> None:
        if not self.filament_file.exists():
            return
        try:
            data = json.loads(self.filament_file.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError
            self.filaments = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                color = str(item.get("color", "")).strip()
                brand = str(item.get("brand", "")).strip()
                if not color or not brand:
                    continue
                quantity = Decimal(str(item.get("quantity", -1)))
                if quantity.is_finite() and quantity >= 0:
                    active_value = item.get("active", True)
                    active = active_value if isinstance(active_value, bool) else True
                    self.filaments.append(Filament(color, brand, quantity, active))
        except (OSError, json.JSONDecodeError, InvalidOperation, KeyError, TypeError, ValueError):
            self.filaments = []

    def _save_filaments(self) -> bool:
        try:
            self.filament_file.parent.mkdir(parents=True, exist_ok=True)
            data = [
                {
                    "color": item.color,
                    "brand": item.brand,
                    "quantity": str(item.quantity),
                    "active": item.active,
                }
                for item in self.filaments
            ]
            self.filament_file.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return True
        except OSError as error:
            self.filament_error.configure(text=f"Não foi possível salvar: {error}")
            return False

    def _refresh_filament_tree(self) -> None:
        if not hasattr(self, "filament_table_body"):
            return
        for widget in self.filament_table_body.grid_slaves():
            widget.destroy()
        if self.selected_filament_index is not None and self.selected_filament_index >= len(self.filaments):
            self.selected_filament_index = None
        if (
            self.selected_filament_index is not None
            and not self.filaments[self.selected_filament_index].active
        ):
            self.selected_filament_index = None
        has_selection = self.selected_filament_index is not None
        button_state = "normal" if has_selection and self.editing_filament_index is None else "disabled"
        self.edit_filament_button.configure(state=button_state)
        self.remove_filament_button.configure(state=button_state)
        visible_filaments = []
        for index in self._filament_table_display_indexes():
            filament = self.filaments[index]
            values = self._filament_table_values(filament)
            if _matches_selected_filters(values, self.filament_column_filters):
                visible_filaments.append((index, filament, values))

        visible_indexes = {index for index, _filament, _values in visible_filaments}
        if (
            self.selected_filament_index is not None
            and self.selected_filament_index not in visible_indexes
        ):
            self.selected_filament_index = None
            for entry in self.filament_entries.values():
                entry.delete(0, tk.END)
            has_selection = False
            self.edit_filament_button.configure(state="disabled")
            self.remove_filament_button.configure(state="disabled")

        for row, (index, filament, values) in enumerate(visible_filaments):
            if not filament.active:
                background = "#d6d6d6"
                foreground = "#666666"
                red, green, blue = 214, 214, 214
            else:
                try:
                    color = FILAMENT_COLOR_NAMES.get(filament.color.casefold(), filament.color)
                    red, green, blue = (
                        channel // 256 for channel in self.root.winfo_rgb(color)
                    )
                    background = f"#{red:02x}{green:02x}{blue:02x}"
                    foreground = (
                        "#000000"
                        if 0.299 * red + 0.587 * green + 0.114 * blue > 150
                        else "#ffffff"
                    )
                except tk.TclError:
                    background = "#b0b0b0"
                    foreground = "#000000"
                    red, green, blue = 176, 176, 176
            if index == self.selected_filament_index:
                if 0.299 * red + 0.587 * green + 0.114 * blue > 150:
                    red, green, blue = (
                        int(channel * 0.72) for channel in (red, green, blue)
                    )
                else:
                    red, green, blue = (
                        int(channel + (255 - channel) * 0.3)
                        for channel in (red, green, blue)
                    )
                background = f"#{red:02x}{green:02x}{blue:02x}"
                foreground = (
                    "#000000"
                    if 0.299 * red + 0.587 * green + 0.114 * blue > 150
                    else "#ffffff"
                )
            for column, value in enumerate(values):
                cell = tk.Label(
                    self.filament_table_body,
                    text=value,
                    bg=background,
                    fg=foreground,
                    font=("Segoe UI", 10),
                    anchor="w" if column < 2 else "center",
                    relief="solid" if index == self.selected_filament_index else "ridge",
                    borderwidth=2 if index == self.selected_filament_index else 1,
                    padx=8,
                    pady=5,
                    cursor="hand2" if filament.active else "arrow",
                )
                cell.filament_index = index
                cell.grid(row=row, column=column, sticky="nsew")
                if filament.active:
                    cell.bind("<Button-1>", self._select_filament)
        self.filament_table_body.update_idletasks()
        self._sync_filament_table_columns()
        self.filament_table_canvas.configure(
            scrollregion=self.filament_table_canvas.bbox("all")
        )
        if visible_filaments:
            self.filaments_empty_label.place_forget()
        else:
            self.filaments_empty_label.configure(
                text=(
                    "Nenhum filamento encontrado."
                    if self.filament_column_filters
                    else "Nenhum filamento cadastrado."
                )
            )
            self.filaments_empty_label.place(relx=0.5, rely=0.5, anchor="center")

    def _edit_selected_filament(self) -> None:
        if self.editing_filament_index is None:
            index = self.selected_filament_index
            if index is None or index >= len(self.filaments):
                self.filament_error.configure(text="Selecione um filamento para editar.")
                return
            filament = self.filaments[index]
            for key, value in (
                ("color", filament.color),
                ("brand", filament.brand),
                ("quantity", format_quantity(filament.quantity)),
            ):
                entry = self.filament_entries[key]
                if key == "brand" and isinstance(entry, ttk.Combobox):
                    entry.set(value)
                    self.previous_filament_brand = value
                else:
                    entry.delete(0, tk.END)
                    entry.insert(0, value)
            self.editing_filament_index = index
            self.add_filament_button.pack_forget()
            self.use_filament_button.pack_forget()
            self.edit_filament_button.pack_forget()
            self.remove_filament_button.pack_forget()
            self.save_filament_edit_button.pack(side="right")
            self.cancel_filament_edit_button.pack(side="right", padx=(0, 8))
            self.filament_error.configure(text="Edite os campos e clique em “Salvar edição”.")
            return

        index = self.editing_filament_index
        color = self.filament_entries["color"].get().strip()
        brand = self.filament_entries["brand"].get().strip()
        quantity_text = self.filament_entries["quantity"].get().strip()
        if not color:
            self.filament_error.configure(text="Preencha a cor do filamento.")
            return
        if not brand:
            self.filament_error.configure(text="Preencha a marca do filamento.")
            return

        try:
            quantity = parse_decimal(quantity_text, "Quantidade")
        except ValueError:
            self.filament_error.configure(text="Informe uma quantidade válida.")
            return
        if quantity < 0:
            self.filament_error.configure(text="A quantidade não pode ser negativa.")
            return

        original_filament = self.filaments[index]
        self.filaments[index] = Filament(
            color=color,
            brand=brand,
            quantity=quantity,
            active=quantity > 0,
        )
        if not self._save_filaments():
            self.filaments[index] = original_filament
            return
        self.editing_filament_index = None
        self.save_filament_edit_button.pack_forget()
        self.cancel_filament_edit_button.pack_forget()
        self.edit_filament_button.pack(
            in_=self.filament_table_actions,
            side="left",
            padx=(0, 8),
        )
        self.remove_filament_button.pack(side="left")
        self.add_filament_button.pack(side="right")
        self.use_filament_button.pack(side="right", padx=(0, 8))
        self._refresh_filament_tree()
        self._refresh_filament_brand_options()
        self._clear_filament_entries()
        self.filament_error.configure(text="Filamento atualizado com sucesso.")

    def _cancel_filament_edit(self) -> None:
        self.editing_filament_index = None
        self.save_filament_edit_button.pack_forget()
        self.cancel_filament_edit_button.pack_forget()
        self.edit_filament_button.pack(
            in_=self.filament_table_actions,
            side="left",
            padx=(0, 8),
        )
        self.remove_filament_button.pack(side="left")
        self.add_filament_button.pack(side="right")
        self.use_filament_button.pack(side="right", padx=(0, 8))
        self._clear_filament_entries()
        self._refresh_filament_tree()
        self.filament_error.configure(text="")

    def _add_filament(self) -> None:
        color = self.filament_entries["color"].get().strip()
        brand = self.filament_entries["brand"].get().strip()
        quantity_text = self.filament_entries["quantity"].get().strip()

        if not color:
            self.filament_error.configure(text="Preencha a cor do filamento.")
            return
        if not brand:
            self.filament_error.configure(text="Preencha a marca do filamento.")
            return
        if not quantity_text:
            self.filament_error.configure(text="Preencha a quantidade.")
            return
        try:
            quantity = parse_decimal(quantity_text, "Quantidade")
        except ValueError:
            self.filament_error.configure(text="Informe uma quantidade válida.")
            return
        if quantity < 0:
            self.filament_error.configure(text="A quantidade não pode ser negativa.")
            return

        self.filaments.append(
            Filament(
                color=color,
                brand=brand,
                quantity=quantity,
                active=quantity > 0,
            )
        )
        self._refresh_filament_tree()
        self._clear_filament_entries()
        if self._save_filaments():
            self._refresh_filament_brand_options()
            self.previous_filament_brand = ""
            self.filament_error.configure(text="Filamento cadastrado com sucesso.")

    def _use_filament(self) -> None:
        index = self.selected_filament_index
        if index is None:
            self.filament_error.configure(
                text="Erro: selecione um filamento da lista para registrar o gasto."
            )
            return

        quantity_text = self.filament_entries["quantity"].get().strip()
        if not quantity_text:
            self.filament_error.configure(
                text="Erro: informe a quantidade gastada."
            )
            return

        try:
            quantity_used = parse_decimal(quantity_text, "Quantidade")
        except ValueError:
            self.filament_error.configure(
                text="Erro: informe uma quantidade válida."
            )
            return

        if quantity_used <= 0:
            self.filament_error.configure(
                text="Erro: a quantidade gastada deve ser maior que zero."
            )
            return

        if index < 0 or index >= len(self.filaments):
            self.filament_error.configure(
                text="Erro: o filamento selecionado não existe na lista."
            )
            return

        filament = self.filaments[index]
        if not filament.active:
            self.filament_error.configure(
                text="Erro: este filamento está inativo."
            )
            return
        if quantity_used > filament.quantity:
            self.filament_error.configure(
                text=(
                    "Erro: quantidade insuficiente."
                    f" Disponível: {format_quantity(filament.quantity)}."
                )
            )
            return

        remaining_quantity = filament.quantity - quantity_used
        self.filaments[index] = Filament(
            color=filament.color,
            brand=filament.brand,
            quantity=remaining_quantity,
            active=remaining_quantity > 0,
        )
        self._refresh_filament_tree()
        self.filament_entries["quantity"].delete(0, tk.END)
        if self._save_filaments():
            self.filament_error.configure(
                text=f"Gasto registrado. Quantidade restante: {format_quantity(remaining_quantity)}."
            )

    def _remove_selected_filament(self) -> None:
        if self.editing_filament_index is not None:
            self.filament_error.configure(text="Salve a edição antes de remover o filamento.")
            return
        index = self.selected_filament_index
        if index is None:
            self.filament_error.configure(text="Selecione um filamento para remover.")
            return
        filament = self.filaments[index]
        confirmed = self._show_centered_confirmation(
            "Confirmar exclusão",
            f"Deseja realmente excluir o filamento {filament.color} — {filament.brand}?",
        )
        if not confirmed:
            return
        del self.filaments[index]
        self.selected_filament_index = None
        self._refresh_filament_tree()
        self._save_filaments()

    def _build_inputs(self, card: ttk.Frame) -> None:
        card.columnconfigure(0, weight=1)
        card.rowconfigure(1, weight=1)

        header = ttk.Frame(card, style="Card.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text="Dados da impressão", style="PricingCardTitle.TLabel").pack(anchor="w")

        form = ttk.Frame(card, style="Card.TFrame")
        form.grid(row=1, column=0, sticky="nsew", pady=(6, 0))

        grid = ttk.Frame(form, style="Card.TFrame")
        grid.pack(fill="x")
        grid.columnconfigure((0, 1), weight=1, uniform="fields")

        self._add_field(
            grid,
            "filament_price_per_kg",
            "Filamento",
            "R$/kg",
            0,
            0,
            self.pricing_cost_settings["filament_price_per_kg"],
        )
        self._add_field(
            grid,
            "energy_cost_per_hour",
            "Energia",
            "R$/hora",
            0,
            1,
            self.pricing_cost_settings["energy_cost_per_hour"],
        )
        self._add_field(grid, "filament_grams", "Filamento usado", "g no lote", 1, 0)
        self._add_field(grid, "quantity", "Peças", "unidades", 1, 1)

        time_group = ttk.Frame(grid, style="Card.TFrame")
        time_group.grid(row=2, column=0, sticky="ew", padx=(0, 8), pady=(0, 3))
        time_label = ttk.Label(
            time_group,
            text="Tempo do lote (HH:MM)",
            style="PricingField.TLabel",
        )
        time_label.pack(fill="x", anchor="w")
        duration_entry = tk.Entry(
            time_group,
            bg=ENTRY_BG,
            fg=ENTRY_FG,
            insertbackground=ENTRY_FG,
            relief="flat",
            font=("Segoe UI", 11),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        duration_entry.pack(fill="x", ipady=2, pady=(2, 0))
        self.entries["duration"] = duration_entry
        duration_entry.bind("<FocusOut>", lambda event: self._format_duration_entry(event.widget))
        duration_entry.bind("<Return>", lambda event: self._format_duration_entry(event.widget))

        self._add_field(grid, "packaging_cost", "Embalagem", "R$ no lote", 2, 1)
        self._add_field(grid, "extra_cost", "Gastos adicionais", "R$ no lote", 3, 0)
        self._add_field(grid, "tax_percent", "Taxa adicional", "% subtotal", 3, 1)
        self._add_field(grid, "sale_price_per_piece", "Venda por peça", "R$/unidade", 4, 0)

        actions = ttk.Frame(card, style="Card.TFrame")
        actions.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        self.error_label = tk.Label(
            actions,
            text="",
            bg=SURFACE,
            fg=DANGER,
            font=("Segoe UI", 10),
            anchor="w",
        )
        self.error_label.pack(fill="x", pady=(2, 6))
        ttk.Button(
            actions,
            text="Calcular",
            style="PricingPrimary.TButton",
            command=self._calculate,
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(
            actions,
            text="Limpar",
            style="PricingSecondary.TButton",
            command=self._clear,
        ).pack(side="left", padx=(8, 0))

    def _add_field(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        helper: str,
        row: int,
        column: int,
        default: str = "",
    ) -> None:
        field = ttk.Frame(parent, style="Card.TFrame")
        horizontal_padding = (0, 8) if column == 0 else (8, 0)
        field.grid(
            row=row,
            column=column,
            sticky="ew",
            padx=horizontal_padding,
            pady=(0, 3),
        )
        field_header = ttk.Frame(field, style="Card.TFrame")
        field_header.pack(fill="x")
        ttk.Label(field_header, text=label, style="PricingField.TLabel").pack(
            side="left", fill="x", expand=True
        )
        ttk.Label(field_header, text=helper, style="PricingFieldHint.TLabel").pack(
            side="right", padx=(4, 0)
        )
        entry = tk.Entry(
            field,
            bg=ENTRY_BG,
            fg=ENTRY_FG,
            insertbackground=ENTRY_FG,
            relief="flat",
            font=("Segoe UI", 11),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        entry.insert(0, default)
        entry.pack(fill="x", ipady=2, pady=(2, 0))
        self.entries[key] = entry
        if key in {
            "filament_price_per_kg",
            "energy_cost_per_hour",
            "extra_cost",
            "packaging_cost",
            "sale_price_per_piece",
        }:
            entry.bind(
                "<FocusOut>",
                lambda event, field_key=key: self._format_currency_entry(field_key, event.widget),
            )
            entry.bind(
                "<Return>",
                lambda event, field_key=key: self._format_currency_entry(field_key, event.widget),
            )
            if key in {"filament_price_per_kg", "energy_cost_per_hour"}:
                entry.bind(
                    "<FocusOut>",
                    lambda event: self._save_pricing_cost_settings(),
                    add="+",
                )
                entry.bind(
                    "<Return>",
                    lambda event: self._save_pricing_cost_settings(),
                    add="+",
                )
        elif key == "tax_percent":
            entry.bind("<FocusOut>", lambda event: self._format_tax_entry(event.widget))
            entry.bind("<Return>", lambda event: self._format_tax_entry(event.widget))

    def _build_results(self, card: ttk.Frame) -> None:
        card.columnconfigure(0, weight=1)
        ttk.Label(card, text="Resumo do orçamento", style="PricingCardTitle.TLabel").pack(
            anchor="w"
        )

        highlights = ttk.Frame(card, style="Card.TFrame")
        highlights.pack(fill="x", pady=(4, 0))
        highlights.grid_columnconfigure((0, 1), weight=1, uniform="result_cards")
        highlights.grid_rowconfigure((0, 1), weight=1)
        cost_box = self._build_highlight_card(
            highlights, ACCENT_DARK, "#244b70", 0, 0
        )
        self.total_label = self._add_highlight_value(
            cost_box, "CUSTO TOTAL DO LOTE", ACCENT_DARK, "#b7e0ff", ACCENT, 14, 9
        )
        unit_box = self._build_highlight_card(
            highlights, ACCENT_DARK, "#244b70", 0, 1
        )
        self.unit_label = self._add_highlight_value(
            unit_box, "CUSTO TOTAL POR PEÇA", ACCENT_DARK, "#b7e0ff", ACCENT, 14, 9
        )
        profit_box = self._build_highlight_card(
            highlights, PROFIT_DARK, "#294966", 1, 0
        )
        self.result_labels["total_profit"] = self._add_highlight_value(
            profit_box, "LUCRO TOTAL", PROFIT_DARK, "#c8bef5", PROFIT_ACCENT, 14, 9
        )
        profit_per_piece_box = self._build_highlight_card(
            highlights, PROFIT_DARK, "#294966", 1, 1
        )
        self.result_labels["profit_per_piece"] = self._add_highlight_value(
            profit_per_piece_box, "LUCRO POR PEÇA", PROFIT_DARK, "#c8bef5", PROFIT_ACCENT, 14, 9
        )

        ttk.Label(card, text="Composição do custo", style="PricingSection.TLabel").pack(
            anchor="w", pady=(2, 1)
        )
        breakdown = ttk.Frame(card, style="Card.TFrame")
        breakdown.pack(fill="x")
        breakdown.grid_columnconfigure(0, weight=1)
        for index, (label, key) in enumerate(
            (
                ("Filamento", "filament"),
                ("Energia", "energy"),
                ("Desgaste e manutenção (R$ 1/h)", "maintenance"),
                ("Gastos adicionais", "extra"),
                ("Embalagem", "packaging"),
                ("Reserva para falhas (10%)", "failure_reserve"),
                ("Taxa", "tax"),
            )
        ):
            self._add_result_row(
                breakdown,
                label,
                key,
                index,
                0,
            )
        self.save_budget_button = tk.Button(
            card,
            text="Salvar orçamento",
            command=self._save_budget,
            bg=ACCENT,
            fg=BG,
            activebackground="#8acbff",
            activeforeground=BG,
            font=("Segoe UI Semibold", 11),
            padx=16,
            pady=5,
            borderwidth=0,
            relief="flat",
            highlightthickness=0,
            cursor="hand2",
        )
        self.save_budget_button.pack(side="bottom", anchor="e", pady=(4, 0))

    def _build_highlight_card(
        self,
        parent: ttk.Frame,
        background: str,
        border: str,
        row: int,
        column: int,
    ) -> tk.Frame:
        box = tk.Frame(
            parent,
            bg=background,
            padx=8,
            pady=4,
            highlightthickness=1,
            highlightbackground=border,
        )
        box.grid(
            row=row,
            column=column,
            sticky="nsew",
            padx=(0, 4) if column == 0 else (4, 0),
            pady=(0, 3) if row == 0 else (3, 0),
        )
        return box

    def _add_highlight_value(
        self,
        parent: tk.Frame,
        title: str,
        background: str,
        title_color: str,
        value_color: str,
        value_size: int,
        title_size: int = 8,
    ) -> tk.Label:
        title_label = tk.Label(
            parent,
            text=title,
            bg=background,
            fg=title_color,
            font=("Segoe UI Semibold", title_size),
            anchor="w",
            justify="left",
        )
        title_label.pack(fill="x", expand=True)
        title_label.bind(
            "<Configure>",
            lambda event: title_label.configure(wraplength=max(70, event.width)),
        )
        value = tk.Label(
            parent,
            text="R$ 0,00",
            bg=background,
            fg=value_color,
            font=("Segoe UI Semibold", value_size),
            anchor="w",
        )
        value.pack(fill="x", expand=True)
        return value

    def _add_result_row(
        self,
        parent: ttk.Frame,
        label: str,
        key: str,
        row_index: int,
        column: int,
    ) -> None:
        row = ttk.Frame(parent, style="Card.TFrame")
        row.grid(
            row=row_index,
            column=column,
            sticky="ew",
            padx=(0, 8) if column == 0 else (8, 0),
        )
        row.columnconfigure(0, weight=1)
        description = ttk.Label(row, text=label, style="PricingBreakdown.TLabel")
        description.grid(row=0, column=0, sticky="ew")
        row.bind(
            "<Configure>",
            lambda event: description.configure(wraplength=max(80, event.width - 90)),
        )
        value = ttk.Label(row, text="R$ 0,00", style="PricingValue.TLabel")
        value.grid(row=0, column=1, sticky="e", padx=(8, 0))
        self.result_labels[key] = value

    def _read_values(self) -> PricingInputs:
        def decimal_field(key: str, label: str, optional: bool = False) -> Decimal:
            if key == "tax_percent":
                self._format_tax_entry()
            elif key in {
                "filament_price_per_kg",
                "energy_cost_per_hour",
                "extra_cost",
                "packaging_cost",
                "sale_price_per_piece",
            }:
                self._format_currency_entry(key)
            return parse_decimal(self.entries[key].get(), label, optional)

        def integer_field(key: str, label: str) -> int:
            raw = self.entries[key].get().strip()
            if not raw:
                raise ValueError(f"Preencha o campo “{label}”.")
            try:
                return int(raw)
            except ValueError as error:
                raise ValueError(f"Informe um número inteiro em “{label}”.") from error

        self._format_duration_entry()
        duration = self.entries["duration"].get().strip()
        if not duration:
            raise ValueError("Preencha o campo “Tempo de impressão do lote”.")
        try:
            hours_text, minutes_text = duration.split(":")
            if (
                len(hours_text) < 2
                or not hours_text.isdigit()
                or len(minutes_text) != 2
                or not minutes_text.isdigit()
            ):
                raise ValueError
            hours = int(hours_text)
            minutes = int(minutes_text)
        except ValueError as error:
            raise ValueError("Informe o tempo no formato HH:MM, por exemplo 02:30.") from error
        if hours < 0 or not 0 <= minutes <= 59:
            raise ValueError("Informe o tempo no formato HH:MM, com minutos entre 00 e 59.")

        quantity = integer_field("quantity", "Quantidade de peças")
        return PricingInputs(
            filament_price_per_kg=decimal_field("filament_price_per_kg", "Valor do filamento"),
            energy_cost_per_hour=decimal_field("energy_cost_per_hour", "Energia"),
            filament_grams=decimal_field("filament_grams", "Filamento utilizado"),
            quantity=quantity,
            sale_price_per_piece=decimal_field("sale_price_per_piece", "Valor de venda por unidade"),
            hours=hours,
            minutes=minutes,
            extra_cost=decimal_field("extra_cost", "Gastos adicionais", optional=True),
            tax_percent=decimal_field("tax_percent", "Taxa adicional", optional=True),
            packaging_cost=decimal_field("packaging_cost", "Embalagem", optional=True),
        )

    def _format_entry_value(self, key: str, value: str) -> None:
        entry = self.entries[key]
        entry.delete(0, tk.END)
        entry.insert(0, value)

    def _format_currency_entry(self, key: str, entry: tk.Entry | None = None) -> None:
        entry = entry or self.entries[key]
        text = entry.get().strip()
        if not text and key in {"extra_cost", "packaging_cost"}:
            value = Decimal(0)
        elif not text:
            return
        else:
            try:
                value = parse_decimal(text, key)
            except ValueError as error:
                self.error_label.configure(text=str(error))
                return
        self._format_entry_value(key, format_currency_input(value))
        self.error_label.configure(text="")

    def _format_tax_entry(self, entry: tk.Entry | None = None) -> None:
        entry = entry or self.entries["tax_percent"]
        text = entry.get().strip()
        if not text:
            value = Decimal(0)
        else:
            try:
                value = parse_decimal(text, "Taxa adicional", optional=True)
            except ValueError as error:
                self.error_label.configure(text=str(error))
                return
        formatted = f"{value:.1f}".replace(".", ",") + "%"
        self._format_entry_value("tax_percent", formatted)
        self.error_label.configure(text="")

    def _format_duration_entry(self, entry: tk.Entry | None = None) -> None:
        entry = entry or self.entries["duration"]
        text = entry.get().strip()
        if not text:
            return
        try:
            if ":" in text:
                hours_text, minutes_text = text.split(":")
                if not hours_text.isdigit() or not minutes_text.isdigit():
                    raise ValueError
                hours, minutes = int(hours_text), int(minutes_text)
            elif text.isdigit() and len(text) <= 2:
                hours, minutes = int(text), 0
            elif text.isdigit() and len(text) <= 4:
                digits = text.zfill(4)
                hours, minutes = int(digits[:-2]), int(digits[-2:])
            else:
                raise ValueError
            if hours < 0 or not 0 <= minutes <= 59:
                raise ValueError
        except ValueError:
            self.error_label.configure(text="Informe o tempo no formato HH:MM, com minutos entre 00 e 59.")
            return
        self._format_entry_value("duration", f"{hours:02d}:{minutes:02d}")
        self.error_label.configure(text="")

    def _calculate(self) -> None:
        try:
            result = calculate_pricing(self._read_values())
        except ValueError as error:
            self.error_label.configure(text=str(error))
            return

        self._display_result(result)

    def _display_result(self, result: PricingResult) -> None:
        self.error_label.configure(text="")
        self.total_label.configure(text=format_currency(result.total_cost))
        self.unit_label.configure(text=format_currency(result.cost_per_piece))
        self.result_labels["profit_per_piece"].configure(text=format_currency(result.profit_per_piece))
        self.result_labels["total_profit"].configure(text=format_currency(result.total_profit))
        self.result_labels["filament"].configure(text=format_currency(result.filament_cost))
        self.result_labels["energy"].configure(text=format_currency(result.energy_cost))
        self.result_labels["maintenance"].configure(text=format_currency(result.maintenance_cost))
        self.result_labels["extra"].configure(text=format_currency(result.extra_cost))
        self.result_labels["packaging"].configure(text=format_currency(result.packaging_cost))
        self.result_labels["failure_reserve"].configure(
            text=format_currency(result.failure_reserve_cost)
        )
        self.result_labels["tax"].configure(text=format_currency(result.tax_cost))

    def _save_budget(self) -> None:
        try:
            inputs = self._read_values()
            result = calculate_pricing(inputs)
        except ValueError as error:
            self.error_label.configure(text=str(error))
            return

        editing_index = None
        existing_budget = None
        if self.editing_budget_id is not None:
            editing_index = next(
                (
                    index
                    for index, budget in enumerate(self.saved_budgets)
                    if budget.budget_id == self.editing_budget_id
                ),
                None,
            )
            if editing_index is None:
                self.error_label.configure(
                    text="O orçamento selecionado não está mais disponível para edição."
                )
                return
            existing_budget = self.saved_budgets[editing_index]

        initial_name = existing_budget.piece_name if existing_budget else ""
        initial_dimensions = (
            existing_budget.dimensions
            if existing_budget is not None and existing_budget.dimensions
            else ""
        )
        while True:
            budget_details = self._ask_budget_details(
                initial_name=initial_name,
                initial_dimensions=initial_dimensions,
                editing=existing_budget is not None,
            )
            if budget_details is None:
                return
            piece_name, dimensions = budget_details
            duplicate_index = find_budget_by_name(
                self.saved_budgets,
                piece_name,
                exclude_budget_id=(
                    existing_budget.budget_id if existing_budget else None
                ),
            )
            if duplicate_index is None:
                break

            duplicate_budget = self.saved_budgets[duplicate_index]
            duplicate_action = self._ask_duplicate_budget_action(piece_name)
            if duplicate_action is None:
                return
            if duplicate_action == "rename":
                initial_name = piece_name
                initial_dimensions = dimensions
                continue
            if duplicate_budget.pricing_inputs is None:
                messagebox.showwarning(
                    "Orçamento antigo",
                    "Este orçamento não possui os dados originais necessários para "
                    "atualizar seu estoque com segurança. Escolha outro nome.",
                    parent=self.root,
                )
                initial_name = piece_name
                initial_dimensions = dimensions
                continue
            existing_budget = duplicate_budget
            editing_index = duplicate_index
            break

        if existing_budget is None:
            updated_quantity = inputs.quantity
        else:
            try:
                updated_quantity = budget_quantity_after_edit(
                    existing_budget,
                    inputs.quantity,
                )
            except ValueError as error:
                self.error_label.configure(text=str(error))
                return

        budget = SavedBudget(
            piece_name=piece_name,
            result=result,
            image_filename=existing_budget.image_filename if existing_budget else None,
            sale_price_per_piece=inputs.sale_price_per_piece,
            quantity=updated_quantity,
            budget_id=existing_budget.budget_id if existing_budget else uuid.uuid4().hex,
            pricing_inputs=inputs,
            dimensions=dimensions,
        )
        updated_budgets = list(self.saved_budgets)
        if editing_index is None:
            updated_budgets.append(budget)
            saved_index = len(updated_budgets) - 1
        else:
            updated_budgets[editing_index] = budget
            saved_index = editing_index
        if not self._write_budgets(updated_budgets):
            return
        self.saved_budgets = updated_budgets
        self._display_result(result)
        self.selected_budget_index = saved_index
        self._refresh_saved_budgets()
        self._select_saved_budget()
        self._clear()
        if existing_budget:
            self.notebook.select(self.budgets_tab)
            self._show_centered_notice(
                "Orçamento atualizado",
                f"As alterações no orçamento de “{piece_name}” foram salvas.",
            )
        else:
            self._show_centered_notice(
                "Orçamento salvo",
                f"O orçamento de “{piece_name}” foi salvo.",
            )

    def _ask_duplicate_budget_action(self, piece_name: str) -> str | None:
        dialog, content = self._create_centered_dialog("Peça já cadastrada", 620, 250)
        self._add_popup_heading(
            content,
            "!",
            "Peça já cadastrada",
            f"Já existe um orçamento para “{piece_name}”. Escolha como deseja continuar.",
        )
        result: str | None = None

        def finish(action: str | None) -> None:
            nonlocal result
            result = action
            dialog.destroy()

        ttk.Separator(content, orient="horizontal").pack(
            side="bottom",
            fill="x",
            pady=(0, 12),
        )
        actions = ttk.Frame(content, style="Card.TFrame")
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(
            actions,
            text="Cancelar",
            style="Secondary.TButton",
            width=12,
            command=lambda: finish(None),
        ).pack(side="right")
        ttk.Button(
            actions,
            text="Salvar com outro nome",
            style="Secondary.TButton",
            width=22,
            command=lambda: finish("rename"),
        ).pack(side="right", padx=(0, 8))
        ttk.Button(
            actions,
            text="Alterar peça da lista",
            style="Primary.TButton",
            width=22,
            command=lambda: finish("update"),
        ).pack(side="right", padx=(0, 8))
        dialog.bind("<Escape>", lambda event: finish(None))
        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(None))
        self.root.wait_window(dialog)
        return result

    def _create_centered_dialog(
        self,
        title: str,
        width: int,
        height: int,
    ) -> tuple[tk.Toplevel, ttk.Frame]:
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.configure(bg=SURFACE)
        tk.Frame(dialog, bg=ACCENT, height=4).pack(fill="x")
        content = ttk.Frame(dialog, style="Card.TFrame", padding=(24, 20, 24, 18))
        content.pack(fill="both", expand=True)
        dialog.update_idletasks()
        self.root.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2
        dialog.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        dialog.grab_set()
        return dialog, content

    def _add_popup_heading(
        self,
        parent: ttk.Frame,
        icon: str,
        title: str,
        message: str,
        icon_color: str = ACCENT,
    ) -> None:
        heading = ttk.Frame(parent, style="Card.TFrame")
        heading.pack(fill="x", pady=(0, 14))
        badge = tk.Canvas(
            heading,
            width=44,
            height=44,
            bg=SURFACE,
            highlightthickness=0,
        )
        badge.pack(side="left", padx=(0, 12))
        badge.create_oval(2, 2, 42, 42, fill=ACCENT_DARK, outline=icon_color, width=2)
        badge.create_text(
            22,
            22,
            text=icon,
            fill=icon_color,
            font=("Segoe UI Semibold", 18),
        )
        text = ttk.Frame(heading, style="Card.TFrame")
        text.pack(side="left", fill="x", expand=True)
        ttk.Label(text, text=title, style="PopupTitle.TLabel").pack(anchor="w")
        ttk.Label(
            text,
            text=message,
            style="PopupMessage.TLabel",
            wraplength=390,
            justify="left",
        ).pack(anchor="w", fill="x", pady=(3, 0))

    def _show_centered_confirmation(self, title: str, message: str) -> bool:
        dialog, content = self._create_centered_dialog(title, 520, 220)
        self._add_popup_heading(content, "?", title, message, DANGER)
        confirmed = False

        def finish(value: bool) -> None:
            nonlocal confirmed
            confirmed = value
            dialog.destroy()

        buttons = ttk.Frame(content, style="Card.TFrame")
        buttons.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Separator(content, orient="horizontal").pack(
            side="bottom", fill="x", pady=(0, 12)
        )
        ttk.Button(
            buttons,
            text="Não",
            style="Secondary.TButton",
            command=lambda: finish(False),
        ).pack(side="right")
        ttk.Button(
            buttons,
            text="Sim",
            style="Primary.TButton",
            command=lambda: finish(True),
        ).pack(side="right", padx=(0, 8))
        dialog.bind("<Return>", lambda event: finish(True))
        dialog.bind("<Escape>", lambda event: finish(False))
        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        self.root.wait_window(dialog)
        return confirmed

    def _show_centered_notice(self, title: str, message: str) -> None:
        dialog, content = self._create_centered_dialog(title, 520, 220)
        self._add_popup_heading(content, "✓", title, message)
        ttk.Separator(content, orient="horizontal").pack(
            side="bottom", fill="x", pady=(0, 12)
        )
        ttk.Button(
            content,
            text="OK",
            style="Primary.TButton",
            command=dialog.destroy,
        ).pack(side="bottom", anchor="e", pady=(8, 0))
        dialog.bind("<Return>", lambda event: dialog.destroy())
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        self.root.wait_window(dialog)

    def _ask_budget_details(
        self,
        initial_name: str = "",
        initial_dimensions: str = "",
        editing: bool = False,
    ) -> tuple[str, str] | None:
        title = "Editar orçamento" if editing else "Salvar orçamento"
        dialog, content = self._create_centered_dialog(title, 560, 360)
        self._add_popup_heading(
            content,
            "✎",
            title,
            "Informe o nome e as medidas da peça para identificar este orçamento.",
        )
        ttk.Label(content, text="Nome da peça", style="Field.TLabel").pack(
            anchor="w",
            pady=(0, 3),
        )
        name_entry = tk.Entry(
            content,
            bg=ENTRY_BG,
            fg=ENTRY_FG,
            insertbackground=ENTRY_FG,
            relief="flat",
            font=("Segoe UI", 11),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        name_entry.pack(fill="x", ipady=7, pady=(0, 8))
        if initial_name:
            name_entry.insert(0, initial_name)
        ttk.Label(
            content,
            text="Medidas (Largura x Comprimento x Altura) — ex.: 00 x 00 x 00",
            style="Field.TLabel",
        ).pack(anchor="w", pady=(0, 3))
        dimensions_entry = tk.Entry(
            content,
            bg=ENTRY_BG,
            fg=ENTRY_FG,
            insertbackground=ENTRY_FG,
            relief="flat",
            font=("Segoe UI", 11),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        dimensions_entry.pack(fill="x", ipady=7, pady=(0, 4))
        if initial_dimensions:
            dimensions_entry.insert(0, initial_dimensions)
        error_label = tk.Label(
            content,
            text="",
            bg=SURFACE,
            fg=DANGER,
            font=("Segoe UI", 9),
            anchor="w",
        )
        error_label.pack(fill="x", pady=(6, 0))

        result: tuple[str, str] | None = None

        def confirm() -> None:
            nonlocal result
            piece_name = name_entry.get().strip()
            if not piece_name:
                error_label.configure(text="Informe o nome da peça para continuar.")
                name_entry.focus_set()
                return
            try:
                dimensions = normalize_piece_dimensions(dimensions_entry.get())
            except ValueError as error:
                error_label.configure(text=str(error))
                dimensions_entry.focus_set()
                return
            result = (piece_name, dimensions)
            dialog.destroy()

        buttons = ttk.Frame(content, style="Card.TFrame")
        buttons.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Separator(content, orient="horizontal").pack(
            side="bottom", fill="x", pady=(0, 12)
        )
        ttk.Button(
            buttons,
            text="Cancelar",
            command=dialog.destroy,
            style="Secondary.TButton",
            width=14,
        ).pack(side="right")
        ttk.Button(
            buttons,
            text="Salvar alterações" if editing else "Confirmar",
            command=confirm,
            style="Primary.TButton",
            width=18 if editing else 14,
        ).pack(side="right", padx=(0, 8))
        dialog.bind("<Return>", lambda event: confirm())
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        name_entry.focus_set()
        self.root.wait_window(dialog)
        return result

    def _clear(self) -> None:
        preserved_fields = {"filament_price_per_kg", "energy_cost_per_hour"}
        for key, entry in self.entries.items():
            if key not in preserved_fields:
                entry.delete(0, tk.END)
        self.editing_budget_id = None
        self.save_budget_button.configure(text="Salvar orçamento")
        self.error_label.configure(text="")
        self.total_label.configure(text="R$ 0,00")
        self.unit_label.configure(text="R$ 0,00")
        for label in self.result_labels.values():
            label.configure(text="R$ 0,00")


def main() -> None:
    root = tk.Tk()
    PricingApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
