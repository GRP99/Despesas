"""Compares the app's reports with the workbook's cached report values.

Read-only on both sides: the workbook is loaded from bytes and never saved, and the database is
copied into a temporary directory before any report runs.
"""

from __future__ import annotations

import argparse
import io
import sqlite3
import sys
import tempfile
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import TextIO

import openpyxl

from despesas.domain.money import format_eur, format_pt_date
from despesas.domain.movement_types import PRODUCTS, Account
from despesas.domain.names import name_key
from despesas.domain.reports import (
    AnnualReport,
    CategoryReport,
    CategoryRow,
    GeneralColumn,
    GroupBlock,
)
from despesas.domain.timeline import MonthFigures
from despesas.migration.plan import AcceptedDifference
from despesas.migration.report_sheets import (
    Area,
    ExpectedValues,
    SheetsSeen,
    ValueKey,
    parse_report_sheets,
)
from despesas.migration.workbook_reader import (
    ADVICE,
    WorkbookError,
    movement_years,
    read_workbook_bytes,
)
from despesas.services.container import Services, build_services
from despesas.storage.adjustments import AdjustmentRepository
from despesas.storage.batches import BatchRepository
from despesas.storage.database import Database, SchemaTooNewError

DB_NAME = "despesas.db"
TEMPLATE_NOTE = "Ano modelo: o Excel não leva saldos."
BLANK_FIRST_YEAR_NOTE = "Excel em branco no primeiro ano."
INVESTMENTS_NOTE = "O Excel soma investimentos categorizados."
AMBIGUOUS_GROUP_NOTE = (
    "Há um grupo com este nome em despesas e em receitas. Foi comparado o de despesas."
)
LAYOUT_PREFIX = "layout:"

AreaKey = tuple[Area, int | None]  # (area, year). Geral is one area: ("general", None).
_AREA_ORDER = {"annual": 0, "general": 1, "categories": 2}


class Status(StrEnum):
    MATCH = "match"
    DIFFERENCE = "difference"
    DIVERGENCE = "divergence"
    ACCEPTED = "accepted"


@dataclass(frozen=True)
class Check:
    key: ValueKey
    expected: int | None  # None = blank cell
    actual: int | None  # None = the app has no such value
    status: Status
    note_pt: str | None = None


@dataclass(frozen=True)
class ValidationReport:
    checks: tuple[Check, ...]
    resolutions: tuple[str, ...] = ()
    coverage: tuple[tuple[AreaKey, int], ...] = ()  # parsed expected cells per area
    missing: tuple[AreaKey, ...] = ()  # required areas without any parsed cell

    def _with(self, status: Status) -> tuple[Check, ...]:
        return tuple(check for check in self.checks if check.status is status)

    @property
    def matches(self) -> tuple[Check, ...]:
        return self._with(Status.MATCH)

    @property
    def divergences(self) -> tuple[Check, ...]:
        return self._with(Status.DIVERGENCE)

    @property
    def accepted(self) -> tuple[Check, ...]:
        return self._with(Status.ACCEPTED)

    @property
    def differences(self) -> tuple[Check, ...]:
        return self._with(Status.DIFFERENCE)

    @property
    def ok(self) -> bool:
        return not self.differences and not self.missing


class UsageError(Exception):
    """The command cannot run. The message is Portuguese and shown to the user."""


