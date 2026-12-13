"""Read-only reader of the legacy workbook. Never saves, executes or modifies it."""

from __future__ import annotations

import hashlib
import io
import re
import warnings
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl
from openpyxl.cell.cell import Cell
from openpyxl.formula.tokenizer import Token
from openpyxl.worksheet.worksheet import Worksheet

from despesas.domain.layout import Section
from despesas.domain.money import DateError, check_year, parse_pt_date, to_cents
from despesas.domain.movement_types import Account
from despesas.domain.names import clean_name, fold
from despesas.migration.formula import FormulaNumbers, formula_numbers, formula_tokens
from despesas.migration.report_sheets import (
    ANNUAL_SHEET,
    CATEGORIES_SHEET,
    AnnualLayout,
    ExpectedValues,
    annual_layout,
    label,
    parse_report_sheets,
)

MOVEMENTS_SHEET = re.compile(r"([0-9]{4})_Movimentos")
# Accepted movement headers on row 2, folded. "Mês" is recognized so it never becomes a category.
MOVEMENT_HEADERS: Mapping[str, str] = {
    "data": "date",
    "descricao": "description",
    "valor": "amount",
    "montante": "amount",
    "tipo": "type",
    "categoria": "category",
    "mes": "month",
}
_REQUIRED_COLUMNS = {"date": "Data", "description": "Descrição", "amount": "Valor", "type": "Tipo"}
_HEADER_ROW = 2
_OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ARCHIVE_MAX_BYTES = 100_000_000  # sum of uncompressed member sizes
ADVICE = "Feche o Excel e use uma cópia do livro, guardada como .xlsx ou .xlsm."
_MOVEMENT_CELL = re.compile(r"'?[0-9]{4}_Movimentos'?!\$?[A-Za-z]{1,3}\$?[0-9]+")
_ACCOUNTS: Mapping[str, Account] = {
    "accumulated_bank": Account.BANK,
    "accumulated_cr": Account.CR,
    "fe": Account.FE,
    "dp": Account.DP,
    "crt": Account.CRT,
    "pi": Account.PI,
}
_BALANCE_ROWS = frozenset({*_ACCOUNTS, "accumulated", "wealth"})
_OPENING_ROWS = (("accumulated_bank", Account.BANK), ("accumulated_cr", Account.CR))
_PRODUCT_ROWS = frozenset({"fe", "dp", "crt", "pi"})
_PRODUCT_OPENING_COLUMN = 3
# (section column, label column) of the left (B, C) and right (Q, R) blocks. Months follow the label.
_CATEGORY_BLOCKS = ((2, 3), (17, 18))
_RIGHT_SECTION_COLUMN = 17
_CATEGORY_SUMMARIES = frozenset({"total receitas", "lucro"})


class WorkbookError(Exception):
    """The workbook cannot be read. The message is Portuguese and shown to the user."""


@dataclass(frozen=True)
class SourceRow:
    sheet: str
    row: int
    year: int
    date: date | None
    description: str
    raw_type: str | None
    raw_category: str | None
    cached_value: Decimal | None
    formula: str | None


@dataclass(frozen=True)
class SourceCategory:
    group: str
    section: Section
    name: str


@dataclass(frozen=True)
class CategorySheet:
    year: int
    categories: tuple[SourceCategory, ...]


@dataclass(frozen=True)
class OpeningCandidate:
    account: Account
    cents: int | None  # None when the cell has literals that are not additive, e.g. =D3*2
    source: str  # earliest annual sheet only, e.g. "2022!D12"
    rounded: bool = False  # the constant had fractional cents


@dataclass(frozen=True)
class ManualAdjustmentCandidate:
    sheet: str
    cell: str
    formula: str
    year: int
    month: int
    account: Account | None
    cents: int | None  # the formula's additive constant when it is the only numeric literal
    rounded: bool = False  # the constant had fractional cents


@dataclass(frozen=True)
class WorkbookSnapshot:
    digest: str
    rows: tuple[SourceRow, ...]
    category_sheets: tuple[CategorySheet, ...]
    openings: tuple[OpeningCandidate, ...]
    manual_adjustments: tuple[ManualAdjustmentCandidate, ...]
    expected: ExpectedValues
    category_problems: tuple[str, ...] = ()  # category rows without section or group, in Portuguese


