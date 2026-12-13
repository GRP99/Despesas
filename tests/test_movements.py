from __future__ import annotations

import re
from datetime import date

import pytest

from despesas.domain.money import DateError
from despesas.domain.movement_types import LedgerEntry, MovementType
from despesas.services.category_config import CategoryConfigService
from despesas.services.movements import CategoryNotAvailable, MovementService
from despesas.storage.movements import (
    MovementFilter,
    MovementRepository,
    PageRequest,
    SortKey,
    SortSpec,
    StaleEditError,
)
from despesas.storage.years import YearRepository
from tests.factories import draft, seed_category

ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


@pytest.fixture
def repo(db):
    return MovementRepository(db)


@pytest.fixture
def categories(db):
    return CategoryConfigService(db, YearRepository(db))


@pytest.fixture
def service(db, repo, categories):
    return MovementService(db, repo, categories)


def ids(page):
    return [row.id for row in page.rows]


def timestamps(db, movement_id):
    row = db.conn.execute(
        "SELECT created_at, updated_at FROM movements WHERE id = ?", (movement_id,)
    ).fetchone()
    return row["created_at"], row["updated_at"]


def first_category(categories, year):
    categories.ensure_year(year)
    return categories.available_for_entry(year)[0].category_id


def test_add_get_update_bumps_version_and_stale_update_fails(repo):
    mid = repo.add(draft())
    assert repo.get(mid).version == 1
    assert repo.update(mid, draft(cents=-2), 1).version == 2
    with pytest.raises(StaleEditError):
        repo.update(mid, draft(cents=-3), 1)
    assert repo.get(mid).cents == -2


def test_get_round_trips_every_field_and_missing_is_none(repo, db):
    seed_category(db, 7, 2026)
    stored = draft(
        date=date(2026, 2, 3),
        description="Supermercado",
        cents=-4599,
        type=MovementType.DCR,
        category_id=7,
    )
    mid = repo.add(stored)
    got = repo.get(mid)
    assert (got.date, got.description, got.cents, got.type, got.category_id) == (
        date(2026, 2, 3),
        "Supermercado",
        -4599,
        MovementType.DCR,
        7,
    )
    assert type(got.type) is MovementType
    assert (got.id, got.version, got.category_name) == (mid, 1, "Categoria 7")
    assert repo.get(mid + 1) is None


def test_add_records_batch_and_utc_timestamps(repo, db):
    with db.transaction() as conn:
        batch = conn.execute(
            "INSERT INTO import_batches(kind, file_name, file_digest, imported_at)"
            " VALUES ('statement', 'extrato.csv', 'abc', '2026-06-15T00:00:00.000Z')"
        ).lastrowid
    mid = repo.add(draft(), batch_id=batch)
    row = db.conn.execute("SELECT batch_id FROM movements WHERE id = ?", (mid,)).fetchone()
    assert row["batch_id"] == batch
    created, updated = timestamps(db, mid)
    assert ISO_UTC.match(created) and ISO_UTC.match(updated)


def test_update_changes_fields_and_keeps_created_at(repo, db):
    seed_category(db, 3, 2025)
    mid = repo.add(draft())
    created, _ = timestamps(db, mid)
    with db.transaction() as conn:
        conn.execute("UPDATE movements SET updated_at = 'old' WHERE id = ?", (mid,))
    new = draft(
        date=date(2025, 12, 31),
        description="Salário",
        cents=150000,
        type=MovementType.RBC,
        category_id=3,
    )
    updated = repo.update(mid, new, 1)
    assert (updated.date, updated.description, updated.cents, updated.type) == (
        date(2025, 12, 31),
        "Salário",
        150000,
        MovementType.RBC,
    )
    assert (updated.category_id, updated.category_name) == (3, "Categoria 3")
    assert timestamps(db, mid)[0] == created
    assert ISO_UTC.match(timestamps(db, mid)[1])


def test_update_of_missing_movement_is_stale(repo):
    with pytest.raises(StaleEditError):
        repo.update(999, draft(), 1)