_ANNUAL_FLOWS: Mapping[str, Callable[[MonthFigures], int]] = {
    "income_bank": lambda m: m.income_bank,
    "income_cr": lambda m: m.income_cr,
    "income": lambda m: m.income,
    "expense_bank": lambda m: m.expense_bank,
    "expense_cr": lambda m: m.expense_cr,
    "expenses": lambda m: m.expenses,
    "invested": lambda m: m.invested_bank_flow,
    "profit": lambda m: m.profit,
}
_ANNUAL_BALANCES: Mapping[str, Callable[[MonthFigures], int]] = {
    "accumulated_bank": lambda m: m.closing[Account.BANK],
    "accumulated_cr": lambda m: m.closing[Account.CR],
    "accumulated": lambda m: m.available,
    "wealth": lambda m: m.wealth,
}
_PRODUCT_ROWS: Mapping[str, Account] = {product.value: product for product in PRODUCTS}
_GENERAL_FLOWS: Mapping[str, Callable[[GeneralColumn], int]] = {
    "income": lambda c: c.income,
    "expenses": lambda c: c.expenses,
    "invested": lambda c: c.invested,
    "profit": lambda c: c.profit,
}
# Accepted balance increments that make up each balance row.
_BALANCE_PARTS: Mapping[str, tuple[str, ...]] = {
    "accumulated_bank": ("accumulated_bank",),
    "accumulated_cr": ("accumulated_cr",),
    "accumulated": ("accumulated_bank", "accumulated_cr"),
    "wealth": ("accumulated_bank", "accumulated_cr", *_PRODUCT_ROWS),
    **{row: (row,) for row in _PRODUCT_ROWS},
}
# Accepted rows whose offsets add up in each flow row. Review records the component rows.
_FLOW_PARTS: Mapping[str, tuple[str, ...]] = {
    "income": ("income", "income_bank", "income_cr"),
    "expenses": ("expenses", "expense_bank", "expense_cr"),
    "profit": (
        "profit", "income", "income_bank", "income_cr", "expenses", "expense_bank", "expense_cr",
    ),
}  # fmt: skip
_TEMPLATE_ROWS = ("income", "expenses")

_MONTHS_PT = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)  # fmt: skip
_ACCOUNT_PT: Mapping[Account, str] = {
    Account.BANK: "Banco",
    Account.CR: "Cr/Car",
    Account.FE: "Fundo de emergência",
    Account.DP: "Depósitos a prazo",
    Account.CRT: "Certificados",
    Account.PI: "Plano de investimento",
}
_ROWS_PT: Mapping[str, str] = {
    "income_bank": "Rendimentos Bc",
    "income_cr": "Rendimentos Cr",
    "income": "Rendimentos TT",
    "expense_bank": "Despesas Bc",
    "expense_cr": "Despesas Cr",
    "expenses": "Despesas TT",
    "invested": "Investido",
    "profit": "Lucro",
    "accumulated_bank": "Acumulado Bc",
    "accumulated_cr": "Acumulado Cr",
    "accumulated": "Acumulado TT",
    "wealth": "Património TT",
    **{row: _ACCOUNT_PT[account] for row, account in _PRODUCT_ROWS.items()},
}
_GENERAL_ROWS_PT: Mapping[str, str] = {
    **_ROWS_PT,
    "income": "Rendimentos",
    "expenses": "Despesas",
}
_CATEGORY_SUMMARIES_PT = {
    "total_expenses": "Total Despesas",
    "total_income": "Total Receitas",
    "profit": "Lucro",
}


def _load_values(path: Path) -> openpyxl.Workbook:
    """The workbook with cached values. The file is read once and never saved."""
    data = read_workbook_bytes(path)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return openpyxl.load_workbook(
                io.BytesIO(data), data_only=True, keep_vba=False, read_only=False
            )
    except Exception as exc:  # any parser failure means an unreadable file
        raise WorkbookError(
            f"{path.name} não é um livro Excel válido ou está danificado. {ADVICE}"
        ) from exc


def read_expected(path: Path) -> ExpectedValues:
    """The cached report values of the workbook. The file is read once and never saved."""
    return parse_report_sheets(_load_values(path))


def required_areas(sheets: SheetsSeen, years_with_movements: Sequence[int]) -> tuple[AreaKey, ...]:
    """Areas that must have values: the annual sheet of every year with movements, Geral when
    the sheet exists, and every Categorias sheet."""
    areas: list[AreaKey] = [("annual", year) for year in sorted(set(years_with_movements))]
    if sheets.general:
        areas.append(("general", None))
    areas += [("categories", year) for year in sorted(set(sheets.categories))]
    return tuple(areas)


