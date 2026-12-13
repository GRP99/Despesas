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
from openpyxl.formula.tokenizer import Token, Tokenizer, TokenizerError
from openpyxl.worksheet.worksheet import Worksheet

from despesas.domain.layout import Section
from despesas.domain.money import DateError, check_year, parse_pt_date, to_cents
from despesas.domain.movement_types import Account
from despesas.domain.names import clean_name, fold
from despesas.migration.report_sheets import (
    ANNUAL_SHEET,
    CATEGORIES_SHEET,
    AnnualLayout,
    ExpectedValues,
    annual_layout,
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
_REQUIRED_COLUMNS = ("date", "description", "amount", "type")
_HEADER_ROW = 2
_OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ADVICE = "Feche o Excel e use uma cópia do livro, guardada como .xlsx ou .xlsm."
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
_PRODUCT_LITERAL_COLUMN = 3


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
    cents: int
    source: str  # earliest annual sheet only, e.g. "2022!D12"


@dataclass(frozen=True)
class ManualAdjustmentCandidate:
    sheet: str
    cell: str
    formula: str
    year: int
    month: int
    account: Account | None
    cents: int | None  # the formula's numeric constant when exactly one is found


@dataclass(frozen=True)
class WorkbookSnapshot:
    digest: str
    rows: tuple[SourceRow, ...]
    category_sheets: tuple[CategorySheet, ...]
    openings: tuple[OpeningCandidate, ...]
    manual_adjustments: tuple[ManualAdjustmentCandidate, ...]
    expected: ExpectedValues


def read_workbook_bytes(path: Path) -> bytes:
    if path.name.startswith("~$"):
        raise WorkbookError(f"{path.name} é um ficheiro temporário do Excel. {_ADVICE}")
    if path.suffix.lower() == ".xls":
        raise WorkbookError(f"O formato .xls não é suportado. {_ADVICE}")
    try:
        data = path.read_bytes()
    except PermissionError as exc:
        raise WorkbookError(
            f"Sem permissão para ler {path.name}. O livro pode estar aberto no Excel. {_ADVICE}"
        ) from exc
    except OSError as exc:
        raise WorkbookError(f"Não foi possível ler {path.name}. {_ADVICE}") from exc
    if data.startswith(_OLE_SIGNATURE):
        raise WorkbookError(f"{path.name} está cifrado ou protegido por palavra-passe. {_ADVICE}")
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise WorkbookError(
            f"{path.name} não é um livro Excel válido ou está danificado. {_ADVICE}"
        )
    return data


def read_workbook(path: Path) -> WorkbookSnapshot:
    data = read_workbook_bytes(path)
    formulas = _load(data, path.name, data_only=False)
    values = _load(data, path.name, data_only=True)
    openings, adjustments = _candidates(formulas)
    return WorkbookSnapshot(
        digest=hashlib.sha256(data).hexdigest(),
        rows=_read_rows(formulas, values),
        category_sheets=_read_category_sheets(formulas),
        openings=openings,
        manual_adjustments=adjustments,
        expected=parse_report_sheets(values),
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
            f"{name} não é um livro Excel válido ou está danificado. {_ADVICE}"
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


def _read_rows(formulas: openpyxl.Workbook, values: openpyxl.Workbook) -> tuple[SourceRow, ...]:
    rows: list[SourceRow] = []
    for year, ws in _sheets(formulas, MOVEMENTS_SHEET):
        header = [cell.value for cell in ws[_HEADER_ROW]] if ws.max_row >= _HEADER_ROW else []
        columns = movement_columns(header)
        missing = [field for field in _REQUIRED_COLUMNS if field not in columns]
        if missing:
            raise WorkbookError(
                f"A folha {ws.title} não tem o cabeçalho esperado na linha {_HEADER_ROW}"
                " (Data, Descrição, Valor, Tipo)."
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


def _read_category_sheets(formulas: openpyxl.Workbook) -> tuple[CategorySheet, ...]:
    return tuple(
        CategorySheet(year, _sheet_categories(ws))
        for year, ws in _sheets(formulas, CATEGORIES_SHEET)
    )


def _sheet_categories(ws: Worksheet) -> tuple[SourceCategory, ...]:
    """Section from column B (carried down), group headers and categories from column C."""
    found: list[SourceCategory] = []
    section: Section | None = None
    group: str | None = None
    for r in range(1, ws.max_row + 1):
        section = section_of(ws.cell(r, 2).value) or section
        text = ws.cell(r, 3).value
        if _blank(text) or not isinstance(text, str) or fold(text.strip()).startswith("total"):
            continue
        first_month = ws.cell(r, 4).value
        if first_month is None:
            group = text.strip()
        elif _is_sumifs(first_month) and group is not None and section is not None:
            found.append(SourceCategory(group, section, text.strip()))
    return tuple(found)


def _is_sumifs(value: object) -> bool:
    return isinstance(value, str) and "sumifs" in value.casefold()


# Opening and manual adjustment candidates


def formula_constants(formula: str) -> tuple[Decimal, ...]:
    """Signed numeric operands outside function calls, e.g. 1000 and -5 in =1000+D3-5."""
    constants: list[Decimal] = []
    depth = 0
    previous: Token | None = None
    for token in _tokens(formula):
        if token.type == Token.FUNC:
            depth += 1 if token.subtype == Token.OPEN else -1
        elif depth == 0 and token.type == Token.OPERAND and token.subtype == Token.NUMBER:
            value = Decimal(token.value)
            negated = previous is not None and previous.type in (Token.OP_PRE, Token.OP_IN)
            constants.append(-value if negated and previous.value == "-" else value)
        previous = token
    return tuple(constants)


def references_movement_cell(formula: str) -> bool:
    return any(
        token.type == Token.OPERAND
        and token.subtype == Token.RANGE
        and _MOVEMENT_CELL.fullmatch(token.value) is not None
        for token in _tokens(formula)
    )


def _tokens(formula: str) -> list[Token]:
    try:
        items = Tokenizer(formula).items
    except TokenizerError:  # an unparseable formula has no candidates
        return []
    return [token for token in items if token.type != Token.WSPACE]


def _candidates(
    formulas: openpyxl.Workbook,
) -> tuple[tuple[OpeningCandidate, ...], tuple[ManualAdjustmentCandidate, ...]]:
    openings: list[OpeningCandidate] = []
    adjustments: list[ManualAdjustmentCandidate] = []
    for index, (year, ws) in enumerate(_sheets(formulas, ANNUAL_SHEET)):
        layout = annual_layout(ws)
        if layout is None:
            continue
        opening_cells: set[str] = set()
        if index == 0:
            openings.extend(_openings(ws, layout))
            opening_cells = {opening.source.split("!")[1] for opening in openings}
        adjustments.extend(
            item for item in _adjustments(ws, year, layout) if item.cell not in opening_cells
        )
    return tuple(openings), tuple(adjustments)


def _openings(ws: Worksheet, layout: AnnualLayout) -> list[OpeningCandidate]:
    first_column = min(layout.months)
    found: list[OpeningCandidate] = []
    for row_key, account in _OPENING_ROWS:
        row = next((r for r, key in sorted(layout.rows.items()) if key == row_key), None)
        if row is None:
            continue
        cell = ws.cell(row, first_column)
        for constant in _constants(cell.value):
            found.append(OpeningCandidate(account, to_cents(constant).cents, _source(ws, cell)))
    for row, row_key in sorted(layout.rows.items()):
        if row_key in ("fe", "dp", "crt", "pi"):
            cell = ws.cell(row, _PRODUCT_LITERAL_COLUMN)
            literal = _number(cell.value)
            if literal is not None:
                found.append(
                    OpeningCandidate(_ACCOUNTS[row_key], to_cents(literal).cents, _source(ws, cell))
                )
    return found


def _constants(value: object) -> tuple[Decimal, ...]:
    if isinstance(value, str) and value.startswith("="):
        return formula_constants(value)
    number = _number(value)
    return () if number is None else (number,)


def _source(ws: Worksheet, cell) -> str:
    return f"{ws.title}!{cell.coordinate}"


def _adjustments(ws: Worksheet, year: int, layout: AnnualLayout) -> list[ManualAdjustmentCandidate]:
    """Constants in balance-row formulas and direct references to single movement cells."""
    found: list[ManualAdjustmentCandidate] = []
    for row, row_key in sorted(layout.rows.items()):
        for column, month in sorted(layout.months.items()):
            cell = ws.cell(row, column)
            if not (isinstance(cell.value, str) and cell.value.startswith("=")):
                continue
            constants = formula_constants(cell.value) if row_key in _BALANCE_ROWS else ()
            if constants or references_movement_cell(cell.value):
                found.append(
                    ManualAdjustmentCandidate(
                        sheet=ws.title,
                        cell=cell.coordinate,
                        formula=cell.value,
                        year=year,
                        month=month,
                        account=_ACCOUNTS.get(row_key),
                        cents=to_cents(constants[0]).cents if len(constants) == 1 else None,
                    )
                )
    return found
