from __future__ import annotations

import pytest

from despesas.domain.layout import YearLayout
from despesas.domain.names import name_key
from despesas.services.category_config import (
    STARTER_GROUPS,
    CategoryChoice,
    CategoryConfigService,
    DeleteOutcome,
    DuplicateNameError,
    UnknownGroupError,
)
from despesas.storage.years import YearRepository
from tests.factories import insert_movement


@pytest.fixture
def svc(db):
    return CategoryConfigService(db, YearRepository(db))


def ids(layout: YearLayout):
    return tuple(
        (group.group_id, tuple(category.category_id for category in group.categories))
        for group in layout.groups
    )


def first_category_id(svc, year):
    return svc.layout(year).groups[0].categories[0].category_id


def category_of(svc, year, category_id):
    for group in svc.layout(year).groups:
        for category in group.categories:
            if category.category_id == category_id:
                return group, category
    return None, None


def name_of(svc, year, category_id):
    return category_of(svc, year, category_id)[1].name


def first_group_id(svc, year, section="expenses"):
    return next(g.group_id for g in svc.layout(year).groups if g.section == section)


def count(db, table):
    return db.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def has_identity(db, category_id):
    row = db.conn.execute("SELECT 1 FROM categories WHERE id = ?", (category_id,)).fetchone()
    return row is not None


def test_name_key_trims_collapses_and_folds_case_but_keeps_accents():
    assert name_key("  Conta\t de   ÁGUA ") == "conta de água"
    assert name_key("A\u0301gua") == name_key("Água")
    assert name_key("agua") != name_key("água")


def test_first_year_uses_starter_list_and_is_idempotent(svc, db):
    svc.ensure_year(2026)
    first = svc.layout(2026)
    svc.ensure_year(2026)
    assert svc.layout(2026) == first and first.groups
    assert [(g.label, g.section, tuple(c.name for c in g.categories)) for g in first.groups] == [
        (label, section, names) for label, section, names in STARTER_GROUPS
    ]
    assert [row[0] for row in db.conn.execute("SELECT year FROM years")] == [2026]


def test_layout_sorts_groups_and_categories_by_sort_order(svc):
    svc.ensure_year(2026)
    groups = svc.layout(2026).groups
    last_group = groups[-1]
    svc.update_group(2026, last_group.group_id, sort_order=-1)
    casa = groups[0]
    last_category = casa.categories[-1]
    svc.update_category(2026, last_category.category_id, sort_order=-1)
    layout = svc.layout(2026)
    assert layout.groups[0].group_id == last_group.group_id
    assert layout.groups[1].categories[0].category_id == last_category.category_id


def test_new_year_copies_nearest_earlier_with_same_identities(svc):
    svc.ensure_year(2022)
    svc.ensure_year(2025)
    svc.update_category(2022, first_category_id(svc, 2022), name="Só em 2022")
    svc.add_category(2025, "Só em 2025", first_group_id(svc, 2025))
    svc.ensure_year(2024)
    assert ids(svc.layout(2024)) == ids(svc.layout(2022))
    assert name_of(svc, 2024, first_category_id(svc, 2024)) == "Só em 2022"


def test_template_year_overrides_nearest_earlier(svc):
    svc.ensure_year(2025)
    svc.add_category(2025, "Extra", first_group_id(svc, 2025))
    svc.ensure_year(2022, template_year=2025)
    assert ids(svc.layout(2022)) == ids(svc.layout(2025))


def test_source_year_is_the_year_or_nearest_earlier_configured(svc):
    assert svc.source_year(2026) is None
    svc.ensure_year(2022)
    svc.ensure_year(2025)
    assert svc.source_year(2022) == 2022
    assert svc.source_year(2025) == 2025
    assert svc.source_year(2024) == 2022
    assert svc.source_year(2030) == 2025
    assert svc.source_year(2021) is None


def test_source_year_writes_nothing(svc, db):
    svc.ensure_year(2025)
    svc.source_year(2027)
    svc.source_year(2020)
    assert [row[0] for row in db.conn.execute("SELECT year FROM years")] == [2025]
    assert svc.layout(2027).groups == () and svc.layout(2020).groups == ()


