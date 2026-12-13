from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import MappingProxyType

import pytest

from despesas.domain.movement_types import Account
from despesas.migration import commit as commit_module
from despesas.migration.commit import (
    AlreadyMigrated,
    CommitResult,
    MigrationNotAllowed,
    commit_migration,
)
from despesas.migration.plan import Resolution, evaluate_migration
from despesas.migration.report_sheets import ExpectedValues, ValueKey
from despesas.migration.workbook_reader import (
    CategorySheet,
    SourceCategory,
    SourceRow,
    WorkbookSnapshot,
    read_workbook,
)
from despesas.services.container import build_services
from despesas.storage.adjustments import AdjustmentRepository, NewAdjustment
from tests.factories import (
    SynthRow,
    build_synthetic_workbook,
    insert_movement,
    sample_categories,
    sample_rows_by_year,
)

OLD = "2022_Movimentos"
ODD_DESCRIPTION = "  Luz  e   água <EDP> & Cª "


def count(db, table: str) -> int:
    return db.conn.execute(f"select count(*) from {table}").fetchone()[0]


def table_counts(db) -> dict[str, int]:
    tables = (
        "movements", "import_sources", "import_batches", "adjustments", "years",
        "groups", "categories", "group_years", "category_years",
    )
    return {table: count(db, table) for table in tables}


def layout_rows(services, year: int) -> list[tuple]:
    return [
        (g.group_id, g.label, g.section, tuple((c.category_id, c.name) for c in g.categories))
        for g in services.categories.layout(year).groups
    ]


def layout_names(services, year: int) -> list[tuple]:
    return [
        (label, section, tuple(name for _, name in categories))
        for _, label, section, categories in layout_rows(services, year)
    ]


def ids_by_name(services, year: int) -> dict[str, int]:
    return {
        c.name: c.category_id
        for g in services.categories.layout(year).groups
        for c in g.categories
    }


def batch_result(db) -> dict:
    return json.loads(db.conn.execute("select result_json from import_batches").fetchone()[0])


@pytest.fixture
def synth(tmp_path):
    rows = sample_rows_by_year()
    rows[2026] = [
        SynthRow(date(2026, 3, 1), ODD_DESCRIPTION, Decimal(-15), "dbc", "Supermercado"),
    ]
    categories = {
        **sample_categories(),
        2027: [
            ("Casa", "expenses", "Agua"),
            ("Casa", "expenses", "Supermercado"),
            ("Lazer", "expenses", "Cinema"),
            ("Trabalhos", "income", "Salário"),
        ],
    }
    path = build_synthetic_workbook(
        tmp_path / "sintetico.xlsx", rows, categories=categories, manual_adjustment=True
    )
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return path, digest, path.stat().st_mtime_ns


@pytest.fixture
def snapshot(synth):
    return read_workbook(synth[0])


@pytest.fixture
def resolved(snapshot):
    openings = {f"opening:{c.account}" for c in snapshot.openings}
    resolutions = [
        Resolution("type:tele", "dbc"),
        Resolution("type:carro", "dbc"),
        Resolution("type:if", "fe"),
        Resolution(f"year:{OLD}!7", "keep_date"),
        Resolution(f"date:{OLD}!8", "exclude", reason="Sem data"),
        *(Resolution(key, "confirm") for key in sorted(openings)),
        Resolution("adjust:2025!E15", "balance_correction", reason="Reforço"),
        Resolution("adjust:2025!F9", "acknowledge", reason="Referência a movimento"),
        Resolution("category:2026:supermercado", "map:Supermercado"),
        Resolution("identity:2027:category:agua", "same:Água"),
        Resolution("identity:2027:group:income:trabalhos", "same:Trabalho"),
    ]
    return snapshot, resolutions


def test_counts_and_signed_sums_match_sheets(db, resolved):
    snap, res = resolved
    result = commit_migration(db, snap, res)
    sums = db.conn.execute(
        "select s.sheet, count(*), sum(m.cents) from movements m"
        " join import_sources s on s.movement_id = m.id group by s.sheet order by s.sheet"
    ).fetchall()
    assert [tuple(row) for row in sums] == [
        (OLD, 5, 100000 - 3000 - 4000 - 10000 - 500),
        ("2025_Movimentos", 3, 1250 - 2000 + 90000),
        ("2026_Movimentos", 1, -1500),
    ]
    assert result == CommitResult(
        batch_id=result.batch_id,
        movements=9,
        adjustments=5,
        excluded=1,
        years=(2022, 2023, 2025, 2026, 2027),
    )
    assert batch_result(db)["counts"] == {
        "movements": 9,
        "adjustments": 5,
        "excluded": 1,
        "years": [2022, 2023, 2025, 2026, 2027],
    }
    assert batch_result(db)["sheet_summaries"] == [
        {"sheet": OLD, "count": 5, "total_cents": 82500, "excluded": 1},
        {"sheet": "2025_Movimentos", "count": 3, "total_cents": 89250, "excluded": 0},
        {"sheet": "2026_Movimentos", "count": 1, "total_cents": -1500, "excluded": 0},
    ]


