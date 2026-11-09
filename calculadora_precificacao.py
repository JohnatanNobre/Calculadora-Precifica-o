from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from tkinter import ttk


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


@dataclass(frozen=True)
class PricingResult:
    filament_cost: Decimal
    energy_cost: Decimal
    extra_cost: Decimal
    subtotal: Decimal
    tax_cost: Decimal
    total_cost: Decimal
    cost_per_piece: Decimal
    profit_per_piece: Decimal
    total_profit: Decimal


def calculate_pricing(values: PricingInputs) -> PricingResult:
    """Calcula os custos totais de um lote e o custo médio por peça."""
    monetary_inputs = (
        values.filament_price_per_kg,
        values.energy_cost_per_hour,
        values.filament_grams,
        values.sale_price_per_piece,
        values.extra_cost,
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
    subtotal = filament_cost + energy_cost + values.extra_cost
    tax_cost = subtotal * values.tax_percent / Decimal(100)
    total_cost = subtotal + tax_cost
    cost_per_piece = total_cost / Decimal(values.quantity)
    profit_per_piece = values.sale_price_per_piece - cost_per_piece

    return PricingResult(
        filament_cost=filament_cost,
        energy_cost=energy_cost,
        extra_cost=values.extra_cost,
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


def format_currency(value: Decimal) -> str:
    formatted = f"{value:,.2f}"
    formatted = formatted.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {formatted}"


def format_currency_input(value: Decimal) -> str:
    return format_currency(value)


class PricingApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Forja Nobre 3D | Precificação")
        self.root.geometry("1000x700")
        self.root.minsize(860, 620)
        self.root.configure(bg=BG)
        self.entries: dict[str, tk.Entry] = {}
        self.result_labels: dict[str, ttk.Label] = {}
        self._configure_styles()
        self._build_interface()

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=SURFACE, borderwidth=0, relief="flat")
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 10))
        style.configure("BrandSubtitle.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 8))
        style.configure("CardTitle.TLabel", background=SURFACE, foreground=TEXT, font=("Segoe UI Semibold", 12))
        style.configure("Field.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Value.TLabel", background=SURFACE, foreground=TEXT, font=("Segoe UI Semibold", 11))
        style.configure("Breakdown.TLabel", background=SURFACE, foreground=MUTED, font=("Segoe UI", 10))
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

    def _build_interface(self) -> None:
        container = ttk.Frame(self.root, padding=(24, 18, 24, 18))
        container.pack(fill="both", expand=True)

        header = ttk.Frame(container)
        header.pack(fill="x", pady=(0, 16))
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
        content = ttk.Frame(container)
        content.pack(fill="both", expand=True)
        content.columnconfigure(0, weight=6, uniform="columns")
        content.columnconfigure(1, weight=5, uniform="columns")
        content.rowconfigure(0, weight=1)

        input_card = ttk.Frame(content, style="Card.TFrame", padding=16)
        input_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        results_card = ttk.Frame(content, style="Card.TFrame", padding=16)
        results_card.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        self._build_inputs(input_card)
        self._build_results(results_card)

    def _build_inputs(self, card: ttk.Frame) -> None:
        header = ttk.Frame(card, style="Card.TFrame")
        header.pack(fill="x")
        ttk.Label(header, text="Dados da impressão", style="CardTitle.TLabel").pack(anchor="w")

        form = ttk.Frame(card, style="Card.TFrame")
        form.pack(fill="both", expand=True)

        grid = ttk.Frame(form, style="Card.TFrame")
        grid.pack(fill="x")
        grid.columnconfigure((0, 1), weight=1, uniform="fields")

        self._add_field(grid, "filament_price_per_kg", "Valor do filamento", "R$ por kg", 0, 0)
        self._add_field(grid, "energy_cost_per_hour", "Energia", "R$ por hora", 0, 1)
        self._add_field(grid, "filament_grams", "Filamento utilizado", "gramas no lote", 1, 0)
        self._add_field(grid, "quantity", "Quantidade de peças", "unidades", 1, 1)

        time_group = ttk.Frame(grid, style="Card.TFrame")
        time_group.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        ttk.Label(time_group, text="Tempo de impressão do lote", style="Field.TLabel").pack(anchor="w")
        duration_entry = tk.Entry(
            time_group,
            bg=SURFACE_LIGHT,
            fg=TEXT,
            insertbackground=ACCENT,
            relief="flat",
            font=("Segoe UI", 10),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        duration_entry.pack(fill="x", ipady=5, pady=(4, 0))
        self.entries["duration"] = duration_entry
        duration_entry.bind("<FocusOut>", lambda event: self._format_duration_entry(event.widget))
        duration_entry.bind("<Return>", lambda event: self._format_duration_entry(event.widget))

        self._add_field(grid, "extra_cost", "Gastos adicionais", "R$ no lote", 3, 0)
        self._add_field(grid, "tax_percent", "Taxa adicional", "% sobre subtotal", 3, 1)
        self._add_field(grid, "sale_price_per_piece", "Valor de venda por unidade", "R$ por peça", 4, 0)
        self._add_field(grid, "quantity_sold", "Quantidade vendida", "unidades", 4, 1)

        actions = ttk.Frame(card, style="Card.TFrame")
        actions.pack(fill="x", side="bottom")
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
        ttk.Label(field, text=label, style="Field.TLabel").pack(anchor="w")
        entry = tk.Entry(
            field,
            bg=SURFACE_LIGHT,
            fg=TEXT,
            insertbackground=ACCENT,
            relief="flat",
            font=("Segoe UI", 10),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        entry.insert(0, default)
        entry.pack(fill="x", ipady=5, pady=(4, 2))
        ttk.Label(field, text=helper, style="Field.TLabel").pack(anchor="w")
        self.entries[key] = entry
        if key in {"filament_price_per_kg", "energy_cost_per_hour", "extra_cost", "sale_price_per_piece"}:
            entry.bind(
                "<FocusOut>",
                lambda event, field_key=key: self._format_currency_entry(field_key, event.widget),
            )
            entry.bind(
                "<Return>",
                lambda event, field_key=key: self._format_currency_entry(field_key, event.widget),
            )
        elif key == "tax_percent":
            entry.bind("<FocusOut>", lambda event: self._format_tax_entry(event.widget))
            entry.bind("<Return>", lambda event: self._format_tax_entry(event.widget))

    def _build_results(self, card: ttk.Frame) -> None:
        ttk.Label(card, text="Resumo do orçamento", style="CardTitle.TLabel").pack(anchor="w")

        cost_box = tk.Frame(
            card,
            bg=ACCENT_DARK,
            padx=14,
            pady=10,
            highlightthickness=1,
            highlightbackground="#244b70",
        )
        cost_box.pack(fill="x", pady=(10, 0))
        self.total_label = self._add_highlight_value(
            cost_box, "CUSTO TOTAL DO LOTE", ACCENT_DARK, "#b7e0ff", ACCENT, 20
        )
        self.unit_label = self._add_highlight_value(
            cost_box, "CUSTO TOTAL POR PEÇA", ACCENT_DARK, "#b7e0ff", ACCENT, 18
        )

        profit_box = tk.Frame(
            card,
            bg=PROFIT_DARK,
            padx=14,
            pady=10,
            highlightthickness=1,
            highlightbackground="#294966",
        )
        profit_box.pack(fill="x", pady=(8, 0))
        self.result_labels["total_profit"] = self._add_highlight_value(
            profit_box, "LUCRO TOTAL", PROFIT_DARK, "#c8bef5", PROFIT_ACCENT, 20
        )
        self.result_labels["profit_per_piece"] = self._add_highlight_value(
            profit_box, "LUCRO POR PEÇA", PROFIT_DARK, "#c8bef5", PROFIT_ACCENT, 18
        )

        ttk.Label(card, text="Composição do custo", style="CardTitle.TLabel").pack(
            anchor="w", pady=(12, 8)
        )
        self._add_result_row(card, "Filamento", "filament")
        self._add_result_row(card, "Energia", "energy")
        self._add_result_row(card, "Gastos adicionais", "extra")
        self._add_result_row(card, "Taxa", "tax")

    def _add_highlight_value(
        self,
        parent: tk.Frame,
        title: str,
        background: str,
        title_color: str,
        value_color: str,
        value_size: int,
    ) -> tk.Label:
        tk.Label(
            parent,
            text=title,
            bg=background,
            fg=title_color,
            font=("Segoe UI Semibold", 9),
        ).pack(anchor="w")
        value = tk.Label(
            parent,
            text="R$ 0,00",
            bg=background,
            fg=value_color,
            font=("Segoe UI Semibold", value_size),
        )
        value.pack(anchor="w", pady=(2, 6))
        return value

    def _add_result_row(self, parent: ttk.Frame, label: str, key: str) -> None:
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x", pady=4)
        ttk.Label(row, text=label, style="Breakdown.TLabel").pack(side="left")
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
        )

    def _format_entry_value(self, key: str, value: str) -> None:
        entry = self.entries[key]
        entry.delete(0, tk.END)
        entry.insert(0, value)

    def _format_currency_entry(self, key: str, entry: tk.Entry | None = None) -> None:
        entry = entry or self.entries[key]
        text = entry.get().strip()
        if not text and key == "extra_cost":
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

        self.error_label.configure(text="")
        self.total_label.configure(text=format_currency(result.total_cost))
        self.unit_label.configure(text=format_currency(result.cost_per_piece))
        self.result_labels["profit_per_piece"].configure(text=format_currency(result.profit_per_piece))
        self.result_labels["total_profit"].configure(text=format_currency(result.total_profit))
        self.result_labels["filament"].configure(text=format_currency(result.filament_cost))
        self.result_labels["energy"].configure(text=format_currency(result.energy_cost))
        self.result_labels["extra"].configure(text=format_currency(result.extra_cost))
        self.result_labels["tax"].configure(text=format_currency(result.tax_cost))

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
