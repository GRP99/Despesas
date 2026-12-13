"""Label-based reading of the workbook's report sheets: annual, Geral and Categorias."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from types import MappingProxyType
from typing import Literal

import openpyxl
from openpyxl.worksheet.worksheet import Worksheet

from despesas.domain.money import MAX_YEAR, MIN_YEAR, to_cents
from despesas.domain.names import clean_name, fold, name_key

Area = Literal["annual", "general", "categories"]

ANNUAL_SHEET = re.compile(r"([0-9]{4})")
CATEGORIES_SHEET = re.compile(r"([0-9]{4})_Categorias")

_MONTH_NAMES = (
    "janeiro",
    "fevereiro",
    "marco",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)
MONTHS: Mapping[str, int] = {
    **{name: month for month, name in enumerate(_MONTH_NAMES, start=1)},
    **{name[:3]: month for month, name in enumerate(_MONTH_NAMES, start=1)},
}
_YEAR_TEXT = re.compile(r"[0-9]{4}")
PRODUCT_ROWS: Mapping[str, str] = {
    "fundo de emergencia": "fe",
    "ferias": "fe",
    "dep prazo": "dp",
    "reforco dep prazo": "dp",
    "certificados": "crt",
    "plano de investimento": "pi",
}
_INCOME = {"bc": "income_bank", "cr": "income_cr", "tt": "income"}
_GROUPED_ROWS: Mapping[str, Mapping[str, str]] = {
    "rendimentos": _INCOME,
    "vencimento": _INCOME,
    "despesas": {"bc": "expense_bank", "cr": "expense_cr", "tt": "expenses"},
    "acumulado": {
        "bc": "accumulated_bank",
        "car": "accumulated_cr",
        "cr": "accumulated_cr",
        "tt": "accumulated",
    },
}
_SINGLE_ROWS = {"investido": "invested", "lucro": "profit"}
_GENERAL_ROWS = {
    "rendimentos": "income",
    "despesas": "expenses",
    "investido": "invested",
    "lucro": "profit",
    "fundo de emergencia": "fe",
    "dep prazo": "dp",
    "certificados": "crt",
    "plano de investimento": "pi",
}
_CATEGORY_SUMMARY = {
    "total despesas": "total_expenses",
    "total receitas": "total_income",
    "lucro": "profit",
}
_LABEL_COLUMN, _SUB_LABEL_COLUMN = 2, 3
_CATEGORY_BLOCKS = (3, 18)  # label columns C and R. Months follow, total is the label plus 13.
_RIGHT_BLOCK = 18


@dataclass(frozen=True)
class ValueKey:
    area: Area
    year: int
    row: str
    month: int | None = None  # None = Total column, or the year column for Geral


@dataclass(frozen=True)
class SheetsSeen:
    """The report sheets of the workbook, by kind."""

    # Year of each annual sheet -> layout problems in Portuguese. Empty = layout recognized.
    annual: Mapping[int, tuple[str, ...]] = field(default_factory=lambda: MappingProxyType({}))
    general: bool = False  # a Geral sheet exists
    categories: tuple[int, ...] = ()  # years of the YYYY_Categorias sheets


@dataclass(frozen=True)
class ExpectedValues:
    values: Mapping[ValueKey, int | None]  # cents. None = blank cell
    sheets: SheetsSeen = field(default_factory=SheetsSeen)


@dataclass(frozen=True)
class AnnualLayout:
    months: Mapping[int, int]  # column -> month
    total_column: int | None
    rows: Mapping[int, str]  # row -> row key, such as "income_bank" or "fe"


def label(value: object) -> str | None:
    """Folded label text, or None for blanks and non-text cells."""
    if not isinstance(value, str) or not value.strip():
        return None
    return fold(clean_name(value))


def cell_cents(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    number = Decimal(str(value))
    return to_cents(number).cents if number.is_finite() else None


def month_of(value: object) -> int | None:
    """Month of a header cell: Portuguese month name or 3-letter abbreviation, or a date."""
    if isinstance(value, date):
        return value.month
    folded = label(value)
    return None if folded is None else MONTHS.get(folded.rstrip("."))


def annual_layout(ws: Worksheet) -> AnnualLayout | None:
    """Month header row, Total column and labelled rows of an annual sheet.

    The header is the first row with two month cells, or one month cell and a Total cell.
    """
    for row in ws.iter_rows():
        months = {cell.column: month for cell in row if (month := month_of(cell.value))}
        total = next((cell.column for cell in row if label(cell.value) == "total"), None)
        if len(months) > 1 or (months and total is not None):
            return AnnualLayout(months, total, annual_row_keys(ws, row[0].row + 1))
    return None


def annual_row_keys(ws: Worksheet, start: int) -> dict[int, str]:
    keys: dict[int, str] = {}
    group: str | None = None
    products_seen = wealth_seen = False
    for r in range(start, ws.max_row + 1):
        b = label(ws.cell(r, _LABEL_COLUMN).value)
        c = label(ws.cell(r, _SUB_LABEL_COLUMN).value)
        group = b or group
        if products_seen and not wealth_seen and "tt" in (b, c):
            keys[r], wealth_seen = "wealth", True
        elif b in PRODUCT_ROWS:
            keys[r], products_seen = PRODUCT_ROWS[b], True
        elif b in _SINGLE_ROWS:
            keys[r] = _SINGLE_ROWS[b]
        elif c in _GROUPED_ROWS.get(group or "", {}):
            keys[r] = _GROUPED_ROWS[group][c]
    return keys


_BALANCE_ROWS_PT = {"accumulated_bank": "Acumulado Bc", "accumulated_cr": "Acumulado Cr"}


def annual_layout_problems(layout: AnnualLayout | None) -> tuple[str, ...]:
    """Why an annual sheet's values cannot all be read. Empty when the layout is recognized."""
    if layout is None:
        return ("o cabeçalho dos meses não foi reconhecido",)
    found = set(layout.rows.values())
    return tuple(
        f"falta a linha {name}" for row, name in _BALANCE_ROWS_PT.items() if row not in found
    )