def _area_of(key: ValueKey) -> AreaKey:
    return (key.area, None if key.area == "general" else key.year)


def _area_sort(area: AreaKey) -> tuple[int, int]:
    return _AREA_ORDER[area[0]], area[1] or 0


def describe_area(area: AreaKey) -> str:
    kind, year = area
    if kind == "annual":
        return f"Folha {year} (resumo anual)"
    if kind == "general":
        return "Folha Geral"
    return f"Folha {year}_Categorias"


def accepted_differences(db: Database) -> tuple[AcceptedDifference, ...]:
    """Every difference accepted during migration review, from the batch results."""
    return tuple(
        difference
        for _, result in BatchRepository(db).migration_results()
        for difference in _accepted_of(result)
    )


def describe_resolutions(db: Database) -> tuple[str, ...]:
    """Portuguese lines for the migration decisions that change or explain report values."""
    results = BatchRepository(db).migration_results()
    batch_ids = {batch_id for batch_id, _ in results}
    lines = [
        f"Correção de saldo {_ACCOUNT_PT[item.account]} em {format_pt_date(item.date)}:"
        f" {format_eur(item.cents)}. Motivo: {item.reason}"
        for item in AdjustmentRepository(db).list()
        if item.kind == "correction" and item.batch_id in batch_ids
    ]
    for _, result in results:
        lines += [
            f"Diferença aceite em {describe_key(difference.key)}:"
            f" {format_eur(difference.cents)} (Excel menos app). Motivo: {difference.reason}"
            for difference in _accepted_of(result)
        ]
        lines += [
            f"Linha excluída: {item['sheet']}, linha {item['row']}. Motivo: {item['reason']}"
            for item in result.get("excluded", ())
        ]
        acknowledged = [
            item for item in result.get("resolutions", ()) if item.get("choice") == "acknowledge"
        ]
        lines += [
            f"Ajuste manual verificado sem correção: {item['issue_key'].removeprefix('adjust:')}."
            f" Motivo: {item['reason']}"
            for item in acknowledged
            if not item["issue_key"].startswith(LAYOUT_PREFIX)
        ]
        lines += [
            f"Folha {item['issue_key'].removeprefix(LAYOUT_PREFIX)} sem formato reconhecido,"
            f" registada como verificada. Motivo: {item['reason']}"
            for item in acknowledged
            if item["issue_key"].startswith(LAYOUT_PREFIX)
        ]
    return tuple(lines)


def _accepted_of(result: Mapping) -> list[AcceptedDifference]:
    return [
        AcceptedDifference(
            ValueKey(item["area"], item["year"], item["row"], item.get("month")),
            item["cents"],
            item["reason"],
        )
        for item in result.get("accepted", ())
    ]


def describe_key(key: ValueKey) -> str:
    if key.area == "annual":
        month = "Total" if key.month is None else _MONTHS_PT[key.month - 1]
        return f"{key.year}, {_ROWS_PT.get(key.row, key.row)}, {month}"
    if key.area == "general":
        return f"Geral {key.year}, {_GENERAL_ROWS_PT.get(key.row, key.row)}"
    kind, _, name = key.row.partition(":")
    if kind == "category":
        row = f"Categoria {name}"
    elif kind == "group":
        row = f"Grupo {name}"
    else:
        row = _CATEGORY_SUMMARIES_PT.get(key.row, key.row)
    return f"{key.year}_Categorias, {row}"


@dataclass
class _Actuals:
    """The app's report values, built once per year."""

    services: Services
    _annual: dict[int, AnnualReport] = field(default_factory=dict)
    _categories: dict[int, CategoryReport] = field(default_factory=dict)
    _general: dict[int, GeneralColumn] | None = None

    def annual(self, year: int) -> AnnualReport:
        if year not in self._annual:
            self._annual[year] = self.services.reports.annual(year)
        return self._annual[year]

    def categories(self, year: int) -> CategoryReport:
        if year not in self._categories:
            self._categories[year] = self.services.reports.categories(year)
        return self._categories[year]

    @property
    def general(self) -> dict[int, GeneralColumn]:
        if self._general is None:
            self._general = {c.year: c for c in self.services.reports.general().columns}
        return self._general

    @property
    def oldest_general_year(self) -> int | None:
        return min(self.general, default=None)