def test_unconfigured_template_year_is_rejected(svc):
    with pytest.raises(ValueError):
        svc.ensure_year(2022, template_year=2019)
    assert svc.layout(2022).groups == ()


def test_clear_unused_years_keeps_years_with_movements(svc, db):
    svc.ensure_year(2025)
    svc.ensure_year(2026)
    only_2026 = svc.add_category(2026, "Só navegada", first_group_id(svc, 2026))
    used = first_category_id(svc, 2025)
    insert_movement(db, "2025-03-01", used)
    kept = svc.layout(2025)

    svc.clear_unused_years()

    assert svc.layout(2026).groups == ()
    assert svc.layout(2025) == kept
    assert not has_identity(db, only_2026)
    assert count(db, "categories") == sum(len(g.categories) for g in kept.groups)
    assert count(db, "groups") == len(kept.groups)
    assert [row[0] for row in db.conn.execute("SELECT year FROM years ORDER BY year")] == [
        2025,
        2026,
    ]


def test_rename_in_2026_keeps_2025_name(svc):
    svc.ensure_year(2025)
    svc.ensure_year(2026)
    cid = first_category_id(svc, 2026)
    svc.update_category(2026, cid, name="Habitação")
    assert name_of(svc, 2025, cid) != "Habitação" and name_of(svc, 2026, cid) == "Habitação"


def test_editing_older_year_never_changes_configured_newer_year(svc):
    svc.ensure_year(2025)
    svc.ensure_year(2026)
    newer = svc.layout(2026)
    cid = first_category_id(svc, 2025)
    gid = first_group_id(svc, 2025)
    other_gid = svc.layout(2025).groups[1].group_id
    svc.update_category(2025, cid, name="Antiga", group_id=other_gid, sort_order=99, active=False)
    svc.update_group(2025, gid, label="Grupo antigo", sort_order=99)
    svc.add_category(2025, "Nova em 2025", gid)
    svc.add_group(2025, "Grupo novo", "expenses")
    assert svc.layout(2026) == newer


def test_archived_category_leaves_entry_choices_but_stays_in_layout(svc):
    svc.ensure_year(2026)
    cid = first_category_id(svc, 2026)
    assert svc.is_available(cid, 2026)
    svc.update_category(2026, cid, active=False)
    assert cid not in [choice.category_id for choice in svc.available_for_entry(2026)]
    assert not svc.is_available(cid, 2026)
    assert category_of(svc, 2026, cid)[1].active is False


def test_available_for_entry_lists_active_categories_with_group_labels(svc):
    svc.ensure_year(2026)
    choices = svc.available_for_entry(2026)
    first_group = svc.layout(2026).groups[0]
    assert choices[0] == CategoryChoice(
        first_group.categories[0].category_id, first_group.categories[0].name, first_group.label
    )
    assert len(choices) == sum(len(names) for _, _, names in STARTER_GROUPS)


def test_is_available_accepts_uncategorized_and_rejects_other_years(svc):
    svc.ensure_year(2026)
    cid = first_category_id(svc, 2026)
    assert svc.is_available(None, 2026)
    assert not svc.is_available(cid, 2025)
    assert not svc.is_available(999, 2026)


def test_duplicate_names_are_rejected_after_normalization(svc):
    svc.ensure_year(2026)
    gid = first_group_id(svc, 2026)
    first = svc.add_category(2026, "água", gid)
    with pytest.raises(DuplicateNameError):
        svc.add_category(2026, "  ÁGUA ", gid)
    svc.add_category(2026, "agua", gid)
    other = first_category_id(svc, 2026)
    with pytest.raises(DuplicateNameError):
        svc.update_category(2026, other, name="Água")
    svc.update_category(2026, first, name="  Água ")
    assert name_of(svc, 2026, first) == "Água"


def test_same_name_is_allowed_in_another_year(svc):
    svc.ensure_year(2025)
    svc.ensure_year(2026)
    gid = first_group_id(svc, 2025)
    svc.add_category(2025, "Ginásio", gid)
    svc.add_category(2026, "Ginásio", gid)


def test_unknown_group_is_rejected(svc):
    svc.ensure_year(2026)
    with pytest.raises(UnknownGroupError):
        svc.add_category(2026, "Nova", 999)
    with pytest.raises(UnknownGroupError):
        svc.update_category(2026, first_category_id(svc, 2026), group_id=999)
    with pytest.raises(UnknownGroupError):
        svc.update_group(2026, 999, label="X")