def test_provenance_and_legacy_type_are_recorded(db, resolved):
    snap, res = resolved
    result = commit_migration(db, snap, res)
    rows = db.conn.execute(
        "select s.sheet, s.row, s.kind, s.batch_id, s.raw_type, s.raw_category, s.raw_value,"
        " s.formula, m.type, m.legacy_type, m.batch_id AS movement_batch, m.date, m.cents"
        " from movements m join import_sources s on s.movement_id = m.id"
    ).fetchall()
    found = {(row["sheet"], row["row"]): dict(row) for row in rows}
    b = result.batch_id
    assert found[(OLD, 4)] == {
        "sheet": OLD, "row": 4, "kind": "migration", "batch_id": b, "raw_type": "tele",
        "raw_category": None, "raw_value": "-30", "formula": None, "type": "dbc",
        "legacy_type": "tele", "movement_batch": b, "date": "2022-02-03", "cents": -3000,
    }
    assert found[(OLD, 3)]["legacy_type"] == "vbc" and found[(OLD, 3)]["type"] == "rbc"
    assert found[(OLD, 7)]["date"] == "2023-01-02"
    assert (OLD, 8) not in found
    compras = found[("2025_Movimentos", 3)]
    assert (compras["raw_value"], compras["formula"], compras["raw_category"]) == (
        "=10+2.5", "=10+2.5", "Supermercado",
    )
    assert compras["legacy_type"] is None and compras["cents"] == 1250
    kinds = db.conn.execute("select kind, file_digest from import_batches").fetchall()
    assert [tuple(row) for row in kinds] == [("migration", snap.digest)]


def test_descriptions_are_preserved_exactly(db, resolved):
    snap, res = resolved
    commit_migration(db, snap, res)
    stored = {
        (row["sheet"], row["row"]): row["description"]
        for row in db.conn.execute(
            "select s.sheet, s.row, m.description from movements m"
            " join import_sources s on s.movement_id = m.id"
        )
    }
    expected = {(r.sheet, r.row): r.description for r in snap.rows if (r.sheet, r.row) in stored}
    assert stored == expected and len(stored) == 9
    assert stored[("2026_Movimentos", 3)] == ODD_DESCRIPTION


def test_failure_midway_leaves_database_empty(db, resolved):
    snap, res = resolved
    calls = []

    def boom(n):
        calls.append(n)
        if n == 3:
            raise RuntimeError

    with pytest.raises(RuntimeError):
        commit_migration(db, snap, res, _after_row=boom)
    assert calls == [1, 2, 3]
    assert count(db, "movements") == 0 and count(db, "import_batches") == 0
    assert count(db, "adjustments") == 0 and count(db, "category_years") == 0
    assert count(db, "years") == 0
    assert commit_migration(db, snap, res).movements == 9


def test_repeat_raises_already_migrated_with_counts_and_changes_nothing(db, resolved):
    snap, res = resolved
    first = commit_migration(db, snap, res)
    before = table_counts(db)
    with pytest.raises(AlreadyMigrated) as raised:
        commit_migration(db, snap, res)
    assert raised.value.result == first
    assert "9 movimentos" in str(raised.value) and "já foi migrado" in str(raised.value)
    assert table_counts(db) == before


def test_workbook_digest_and_mtime_unchanged(db, synth, resolved):
    path, digest, mtime = synth
    snap, res = resolved
    commit_migration(db, snap, res)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest == snap.digest
    assert path.stat().st_mtime_ns == mtime


@pytest.mark.parametrize("existing", ["movement", "adjustment"])
def test_non_empty_database_is_blocked(db, resolved, existing):
    snap, res = resolved
    if existing == "movement":
        insert_movement(db, "2026-01-05")
    else:
        AdjustmentRepository(db).add(
            NewAdjustment(date(2025, 12, 31), Account.BANK, 100, "opening", "Manual", "manual")
        )
    before = table_counts(db)
    with pytest.raises(MigrationNotAllowed, match="já tem dados"):
        commit_migration(db, snap, res)
    assert table_counts(db) == before