class _Skip:
    """The cell is not compared."""


_SKIP = _Skip()


@dataclass(frozen=True)
class _Actual:
    value: int | None
    investments: int = 0  # signed categorized investments in the same scope
    note_pt: str | None = None


def _annual_actual(key: ValueKey, expected: int | None, app: _Actuals) -> _Actual | _Skip:
    report = app.annual(key.year)
    figures = report.total if key.month is None else report.months[key.month - 1]
    if key.row in _ANNUAL_FLOWS:
        return _Actual(_ANNUAL_FLOWS[key.row](figures))
    if key.row in _ANNUAL_BALANCES:
        if key.month is None or expected is None:
            return _SKIP
        return _Actual(_ANNUAL_BALANCES[key.row](figures))
    if key.row in _PRODUCT_ROWS and key.month is None:
        return _Actual(report.total.closing[_PRODUCT_ROWS[key.row]])
    return _SKIP


def _general_actual(key: ValueKey, app: _Actuals) -> _Actual | _Skip:
    column = app.general.get(key.year)
    if key.row in _GENERAL_FLOWS:
        return _Actual(None if column is None else _GENERAL_FLOWS[key.row](column))
    if key.row in _PRODUCT_ROWS:
        return _Actual(None if column is None else column.products[_PRODUCT_ROWS[key.row]])
    return _SKIP


def _invested(report: CategoryReport, rows: Sequence[CategoryRow]) -> int:
    ids = {row.category_id for row in rows}
    return sum(row.total for row in report.investments if row.category_id in ids)


def _rows(groups: Sequence[GroupBlock]) -> list[CategoryRow]:
    return [row for group in groups for row in group.rows]


def _categories_actual(key: ValueKey, app: _Actuals) -> _Actual | _Skip:
    report = app.categories(key.year)
    kind, _, name = key.row.partition(":")
    if kind == "category":
        found = next((r for r in _rows(report.groups) if name_key(r.name) == name), None)
        return _Actual(None) if found is None else _Actual(found.total, _invested(report, [found]))
    if kind == "group":
        return _group_actual(report, name)
    sections = {
        "total_expenses": ("expenses", report.categorized_expenses),
        "total_income": ("income", report.categorized_income),
        "profit": (None, report.categorized_profit),
    }
    if key.row not in sections:
        return _SKIP
    section, months = sections[key.row]
    groups = [g for g in report.groups if section is None or g.section == section]
    return _Actual(sum(months), _invested(report, _rows(groups)))


def _group_actual(report: CategoryReport, name: str) -> _Actual:
    found = [g for g in report.groups if name_key(g.label) == name]
    if not found:
        return _Actual(None)
    expenses = [g for g in found if g.section == "expenses"]
    group = (expenses or found)[0]
    ambiguous = bool(expenses) and len(expenses) < len(found)
    return _Actual(
        group.total,
        _invested(report, group.rows),
        AMBIGUOUS_GROUP_NOTE if ambiguous else None,
    )


def _template_year(key: ValueKey, expected: ExpectedValues, app: _Actuals) -> bool:
    """The workbook's income and expenses are zero or blank for the year, and so are the app's."""
    workbook_flows = [
        cents
        for other, cents in expected.values.items()
        if (other.area, other.year) == (key.area, key.year) and other.row in _TEMPLATE_ROWS
    ]
    if any(workbook_flows):
        return False
    if key.area == "annual":
        total = app.annual(key.year).total
        return total.income == 0 and total.expenses == 0
    column = app.general.get(key.year)
    return column is not None and column.income == 0 and column.expenses == 0


