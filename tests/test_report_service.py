from __future__ import annotations

from datetime import date

from despesas.domain.movement_types import Account, MovementType
from despesas.storage.adjustments import NewAdjustment
from tests.factories import draft


def _add(services, iso_date: str, cents: int, kind: MovementType, category_id=None) -> int:
    return services.movements.create(
        draft(date=date.fromisoformat(iso_date), cents=cents, type=kind, category_id=category_id)
    )


def _adjust(services, iso_date: str, cents: int, kind: str, account=Account.BANK) -> int:
    return services.adjustments.add(
        NewAdjustment(date.fromisoformat(iso_date), account, cents, kind, "Teste", "manual")
    )


def test_empty_database_reports_are_empty_not_errors(services):
    assert services.reports.general().columns == ()
    assert services.reports.annual(2026).total.income == 0
    assert services.reports.categories(2026).groups


def test_general_spans_gap_years_up_to_current_year(services):
    _add(services, "2022-03-01", -100, MovementType.DBC)
    _add(services, "2024-03-01", -100, MovementType.DBC)
    assert [c.year for c in services.reports.general().columns] == [2026, 2025, 2024, 2023, 2022]


def test_general_includes_registered_empty_later_year(services):
    _add(services, "2025-03-01", -100, MovementType.DBC)
    services.years.ensure(2027)
    assert [c.year for c in services.reports.general().columns] == [2027, 2026, 2025]


def test_general_is_empty_without_movements_or_adjustments_even_with_registered_years(services):
    services.years.ensure(2024)
    assert services.reports.general().columns == ()


def test_general_with_only_an_opening_shows_the_following_year(services):
    _adjust(services, "2025-12-31", 5000, "opening", Account.FE)
    _adjust(services, "2025-12-31", 3000, "opening", Account.PI)
    columns = services.reports.general().columns
    assert [c.year for c in columns] == [2026]
    assert columns[0].products[Account.FE] == 5000 and columns[0].products[Account.PI] == 3000
    assert (columns[0].income, columns[0].expenses, columns[0].invested) == (0, 0, 0)


def test_general_span_includes_adjustment_years(services):
    services.years.ensure(2024)
    _adjust(services, "2022-05-10", 700, "correction", Account.DP)
    _adjust(services, "2026-12-31", 900, "opening", Account.CRT)
    columns = services.reports.general().columns
    assert [c.year for c in columns] == [2027, 2026, 2025, 2024, 2023, 2022]
    assert columns[0].products[Account.CRT] == 900 and columns[1].products[Account.CRT] == 900


def test_adjustments_for_year_lists_opening_and_corrections(services):
    late_correction = _adjust(services, "2026-09-01", -300, "correction")
    opening = _adjust(services, "2025-12-31", 5000, "opening")
    _adjust(services, "2024-12-31", 4000, "opening")
    _adjust(services, "2025-12-31", 700, "correction")
    early_correction = _adjust(services, "2026-02-10", 200, "correction")
    same_day_correction = _adjust(services, "2026-02-10", 100, "correction", Account.CR)
    next_opening = _adjust(services, "2026-12-31", 9000, "opening")
    _adjust(services, "2027-01-01", 50, "correction")

    listed = services.reports.adjustments_for(2026)

    assert [a.id for a in listed] == [
        opening,
        early_correction,
        same_day_correction,
        late_correction,
        next_opening,
    ]
    assert listed[0].kind == "opening"
    assert listed[0].cents == 5000


def test_editing_older_movement_recalculates_later_balances(services):
    movement_id = _add(services, "2025-04-10", 1000, MovementType.RBC)
    assert services.reports.annual(2026).opening[Account.BANK] == 1000

    stored = services.movement_repo.get(movement_id)
    services.movements.edit(
        movement_id,
        draft(date=stored.date, cents=3000, type=MovementType.RBC),
        stored.version,
    )

    report = services.reports.annual(2026)
    assert report.opening[Account.BANK] == 3000
    assert report.total.closing[Account.BANK] == 3000
    assert services.reports.annual(2027).opening[Account.BANK] == 3000


def test_balances_carry_across_year_boundary_with_empty_months(services):
    _adjust(services, "2023-12-31", 10000, "opening")
    _add(services, "2024-11-05", 1000, MovementType.RBC)
    _add(services, "2026-03-05", -200, MovementType.DBC)

    empty_year = services.reports.annual(2025)
    assert empty_year.opening[Account.BANK] == 11000
    assert [m.closing[Account.BANK] for m in empty_year.months] == [11000] * 12
    assert empty_year.total.income == 0

    report = services.reports.annual(2026)
    assert report.opening[Account.BANK] == 11000
    assert [m.closing[Account.BANK] for m in report.months[:4]] == [11000, 11000, 10800, 10800]
    assert report.total.closing[Account.BANK] == 10800


def test_acceptance_15_end_to_end(services):
    services.categories.ensure_year(2026)
    category_id = services.categories.available_for_entry(2026)[0].category_id
    _add(services, "2026-05-02", -10000, MovementType.DBC, category_id)
    _add(services, "2026-05-20", 2000, MovementType.RBC, category_id)
    _add(services, "2026-05-21", -5000, MovementType.FE, category_id)

    report = services.reports.categories(2026)

    row = next(r for g in report.groups for r in g.rows if r.category_id == category_id)
    assert row.total == -8000
    assert row.months[4] == -8000
    assert sum(report.expenses) == -10000
    assert sum(report.income) == 2000
    assert sum(report.profit) == -8000
    assert [r.total for r in report.investments] == [-5000]


def test_acceptance_12_investment_transfer(services):
    _add(services, "2026-01-05", 100000, MovementType.RBC)
    _add(services, "2026-02-05", -50000, MovementType.PI)

    february = services.reports.annual(2026).months[1]
    assert february.closing[Account.BANK] == 50000
    assert february.closing[Account.PI] == 50000
    assert february.income == 0
    assert february.expenses == 0
    assert february.profit == 0
    assert february.invested_bank_flow == -50000

    _add(services, "2026-03-05", 20000, MovementType.PI)

    report = services.reports.annual(2026)
    march = report.months[2]
    assert march.closing[Account.BANK] == 70000
    assert march.closing[Account.PI] == 30000
    assert march.invested_bank_flow == 20000
    assert report.total.income == 100000
    assert report.total.expenses == 0
    assert report.total.profit == 100000


def test_annual_and_general_investido_follow_their_own_signs(services):
    _add(services, "2026-04-01", -30000, MovementType.FE)
    assert services.reports.annual(2026).total.invested_bank_flow == -30000
    assert services.reports.general().columns[0].invested == 30000


def test_annual_and_general_do_not_write(services):
    _add(services, "2024-04-01", -100, MovementType.DBC)
    before = services.db.conn.total_changes

    services.reports.annual(2030)
    services.reports.general()
    services.reports.adjustments_for(2030)

    assert services.db.conn.total_changes == before
    assert services.years.selectable(date(2026, 6, 15)) == [2026, 2024]


def test_categories_of_unconfigured_year_previews_without_configuring(services):
    services.categories.ensure_year(2026)
    report = services.reports.categories(2028)
    assert report.year == 2028
    assert 2028 not in services.years.selectable(date(2026, 6, 15))
    assert services.categories.source_year(2028) == 2026
    assert [g.label for g in report.groups] == [
        g.label for g in services.categories.layout(2026).groups
    ]