def test_starter_config_from_browsing_is_replaced(db, resolved):
    snap, res = resolved
    services = build_services(db)
    services.categories.ensure_year(2026)
    assert "Renda / Prestação" in ids_by_name(services, 2026)
    commit_migration(db, snap, res)
    assert layout_rows(services, 2026) == layout_rows(services, 2025)
    assert layout_names(services, 2026) == [
        ("Casa", "expenses", ("Água", "Supermercado")),
        ("Trabalho", "income", ("Salário",)),
    ]
    assert count(db, "categories") == 4  # Água, Supermercado, Salário, Cinema
    assert db.conn.execute(
        "select count(*) from category_years where name = 'Renda / Prestação'"
    ).fetchone()[0] == 0


def test_unresolved_issues_block_commit(db, snapshot):
    with pytest.raises(MigrationNotAllowed, match="14 questões por resolver"):
        commit_migration(db, snapshot, [])
    assert table_counts(db) == dict.fromkeys(table_counts(db), 0)


def test_category_years_use_sheet_layout_or_nearest_earlier(db, resolved):
    snap, res = resolved
    commit_migration(db, snap, res)
    services = build_services(db)
    assert layout_names(services, 2025) == [
        ("Casa", "expenses", ("Água", "Supermercado")),
        ("Trabalho", "income", ("Salário",)),
    ]
    assert [c.sort_order for g in services.categories.layout(2025).groups
            for c in g.categories] == [1, 2, 3]
    assert layout_rows(services, 2026) == layout_rows(services, 2025)
    assert layout_names(services, 2027) == [
        ("Casa", "expenses", ("Agua", "Supermercado")),
        ("Lazer", "expenses", ("Cinema",)),
        ("Trabalhos", "income", ("Salário",)),
    ]
    category = db.conn.execute(
        "select category_id from movements where date = '2026-03-01'"
    ).fetchone()[0]
    assert category == ids_by_name(services, 2026)["Supermercado"]
    by_row = dict(
        db.conn.execute(
            "select s.row, m.category_id from movements m"
            " join import_sources s on s.movement_id = m.id where s.sheet = '2025_Movimentos'"
        ).fetchall()
    )
    ids = ids_by_name(services, 2025)
    assert by_row == {3: ids["Supermercado"], 4: ids["Água"], 5: ids["Salário"]}


def test_years_before_first_categorias_copy_its_layout(db, resolved):
    snap, res = resolved
    commit_migration(db, snap, res)
    services = build_services(db)
    assert layout_rows(services, 2022) == layout_rows(services, 2025)
    assert layout_rows(services, 2023) == layout_rows(services, 2025)
    assert db.conn.execute(
        "select count(*) from movements where date < '2025-01-01' and category_id is not null"
    ).fetchone()[0] == 0


def test_empty_template_year_is_registered(db, resolved, today):
    snap, res = resolved
    commit_migration(db, snap, res)
    services = build_services(db)
    assert 2027 in services.years.selectable(today)
    assert db.conn.execute(
        "select count(*) from movements where date >= '2027-01-01'"
    ).fetchone()[0] == 0
    assert layout_names(services, 2027)


def test_identity_decision_links_categories_across_years(db, resolved):
    snap, res = resolved
    commit_migration(db, snap, res)
    services = build_services(db)
    before, after = ids_by_name(services, 2025), ids_by_name(services, 2027)
    assert after["Agua"] == before["Água"]
    assert after["Supermercado"] == before["Supermercado"]
    assert after["Salário"] == before["Salário"]
    assert after["Cinema"] not in before.values()
    groups_2025 = {g.label: g.group_id for g in services.categories.layout(2025).groups}
    groups_2027 = {g.label: g.group_id for g in services.categories.layout(2027).groups}
    assert groups_2027["Trabalhos"] == groups_2025["Trabalho"]
    assert groups_2027["Casa"] == groups_2025["Casa"]
    assert groups_2027["Lazer"] not in groups_2025.values()


def test_excluded_rows_and_accepted_differences_are_recorded(db, resolved):
    snap, res = resolved
    key = ValueKey("annual", 2025, "income_bank", 2)
    values = {k: v for k, v in snap.expected.values.items() if k.year != 2025}
    snap = replace(snap, expected=ExpectedValues(MappingProxyType({**values, key: 90100})))
    accept = Resolution(
        "diff:2025-02:income_bank", "accept_difference", reason="Erro do Excel"
    )
    commit_migration(db, snap, [*res, accept])
    result = batch_result(db)
    assert result["excluded"] == [{"sheet": OLD, "row": 8, "reason": "Sem data"}]
    assert result["accepted"] == [
        {
            "area": "annual", "year": 2025, "row": "income_bank", "month": 2,
            "cents": 100, "reason": "Erro do Excel",
        }
    ]
    assert {
        "issue_key": "diff:2025-02:income_bank", "choice": "accept_difference", "value": None,
        "reason": "Erro do Excel", "effective_date": None, "cents": None,
    } in result["resolutions"]
    assert len(result["resolutions"]) == len(res) + 1


