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
import uuid
import webbrowser
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tkinter import filedialog, messagebox
from tkinter import ttk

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
PROFIT_DARK = "#102a43"
PROFIT_ACCENT = "#b7e0ff"
DANGER = "#ff7d86"
BORDER = "#26384b"
ENTRY_BG = "#ffffff"
ENTRY_FG = "#111111"


def _matches_selected_filters(
    values: tuple[str, ...],
    filters: dict[int, set[str]],
) -> bool:
    if any(column < 0 or column >= len(values) for column in filters):
        raise ValueError("Índice de coluna de filtro inválido.")
    return all(values[column] in selected for column, selected in filters.items())


@dataclass(frozen=True)
class PricingInputs:
    filament_price_per_kg: Decimal
    energy_cost_per_hour: Decimal
    filament_grams: Decimal
    quantity: int
    sale_price_per_piece: Decimal
    quantity_sold: int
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


@dataclass(frozen=True)
class SavedBudget:
    piece_name: str
    result: PricingResult
    image_filename: str | None = None
    sale_price_per_piece: Decimal | None = None
    quantity: int | None = None
    budget_id: str = field(default_factory=lambda: uuid.uuid4().hex)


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
    }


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
    return SavedBudget(
        data["piece_name"],
        result,
        image_filename,
        sale_price_per_piece,
        quantity_value,
        budget_id,
    )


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
    sold_at = data.get("sold_at")
    if (
        not sale_price.is_finite()
        or not total_value.is_finite()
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
    )