def test_category_moves_to_another_group(svc):
    svc.ensure_year(2026)
    cid = first_category_id(svc, 2026)
    target = svc.layout(2026).groups[1].group_id
    svc.update_category(2026, cid, group_id=target)
    assert category_of(svc, 2026, cid)[0].group_id == target


def test_add_group_and_category_append_at_the_end(svc):
    svc.ensure_year(2026)
    gid = svc.add_group(2026, "  Animais ", "expenses")
    cid = svc.add_category(2026, "Veterinário", gid)
    group = svc.layout(2026).groups[-1]
    assert (group.group_id, group.label, group.section) == (gid, "Animais", "expenses")
    assert [c.category_id for c in group.categories] == [cid]
    assert group.categories[0].active is True


def test_delete_unused_removes_and_delete_used_archives(svc, db):
    svc.ensure_year(2026)
    gid = first_group_id(svc, 2026)
    unused = svc.add_category(2026, "Sem uso", gid)
    used = svc.add_category(2026, "Com uso", gid)
    insert_movement(db, "2026-03-01", used)

    assert svc.delete_if_unused(2026, unused) is DeleteOutcome.DELETED
    assert category_of(svc, 2026, unused) == (None, None)
    assert not has_identity(db, unused)

    assert svc.delete_if_unused(2026, used) is DeleteOutcome.ARCHIVED
    assert category_of(svc, 2026, used)[1].active is False


def test_delete_in_one_year_keeps_identity_used_by_another_year(svc, db):
    svc.ensure_year(2025)
    svc.ensure_year(2026)
    cid = first_category_id(svc, 2026)
    insert_movement(db, "2025-03-01", cid)
    assert svc.delete_if_unused(2026, cid) is DeleteOutcome.DELETED
    assert category_of(svc, 2026, cid) == (None, None)
    assert category_of(svc, 2025, cid)[1] is not None
    assert has_identity(db, cid)


def test_group_rename_is_year_specific(svc):
    svc.ensure_year(2025)
    svc.ensure_year(2026)
    gid = first_group_id(svc, 2026)
    before = svc.layout(2025).groups[0].label
    svc.update_group(2026, gid, label="Habitação")
    assert svc.layout(2026).groups[0].label == "Habitação"
    assert svc.layout(2025).groups[0].label == before


def _category_rows(db) -> tuple[int, int, int]:
    tables = ("years", "group_years", "category_years")
    return tuple(db.conn.execute(f"select count(*) from {t}").fetchone()[0] for t in tables)


def test_preview_layout_of_configured_year_is_its_layout(svc):
    svc.ensure_year(2026)
    assert svc.preview_layout(2026) == svc.layout(2026)


def test_preview_layout_inherits_source_year_without_writing(svc, db):
    svc.ensure_year(2025)
    group = svc.layout(2025).groups[0].group_id
    svc.add_category(2025, "Só em 2025", group)
    before = _category_rows(db)

    preview = svc.preview_layout(2027)

    assert preview == YearLayout(2027, svc.layout(2025).groups)
    assert _category_rows(db) == before
    assert svc.source_year(2027) == 2025


def test_preview_layout_without_source_is_the_unsaved_starter_list(svc, db):
    preview = svc.preview_layout(2026)

    assert preview.year == 2026
    assert [(g.label, g.section) for g in preview.groups] == [
        (label, section) for label, section, _ in STARTER_GROUPS
    ]
    assert [[c.name for c in g.categories] for g in preview.groups] == [
        list(names) for _, _, names in STARTER_GROUPS
    ]
    assert [g.group_id for g in preview.groups] == list(range(-1, -len(STARTER_GROUPS) - 1, -1))
    category_ids = [c.category_id for g in preview.groups for c in g.categories]
    assert category_ids == list(range(-1, -len(category_ids) - 1, -1))
    assert [c.sort_order for g in preview.groups for c in g.categories] == list(
        range(1, len(category_ids) + 1)
    )
    assert all(c.active for g in preview.groups for c in g.categories)
    assert _category_rows(db) == (0, 0, 0)