def read_workbook_bytes(path: Path) -> bytes:
    if path.name.startswith("~$"):
        raise WorkbookError(f"{path.name} é um ficheiro temporário do Excel. {ADVICE}")
    if path.suffix.lower() == ".xls":
        raise WorkbookError(f"O formato .xls não é suportado. {ADVICE}")
    try:
        data = path.read_bytes()
    except PermissionError as exc:
        raise WorkbookError(
            f"Sem permissão para ler {path.name}. O livro pode estar aberto no Excel. {ADVICE}"
        ) from exc
    except OSError as exc:
        raise WorkbookError(f"Não foi possível ler {path.name}. {ADVICE}") from exc
    if data.startswith(_OLE_SIGNATURE):
        raise WorkbookError(f"{path.name} está cifrado ou protegido por palavra-passe. {ADVICE}")
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise WorkbookError(
            f"{path.name} não é um livro Excel válido ou está danificado. {ADVICE}"
        )
    check_archive_size(data, ARCHIVE_MAX_BYTES)
    return data


def check_archive_size(data: bytes, limit: int) -> None:
    """Refuse an archive whose members add up to more than limit bytes once uncompressed."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            total = sum(info.file_size for info in archive.infolist())
    except zipfile.BadZipFile as exc:
        raise WorkbookError(f"O livro não é válido ou está danificado. {ADVICE}") from exc
    if total > limit:
        raise WorkbookError(
            "O livro é demasiado grande depois de descomprimido."
            f" Limite: {limit // 1_000_000} MB."
        )


def read_workbook(path: Path) -> WorkbookSnapshot:
    data = read_workbook_bytes(path)
    formulas = _load(data, path.name, data_only=False)
    values = _load(data, path.name, data_only=True)
    openings, adjustments = _candidates(formulas, values)
    category_sheets, category_problems = _read_category_sheets(formulas, values)
    return WorkbookSnapshot(
        digest=hashlib.sha256(data).hexdigest(),
        rows=_read_rows(formulas, values),
        category_sheets=category_sheets,
        openings=openings,
        manual_adjustments=adjustments,
        expected=parse_report_sheets(values),
        category_problems=category_problems,
    )


def _load(data: bytes, name: str, *, data_only: bool) -> openpyxl.Workbook:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return openpyxl.load_workbook(
                io.BytesIO(data), data_only=data_only, keep_vba=False, read_only=False
            )
    except Exception as exc:  # any parser failure means an unreadable file
        raise WorkbookError(
            f"{name} não é um livro Excel válido ou está danificado. {ADVICE}"
        ) from exc


def _sheets(wb: openpyxl.Workbook, pattern: re.Pattern[str]) -> list[tuple[int, Worksheet]]:
    found = [
        (int(m.group(1)), wb[name]) for name in wb.sheetnames if (m := pattern.fullmatch(name))
    ]
    return sorted(found, key=lambda item: item[0])


# Movements


def movement_columns(header: Sequence[object]) -> dict[str, int]:
    """Column number per field, from the folded row-2 header names."""
    columns: dict[str, int] = {}
    for number, value in enumerate(header, start=1):
        if isinstance(value, str):
            field = MOVEMENT_HEADERS.get(fold(clean_name(value)))
            if field is not None:
                columns.setdefault(field, number)
    return columns


def cell_date(value: object) -> date | None:
    if isinstance(value, str):
        try:
            return parse_pt_date(value)
        except DateError:
            return None
    if not isinstance(value, date):
        return None
    try:
        return check_year(value.date() if isinstance(value, datetime) else value)
    except DateError:
        return None


def movement_years(wb: openpyxl.Workbook) -> tuple[int, ...]:
    """Years of the movement sheets with at least one row that has a date, description or amount."""
    years = []
    for year, ws in _sheets(wb, MOVEMENTS_SHEET):
        header = [cell.value for cell in ws[_HEADER_ROW]] if ws.max_row >= _HEADER_ROW else []
        columns = movement_columns(header)
        fields = [columns[name] for name in ("date", "description", "amount") if name in columns]
        if any(
            not _blank(ws.cell(r, column).value)
            for r in range(_HEADER_ROW + 1, ws.max_row + 1)
            for column in fields
        ):
            years.append(year)
    return tuple(years)


def _read_rows(formulas: openpyxl.Workbook, values: openpyxl.Workbook) -> tuple[SourceRow, ...]:
    rows: list[SourceRow] = []
    for year, ws in _sheets(formulas, MOVEMENTS_SHEET):
        header = [cell.value for cell in ws[_HEADER_ROW]] if ws.max_row >= _HEADER_ROW else []
        columns = movement_columns(header)
        missing = [name for field, name in _REQUIRED_COLUMNS.items() if field not in columns]
        if missing:
            raise WorkbookError(
                f"A folha {ws.title} não tem o cabeçalho esperado na linha {_HEADER_ROW}."
                f" Faltam as colunas: {', '.join(missing)}."
            )
        value_ws = values[ws.title]
        for r in range(_HEADER_ROW + 1, ws.max_row + 1):
            row = _source_row(ws, value_ws, r, year, columns)
            if row is not None:
                rows.append(row)
    return tuple(rows)


def _source_row(
    ws: Worksheet, value_ws: Worksheet, r: int, year: int, columns: Mapping[str, int]
) -> SourceRow | None:
    def shown(field: str) -> object:
        return value_ws.cell(r, columns[field]).value if field in columns else None

    amount = ws.cell(r, columns["amount"]).value
    description = "" if shown("description") is None else str(shown("description"))
    if shown("date") is None and not description.strip() and _blank(amount):
        return None
    formula = amount if isinstance(amount, str) and amount.startswith("=") else None
    return SourceRow(
        sheet=ws.title,
        row=r,
        year=year,
        date=cell_date(shown("date")),
        description=description,
        raw_type=_code(shown("type")),
        raw_category=_code(shown("category")),
        cached_value=_number(shown("amount")),
        formula=formula,
    )


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _code(value: object) -> str | None:
    return None if _blank(value) else str(value).strip()


def _number(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    return Decimal(str(value))


# Category sheets


def section_of(text: object) -> Section | None:
    folded = fold(clean_name(text)) if isinstance(text, str) else ""
    if folded.startswith("despesa"):
        return "expenses"
    if folded.startswith(("receita", "rendimento")):
        return "income"
    return None


def _read_category_sheets(
    formulas: openpyxl.Workbook, values: openpyxl.Workbook
) -> tuple[tuple[CategorySheet, ...], tuple[str, ...]]:
    sheets: list[CategorySheet] = []
    problems: list[str] = []
    for year, ws in _sheets(formulas, CATEGORIES_SHEET):
        found: list[SourceCategory] = []
        for section_column, label_column in _CATEGORY_BLOCKS:
            _block_categories(ws, values[ws.title], section_column, label_column, found, problems)
        sheets.append(CategorySheet(year, tuple(found)))
    return tuple(sheets), tuple(problems)


def _block_categories(
    ws: Worksheet,
    value_ws: Worksheet,
    section_column: int,
    label_column: int,
    found: list[SourceCategory],
    problems: list[str],
) -> None:
    """Section labels carried down, group headers (blank first month), SUMIFS category rows.

    The right block without a section label is income when it holds "Total Receitas".
    """
    labels = {r: label(value_ws.cell(r, label_column).value) for r in range(1, ws.max_row + 1)}
    section: Section | None = None
    if section_column == _RIGHT_SECTION_COLUMN and "total receitas" in labels.values():
        section = "income"
    group: str | None = None
    for r, folded in labels.items():
        new_section = section_of(value_ws.cell(r, section_column).value)
        if new_section is not None and new_section != section:
            section, group = new_section, None
        if folded is None or folded.startswith("total desp") or folded in _CATEGORY_SUMMARIES:
            continue
        name = str(value_ws.cell(r, label_column).value).strip()
        first_month = ws.cell(r, label_column + 1).value
        if _blank(first_month):
            group = name
        elif _is_sumifs(first_month):
            if section is not None and group is not None:
                found.append(SourceCategory(group, section, name))
                continue
            missing = "secção (Despesas ou Receitas)" if section is None else "grupo"
            cell = ws.cell(r, label_column).coordinate
            problems.append(f'{ws.title}!{cell}: a categoria "{name}" não tem {missing}.')


def _is_sumifs(value: object) -> bool:
    return isinstance(value, str) and "sumifs" in value.casefold()


# Opening and manual adjustment candidates


def references_movement_cell(formula: str) -> bool:
    return any(
        token.type == Token.OPERAND
        and token.subtype == Token.RANGE
        and _MOVEMENT_CELL.fullmatch(token.value) is not None
        for token in formula_tokens(formula)
    )


def _candidates(
    formulas: openpyxl.Workbook, values: openpyxl.Workbook
) -> tuple[tuple[OpeningCandidate, ...], tuple[ManualAdjustmentCandidate, ...]]:
    """Layout from the displayed values, formulas read at the same coordinates.

    The earliest annual sheet gives openings only. Later sheets give manual adjustments.
    """
    openings: list[OpeningCandidate] = []
    adjustments: list[ManualAdjustmentCandidate] = []
    for index, (year, value_ws) in enumerate(_sheets(values, ANNUAL_SHEET)):
        layout = annual_layout(value_ws)
        if layout is None:
            continue
        ws = formulas[value_ws.title]
        if index == 0:
            openings.extend(_openings(ws, layout))
        else:
            adjustments.extend(_adjustments(ws, year, layout))
    return tuple(openings), tuple(adjustments)


def _openings(ws: Worksheet, layout: AnnualLayout) -> list[OpeningCandidate]:
    first_column = min(layout.months)
    cells: list[tuple[Cell, Account]] = []
    for row_key, account in _OPENING_ROWS:
        row = next((r for r, key in sorted(layout.rows.items()) if key == row_key), None)
        if row is not None:
            cells.append((ws.cell(row, first_column), account))
    for row, row_key in sorted(layout.rows.items()):
        if row_key in _PRODUCT_ROWS:
            cells.append((ws.cell(row, _PRODUCT_OPENING_COLUMN), _ACCOUNTS[row_key]))
    found: list[OpeningCandidate] = []
    for cell, account in cells:
        numbers = _numbers(cell.value)
        if numbers.other:
            found.append(OpeningCandidate(account, None, _source(ws, cell)))
            continue
        for constant in numbers.additive:
            rounded = to_cents(constant)
            found.append(
                OpeningCandidate(account, rounded.cents, _source(ws, cell), rounded.rounded)
            )
    return found


def _numbers(value: object) -> FormulaNumbers:
    if isinstance(value, str) and value.startswith("="):
        return formula_numbers(value)
    number = _number(value)
    return FormulaNumbers() if number is None else FormulaNumbers((number,))


def _source(ws: Worksheet, cell: Cell) -> str:
    return f"{ws.title}!{cell.coordinate}"


def _adjustments(ws: Worksheet, year: int, layout: AnnualLayout) -> list[ManualAdjustmentCandidate]:
    """Literals in balance-row formulas, product column C values and single movement-cell refs.

    Column C of a product row maps to the sheet's first month.
    """
    first_month = layout.months[min(layout.months)]
    cells: list[tuple[Cell, int, str]] = []
    for row, row_key in sorted(layout.rows.items()):
        if row_key in _PRODUCT_ROWS:
            cells.append((ws.cell(row, _PRODUCT_OPENING_COLUMN), first_month, row_key))
        for column, month in sorted(layout.months.items()):
            if _is_formula(ws.cell(row, column).value):
                cells.append((ws.cell(row, column), month, row_key))
    found: list[ManualAdjustmentCandidate] = []
    for cell, month, row_key in cells:
        numbers = _numbers(cell.value) if row_key in _BALANCE_ROWS else FormulaNumbers()
        is_formula = _is_formula(cell.value)
        if not numbers.found and not (is_formula and references_movement_cell(cell.value)):
            continue
        rounded = (
            to_cents(numbers.additive[0])
            if len(numbers.additive) == 1 and not numbers.other
            else None
        )
        found.append(
            ManualAdjustmentCandidate(
                sheet=ws.title,
                cell=cell.coordinate,
                formula=cell.value if is_formula else str(_number(cell.value)),
                year=year,
                month=month,
                account=_ACCOUNTS.get(row_key),
                cents=None if rounded is None else rounded.cents,
                rounded=rounded is not None and rounded.rounded,
            )
        )
    return found


def _is_formula(value: object) -> bool:
    return isinstance(value, str) and value.startswith("=")
