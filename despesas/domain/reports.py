"""Pure builders for the annual, general and category reports."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from despesas.domain.layout import CategoryLayout, Section, YearLayout
from despesas.domain.movement_types import (
    INCOME_TYPES,
    INVESTMENT_TYPES,
    PRODUCTS,
    Account,
    LedgerEntry,
)
from despesas.domain.timeline import MonthFigures, Timeline

Row = tuple[int, ...]

_ZERO_ROW: Row = (0,) * 12


@dataclass(frozen=True)
class AnnualReport:
    year: int
    opening: Mapping[Account, int]
    months: tuple[MonthFigures, ...]
    total: MonthFigures


def build_annual_report(timeline: Timeline, year: int) -> AnnualReport:
    months = tuple(timeline.month(year, month) for month in range(1, 13))
    total = MonthFigures(
        income_bank=sum(m.income_bank for m in months),
        income_cr=sum(m.income_cr for m in months),
        expense_bank=sum(m.expense_bank for m in months),
        expense_cr=sum(m.expense_cr for m in months),
        invested=sum(m.invested for m in months),
        closing=months[-1].closing,
    )
    return AnnualReport(year, timeline.opening(year), months, total)


@dataclass(frozen=True)
class GeneralColumn:
    year: int
    income: int
    expenses: int
    invested: int
    profit: int
    products: Mapping[Account, int]


@dataclass(frozen=True)
class GeneralReport:
    columns: tuple[GeneralColumn, ...]


def _general_column(timeline: Timeline, year: int) -> GeneralColumn:
    total = build_annual_report(timeline, year).total
    opening = timeline.opening(year)
    products = MappingProxyType({product: total.closing[product] for product in PRODUCTS})
    invested = sum(products.values()) - sum(opening[product] for product in PRODUCTS)
    return GeneralColumn(year, total.income, total.expenses, invested, total.profit, products)


def build_general_report(timeline: Timeline, years: Sequence[int]) -> GeneralReport:
    return GeneralReport(
        tuple(_general_column(timeline, year) for year in sorted(years, reverse=True))
    )


@dataclass(frozen=True)
class CategoryRow:
    category_id: int
    name: str
    active: bool
    months: Row
    total: int


@dataclass(frozen=True)
class GroupBlock:
    group_id: int
    label: str
    section: Section
    rows: tuple[CategoryRow, ...]
    months: Row
    total: int


@dataclass(frozen=True)
class CategoryReport:
    year: int
    groups: tuple[GroupBlock, ...]
    uncategorized_expenses: Row
    uncategorized_income: Row
    investments: tuple[CategoryRow, ...]
    expenses: Row
    income: Row
    profit: Row
    categorized_expenses: Row
    categorized_income: Row
    categorized_profit: Row


class _Buckets:
    def __init__(self) -> None:
        self._values: dict[object, list[int]] = defaultdict(lambda: [0] * 12)

    def add(self, key: object, month: int, cents: int) -> None:
        self._values[key][month - 1] += cents

    def has(self, key: object) -> bool:
        return key in self._values

    def row(self, key: object) -> Row:
        return tuple(self._values[key]) if key in self._values else _ZERO_ROW


def _add_rows(*rows: Row) -> Row:
    return tuple(sum(values) for values in zip(*rows, strict=True)) if rows else _ZERO_ROW


def _category_row(category: CategoryLayout, months: Row) -> CategoryRow:
    return CategoryRow(category.category_id, category.name, category.active, months, sum(months))


def build_category_report(
    year: int, layout: YearLayout, entries: Iterable[LedgerEntry]
) -> CategoryReport:
    known = {c.category_id for g in layout.groups for c in g.categories}
    categorized = _Buckets()
    invested = _Buckets()
    by_type = _Buckets()
    uncategorized = _Buckets()
    for entry in entries:
        if entry.date.year != year:
            continue
        month = entry.date.month
        is_known = entry.category_id in known
        if entry.type in INVESTMENT_TYPES:
            if is_known:
                invested.add(entry.category_id, month, entry.cents)
            continue
        section = "income" if entry.type in INCOME_TYPES else "expenses"
        by_type.add(section, month, entry.cents)
        if is_known:
            categorized.add(entry.category_id, month, entry.cents)
        else:
            uncategorized.add(section, month, entry.cents)

    groups = []
    investments = []
    for group in layout.groups:
        rows = tuple(_category_row(c, categorized.row(c.category_id)) for c in group.categories)
        months = _add_rows(*(row.months for row in rows))
        groups.append(
            GroupBlock(group.group_id, group.label, group.section, rows, months, sum(months))
        )
        investments.extend(
            _category_row(c, invested.row(c.category_id))
            for c in group.categories
            if invested.has(c.category_id)
        )

    def sign_total(sign: int) -> Row:
        """A group counts as expenses or income by the sign of its monthly net, not its section."""
        return tuple(
            sum(g.months[m] for g in groups if g.months[m] * sign > 0) for m in range(12)
        )

    expenses, income = by_type.row("expenses"), by_type.row("income")
    categorized_expenses = sign_total(-1)
    categorized_income = sign_total(1)
    return CategoryReport(
        year=year,
        groups=tuple(groups),
        uncategorized_expenses=uncategorized.row("expenses"),
        uncategorized_income=uncategorized.row("income"),
        investments=tuple(investments),
        expenses=expenses,
        income=income,
        profit=_add_rows(expenses, income),
        categorized_expenses=categorized_expenses,
        categorized_income=categorized_income,
        categorized_profit=_add_rows(categorized_expenses, categorized_income),
    )
