from datetime import date

from despesas.domain.layout import CategoryLayout, GroupLayout, YearLayout
from despesas.domain.movement_types import PRODUCTS, Account, Adjustment, LedgerEntry, MovementType
from despesas.domain.reports import (
    build_annual_report,
    build_category_report,
    build_general_report,
)
from despesas.domain.timeline import build_timeline


def e(d, t, c, cat=None):
    return LedgerEntry(date.fromisoformat(d), MovementType(t), c, cat)


def layout_with(casa: int | None = None, salario: int | None = None) -> YearLayout:
    casa_categories = () if casa is None else (CategoryLayout(casa, "Renda", 1, True),)
    salario_categories = () if salario is None else (CategoryLayout(salario, "Salário", 1, True),)
    return YearLayout(
        2026,
        (
            GroupLayout(10, "Casa", "expenses", 1, casa_categories),
            GroupLayout(20, "Receitas", "income", 2, salario_categories),
        ),
    )


def test_annual_closing_column_is_december_not_a_sum():
    tl = build_timeline(
        [e(f"2026-{m:02d}-05", "rbc", 1000) for m in range(1, 13)],
        [Adjustment(date(2025, 12, 31), Account.BANK, 500)],
    )
    r = build_annual_report(tl, 2026)
    assert len(r.months) == 12 and r.opening[Account.BANK] == 500
    assert r.total.income_bank == 12000 and r.total.closing[Account.BANK] == 12500


def test_annual_total_sums_every_flow():
    tl = build_timeline(
        [
            e("2026-01-05", "rcr", 300),
            e("2026-02-05", "dbc", -100),
            e("2026-07-05", "dcr", -40),
            e("2026-11-05", "fe", -200),
        ],
        [],
    )
    r = build_annual_report(tl, 2026)
    assert (r.total.income_cr, r.total.expense_bank, r.total.expense_cr) == (300, -100, -40)
    assert (r.total.invested, r.total.profit) == (200, 160)
    assert r.months[6].expense_cr == -40 and r.year == 2026


def test_general_report_has_eight_indicators_newest_first():
    tl = build_timeline(
        [e("2024-03-01", "rbc", 100), e("2025-03-01", "dbc", -50), e("2026-03-01", "crt", -20)],
        [],
    )
    r = build_general_report(tl, [2024, 2026, 2025])
    assert [c.year for c in r.columns] == [2026, 2025, 2024]
    assert set(r.columns[0].products) == set(PRODUCTS)
    newest = r.columns[0]
    assert (newest.income, newest.expenses, newest.invested, newest.profit) == (0, 0, 20, 0)
    assert r.columns[2].income == 100 and r.columns[1].expenses == -50
    assert r.columns[1].profit == -50 and newest.products[Account.CRT] == 20


def test_general_invested_is_change_in_product_balances():
    tl = build_timeline(
        [e("2025-03-01", "fe", -30000), e("2026-03-01", "dp", 20000)],
        [Adjustment(date(2026, 2, 15), Account.DP, 3000)],
    )
    cols = {c.year: c for c in build_general_report(tl, [2025, 2026]).columns}
    assert cols[2025].invested == 30000
    assert cols[2026].invested == -17000
    assert sum(cols[2026].products.values()) == 30000 - 17000


def test_first_year_general_invested_starts_from_opening_balances():
    tl = build_timeline(
        [e("2022-05-01", "dp", -1000)], [Adjustment(date(2021, 12, 31), Account.DP, 100000)]
    )
    assert build_general_report(tl, [2022]).columns[0].invested == 1000


def test_category_row_nets_expense_and_reimbursement():
    r = build_category_report(
        2026,
        layout_with(casa=1),
        [e("2026-03-01", "dbc", -10000, 1), e("2026-03-09", "rbc", 2000, 1)],
    )
    assert r.groups[0].rows[0].total == -8000 and r.groups[0].total == -8000
    assert (sum(r.expenses), sum(r.income), sum(r.profit)) == (-10000, 2000, -8000)