def test_openings_and_corrections_become_adjustments(db, resolved):
    snap, res = resolved
    result = commit_migration(db, snap, res)
    adjustments = AdjustmentRepository(db).list()
    openings = {a.account: a for a in adjustments if a.kind == "opening"}
    assert {account: a.cents for account, a in openings.items()} == {
        Account.BANK: 100000, Account.CR: 5000, Account.FE: 30000, Account.DP: 200000,
    }
    assert {a.date for a in openings.values()} == {date(2021, 12, 31)}
    assert openings[Account.FE].provenance == "2022!C15"
    corrections = [a for a in adjustments if a.kind == "correction"]
    assert [(a.date, a.account, a.cents, a.reason, a.provenance) for a in corrections] == [
        (date(2025, 2, 28), Account.FE, 15000, "Reforço", "adjust:2025!E15"),
    ]
    assert {a.batch_id for a in adjustments} == {result.batch_id}
    dated = [r for r in batch_result(db)["resolutions"] if r["issue_key"] == f"year:{OLD}!7"]
    assert dated == [
        {
            "issue_key": f"year:{OLD}!7", "choice": "keep_date", "value": None,
            "reason": None, "effective_date": None, "cents": None,
        }
    ]


def test_new_category_decision_creates_the_category(db, resolved):
    snap, res = resolved
    extra = SourceRow(
        "2025_Movimentos", 99, 2025, date(2025, 5, 2), "Mensalidade", "dbc", "Ginásio",
        Decimal(-25), None,
    )
    snap = replace(snap, rows=(*snap.rows, extra))
    commit_migration(db, snap, [*res, Resolution("category:2025:ginásio", "new")])
    services = build_services(db)
    names = layout_names(services, 2025)
    assert names[-1] == ("Novas categorias", "expenses", ("Ginásio",))
    category = db.conn.execute(
        "select category_id from movements where description = 'Mensalidade'"
    ).fetchone()[0]
    assert category == ids_by_name(services, 2025)["Ginásio"]


def test_same_group_name_in_both_sections_gets_two_groups(db):
    sheets = (
        CategorySheet(
            2025,
            (
                SourceCategory("Outros", "expenses", "Diversos"),
                SourceCategory("Outros", "income", "Prémios"),
            ),
        ),
        CategorySheet(
            2026,
            (
                SourceCategory("outros", "expenses", "Diversos"),
                SourceCategory("Outro", "income", "Prémios"),
            ),
        ),
    )
    row = SourceRow(
        "2025_Movimentos", 3, 2025, date(2025, 2, 1), "Sorteio", "rbc", "Prémios",
        Decimal(50), None,
    )
    snap = WorkbookSnapshot(
        "outros", (row,), sheets, (), (), ExpectedValues(MappingProxyType({}))
    )
    commit_migration(db, snap, [Resolution("identity:2026:group:income:outro", "same:Outros")])
    services = build_services(db)
    assert layout_names(services, 2025) == [
        ("Outros", "expenses", ("Diversos",)),
        ("Outros", "income", ("Prémios",)),
    ]
    assert layout_names(services, 2026) == [
        ("outros", "expenses", ("Diversos",)),
        ("Outro", "income", ("Prémios",)),
    ]
    before = {g.section: g.group_id for g in services.categories.layout(2025).groups}
    after = {g.section: g.group_id for g in services.categories.layout(2026).groups}
    assert before["expenses"] != before["income"]
    assert after == before
    category = db.conn.execute("select category_id from movements").fetchone()[0]
    assert category == ids_by_name(services, 2025)["Prémios"]


def test_category_missing_from_layout_without_new_decision_raises(db, resolved, monkeypatch):
    snap, res = resolved
    review = evaluate_migration(snap, res)
    index = next(i for i, p in enumerate(review.planned) if p.category_name is not None)
    planned = list(review.planned)
    planned[index] = replace(planned[index], category_name="Inexistente")
    broken = replace(review, planned=tuple(planned))
    monkeypatch.setattr(commit_module, "evaluate_migration", lambda *_: broken)
    with pytest.raises(RuntimeError, match="Inexistente"):
        commit_migration(db, snap, res)
    assert table_counts(db) == dict.fromkeys(table_counts(db), 0)


def test_opening_without_cents_raises(db, resolved, monkeypatch):
    snap, res = resolved
    review = evaluate_migration(snap, res)
    openings = (replace(review.openings[0], cents=None), *review.openings[1:])
    broken = replace(review, openings=openings)
    monkeypatch.setattr(commit_module, "evaluate_migration", lambda *_: broken)
    with pytest.raises(RuntimeError, match="saldo inicial"):
        commit_migration(db, snap, res)
    assert table_counts(db) == dict.fromkeys(table_counts(db), 0)
