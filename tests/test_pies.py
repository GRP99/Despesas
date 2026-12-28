from __future__ import annotations

from datetime import date

from despesas.domain.layout import CategoryLayout, GroupLayout, YearLayout
from despesas.domain.movement_types import LedgerEntry, MovementType
from despesas.domain.pies import (
    LeftOut,
    category_pie,
    default_month,
    format_permille,
    group_pie,
)
from despesas.domain.reports import CategoryReport, build_category_report

LAYOUT = YearLayout(
    2026,
    (
        GroupLayout(
            10,
            "Casa",
            "expenses",
            1,
            (
                CategoryLayout(1, "Renda", 1, True),
                CategoryLayout(2, "Luz", 2, True),
                CategoryLayout(3, "Água", 3, True),
            ),
        ),
        GroupLayout(11, "Lazer", "expenses", 2, (CategoryLayout(4, "Cinema", 1, True),)),
        GroupLayout(12, "Saúde", "expenses", 3, (CategoryLayout(7, "Consultas", 1, True),)),
        GroupLayout(20, "Receitas", "income", 4, (CategoryLayout(5, "Salário", 1, True),)),
        GroupLayout(21, "Outros", "income", 5, (CategoryLayout(8, "Diversos", 1, True),)),
    ),
)


def e(month: int, kind: str, cents: int, category_id: int | None = None) -> LedgerEntry:
    return LedgerEntry(date(2026, month, 5), MovementType(kind), cents, category_id)


def report_of(*entries: LedgerEntry) -> CategoryReport:
    return build_category_report(2026, LAYOUT, entries)


def test_group_pie_drops_zero_groups_and_orders_largest_first():
    report = report_of(e(6, "dbc", -10000, 4), e(6, "dbc", -30000, 1), e(6, "dbc", -5000, 2))
    pie = group_pie(report, "expenses", 6)
    assert [s.label for s in pie.slices] == ["Casa", "Lazer"]
    assert [s.cents for s in pie.slices] == [35000, 10000]
    assert [s.permille for s in pie.slices] == [778, 222]
    assert pie.total == 45000 and pie.left_out == ()


def test_groups_follow_the_sign_of_their_net_not_their_stored_section():
    # Lazer is stored as expenses but nets positive. Outros is stored as income but nets negative.
    report = report_of(
        e(10, "rbc", 217600, 4), e(10, "dbc", -7046, 8), e(10, "dbc", -30000, 1)
    )
    assert [(s.label, s.cents) for s in group_pie(report, "expenses", 10).slices] == [
        ("Casa", 30000),
        ("Outros", 7046),
    ]
    assert [(s.label, s.cents) for s in group_pie(report, "income", 10).slices] == [
        ("Lazer", 217600)
    ]
    assert group_pie(report, "expenses", 10).left_out == ()
    assert category_pie(report.groups[-1], "expenses", 10).slices[0].label == "Diversos"


def test_category_pie_leaves_out_opposite_sign_categories():
    report = report_of(
        e(6, "dbc", -10000, 1), e(6, "dbc", -1000, 2), e(6, "rbc", 4000, 2), e(6, "dbc", -500, 3)
    )
    pie = category_pie(report.groups[0], "expenses", 6)
    assert [(s.label, s.cents) for s in pie.slices] == [("Renda", 10000), ("Água", 500)]
    assert pie.total == 10500 and pie.left_out == (LeftOut("Luz", 3000),)


def test_uncategorized_amount_follows_the_section():
    report = report_of(e(6, "dbc", -21200), e(6, "rbc", 900))
    assert group_pie(report, "expenses", 6).uncategorized == 21200
    assert group_pie(report, "income", 6).uncategorized == 900
    assert group_pie(report, "expenses", 7).uncategorized == 0


def test_month_without_values_gives_an_empty_pie():
    pie = group_pie(report_of(e(6, "dbc", -100, 1)), "expenses", 2)
    assert pie.slices == () and pie.total == 0


def test_default_month_is_the_latest_with_a_slice():
    report = report_of(e(3, "dbc", -100, 1), e(5, "dbc", -200, 4), e(2, "rbc", 900, 5))
    assert default_month(report, "expenses") == 5
    assert default_month(report, "income") == 2
    assert default_month(report_of(), "expenses") == 1


def test_format_permille_uses_comma_and_one_decimal():
    assert [format_permille(v) for v in (496, 1000, 5)] == ["49,6 %", "100,0 %", "0,5 %"]