def _accepted_offset(
    key: ValueKey, accepted: Sequence[AcceptedDifference]
) -> tuple[int, list[str]]:
    """The accepted amount expected minus actual should show at this cell, and its reasons."""
    if key.area == "general" and key.row == "invested":
        # Geral Investido is the change in products during the year.
        found = [
            item
            for item in accepted
            if item.key == key or (item.key.row in _PRODUCT_ROWS and item.key.year == key.year)
        ]
    elif key.row in _BALANCE_PARTS:
        parts = _BALANCE_PARTS[key.row]
        until = (key.year, key.month or 12)
        found = [
            item
            for item in accepted
            if item.key.row in parts and (item.key.year, item.key.month or 12) <= until
        ]
    else:
        rows = _FLOW_PARTS.get(key.row, (key.row,))
        found = [
            item
            for item in accepted
            if item.key == key
            or (
                (item.key.area, item.key.year) == ("annual", key.year)
                and item.key.row in rows
                and key.month in (None, item.key.month)
            )
        ]
    reasons = list(dict.fromkeys(item.reason for item in found))
    return sum(item.cents for item in found), reasons


def _join(*notes: str | None) -> str | None:
    text = " ".join(note for note in notes if note)
    return text or None


def _check(
    key: ValueKey,
    expected_cents: int | None,
    expected: ExpectedValues,
    app: _Actuals,
    accepted: Sequence[AcceptedDifference],
) -> Check | None:
    if key.area == "annual":
        actual = _annual_actual(key, expected_cents, app)
    elif key.area == "general":
        actual = _general_actual(key, app)
    else:
        actual = _categories_actual(key, app)
    if isinstance(actual, _Skip):
        return None
    value = actual.value

    def check(status: Status, note: str | None = None) -> Check:
        return Check(key, expected_cents, value, status, _join(note, actual.note_pt))

    if value is None:
        return check(Status.DIFFERENCE)
    blank_first_year = (
        key.area == "general"
        and key.row == "invested"
        and expected_cents is None
        and key.year == app.oldest_general_year
    )
    if blank_first_year:
        return check(Status.MATCH if value == 0 else Status.DIVERGENCE, BLANK_FIRST_YEAR_NOTE)
    gap = (expected_cents or 0) - value
    if gap == 0:
        return check(Status.MATCH)
    if key.area in ("annual", "general") and _template_year(key, expected, app):
        return check(Status.DIVERGENCE, TEMPLATE_NOTE)
    if key.area == "categories" and actual.investments and gap == actual.investments:
        return check(Status.DIVERGENCE, INVESTMENTS_NOTE)
    offset, reasons = _accepted_offset(key, accepted)
    if offset and gap == offset:
        return check(Status.ACCEPTED, "; ".join(reasons))
    return check(Status.DIFFERENCE)


def compare(
    expected: ExpectedValues,
    services: Services,
    accepted: Sequence[AcceptedDifference] = (),
    *,
    required: Sequence[AreaKey] = (),
) -> ValidationReport:
    """One check per expected cell. Cells the rules skip, such as blank balances, are left out.

    Each area in `required` must have at least one parsed expected cell, else it is `missing`.
    """
    app = _Actuals(services)
    checks = (_check(key, cents, expected, app, accepted) for key, cents in expected.values.items())
    counts: dict[AreaKey, int] = dict.fromkeys(required, 0)
    for key in expected.values:
        area = _area_of(key)
        counts[area] = counts.get(area, 0) + 1
    return ValidationReport(
        tuple(check for check in checks if check is not None),
        coverage=tuple(sorted(counts.items(), key=lambda item: _area_sort(item[0]))),
        missing=tuple(area for area in required if not counts[area]),
    )


def _amount(cents: int | None, blank: str) -> str:
    return blank if cents is None else format_eur(cents)