def test_add_and_update_reject_years_outside_range(repo):
    with pytest.raises(DateError):
        repo.add(draft(date=date(1989, 12, 31)))
    mid = repo.add(draft())
    with pytest.raises(DateError):
        repo.update(mid, draft(date=date(2101, 1, 1)), 1)
    assert repo.get(mid).version == 1


def test_delete_checks_the_version(repo):
    mid = repo.add(draft())
    repo.update(mid, draft(description="Alterado"), 1)
    with pytest.raises(StaleEditError):
        repo.delete(mid, 1)
    assert repo.get(mid).description == "Alterado"
    repo.delete(mid, 2)
    assert repo.get(mid) is None
    with pytest.raises(StaleEditError):
        repo.delete(mid, 2)
    assert repo.search(MovementFilter()).total_count == 0


def test_search_orders_by_date_then_id_descending(repo):
    a = repo.add(draft(date=date(2026, 1, 10)))
    b = repo.add(draft(date=date(2026, 3, 1)))
    c = repo.add(draft(date=date(2026, 1, 10)))
    d = repo.add(draft(date=date(2025, 12, 31)))
    assert ids(repo.search(MovementFilter())) == [b, c, a, d]
    ascending = repo.search(MovementFilter(), sort=SortSpec(SortKey.DATE, descending=False))
    assert ids(ascending) == [d, c, a, b]


def test_totals_cover_all_matches_not_one_page(repo):
    for _ in range(5):
        repo.add(draft(cents=-100))
    p = repo.search(MovementFilter(), PageRequest(1, 2))
    assert (len(p.rows), p.total_count, p.total_cents) == (2, 5, -500)


def test_pages_start_at_one_and_none_returns_every_row(repo):
    made = [repo.add(draft(date=date(2026, 1, day))) for day in range(1, 6)]
    newest_first = list(reversed(made))
    assert ids(repo.search(MovementFilter(), PageRequest(1, 2))) == newest_first[:2]
    assert ids(repo.search(MovementFilter(), PageRequest(2, 2))) == newest_first[2:4]
    assert ids(repo.search(MovementFilter(), PageRequest(3, 2))) == newest_first[4:]
    assert ids(repo.search(MovementFilter(), PageRequest(4, 2))) == []
    assert ids(repo.search(MovementFilter())) == newest_first
    with pytest.raises(ValueError):
        repo.search(MovementFilter(), PageRequest(0, 2))


def test_empty_search_has_zero_totals(repo):
    page = repo.search(MovementFilter())
    assert (page.rows, page.total_count, page.total_cents) == ((), 0, 0)


def test_search_is_case_insensitive_for_accents(repo):
    repo.add(draft(description="Conta de água"))
    assert repo.search(MovementFilter(text="ÁGUA")).total_count == 1
    assert repo.search(MovementFilter(text="agua")).total_count == 1
    assert repo.search(MovementFilter(text="luz")).total_count == 0


def test_percent_and_underscore_are_literal(repo):
    percent = repo.add(draft(description="Desconto 50% loja"))
    repo.add(draft(description="Desconto 500 loja"))
    underscore = repo.add(draft(description="ref a_b"))
    repo.add(draft(description="ref axb"))
    backslash = repo.add(draft(description="pasta c\\d"))
    repo.add(draft(description="pasta cd"))
    assert ids(repo.search(MovementFilter(text="50%"))) == [percent]
    assert ids(repo.search(MovementFilter(text="a_b"))) == [underscore]
    assert ids(repo.search(MovementFilter(text="c\\d"))) == [backslash]
    assert repo.search(MovementFilter(text="%")).total_count == 1
    assert repo.search(MovementFilter(text="_")).total_count == 1


