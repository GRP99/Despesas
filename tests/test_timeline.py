from datetime import date

from despesas.domain.movement_types import (
    PRODUCTS,
    Account,
    Adjustment,
    LedgerEntry,
    MovementType,
    effects,
)
from despesas.domain.timeline import build_timeline


def e(d, t, c, cat=None):
    return LedgerEntry(date.fromisoformat(d), MovementType(t), c, cat)


def test_negative_investment_moves_bank_money_to_product():
    m = build_timeline([e("2026-01-10", "fe", -50000)], []).month(2026, 1)
    assert (m.invested, m.income, m.expenses, m.profit) == (50000, 0, 0, 0)
    assert m.invested_bank_flow == -50000
    assert m.closing[Account.BANK] == -50000 and m.closing[Account.FE] == 50000


def test_positive_withdrawal_reverses_transfer():
    m = build_timeline([e("2026-01-10", "dp", 20000)], []).month(2026, 1)
    assert (m.invested, m.closing[Account.BANK], m.closing[Account.DP]) == (-20000, 20000, -20000)


def test_income_and_expense_types_are_not_sign_constrained():
    m = build_timeline([e("2026-01-02", "rbc", -500), e("2026-01-03", "dbc", 300)], []).month(
        2026, 1
    )
    assert (m.income_bank, m.expense_bank) == (-500, 300)


def test_balances_carry_across_empty_months_and_years():
    tl = build_timeline([e("2022-04-01", "dbc", -100), e("2024-02-01", "rbc", 50)], [])
    assert tl.month(2023, 6).closing[Account.BANK] == -100
    assert tl.opening(2024)[Account.BANK] == -100 and tl.month(2024, 2).closing[Account.BANK] == -50
    assert tl.month(2021, 5).closing[Account.BANK] == 0
    assert tl.month(2030, 1).closing[Account.BANK] == -50


def test_opening_adjustment_dated_previous_december_31():
    tl = build_timeline(
        [e("2022-04-01", "dbc", -100)], [Adjustment(date(2021, 12, 31), Account.BANK, 12345)]
    )
    assert tl.opening(2022)[Account.BANK] == 12345


def test_correction_changes_balance_not_flows():
    tl = build_timeline(
        [e("2023-01-05", "rbc", 1)], [Adjustment(date(2023, 2, 15), Account.DP, 3000)]
    )
    assert tl.month(2023, 2).invested == 0 and tl.month(2023, 2).closing[Account.DP] == 3000
    assert tl.month(2023, 1).closing[Account.DP] == 0


def test_wealth_is_available_plus_products():
    m = build_timeline(
        [e("2026-03-01", "rbc", 100), e("2026-03-02", "rcr", 40), e("2026-03-03", "fe", -30)], []
    ).month(2026, 3)
    assert (m.available, m.investments_total, m.wealth) == (110, 30, 140)


def test_empty_timeline_is_all_zero():
    tl = build_timeline([], [])
    assert tl.years == ()
    m = tl.month(2026, 6)
    assert (m.income, m.expenses, m.invested, m.wealth) == (0, 0, 0, 0)
    assert set(m.closing) == set(Account) and set(m.closing.values()) == {0}
    assert set(tl.opening(2026).values()) == {0}


def test_monthly_flows_aggregate_by_type():
    tl = build_timeline(
        [
            e("2025-05-01", "rbc", 1000),
            e("2025-05-02", "rcr", 200),
            e("2025-05-03", "dbc", -300),
            e("2025-05-04", "dcr", -50),
            e("2025-05-05", "crt", -100),
            e("2025-05-06", "pi", -40),
            e("2025-06-01", "dbc", -7),
        ],
        [],
    )
    m = tl.month(2025, 5)
    assert (m.income_bank, m.income_cr, m.expense_bank, m.expense_cr) == (1000, 200, -300, -50)
    assert (m.income, m.expenses, m.profit, m.invested) == (1200, -350, 850, 140)
    assert m.closing[Account.BANK] == 1000 - 300 - 100 - 40
    assert m.closing[Account.CR] == 150
    assert (m.closing[Account.CRT], m.closing[Account.PI]) == (100, 40)
    assert tl.month(2025, 6).income == 0 and tl.month(2025, 6).closing[Account.BANK] == 553
    assert tl.years == (2025,)


def test_years_lists_only_years_with_entries():
    tl = build_timeline(
        [e("2024-02-01", "rbc", 1), e("2022-04-01", "dbc", -1)],
        [Adjustment(date(2021, 12, 31), Account.BANK, 5)],
    )
    assert tl.years == (2022, 2024)


def test_effects_table():
    assert effects(MovementType.RBC, 7) == {Account.BANK: 7}
    assert effects(MovementType.DCR, -7) == {Account.CR: -7}
    assert effects(MovementType.PI, -7) == {Account.BANK: -7, Account.PI: 7}
    assert PRODUCTS == (Account.FE, Account.DP, Account.CRT, Account.PI)