def _describe_check(check: Check) -> str:
    difference = (
        "sem valor" if check.actual is None else format_eur(check.actual - (check.expected or 0))
    )
    line = (
        f"- {describe_key(check.key)}: Excel {_amount(check.expected, 'em branco')},"
        f" app {_amount(check.actual, 'sem valor')}, diferença (app menos Excel) {difference}."
    )
    return f"{line} Nota: {check.note_pt}" if check.note_pt else line


def format_report(report: ValidationReport) -> str:
    lines = [
        "Validação do livro Excel",
        f"Valores iguais: {len(report.matches)}",
        f"Diferenças: {len(report.differences)}",
        f"Diferenças aceites na migração: {len(report.accepted)}",
        f"Divergências documentadas: {len(report.divergences)}",
    ]
    sections = (
        ("Diferenças", report.differences),
        ("Diferenças aceites na migração", report.accepted),
        ("Divergências documentadas", report.divergences),
    )
    if report.coverage:
        lines += ["", "Valores comparados por área"]
        lines += [f"- {describe_area(area)}: {count}" for area, count in report.coverage]
    if report.missing:
        lines += ["", "Áreas sem valores reconhecidos"]
        lines += [
            f"- {describe_area(area)}: confirme os cabeçalhos e os nomes das linhas da folha."
            for area in report.missing
        ]
    for title, checks in sections:
        if checks:
            lines += ["", title, *(_describe_check(check) for check in checks)]
    noted = [check for check in report.matches if check.note_pt]
    if noted:
        lines += ["", "Observações", *(f"- {describe_key(c.key)}: {c.note_pt}" for c in noted)]
    lines += ["", "Decisões aprovadas na migração"]
    lines += [f"- {line}" for line in report.resolutions] or ["- Nenhuma."]
    lines.append("")
    if report.ok:
        lines.append("Resultado: Sem diferenças.")
    else:
        parts = []
        if report.differences:
            parts.append(f"{len(report.differences)} diferenças por explicar")
        if report.missing:
            parts.append(f"{len(report.missing)} áreas sem valores reconhecidos")
        lines.append(f"Resultado: {'; '.join(parts)}.")
    return "\n".join(lines)


@contextmanager
def open_private_copy(data_dir: Path) -> Iterator[Database]:
    """A temporary copy of the database. The real file is opened read-only and never written."""
    source_path = Path(data_dir) / DB_NAME
    if not source_path.is_file():
        raise UsageError(f"Não existe base de dados em {source_path}.")
    with tempfile.TemporaryDirectory(prefix="despesas-validar-") as directory:
        copy_path = Path(directory) / DB_NAME
        try:
            source = sqlite3.connect(f"{source_path.resolve().as_uri()}?mode=ro", uri=True)
            try:
                target = sqlite3.connect(copy_path)
                try:
                    source.backup(target)
                finally:
                    target.close()
            finally:
                source.close()
            database = Database.open(copy_path)
        except (sqlite3.Error, SchemaTooNewError) as exc:
            raise UsageError(
                f"Não foi possível ler a base de dados em {source_path}: {exc}"
            ) from exc
        try:
            yield database
        finally:
            database.close()


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    out = sys.stdout if out is None else out
    parser = argparse.ArgumentParser(
        prog="python -m despesas.migration.validate",
        description="Compara os relatórios da aplicação com os valores do livro Excel."
        " Não altera o livro nem a base de dados.",
    )
    parser.add_argument("--workbook", type=Path, required=True, help="Caminho do livro Excel.")
    parser.add_argument(
        "--data-dir", type=Path, required=True, help="Pasta de dados com despesas.db."
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    try:
        workbook = _load_values(args.workbook)
        expected = parse_report_sheets(workbook)
        required = required_areas(expected.sheets, movement_years(workbook))
        with open_private_copy(args.data_dir) as db:
            report = compare(
                expected, build_services(db), accepted_differences(db), required=required
            )
            report = replace(report, resolutions=describe_resolutions(db))
    except (WorkbookError, UsageError) as exc:
        print(exc, file=out)
        return 2
    print(format_report(report), file=out)
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