def test_filters_combine_month_type_category_and_uncategorized(repo, db):
    seed_category(db, 1, 2026)
    seed_category(db, 1, 2025)
    seed_category(db, 2, 2026)
    target = repo.add(draft(date=date(2026, 3, 5), category_id=1))
    loose = repo.add(draft(date=date(2026, 3, 6)))
    income = repo.add(draft(date=date(2026, 3, 7), type=MovementType.RBC, cents=900))
    other_cat = repo.add(draft(date=date(2026, 3, 8), category_id=2))
    april = repo.add(draft(date=date(2026, 4, 1), category_id=1))
    last_year = repo.add(draft(date=date(2025, 3, 5), category_id=1))

    march = MovementFilter(year=2026, month=3)
    assert ids(repo.search(march)) == [other_cat, income, loose, target]
    combined = MovementFilter(year=2026, month=3, type=MovementType.DBC, category_id=1)
    assert ids(repo.search(combined)) == [target]
    uncategorized = MovementFilter(year=2026, month=3, uncategorized_only=True)
    assert ids(repo.search(uncategorized)) == [income, loose]
    assert ids(repo.search(MovementFilter(year=2026, type=MovementType.RBC))) == [income]
    assert ids(repo.search(MovementFilter(category_id=1))) == [april, target, last_year]
    assert ids(repo.search(MovementFilter(year=2025))) == [last_year]
    assert ids(repo.search(MovementFilter(month=3, category_id=1))) == [target, last_year]
    window = MovementFilter(date_from=date(2026, 3, 6), date_to=date(2026, 3, 8))
    assert ids(repo.search(window)) == [other_cat, income, loose]
    page = repo.search(MovementFilter(year=2026, month=3, type=MovementType.DBC))
    assert (page.total_count, page.total_cents) == (3, -300)


def test_category_name_comes_from_the_year_of_the_date(repo, categories, db):
    seed_category(db, 1, 2025)
    seed_category(db, 1, 2026)
    categories.update_category(2026, 1, name="Nome novo")
    old = repo.add(draft(date=date(2025, 5, 1), category_id=1))
    new = repo.add(draft(date=date(2026, 5, 1), category_id=1))
    plain = repo.add(draft(date=date(2026, 5, 2)))
    names = {row.id: row.category_name for row in repo.search(MovementFilter()).rows}
    assert names == {old: "Categoria 1", new: "Nome novo", plain: None}


def test_sort_by_amount_ascending(repo):
    big = repo.add(draft(cents=-500))
    income = repo.add(draft(cents=100))
    small = repo.add(draft(cents=-20))
    tie = repo.add(draft(cents=-20))
    page = repo.search(MovementFilter(), sort=SortSpec(SortKey.AMOUNT, descending=False))
    assert ids(page) == [big, tie, small, income]


def test_sort_by_description_folds_case_and_type(repo):
    zeta = repo.add(draft(description="zeta", type=MovementType.DBC))
    alpha = repo.add(draft(description="Água", type=MovementType.RBC))
    beta = repo.add(draft(description="beta", type=MovementType.FE))
    by_name = repo.search(MovementFilter(), sort=SortSpec(SortKey.DESCRIPTION, descending=False))
    assert ids(by_name) == [alpha, beta, zeta]
    by_type = repo.search(MovementFilter(), sort=SortSpec(SortKey.TYPE, descending=True))
    assert ids(by_type) == [alpha, beta, zeta]


def test_ledger_entries_lists_every_movement_by_date(repo, db):
    seed_category(db, 4, 2026)
    later = draft(date=date(2026, 5, 1), cents=-300, type=MovementType.PI, category_id=None)
    repo.add(later)
    repo.add(draft(date=date(2025, 1, 2), cents=1000, type=MovementType.RBC))
    repo.add(draft(date=date(2026, 1, 1), cents=-50, type=MovementType.DCR, category_id=4))
    assert repo.ledger_entries() == [
        LedgerEntry(date(2025, 1, 2), MovementType.RBC, 1000, None),
        LedgerEntry(date(2026, 1, 1), MovementType.DCR, -50, 4),
        LedgerEntry(date(2026, 5, 1), MovementType.PI, -300, None),
    ]


def test_create_requires_category_available_in_year_and_configures_year(service, categories, repo):
    with pytest.raises(CategoryNotAvailable):
        service.create(draft(category_id=999))
    assert categories.available_for_entry(2026) == []
    assert repo.get(service.create(draft())).category_id is None
    assert categories.available_for_entry(2026)
    cid = categories.available_for_entry(2026)[0].category_id
    mid = service.create(draft(category_id=cid))
    assert repo.get(mid).category_id == cid
    categories.update_category(2026, cid, active=False)
    with pytest.raises(CategoryNotAvailable):
        service.create(draft(category_id=cid))
    assert repo.search(MovementFilter()).total_count == 2