def create_sale_record(
    budget: SavedBudget,
    quantity_sold: int,
    sold_at: str | None = None,
    client: Client | None = None,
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

    remaining_quantity = budget.quantity - quantity_sold
    sale = SaleRecord(
        piece_name=budget.piece_name,
        quantity_sold=quantity_sold,
        sale_price_per_piece=budget.sale_price_per_piece,
        total_value=budget.sale_price_per_piece * quantity_sold,
        remaining_quantity=remaining_quantity,
        sold_at=sold_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        budget_id=budget.budget_id,
        customer_name=client.full_name if client is not None else None,
        customer_email=client.email if client is not None else None,
        customer_id=client.client_id if client is not None else None,
    )
    return replace(budget, quantity=remaining_quantity), sale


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
    if values.quantity_sold < 0:
        raise ValueError("A quantidade vendida não pode ser negativa.")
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
    failure_reserve_cost = costs_before_reserve * Decimal("0.03")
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
        total_profit=profit_per_piece * Decimal(values.quantity_sold),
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
    if stock_quantity <= 0:
        raise ValueError(
            "Informe uma quantidade em estoque maior que zero para calcular o valor por unidade."
        )

    return ExpenseItem(
        product_name,
        total_value,
        stock_quantity,
        stock_quantity,
    )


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
        self.root.title("Forja Nobre 3D | Precificação")
        self.root.geometry("1100x760")
        self.root.minsize(820, 560)
        self.root.configure(bg=BG)
        self.entries: dict[str, tk.Entry] = {}
        self.result_labels: dict[str, ttk.Label] = {}
        self.filaments: list[Filament] = []
        self.saved_budgets: list[SavedBudget] = []
        self.saved_sales: list[SaleRecord] = []
        self.expense_items: list[ExpenseItem] = []
        self.clients: list[Client] = []
        self.filament_entries: dict[str, tk.Entry] = {}
        self.expense_entries: dict[str, tk.Entry] = {}
        self.client_entries: dict[str, tk.Entry] = {}
        self.selected_client_id: str | None = None
        self.selected_filament_index: int | None = None
        self.editing_filament_index: int | None = None
        self.selected_expense_index: int | None = None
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
        self.budget_column_filters: dict[int, set[str]] = {}
        self.sales_column_filters: dict[int, set[str]] = {}
        self.client_column_filters: dict[int, set[str]] = {}
        self.budget_table_canvas: tk.Canvas
        self.budget_table_body: tk.Frame
        self.expense_table_canvas: tk.Canvas
        self.expense_table_body: tk.Frame
        self.expense_table_window: int
        self.sales_table_canvas: tk.Canvas
        self.sales_table_body: tk.Frame
        self.sales_table_window: int
        self.clients_table_canvas: tk.Canvas
        self.clients_table_body: tk.Frame
        self.clients_table_window: int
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
        style.configure("Field.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI Semibold", 11))
        style.configure("FieldHint.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI", 9))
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
            padding=(14, 8),
            font=("Segoe UI Semibold", 10),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", SURFACE_LIGHT), ("active", "#1c3046")],
            foreground=[("selected", TEXT)],
        )

    def _create_table_filter_header(
        self,
        parent: tk.Frame,
        column: int,
        heading: str,
        anchor: str,
        get_values: Callable[[], list[str]],
        filters: dict[int, set[str]],
        refresh: Callable[[], None],
    ) -> tk.Menubutton:
        header = tk.Menubutton(
            parent,
            text=heading,
            bg="#244b70" if column in filters else ACCENT_DARK,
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
            values = sorted(set(get_values()), key=str.casefold)
            menu.delete(0, tk.END)
            menu.add_command(
                label="Selecionar tudo",
                command=lambda: set_all(True),
            )
            menu.add_command(
                label="Limpar seleção",
                command=lambda: set_all(False),
            )
            menu.add_separator()
            variables = {
                value: tk.BooleanVar(
                    master=self.root,
                    value=column not in filters or value in filters[column],
                )
                for value in values
            }

            def apply_selection() -> None:
                selected = {
                    value for value, variable in variables.items() if variable.get()
                }
                if len(selected) == len(values):
                    filters.pop(column, None)
                    header.configure(bg=ACCENT_DARK)
                else:
                    filters[column] = selected
                    header.configure(bg="#244b70")
                refresh()

            def set_all(selected: bool) -> None:
                for variable in variables.values():
                    variable.set(selected)
                apply_selection()

            if not values:
                menu.add_command(label="Sem valores", state="disabled")
            for value, variable in variables.items():
                menu.add_checkbutton(
                    label=value,
                    variable=variable,
                    command=apply_selection,
                )

        menu.configure(postcommand=populate_menu)
        header.configure(menu=menu)
        header.grid(row=0, column=column, sticky="nsew")
        return header

    @staticmethod
    def _budget_table_values(budget: SavedBudget) -> tuple[str, ...]:
        return (
            budget.piece_name,
            (
                format_currency(budget.sale_price_per_piece)
                if budget.sale_price_per_piece is not None
                else "—"
            ),
            str(budget.quantity) if budget.quantity is not None else "—",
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
            width=48,
            height=48,
            bg=BG,
            highlightthickness=0,
        )
        logo.pack(side="left", padx=(0, 12))
        logo.create_oval(2, 2, 46, 46, fill=ACCENT_DARK, outline="#263d55")
        logo.create_polygon(
            24, 6, 40, 15, 40, 33, 24, 42, 8, 33, 8, 15,
            outline="#62b6ff",
            fill="",
            width=1.5,
        )
        logo.create_polygon(
            24, 14, 34, 20, 34, 31, 24, 37, 14, 31, 14, 20,
            outline="#b7e0ff",
            fill="#102a43",
            width=1.4,
        )
        logo.create_line(24, 14, 24, 25, 34, 20, fill="#b7e0ff", width=1.2)
        logo.create_line(14, 20, 24, 25, 24, 37, fill="#b7e0ff", width=1.2)
        logo.create_polygon(20, 31, 28, 31, 31, 35, 17, 35, fill="#62b6ff")
        logo.create_polygon(34, 9, 35, 6, 36, 9, 39, 10, 36, 11, 35, 14, 34, 11, 31, 10, fill="#d9f0ff")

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
            text="PRECIFICAÇÃO  •  IMPRESSÃO 3D",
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

        pricing_tab = ttk.Frame(self.notebook)
        filament_tab = ttk.Frame(self.notebook)
        self.budgets_tab = ttk.Frame(self.notebook)
        self.notebook.add(pricing_tab, text="  Precificação  ")
        self.notebook.add(self.budgets_tab, text="  Orçamentos Salvos  ")

        pricing_tab.columnconfigure(0, weight=6, uniform="columns")
        pricing_tab.columnconfigure(1, weight=5, uniform="columns")
        pricing_tab.rowconfigure(0, weight=1)

        input_card = ttk.Frame(pricing_tab, style="Card.TFrame", padding=16)
        input_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        results_card = ttk.Frame(pricing_tab, style="Card.TFrame", padding=16)
        results_card.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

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
        table_frame.rowconfigure(0, weight=1)

        self.filament_table_canvas = tk.Canvas(
            table_frame,
            bg="#ffffff",
            highlightthickness=0,
            borderwidth=0,
        )
        self.filament_table_canvas.grid(row=0, column=0, sticky="nsew")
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
            lambda event: self.filament_table_canvas.itemconfigure(
                self.filament_table_window, width=event.width
            ),
        )
        self.filament_table_body.grid_columnconfigure(0, weight=2, minsize=160)
        self.filament_table_body.grid_columnconfigure(1, weight=2, minsize=160)
        self.filament_table_body.grid_columnconfigure(2, weight=1, minsize=100)
        for column, heading in enumerate(("Cor", "Marca", "Quantidade")):
            tk.Label(
                self.filament_table_body,
                text=heading,
                bg="#ffffff",
                fg="#1b1b1b",
                font=("Segoe UI Semibold", 10),
                anchor="w" if column < 2 else "center",
                relief="solid",
                borderwidth=1,
                padx=8,
                pady=6,
            ).grid(row=0, column=column, sticky="nsew")

        scrollbar = ttk.Scrollbar(
            table_frame,
            orient="vertical",
            command=self.filament_table_canvas.yview,
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.filament_table_canvas.configure(yscrollcommand=scrollbar.set)

        self.filament_table_actions = ttk.Frame(list_card, style="Card.TFrame")
        self.filament_table_actions.grid(row=2, column=0, sticky="e", pady=(10, 0))
        self.edit_filament_button = ttk.Button(
            self.filament_table_actions,
            text="Editar selecionado",
            style="Secondary.TButton",
            command=self._edit_selected_filament,
        )
        self.edit_filament_button.pack(side="left", padx=(0, 8))
        self.remove_filament_button = ttk.Button(
            self.filament_table_actions,
            text="Remover selecionado",
            style="Secondary.TButton",
            command=self._remove_selected_filament,
        )
        self.remove_filament_button.pack(side="left")

        self.root.bind_all("<Button-1>", self._clear_filament_selection_on_click, add="+")
        self._refresh_filament_tree()

    def _build_budgets_tab(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        tab.rowconfigure(3, weight=2)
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
        list_card.rowconfigure(0, weight=1)
        self.budget_table_canvas = tk.Canvas(
            list_card,
            bg=ENTRY_BG,
            highlightthickness=0,
            borderwidth=0,
        )
        self.budget_table_canvas.grid(row=0, column=0, sticky="nsew")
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
        self.budget_table_body.grid_columnconfigure(0, weight=3, minsize=250)
        self.budget_table_body.grid_columnconfigure(1, weight=2, minsize=200)
        self.budget_table_body.grid_columnconfigure(2, weight=1, minsize=150)
        for column, heading in enumerate(
            ("Nome da peça", "Valor de venda por unidade", "Quantidade de peças")
        ):
            self._create_table_filter_header(
                self.budget_table_body,
                column=column,
                heading=heading,
                anchor="w" if column == 0 else "center",
                get_values=lambda column=column: [
                    self._budget_table_values(budget)[column]
                    for budget in self.saved_budgets
                ],
                filters=self.budget_column_filters,
                refresh=self._refresh_saved_budgets,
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
            lambda event: self.budget_table_canvas.itemconfigure(
                self.budget_table_window,
                width=max(event.width, 600),
            ),
        )
        self.root.bind_all(
            "<Button-1>",
            self._clear_budget_selection_on_click,
            add="+",
        )
        budget_actions = ttk.Frame(list_card, style="Card.TFrame")
        budget_actions.grid(row=1, column=0, sticky="e", pady=(8, 0))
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
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.budget_table_canvas.configure(yscrollcommand=scrollbar.set)

        detail_card = ttk.Frame(tab, style="Card.TFrame", padding=12)
        detail_card.grid(row=3, column=0, sticky="nsew", padx=8, pady=(8, 8))
        detail_card.columnconfigure(0, weight=1)
        ttk.Label(detail_card, text="Resumo completo", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 6)
        )
        self.empty_budget_details_label = ttk.Label(
            detail_card,
            text="Selecione um orçamento para ver os detalhes.",
            style="BudgetEmpty.TLabel",
            anchor="center",
            justify="center",
        )
        self.empty_budget_details_label.grid(
            row=1, column=0, sticky="nsew", padx=8, pady=8
        )
        self.budget_summary_content = ttk.Frame(detail_card, style="Card.TFrame")
        self.budget_summary_content.grid(row=1, column=0, sticky="nsew")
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
        ttk.Label(
            self.budget_summary_content,
            text="Composição dos custos",
            style="Field.TLabel",
        ).grid(row=2, column=0, sticky="w", pady=(8, 4))

        cost_grid = ttk.Frame(self.budget_summary_content, style="Card.TFrame")
        cost_grid.grid(row=3, column=0, sticky="ew")
        cost_grid.grid_columnconfigure((0, 1), weight=1, uniform="budget_costs")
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
            row, column = divmod(index, 2)
            cell = tk.Frame(
                cost_grid,
                bg=SURFACE_LIGHT,
                padx=8,
                pady=5,
                highlightthickness=1,
                highlightbackground=BORDER,
            )
            cell.grid(
                row=row,
                column=column,
                sticky="ew",
                padx=(0, 4) if column == 0 else (4, 0),
                pady=2,
            )
            cell.grid_columnconfigure(0, weight=1)
            tk.Label(
                cell,
                text=title,
                bg=SURFACE_LIGHT,
                fg=MUTED,
                font=("Segoe UI", 9),
                anchor="w",
            ).grid(row=0, column=0, sticky="ew")
            value_label = tk.Label(
                cell,
                text="",
                bg=SURFACE_LIGHT,
                fg=TEXT,
                font=("Segoe UI Semibold", 10),
                anchor="e",
            )
            value_label.grid(row=0, column=1, sticky="e", padx=(8, 0))
            self.budget_cost_value_labels.append(value_label)
        detail_card.rowconfigure(1, weight=1)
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
        sales_card.rowconfigure(0, weight=1)
        self.sales_table_canvas = tk.Canvas(
            sales_card,
            bg=ENTRY_BG,
            highlightthickness=0,
            borderwidth=0,
        )
        self.sales_table_canvas.grid(row=0, column=0, sticky="nsew")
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
                ("Data e hora", 145, "w"),
                ("Peça", 180, "w"),
                ("Cliente", 180, "w"),
                ("Peças vendidas", 105, "e"),
                ("Valor por unidade", 140, "e"),
                ("Total da venda", 135, "e"),
                ("Estoque restante", 125, "e"),
            )
        ):
            self.sales_table_body.grid_columnconfigure(
                column_index,
                weight=weight,
                minsize=80,
            )
            self._create_table_filter_header(
                self.sales_table_body,
                column=column_index,
                heading=heading,
                anchor=anchor,
                get_values=lambda column=column_index: [
                    self._sale_table_values(sale)[column]
                    for sale in self.saved_sales
                ],
                filters=self.sales_column_filters,
                refresh=self._refresh_sales_table,
            )
        self.sales_table_body.bind(
            "<Configure>",
            lambda _event: self.sales_table_canvas.configure(
                scrollregion=self.sales_table_canvas.bbox("all")
            ),
        )
        self.sales_table_canvas.bind(
            "<Configure>",
            lambda event: self.sales_table_canvas.itemconfigure(
                self.sales_table_window,
                width=event.width,
            ),
        )
        scrollbar = ttk.Scrollbar(
            sales_card,
            orient="vertical",
            command=self.sales_table_canvas.yview,
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.sales_table_canvas.configure(yscrollcommand=scrollbar.set)
        sales_actions = ttk.Frame(sales_card, style="Card.TFrame")
        sales_actions.grid(row=1, column=0, sticky="e", pady=(8, 0))
        self.delete_sale_button = ttk.Button(
            sales_actions,
            text="Excluir venda selecionada",
            style="Secondary.TButton",
            command=self._delete_selected_sale,
            state="disabled",
        )
        self.delete_sale_button.pack(side="right")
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
        clients_table_frame.rowconfigure(0, weight=1)
        self.clients_table_canvas = tk.Canvas(
            clients_table_frame,
            bg="#ffffff",
            highlightthickness=0,
            borderwidth=0,
        )
        self.clients_table_canvas.grid(row=0, column=0, sticky="nsew")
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
            self.clients_table_body.grid_columnconfigure(
                column,
                weight=weight,
                minsize=(100 if column == 4 else 130),
            )
            if column < 4:
                self._create_table_filter_header(
                    self.clients_table_body,
                    column=column,
                    heading=heading,
                    anchor="w",
                    get_values=lambda column=column: [
                        self._client_table_values(client)[column]
                        for client in self.clients
                    ],
                    filters=self.client_column_filters,
                    refresh=self._refresh_clients_tree,
                )
            else:
                tk.Label(
                    self.clients_table_body,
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
        self.clients_table_body.bind(
            "<Configure>",
            lambda _event: self.clients_table_canvas.configure(
                scrollregion=self.clients_table_canvas.bbox("all")
            ),
        )
        self.clients_table_canvas.bind(
            "<Configure>",
            lambda event: self.clients_table_canvas.itemconfigure(
                self.clients_table_window,
                width=event.width,
            ),
        )
        scrollbar = ttk.Scrollbar(
            clients_table_frame,
            orient="vertical",
            command=self.clients_table_canvas.yview,
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.clients_table_canvas.configure(yscrollcommand=scrollbar.set)
        client_actions = ttk.Frame(list_card, style="Card.TFrame")
        client_actions.grid(row=2, column=0, sticky="e", pady=(8, 0))
        self.edit_client_button = ttk.Button(
            client_actions,
            text="Editar selecionado",
            style="Secondary.TButton",
            command=self._begin_client_edit,
            state="disabled",
        )
        self.edit_client_button.pack(side="left", padx=(0, 8))
        self.delete_client_button = ttk.Button(
            client_actions,
            text="Excluir selecionado",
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

        list_card = ttk.Frame(tab, style="Card.TFrame", padding=12)
        list_card.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        list_card.columnconfigure(0, weight=1)
        list_card.rowconfigure(1, weight=1)
        ttk.Label(list_card, text="Produtos cadastrados", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 10)
        )
        table_frame = ttk.Frame(list_card, style="Card.TFrame")
        table_frame.grid(row=1, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        self.expense_table_canvas = tk.Canvas(
            table_frame,
            bg=ENTRY_BG,
            highlightthickness=0,
            borderwidth=0,
        )
        self.expense_table_canvas.grid(row=0, column=0, sticky="nsew")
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
            self.expense_table_body.grid_columnconfigure(
                column,
                weight=weight,
                minsize=minsize,
            )
            tk.Label(
                self.expense_table_body,
                text=heading,
                bg=ACCENT_DARK,
                fg=TEXT,
                font=("Segoe UI Semibold", 10),
                anchor="w" if column == 0 else "center",
                padx=8,
                pady=7,
                relief="solid",
                borderwidth=1,
            ).grid(row=0, column=column, sticky="nsew")
        self.expense_table_body.bind(
            "<Configure>",
            lambda _event: self.expense_table_canvas.configure(
                scrollregion=self.expense_table_canvas.bbox("all")
            ),
        )
        self.expense_table_canvas.bind(
            "<Configure>",
            lambda event: self.expense_table_canvas.itemconfigure(
                self.expense_table_window,
                width=event.width,
            ),
        )
        scrollbar = ttk.Scrollbar(
            table_frame,
            orient="vertical",
            command=self.expense_table_canvas.yview,
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.expense_table_canvas.configure(yscrollcommand=scrollbar.set)
        table_actions = ttk.Frame(list_card, style="Card.TFrame")
        table_actions.grid(row=2, column=0, sticky="e", pady=(8, 0))
        self.delete_expense_button = ttk.Button(
            table_actions,
            text="Excluir selecionado",
            style="Secondary.TButton",
            command=self._delete_selected_expense,
            state="disabled",
        )
        self.delete_expense_button.pack(side="right")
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
        for widget in self.expense_table_body.grid_slaves():
            if int(widget.grid_info()["row"]) > 0:
                widget.destroy()
        if (
            self.selected_expense_index is not None
            and self.selected_expense_index >= len(self.expense_items)
        ):
            self.selected_expense_index = None

        for row, item in enumerate(self.expense_items, start=1):
            if item.stock_quantity == 0:
                background = "#ffe0e0"
            elif row - 1 == self.selected_expense_index:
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
                    anchor="w" if column == 0 else "e",
                    padx=8,
                    pady=7,
                    relief="solid",
                    borderwidth=1,
                    cursor="hand2",
                )
                cell.grid(row=row, column=column, sticky="nsew")
                cell.bind(
                    "<Button-1>",
                    lambda _event, index=row - 1: self._select_expense_row(index),
                )
        self.expense_table_body.update_idletasks()
        self.expense_table_canvas.configure(
            scrollregion=self.expense_table_canvas.bbox("all")
        )
        self.delete_expense_button.configure(
            state=(
                "normal"
                if self.selected_expense_index is not None
                else "disabled"
            )
        )
        if self.expense_items:
            self.expenses_empty_label.place_forget()
        else:
            self.expenses_empty_label.place(relx=0.5, rely=0.5, anchor="center")

    def _select_expense_row(self, index: int) -> None:
        self.selected_expense_index = index
        product_name_entry = self.expense_entries["product_name"]
        product_name_entry.delete(0, tk.END)
        product_name_entry.insert(0, self.expense_items[index].product_name)
        self._refresh_expenses_table()

    def _delete_selected_expense(self) -> None:
        index = self.selected_expense_index
        if index is None or index >= len(self.expense_items):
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
            if int(widget.grid_info()["row"]) > 0:
                widget.destroy()
        visible_clients = []
        for client in self.clients:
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
                cell.grid(row=index + 1, column=column, sticky="nsew")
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
            ).grid(row=index + 1, column=4, sticky="ew", padx=4, pady=3)
        self.clients_table_body.update_idletasks()
        self.clients_table_canvas.configure(
            scrollregion=self.clients_table_canvas.bbox("all")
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
        for widget in self.budget_table_body.grid_slaves():
            if int(widget.grid_info()["row"]) > 0:
                widget.destroy()
        if (
            self.selected_budget_index is not None
            and self.selected_budget_index >= len(self.saved_budgets)
        ):
            self.selected_budget_index = None

        visible_budgets = []
        for index in budget_display_order(self.saved_budgets):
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

        for row, (index, budget, values) in enumerate(visible_budgets, start=1):
            selected = index == self.selected_budget_index
            if budget.quantity == 0:
                background = "#ffe0e0"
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

    def _refresh_sales_table(self, selected_sale_index: int | None = None) -> None:
        if not hasattr(self, "sales_table_body"):
            return
        for widget in self.sales_table_body.grid_slaves():
            if int(widget.grid_info()["row"]) > 0:
                widget.destroy()
        visible_sales = []
        for index, sale in enumerate(self.saved_sales):
            values = self._sale_table_values(sale)
            if _matches_selected_filters(values, self.sales_column_filters):
                visible_sales.append((index, values))

        visible_indexes = {index for index, _values in visible_sales}
        self.selected_sale_index = (
            selected_sale_index
            if selected_sale_index in visible_indexes
            else None
        )
        for row, (index, values) in enumerate(visible_sales, start=1):
            background = "#d9efff" if index == self.selected_sale_index else ENTRY_BG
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
                    relief="solid",
                    borderwidth=1,
                    cursor="hand2",
                )
                cell.grid(row=row, column=column, sticky="nsew")
                cell.bind(
                    "<Button-1>",
                    lambda _event, sale_index=index: self._select_sale(sale_index),
                )
        self.sales_table_body.update_idletasks()
        self.sales_table_canvas.configure(
            scrollregion=self.sales_table_canvas.bbox("all")
        )
        self.delete_sale_button.configure(
            state="normal" if self.selected_sale_index is not None else "disabled"
        )
        if visible_sales:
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

    def _select_sale(self, sale_index: int) -> None:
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

    def _show_empty_budget_details(self) -> None:
        self.selected_budget_index = None
        self._refresh_saved_budgets()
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
            self.register_sale_button,
            self.budget_image_button,
            self.change_budget_image_button,
        ):
            return

        clicked_budget_index = getattr(event.widget, "budget_index", None)
        if isinstance(clicked_budget_index, int):
            self.selected_budget_index = clicked_budget_index
            self._refresh_saved_budgets()
            self._select_saved_budget()
            return
        if self.selected_budget_index is None:
            return

        self._show_empty_budget_details()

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

        sale_details = self._ask_sale_quantity(budget.quantity)
        if sale_details is None:
            return
        quantity_sold, client = sale_details
        try:
            updated_budget, sale = create_sale_record(
                budget,
                quantity_sold,
                client=client,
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
    ) -> tuple[int, Client | None] | None:
        dialog, content = self._create_centered_dialog("Cadastrar venda", 520, 310)
        self._add_popup_heading(
            content,
            "V",
            "Cadastrar venda",
            f"Informe quantas peças foram vendidas. Disponíveis: {available_quantity}.",
        )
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
            selected_client_index = client_selector.current()
            client = (
                self.clients[selected_client_index - 1]
                if 1 <= selected_client_index <= len(self.clients)
                else None
            )
            result = (quantity, client)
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
        if (
            not isinstance(index, int)
            or index >= len(self.filaments)
            or self.editing_filament_index is not None
        ):
            return
        self.selected_filament_index = index
        filament = self.filaments[index]
        self.filament_entries["color"].delete(0, tk.END)
        self.filament_entries["color"].insert(0, filament.color)
        self.filament_entries["brand"].delete(0, tk.END)
        self.filament_entries["brand"].insert(0, filament.brand)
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
            self.edit_filament_button,
            self.remove_filament_button,
        )
        if hasattr(widget, "filament_index") or widget in protected_widgets:
            return

        self.selected_filament_index = None
        for entry in self.filament_entries.values():
            entry.delete(0, tk.END)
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
                    self.filaments.append(Filament(color, brand, quantity))
        except (OSError, json.JSONDecodeError, InvalidOperation, KeyError, TypeError, ValueError):
            self.filaments = []

    def _save_filaments(self) -> bool:
        try:
            self.filament_file.parent.mkdir(parents=True, exist_ok=True)
            data = [
                {"color": item.color, "brand": item.brand, "quantity": str(item.quantity)}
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
            if int(widget.grid_info()["row"]) > 0:
                widget.destroy()
        if self.selected_filament_index is not None and self.selected_filament_index >= len(self.filaments):
            self.selected_filament_index = None
        has_selection = self.selected_filament_index is not None
        button_state = "normal" if has_selection and self.editing_filament_index is None else "disabled"
        self.edit_filament_button.configure(state=button_state)
        self.remove_filament_button.configure(state=button_state)
        for index, filament in enumerate(self.filaments):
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
            for column, value in enumerate(
                (filament.color, filament.brand, format_quantity(filament.quantity))
            ):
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
                    cursor="hand2",
                )
                cell.filament_index = index
                cell.grid(row=index + 1, column=column, sticky="nsew")
                cell.bind("<Button-1>", self._select_filament)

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
                entry.delete(0, tk.END)
                entry.insert(0, value)
            self.editing_filament_index = index
            self.add_filament_button.pack_forget()
            self.use_filament_button.pack_forget()
            self.edit_filament_button.pack_forget()
            self.remove_filament_button.pack_forget()
            self.save_filament_edit_button.pack(side="right")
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
        self.filaments[index] = Filament(color=color, brand=brand, quantity=quantity)
        if not self._save_filaments():
            self.filaments[index] = original_filament
            return
        self.editing_filament_index = None
        self.save_filament_edit_button.pack_forget()
        self.edit_filament_button.pack(
            in_=self.filament_table_actions,
            side="left",
            padx=(0, 8),
        )
        self.remove_filament_button.pack(side="left")
        self.add_filament_button.pack(side="right")
        self.use_filament_button.pack(side="right", padx=(0, 8))
        self._refresh_filament_tree()
        self.filament_error.configure(text="Filamento atualizado com sucesso.")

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

        self.filaments.append(Filament(color=color, brand=brand, quantity=quantity))
        self._refresh_filament_tree()
        for entry in self.filament_entries.values():
            entry.delete(0, tk.END)
        if self._save_filaments():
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
        ttk.Label(header, text="Dados da impressão", style="CardTitle.TLabel").pack(anchor="w")

        form = ttk.Frame(card, style="Card.TFrame")
        form.grid(row=1, column=0, sticky="nsew")

        grid = ttk.Frame(form, style="Card.TFrame")
        grid.pack(fill="x")
        grid.columnconfigure((0, 1), weight=1, uniform="fields")

        self._add_field(
            grid,
            "filament_price_per_kg",
            "Valor do filamento",
            "R$ por kg",
            0,
            0,
            self.pricing_cost_settings["filament_price_per_kg"],
        )
        self._add_field(
            grid,
            "energy_cost_per_hour",
            "Energia",
            "R$ por hora",
            0,
            1,
            self.pricing_cost_settings["energy_cost_per_hour"],
        )
        self._add_field(grid, "filament_grams", "Filamento utilizado", "Gramas no lote", 1, 0)
        self._add_field(grid, "quantity", "Quantidade de peças", "unidades", 1, 1)

        time_group = ttk.Frame(grid, style="Card.TFrame")
        time_group.grid(row=2, column=0, sticky="ew", padx=(0, 8), pady=(0, 8))
        time_label = ttk.Label(time_group, text="Tempo de impressão do lote", style="Field.TLabel")
        time_label.pack(fill="x", anchor="w")
        time_group.bind(
            "<Configure>",
            lambda event: time_label.configure(wraplength=max(1, event.width)),
        )
        duration_entry = tk.Entry(
            time_group,
            bg=ENTRY_BG,
            fg=ENTRY_FG,
            insertbackground=ENTRY_FG,
            relief="flat",
            font=("Segoe UI", 10),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        duration_entry.pack(fill="x", ipady=5, pady=(4, 2))
        self.entries["duration"] = duration_entry
        duration_entry.bind("<FocusOut>", lambda event: self._format_duration_entry(event.widget))
        duration_entry.bind("<Return>", lambda event: self._format_duration_entry(event.widget))

        self._add_field(grid, "packaging_cost", "Embalagem", "R$ no lote", 2, 1)
        self._add_field(grid, "extra_cost", "Gastos adicionais", "R$ no lote", 3, 0)
        self._add_field(grid, "tax_percent", "Taxa adicional", "% sobre subtotal", 3, 1)
        self._add_field(grid, "sale_price_per_piece", "Valor de venda por unidade", "R$ por peça", 4, 0)
        self._add_field(grid, "quantity_sold", "Quantidade vendida", "unidades", 4, 1)

        actions = ttk.Frame(card, style="Card.TFrame")
        actions.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        self.error_label = tk.Label(
            actions,
            text="",
            bg=SURFACE,
            fg=DANGER,
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.error_label.pack(fill="x", pady=(2, 4))
        ttk.Button(
            actions,
            text="Calcular",
            style="Primary.TButton",
            command=self._calculate,
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(
            actions,
            text="Limpar",
            style="Secondary.TButton",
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
        field.grid(row=row, column=column, sticky="ew", padx=(0, 8) if column == 0 else (8, 0), pady=(0, 8))
        field_label = ttk.Label(field, text=label, style="Field.TLabel")
        field_label.pack(fill="x", anchor="w")
        field.bind(
            "<Configure>",
            lambda event: field_label.configure(wraplength=max(1, event.width)),
        )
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
        entry.insert(0, default)
        entry.pack(fill="x", ipady=5, pady=(4, 2))
        ttk.Label(field, text=helper, style="FieldHint.TLabel").pack(anchor="w")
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
        ttk.Label(card, text="Resumo do orçamento", style="CardTitle.TLabel").pack(
            anchor="w"
        )

        highlights = ttk.Frame(card, style="Card.TFrame")
        highlights.pack(fill="x", pady=(8, 0))
        highlights.grid_columnconfigure((0, 1), weight=1, uniform="result_cards")
        highlights.grid_rowconfigure((0, 1), weight=1)
        cost_box = self._build_highlight_card(
            highlights, ACCENT_DARK, "#244b70", 0, 0
        )
        self.total_label = self._add_highlight_value(
            cost_box, "CUSTO TOTAL DO LOTE", ACCENT_DARK, "#b7e0ff", ACCENT, 15
        )
        unit_box = self._build_highlight_card(
            highlights, ACCENT_DARK, "#244b70", 0, 1
        )
        self.unit_label = self._add_highlight_value(
            unit_box, "CUSTO TOTAL POR PEÇA", ACCENT_DARK, "#b7e0ff", ACCENT, 15
        )
        profit_box = self._build_highlight_card(
            highlights, PROFIT_DARK, "#294966", 1, 0
        )
        self.result_labels["total_profit"] = self._add_highlight_value(
            profit_box, "LUCRO TOTAL", PROFIT_DARK, "#c8bef5", PROFIT_ACCENT, 15
        )
        profit_per_piece_box = self._build_highlight_card(
            highlights, PROFIT_DARK, "#294966", 1, 1
        )
        self.result_labels["profit_per_piece"] = self._add_highlight_value(
            profit_per_piece_box, "LUCRO POR PEÇA", PROFIT_DARK, "#c8bef5", PROFIT_ACCENT, 15
        )

        ttk.Label(card, text="Composição do custo", style="CardTitle.TLabel").pack(
            anchor="w", pady=(8, 4)
        )
        self._add_result_row(card, "Filamento", "filament")
        self._add_result_row(card, "Energia", "energy")
        self._add_result_row(card, "Desgaste e manutenção (R$ 1/h)", "maintenance")
        self._add_result_row(card, "Gastos adicionais", "extra")
        self._add_result_row(card, "Embalagem", "packaging")
        self._add_result_row(card, "Reserva para falhas (3%)", "failure_reserve")
        self._add_result_row(card, "Taxa", "tax")
        tk.Button(
            card,
            text="Salvar orçamento",
            command=self._save_budget,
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
        ).pack(side="bottom", anchor="e", pady=(8, 0))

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
            pady=6,
            highlightthickness=1,
            highlightbackground=border,
        )
        box.grid(
            row=row,
            column=column,
            sticky="nsew",
            padx=(0, 4) if column == 0 else (4, 0),
            pady=(0, 4) if row == 0 else (4, 0),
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
    ) -> tk.Label:
        title_label = tk.Label(
            parent,
            text=title,
            bg=background,
            fg=title_color,
            font=("Segoe UI Semibold", 9),
            anchor="w",
            justify="left",
        )
        title_label.pack(fill="x")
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
        value.pack(fill="x", pady=(2, 0))
        return value

    def _add_result_row(self, parent: ttk.Frame, label: str, key: str) -> None:
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x", pady=1)
        description = ttk.Label(row, text=label, style="Breakdown.TLabel")
        description.pack(side="left")
        row.bind(
            "<Configure>",
            lambda event: description.configure(wraplength=max(80, event.width - 110)),
        )
        value = ttk.Label(row, text="R$ 0,00", style="Value.TLabel")
        value.pack(side="right")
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

        return PricingInputs(
            filament_price_per_kg=decimal_field("filament_price_per_kg", "Valor do filamento"),
            energy_cost_per_hour=decimal_field("energy_cost_per_hour", "Energia"),
            filament_grams=decimal_field("filament_grams", "Filamento utilizado"),
            quantity=integer_field("quantity", "Quantidade de peças"),
            sale_price_per_piece=decimal_field("sale_price_per_piece", "Valor de venda por unidade"),
            quantity_sold=integer_field("quantity_sold", "Quantidade vendida"),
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

        piece_name = self._ask_piece_name()
        if piece_name is None:
            return

        budget = SavedBudget(
            piece_name=piece_name,
            result=result,
            sale_price_per_piece=inputs.sale_price_per_piece,
            quantity=inputs.quantity,
        )
        updated_budgets = [*self.saved_budgets, budget]
        if not self._write_budgets(updated_budgets):
            return
        self.saved_budgets = updated_budgets
        self._display_result(result)
        self._refresh_saved_budgets()
        self.selected_budget_index = len(self.saved_budgets) - 1
        self._refresh_saved_budgets()
        self._select_saved_budget()
        self._clear()
        self._show_centered_notice(
            "Orçamento salvo",
            f"O orçamento de “{piece_name}” foi salvo.",
        )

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

    def _ask_piece_name(self) -> str | None:
        dialog, content = self._create_centered_dialog("Salvar orçamento", 520, 220)
        self._add_popup_heading(
            content,
            "✎",
            "Salvar orçamento",
            "Informe o nome da peça para identificar este orçamento.",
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
        name_entry.pack(fill="x", ipady=9, pady=(0, 4))
        error_label = tk.Label(
            content,
            text="",
            bg=SURFACE,
            fg=DANGER,
            font=("Segoe UI", 9),
            anchor="w",
        )
        error_label.pack(fill="x", pady=(6, 0))

        result: str | None = None

        def confirm() -> None:
            nonlocal result
            piece_name = name_entry.get().strip()
            if not piece_name:
                error_label.configure(text="Informe o nome da peça para continuar.")
                name_entry.focus_set()
                return
            result = piece_name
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
        name_entry.focus_set()
        self.root.wait_window(dialog)
        return result

    def _clear(self) -> None:
        preserved_fields = {"filament_price_per_kg", "energy_cost_per_hour"}
        for key, entry in self.entries.items():
            if key not in preserved_fields:
                entry.delete(0, tk.END)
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
