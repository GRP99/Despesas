"""Turn a raw statement table into preview rows using the user's column mapping."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from despesas.domain.money import (
    AmbiguousAmount,
    AmountError,
    AmountTooLarge,
    DateError,
    check_year,
    format_eur,
    parse_amount,
    parse_pt_date,
    to_cents,
)
from despesas.domain.movement_types import MovementType
from despesas.importing.readers import Cell, ImportFileError, RawTable, cell_text

PT_DATE_FORMAT = "%d/%m/%Y"
MAX_ABS_CENTS = 100_000_000_000 - 1
"""Same limit as the movement form: below 1.000.000.000,00 €."""
OUT_OF_RANGE = "Valor fora do intervalo permitido."


@dataclass(frozen=True)
class ColumnMapping:
    header_row: int
    date_column: str
    description_column: str
    amount_column: str | None
    debit_column: str | None
    credit_column: str | None
    decimal_separator: str
    date_format: str
    account: Literal["bank", "cr"]


@dataclass
class PreviewRow:
    index: int
    """0-based position in `RawTable.rows`."""
    source_row: int
    """1-based line or row number in the file."""
    raw_amount: str
    """Original amount cell text. Split columns give "<debit>|<credit>"."""
    date: date | None
    description: str
    cents: int | None
    type: MovementType | None
    category_id: int | None
    issues: list[str]
    selected: bool
    rounded: bool
    duplicate_of: int | None
    duplicate_decision: Literal["keep", "exclude"] | None


class _Issue(ValueError):
    """A problem with one cell, phrased in Portuguese and naming the field."""


def suggest_type(account: str, cents: int) -> MovementType:
    if account == "bank":
        return MovementType.RBC if cents >= 0 else MovementType.DBC
    if account == "cr":
        return MovementType.RCR if cents >= 0 else MovementType.DCR
    raise ValueError(f"Unknown account: {account!r}")


def build_preview(table: RawTable, mapping: ColumnMapping) -> list[PreviewRow]:
    columns = _columns(table, mapping)
    return [_row(table, index, cells, mapping, columns) for index, cells in enumerate(table.rows)]


def _columns(table: RawTable, mapping: ColumnMapping) -> dict[str, int | None]:
    if mapping.amount_column is None and not (mapping.debit_column or mapping.credit_column):
        raise ImportFileError("Escolha a coluna do valor ou as colunas de débito e crédito.")
    names = {
        "date": mapping.date_column,
        "description": mapping.description_column,
        "amount": mapping.amount_column,
        "debit": mapping.debit_column,
        "credit": mapping.credit_column,
    }
    for name in names.values():
        if name is not None and name not in table.headers:
            raise ImportFileError(f"A coluna {name} não existe no ficheiro.")
    return {key: None if name is None else table.headers.index(name) for key, name in names.items()}


def _row(
    table: RawTable,
    index: int,
    cells: tuple[Cell, ...],
    mapping: ColumnMapping,
    columns: dict[str, int | None],
) -> PreviewRow:
    def cell(key: str) -> Cell:
        position = columns[key]
        return "" if position is None else cells[position]

    issues: list[str] = []
    parsed_date = _attempt(issues, lambda: _date(cell("date"), mapping.date_format))
    if columns["amount"] is not None:
        raw_amount = cell_text(cell("amount"))
        value = _attempt(issues, lambda: _signed(cell("amount"), mapping.decimal_separator))
    else:
        raw_amount = f"{cell_text(cell('debit'))}|{cell_text(cell('credit'))}"
        value = _attempt(
            issues, lambda: _split(cell("debit"), cell("credit"), mapping.decimal_separator)
        )
    cents, rounded = None, False
    if value is not None:
        cents, rounded = _cents(value, issues)
    return PreviewRow(
        index=index,
        source_row=_source_row(table, index, mapping.header_row),
        raw_amount=raw_amount,
        date=parsed_date,
        description=cell_text(cell("description")),
        cents=cents,
        type=None if cents is None else suggest_type(mapping.account, cents),
        category_id=None,
        issues=issues,
        selected=not issues,
        rounded=rounded,
        duplicate_of=None,
        duplicate_decision=None,
    )


def _cents(value: Decimal, issues: list[str]) -> tuple[int | None, bool]:
    try:
        converted = to_cents(value)
    except (InvalidOperation, ValueError):  # too many digits, NaN or infinity
        converted = None
    if converted is None or abs(converted.cents) > MAX_ABS_CENTS:
        issues.append(OUT_OF_RANGE)
        return None, False
    if converted.rounded:
        issues.append(
            f"Valor com mais de 2 casas decimais, arredondado para {format_eur(converted.cents)}."
        )
    return converted.cents, converted.rounded


def _source_row(table: RawTable, index: int, header_row: int) -> int:
    return table.source_rows[index] if table.source_rows else header_row + 1 + index


def _attempt[T](issues: list[str], parse: Callable[[], T]) -> T | None:
    try:
        return parse()
    except _Issue as exc:
        issues.append(str(exc))
        return None


def _date(cell: Cell, date_format: str) -> date:
    if cell == "":
        raise _Issue("Data em falta.")
    if isinstance(cell, Decimal):
        raise _Issue(f"Data inválida: {cell}.")
    try:
        if isinstance(cell, date):
            return check_year(cell)
        if date_format == PT_DATE_FORMAT:
            return parse_pt_date(cell)
        return check_year(_strptime(cell, date_format))
    except DateError as exc:
        message = str(exc)
        if not message.startswith("Data"):
            message = f"Data {cell_text(cell)}: {message}"
        raise _Issue(message) from exc


def _strptime(text: str, date_format: str) -> date:
    try:
        return datetime.strptime(text, date_format).date()
    except ValueError as exc:
        raise DateError(f"Data inválida: {text}.") from exc


def _signed(cell: Cell, separator: str) -> Decimal:
    if cell == "":
        raise _Issue("Valor em falta.")
    return _amount(cell, separator, "Valor")


def _split(debit: Cell, credit: Cell, separator: str) -> Decimal:
    """Credit minus debit. Debits count as outflows even when the bank already signs them."""
    if debit == "" and credit == "":
        raise _Issue("Valor em falta.")
    total = Decimal(0)
    if debit != "":
        total -= abs(_amount(debit, separator, "Débito"))
    if credit != "":
        total += _amount(credit, separator, "Crédito")
    return total


def _amount(cell: Cell, separator: str, field: str) -> Decimal:
    if isinstance(cell, Decimal):
        return cell
    if isinstance(cell, date):
        raise _Issue(f"{field} inválido: {cell.isoformat()}.")
    try:
        return parse_amount(cell, separator)
    except AmbiguousAmount as exc:
        raise _Issue(f"{field} ambíguo: {cell}. Confirme o separador decimal.") from exc
    except AmountTooLarge as exc:
        raise _Issue(OUT_OF_RANGE) from exc
    except AmountError as exc:
        raise _Issue(f"{field} inválido: {cell}.") from exc