def test_create_rejects_years_outside_range(service, repo):
    with pytest.raises(DateError):
        service.create(draft(date=date(2101, 1, 1)))
    assert repo.search(MovementFilter()).total_count == 0


def test_edit_date_into_other_year_requires_available_category(service, categories, repo):
    cid = first_category(categories, 2026)
    mid = service.create(draft(date=date(2026, 6, 1), category_id=cid))
    categories.ensure_year(2027)
    categories.update_category(2027, cid, active=False)
    with pytest.raises(CategoryNotAvailable):
        service.edit(mid, draft(date=date(2027, 1, 1), category_id=cid), 1)
    with pytest.raises(CategoryNotAvailable):
        service.edit(mid, draft(date=date(2025, 1, 1), category_id=cid), 1)
    assert categories.available_for_entry(2025) == []
    assert repo.get(mid).date == date(2026, 6, 1)
    categories.update_category(2027, cid, active=True)
    moved = service.edit(mid, draft(date=date(2027, 1, 1), category_id=cid), 1)
    assert (moved.date, moved.category_id, moved.version) == (date(2027, 1, 1), cid, 2)
    uncategorized = service.edit(mid, draft(date=date(2025, 1, 1)), 2)
    assert (uncategorized.date, uncategorized.category_id) == (date(2025, 1, 1), None)


def year_rows(db):
    return [
        db.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in ("years", "group_years", "category_years")
    ]


def test_failed_saves_leave_no_new_year_behind(service, categories, repo, db):
    cid = first_category(categories, 2026)
    mid = service.create(draft(category_id=cid))
    before = year_rows(db)
    with pytest.raises(CategoryNotAvailable):
        service.create(draft(date=date(2027, 1, 1), category_id=999))
    with pytest.raises(CategoryNotAvailable):
        service.edit(mid, draft(date=date(2028, 1, 1), category_id=999), 1)
    with pytest.raises(StaleEditError):
        service.edit(mid, draft(date=date(2029, 1, 1)), 7)
    assert year_rows(db) == before
    assert categories.source_year(2027) == 2026


def test_create_in_new_year_keeps_category_of_nearest_earlier_year(service, categories, repo):
    cid = first_category(categories, 2026)
    mid = service.create(draft(date=date(2027, 3, 1), category_id=cid))
    assert repo.get(mid).category_id == cid
    assert categories.is_available(cid, 2027)


def test_edit_keeps_unchanged_archived_category(service, categories, repo):
    categories.ensure_year(2026)
    first, second, third = (c.category_id for c in categories.available_for_entry(2026)[:3])
    mid = service.create(draft(date=date(2026, 6, 1), category_id=first))
    categories.update_category(2026, first, active=False)
    categories.update_category(2026, third, active=False)
    kept = service.edit(
        mid, draft(date=date(2026, 9, 1), description="Nova", cents=-7, category_id=first), 1
    )
    assert (kept.date, kept.description, kept.cents, kept.category_id, kept.version) == (
        date(2026, 9, 1),
        "Nova",
        -7,
        first,
        2,
    )
    with pytest.raises(CategoryNotAvailable):
        service.edit(mid, draft(date=date(2026, 9, 1), category_id=third), 2)
    changed = service.edit(mid, draft(date=date(2026, 9, 1), category_id=second), 2)
    assert changed.category_id == second
    with pytest.raises(CategoryNotAvailable):
        service.edit(mid, draft(date=date(2026, 9, 1), category_id=first), 3)


def test_edit_with_stale_version_fails_before_category_checks(service, categories, repo):
    cid = first_category(categories, 2026)
    mid = service.create(draft(category_id=cid))
    service.edit(mid, draft(cents=-1, category_id=cid), 1)
    with pytest.raises(StaleEditError):
        service.edit(mid, draft(category_id=999), 1)
    with pytest.raises(StaleEditError):
        service.edit(mid + 100, draft(), 1)
    assert repo.get(mid).cents == -1