def test_categorized_investment_is_shown_apart_and_not_in_totals():
    r = build_category_report(2026, layout_with(casa=1), [e("2026-03-01", "fe", -30000, 1)])
    assert r.investments[0].total == -30000 and sum(r.profit) == 0 and r.groups[0].total == 0
    assert r.investments[0].category_id == 1 and r.investments[0].months[2] == -30000


def test_uncategorized_money_stays_visible_and_empty_categories_remain():
    r = build_category_report(
        2026, layout_with(casa=1), [e("2026-01-01", "dbc", -500), e("2026-01-02", "rbc", 900)]
    )
    assert r.uncategorized_expenses[0] == -500 and r.uncategorized_income[0] == 900
    assert r.groups[0].rows[0].total == 0


def test_other_years_are_ignored():
    r = build_category_report(
        2026,
        layout_with(casa=1),
        [
            e("2025-12-31", "dbc", -700, 1),
            e("2027-01-01", "rbc", 400),
            e("2025-06-01", "pi", -100, 1),
        ],
    )
    assert r.groups[0].rows[0].total == 0 and r.investments == ()
    assert set(r.uncategorized_expenses) == {0} and set(r.uncategorized_income) == {0}
    assert set(r.expenses) == {0} and set(r.income) == {0} and set(r.profit) == {0}


def test_categorized_totals_bridge_to_financial_totals():
    r = build_category_report(
        2026,
        layout_with(casa=1, salario=2),
        [
            e("2026-03-01", "dbc", -10000, 1),
            e("2026-03-09", "rbc", 2000, 1),
            e("2026-03-10", "rbc", 30000, 2),
            e("2026-03-11", "dbc", -500),
            e("2026-03-12", "rbc", 900),
        ],
    )
    assert (sum(r.categorized_expenses), sum(r.categorized_income), sum(r.categorized_profit)) == (
        -8000,
        30000,
        22000,
    )
    assert (sum(r.expenses), sum(r.income), sum(r.profit)) == (-10500, 32900, 22400)
    assert (
        r.profit[2]
        == r.categorized_profit[2] + r.uncategorized_expenses[2] + r.uncategorized_income[2]
    )


def test_categorized_totals_follow_the_sign_of_each_group_month():
    swapped = YearLayout(
        2026,
        (
            GroupLayout(10, "Casa", "income", 1, (CategoryLayout(1, "Renda", 1, True),)),
            GroupLayout(20, "Receitas", "expenses", 2, (CategoryLayout(2, "Salário", 1, True),)),
        ),
    )
    r = build_category_report(
        2026,
        swapped,
        [
            e("2026-03-01", "dbc", -10000, 1),
            e("2026-03-10", "rbc", 30000, 2),
            e("2026-04-01", "rbc", 5000, 1),
        ],
    )
    assert (r.categorized_expenses[2], r.categorized_income[2]) == (-10000, 30000)
    assert (r.categorized_expenses[3], r.categorized_income[3]) == (0, 5000)
    assert r.categorized_profit[2] == 20000 and sum(r.categorized_profit) == 25000


def test_categorized_investment_stays_out_of_categorized_totals():
    r = build_category_report(
        2026, layout_with(casa=1, salario=2), [e("2026-03-01", "pi", -30000, 1)]
    )
    assert sum(r.categorized_expenses) == 0 and sum(r.categorized_profit) == 0


def test_archived_category_keeps_its_row():
    layout = YearLayout(
        2026,
        (GroupLayout(10, "Casa", "expenses", 1, (CategoryLayout(5, "Antiga", 2, False),)),),
    )
    r = build_category_report(2026, layout, [e("2026-04-01", "dcr", -250, 5)])
    row = r.groups[0].rows[0]
    assert (row.category_id, row.name, row.active, row.total) == (5, "Antiga", False, -250)
    assert row.months[3] == -250 and len(row.months) == 12
