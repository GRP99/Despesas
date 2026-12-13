from __future__ import annotations

import json
from datetime import date

import pytest

from despesas.domain.movement_types import MovementType
from despesas.importing.commit import ImportRejected, commit_import
from despesas.importing.mapping import PreviewRow
from tests.factories import insert_movement, seed_category

DIGEST = "a" * 64


def row(index: int, when: date | None = date(2026, 1, 5), **overrides) -> PreviewRow:
    values = {
        "index": index,
        "source_row": index + 2,
        "raw_amount": "-12,50",
        "date": when,
        "description": f"Compra {index}",
        "cents": -1250,
        "type": MovementType.DBC,
        "category_id": None,
        "issues": [],
        "selected": True,
        "rounded": False,
        "duplicate_of": None,
        "duplicate_decision": None,
    }
    values.update(overrides)
    return PreviewRow(**values)


def counts(db) -> dict[str, int]:
    tables = ("movements", "import_batches", "import_sources", "years", "category_years")
    return {t: db.conn.execute(f"select count(*) from {t}").fetchone()[0] for t in tables}


def commit(db, rows, *, source_kind="csv", sheet=None):
    return commit_import(
        db, rows, file_name="extrato.csv", file_digest=DIGEST, source_kind=source_kind, sheet=sheet
    )


def test_invalid_row_aborts_whole_batch(db):
    seed_category(db, 1, 2026)
    before = counts(db)
    rows = [row(0), row(1, issues=["Data em falta."], date=None), row(2)]
    with pytest.raises(ImportRejected) as error:
        commit(db, rows)
    assert error.value.rows == (1,)
    assert counts(db) == before

    unavailable = [row(0, category_id=1), row(1, date(2025, 3, 1), category_id=1)]
    with pytest.raises(ImportRejected) as error:
        commit(db, unavailable)
    assert error.value.rows == (1,)
    assert "2025" in error.value.problems[1]
    assert counts(db) == before, "ensure_year(2025) must roll back with the batch"


def test_flagged_duplicate_without_decision_is_rejected(db):
    rows = [row(0), row(1, duplicate_of=-1)]
    with pytest.raises(ImportRejected) as error:
        commit(db, rows)
    assert error.value.rows == (1,)
    assert counts(db)["movements"] == 0


def test_nothing_selected_is_rejected(db):
    with pytest.raises(ImportRejected) as error:
        commit(db, [row(0, selected=False)])
    assert error.value.rows == ()
    assert counts(db)["import_batches"] == 0


def test_commit_records_sources_and_duplicate_decisions(db):
    existing = insert_movement(db, "2026-01-05", cents=-1250, description="Compra 1")
    rows = [
        row(0, raw_amount="-12,50"),
        row(1, duplicate_of=existing, duplicate_decision="keep", raw_amount="-12,5"),
        row(2, duplicate_of=-1, duplicate_decision="exclude"),
        row(3, selected=False),
        row(4, selected=False, issues=["Valor em falta."], cents=None, type=None),
    ]
    result = commit(db, rows, source_kind="xlsx", sheet="Folha1")
    assert (result.inserted, result.skipped) == (2, 3)

    batch = db.conn.execute("select * from import_batches where id = ?", (result.batch_id,))
    batch = batch.fetchone()
    assert (batch["kind"], batch["file_name"], batch["file_digest"]) == (
        "statement",
        "extrato.csv",
        DIGEST,
    )
    assert json.loads(batch["result_json"]) == {
        "source_kind": "xlsx",
        "sheet": "Folha1",
        "inserted": 2,
        "unselected": 2,
        "excluded": 1,
        "duplicates": [
            {"source_row": 3, "duplicate_of": existing, "decision": "keep"},
            {"source_row": 4, "duplicate_of": -1, "decision": "exclude"},
        ],
        "excluded_problems": [{"source_row": 6, "issues": ["Valor em falta."]}],
    }
    sources = db.conn.execute(
        "select m.description, m.batch_id, s.batch_id as source_batch, s.kind, s.sheet, s.row,"
        " s.raw_value from movements m join import_sources s on s.movement_id = m.id"
        " order by m.id"
    ).fetchall()
    assert [tuple(s) for s in sources] == [
        ("Compra 0", result.batch_id, result.batch_id, "statement", "Folha1", 2, "-12,50"),
        ("Compra 1", result.batch_id, result.batch_id, "statement", "Folha1", 3, "-12,5"),
    ]
    assert counts(db)["movements"] == 3


def test_csv_sources_use_csv_as_sheet(db):
    result = commit(db, [row(0)])
    sheet = db.conn.execute("select sheet from import_sources").fetchone()[0]
    assert (result.inserted, result.skipped, sheet) == (1, 0, "csv")


def test_commit_configures_each_row_year_from_its_own_source(db):
    seed_category(db, 7, 2025)
    rows = [row(0, date(2025, 12, 31), category_id=7), row(1, date(2027, 1, 2), category_id=7)]
    commit(db, rows)
    stored = db.conn.execute(
        "select m.date, cy.year from movements m join category_years cy"
        " on cy.category_id = m.category_id and cy.year = cast(substr(m.date, 1, 4) as integer)"
        " order by m.date"
    ).fetchall()
    assert [tuple(s) for s in stored] == [("2025-12-31", 2025), ("2027-01-02", 2027)]
    years = [r[0] for r in db.conn.execute("select year from years order by year")]
    assert years == [2025, 2027]