def parse_report_sheets(values_wb: openpyxl.Workbook) -> ExpectedValues:
    values: dict[ValueKey, int | None] = {}
    annual: dict[int, tuple[str, ...]] = {}
    years = sorted(int(name) for name in values_wb.sheetnames if ANNUAL_SHEET.fullmatch(name))
    for year in years:
        annual[year] = _parse_annual(values_wb[str(year)], year, values)
    general = "Geral" in values_wb.sheetnames
    if general:
        _parse_general(values_wb["Geral"], values)
    category_years: list[int] = []
    for name in values_wb.sheetnames:
        if match := CATEGORIES_SHEET.fullmatch(name):
            category_years.append(int(match.group(1)))
            _parse_categories(values_wb[name], int(match.group(1)), values)
    sheets = SheetsSeen(MappingProxyType(annual), general, tuple(sorted(category_years)))
    return ExpectedValues(MappingProxyType(values), sheets)


def _parse_annual(
    ws: Worksheet, year: int, values: dict[ValueKey, int | None]
) -> tuple[str, ...]:
    """Adds the sheet's values. Returns its layout problems."""
    layout = annual_layout(ws)
    if layout is None:
        return annual_layout_problems(None)
    columns: dict[int, int | None] = dict(layout.months)
    if layout.total_column is not None:
        columns[layout.total_column] = None
    for r, row_key in layout.rows.items():
        for column, month in columns.items():
            key = ValueKey("annual", year, row_key, month)
            cents = cell_cents(ws.cell(r, column).value)
            if row_key in PRODUCT_ROWS.values() and key in values:
                cents = _add(values[key], cents)  # e.g. Dep Prazo and Reforço Dep Prazo
            elif key in values:
                continue
            values[key] = cents
    return annual_layout_problems(layout)


def _add(left: int | None, right: int | None) -> int | None:
    if left is None or right is None:
        return right if left is None else left
    return left + right


def header_year(value: object) -> int | None:
    """A four-digit year in a header cell, as a number or text."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        year = value
    elif isinstance(value, str) and _YEAR_TEXT.fullmatch(value.strip()):
        year = int(value.strip())
    else:
        return None
    return year if MIN_YEAR <= year <= MAX_YEAR else None


def _general_years(ws: Worksheet) -> dict[int, int]:
    """Column -> year from the first header row with year cells right of the label column."""
    for row in ws.iter_rows():
        if _GENERAL_ROWS.get(label(ws.cell(row[0].row, _LABEL_COLUMN).value) or ""):
            continue
        years = {
            cell.column: year
            for cell in row
            if cell.column > _LABEL_COLUMN and (year := header_year(cell.value)) is not None
        }
        if years:
            return years
    return {}


def _parse_general(ws: Worksheet, values: dict[ValueKey, int | None]) -> None:
    years = _general_years(ws)
    for r in range(1, ws.max_row + 1):
        row_key = _GENERAL_ROWS.get(label(ws.cell(r, _LABEL_COLUMN).value) or "")
        if row_key is None:
            continue
        for column, year in years.items():
            values.setdefault(
                ValueKey("general", year, row_key), cell_cents(ws.cell(r, column).value)
            )


def _parse_categories(ws: Worksheet, year: int, values: dict[ValueKey, int | None]) -> None:
    for label_column in _CATEGORY_BLOCKS:
        group: str | None = None
        for r in range(1, ws.max_row + 1):
            raw = ws.cell(r, label_column).value
            folded = label(raw)
            if folded is None:
                continue
            row_key, group = _category_row(raw, folded, ws.cell(r, label_column + 1).value, group)
            if folded in _CATEGORY_SUMMARY and label_column == _RIGHT_BLOCK:
                row_key = _CATEGORY_SUMMARY[folded]
            if row_key is not None:
                total = cell_cents(ws.cell(r, label_column + 13).value)
                values.setdefault(ValueKey("categories", year, row_key), total)


def _category_row(
    raw: str, folded: str, first_month: object, group: str | None
) -> tuple[str | None, str | None]:
    """Row key and the current group after this row."""
    if folded in _CATEGORY_SUMMARY:
        return None, group
    if first_month is None or (isinstance(first_month, str) and not first_month.strip()):
        return None, raw.strip()
    if cell_cents(first_month) is None:
        return None, group
    if folded.startswith("total desp"):
        return (f"group:{name_key(group)}" if group else None), group
    return f"category:{name_key(raw)}", group
