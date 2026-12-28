"""Pure pie slices for the Categorias chart."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from despesas.domain.layout import Section
from despesas.domain.reports import CategoryReport, GroupBlock


@dataclass(frozen=True)
class Slice:
    key: int
    label: str
    cents: int
    permille: int


@dataclass(frozen=True)
class LeftOut:
    label: str
    cents: int


@dataclass(frozen=True)
class Pie:
    slices: tuple[Slice, ...]
    total: int
    left_out: tuple[LeftOut, ...]
    uncategorized: int = 0


def _toward(section: Section, cents: int) -> int:
    """Spending reads positive in the expenses pie, income reads positive in the income pie."""
    return -cents if section == "expenses" else cents


def _build(
    items: Iterable[tuple[int, str, int]],
    section: Section,
    uncategorized: int = 0,
    *,
    name_opposite: bool = True,
) -> Pie:
    counted: list[tuple[int, str, int]] = []
    left_out: list[LeftOut] = []
    for key, label, cents in items:
        value = _toward(section, cents)
        if value > 0:
            counted.append((key, label, value))
        elif value < 0 and name_opposite:
            left_out.append(LeftOut(label, cents))
    counted.sort(key=lambda item: -item[2])
    total = sum(value for _, _, value in counted)
    slices = tuple(
        Slice(key, label, value, (value * 2000 + total) // (2 * total))
        for key, label, value in counted
    )
    return Pie(slices, total, tuple(left_out), uncategorized)


def group_pie(report: CategoryReport, section: Section, month: int) -> Pie:
    """Groups split by the sign of their net amount, whatever section they are stored in.

    A group with the opposite sign shows in the other pie, so nothing is named as left out.
    """
    items = ((group.group_id, group.label, group.months[month - 1]) for group in report.groups)
    row = report.uncategorized_expenses if section == "expenses" else report.uncategorized_income
    return _build(items, section, _toward(section, row[month - 1]), name_opposite=False)


def category_pie(group: GroupBlock, section: Section, month: int) -> Pie:
    items = ((row.category_id, row.name, row.months[month - 1]) for row in group.rows)
    return _build(items, section)


def default_month(report: CategoryReport, section: Section) -> int:
    for month in range(12, 0, -1):
        if group_pie(report, section, month).slices:
            return month
    return 1


def format_permille(permille: int) -> str:
    return f"{permille // 10},{permille % 10} %"
