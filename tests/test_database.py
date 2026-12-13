import hashlib
import sqlite3
from datetime import date

import pytest

from despesas.domain.movement_types import Account, Adjustment
from despesas.storage.adjustments import AdjustmentRepository, NewAdjustment, StoredAdjustment
from despesas.storage.database import Database, SchemaTooNewError, TransactionRolledBack
from despesas.storage.years import YearRepository
from tests.factories import insert_movement, seed_category


def make_db_with_version(tmp_path, version):
    path = tmp_path / "new.db"
    conn = sqlite3.connect(path)
    conn.execute("create table schema_meta(key text primary key, value text not null)")
    conn.execute("insert into schema_meta values ('schema_version', ?)", (str(version),))
    conn.commit()
    conn.close()
    return path


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def add_batch(db, kind="migration", digest="d1"):
    with db.transaction() as conn:
        cursor = conn.execute(
            "insert into import_batches(kind, file_name, file_digest, imported_at)"
            " values (?, 'f.xlsm', ?, '2026-06-15T10:00:00')",
            (kind, digest),
        )
    return cursor.lastrowid


def add_source(db, movement_id, batch_id, sheet="2025", row=7):
    with db.transaction() as conn:
        conn.execute(
            "insert into import_sources(movement_id, batch_id, kind, sheet, row, raw_value)"
            " values (?, ?, 'migration', ?, ?, '-12,50')",
            (movement_id, batch_id, sheet, row),
        )


def test_fresh_database_has_schema_and_foreign_keys(db):
    assert (
        db.conn.execute("select value from schema_meta where key='schema_version'").fetchone()[0]
        == "1"
    )
    assert db.conn.execute("pragma foreign_keys").fetchone()[0] == 1


def test_open_creates_parent_directory_and_reopens_existing_file(tmp_path):
    path = tmp_path / "nested" / "dir" / "d.db"
    Database.open(path).close()
    database = Database.open(path)
    assert database.path == path
    assert database.conn.execute("select count(*) from schema_meta").fetchone()[0] == 1
    database.close()


def test_newer_schema_is_refused_and_file_untouched(tmp_path):
    path = make_db_with_version(tmp_path, 99)
    before = sha256(path)
    with pytest.raises(SchemaTooNewError):
        Database.open(path)
    assert sha256(path) == before


def test_pre_migration_backup_is_written(tmp_path):
    Database.open(tmp_path / "a.db").close()
    Database.open(
        tmp_path / "a.db", target=2, migrations={2: lambda c: c.execute("create table x(i)")}
    ).close()
    backups = list(tmp_path.glob("a.db.pre-v2*.bak"))
    assert backups
    backup = sqlite3.connect(backups[0])
    assert backup.execute("select value from schema_meta").fetchone()[0] == "1"
    backup.close()
    migrated = Database.open(tmp_path / "a.db", target=2, migrations={})
    assert migrated.conn.execute("select value from schema_meta").fetchone()[0] == "2"
    assert migrated.conn.execute("select count(*) from x").fetchone()[0] == 0
    migrated.close()


def test_fresh_database_runs_migrations_past_base_version(tmp_path, monkeypatch):
    monkeypatch.setattr("despesas.storage.database.SCHEMA_VERSION", 2)
    database = Database.open(
        tmp_path / "fresh.db", target=2, migrations={2: lambda c: c.execute("create table x(i)")}
    )
    assert database.conn.execute("select value from schema_meta").fetchone()[0] == "2"
    assert database.conn.execute("select count(*) from x").fetchone()[0] == 0
    database.close()


def test_movement_category_must_exist_in_its_year(db):
    seed_category(db, category_id=1, year=2025)
    with pytest.raises(sqlite3.IntegrityError):
        insert_movement(db, "2026-01-01", category_id=1)
    movement_id = insert_movement(db, "2025-12-31", category_id=1)
    with pytest.raises(sqlite3.IntegrityError), db.transaction() as conn:
        conn.execute("update movements set date = '2026-01-01' where id = ?", (movement_id,))


def test_category_year_in_use_cannot_be_deleted(db):
    seed_category(db, category_id=1, year=2025)
    seed_category(db, category_id=1, year=2026)
    insert_movement(db, "2025-03-01", category_id=1)
    with pytest.raises(sqlite3.IntegrityError), db.transaction() as conn:
        conn.execute("delete from category_years where category_id = 1 and year = 2025")
    with db.transaction() as conn:
        conn.execute("delete from category_years where category_id = 1 and year = 2026")
    years = db.conn.execute("select year from category_years where category_id = 1").fetchall()
    assert [row[0] for row in years] == [2025]


def test_fold_matches_case_and_accents(db):
    row = db.conn.execute(
        "select fold('ÁGUA') = fold('água'), fold('agua') = fold('Água')"
    ).fetchone()
    assert tuple(row) == (1, 1)


def test_fold_is_registered_after_reopen(db):
    db.reopen()
    assert db.conn.execute("select fold('Ação')").fetchone()[0] == "acao"
    assert db.conn.execute("pragma foreign_keys").fetchone()[0] == 1


def test_reopen_applies_pending_migrations_with_backup(tmp_path):
    path = tmp_path / "r.db"
    database = Database.open(
        path, target=2, migrations={2: lambda c: c.execute("create table x(i)")}
    )
    raw = sqlite3.connect(path, isolation_level=None)
    raw.execute("drop table x")
    raw.execute("update schema_meta set value = '1' where key = 'schema_version'")
    raw.close()
    for old_backup in tmp_path.glob("r.db.pre-v2*.bak"):
        old_backup.unlink()

    database.reopen()

    assert database.conn.execute("select value from schema_meta").fetchone()[0] == "2"
    assert database.conn.execute("select count(*) from x").fetchone()[0] == 0
    assert list(tmp_path.glob("r.db.pre-v2*.bak"))
    database.close()


def test_backup_inside_a_transaction_is_refused(db, tmp_path):
    target = sqlite3.connect(tmp_path / "copia.db")
    with pytest.raises(RuntimeError), db.transaction():
        db.backup_to(target)
    db.backup_to(target)
    assert target.execute("select value from schema_meta").fetchone()[0] == "1"
    target.close()


def test_migration_source_row_is_unique(db):
    batch_id = add_batch(db)
    first = insert_movement(db, "2025-01-02")
    second = insert_movement(db, "2025-01-03")
    add_source(db, first, batch_id)
    with pytest.raises(sqlite3.IntegrityError):
        add_source(db, second, batch_id)


def test_deleting_migrated_movement_removes_its_source(db):
    batch_id = add_batch(db)
    movement_id = insert_movement(db, "2025-01-02")
    add_source(db, movement_id, batch_id)
    with db.transaction() as conn:
        conn.execute("delete from movements where id = ?", (movement_id,))
    assert db.conn.execute("select count(*) from import_sources").fetchone()[0] == 0


def test_nested_transaction_rolls_back_with_outer(db):
    with pytest.raises(RuntimeError, match="boom"), db.transaction() as conn:
        conn.execute("insert into years(year) values (2024)")
        with db.transaction() as inner:
            inner.execute("insert into years(year) values (2025)")
        raise RuntimeError("boom")
    assert db.conn.execute("select count(*) from years").fetchone()[0] == 0
    assert db.conn.in_transaction is False


def test_inner_failure_rolls_back_outer_even_when_caught(db):
    with pytest.raises(TransactionRolledBack), db.transaction() as conn:
        conn.execute("insert into years(year) values (2024)")
        try:
            with db.transaction() as inner:
                inner.execute("insert into years(year) values (2025)")
                raise ValueError("inner")
        except ValueError:
            pass
    assert db.conn.execute("select count(*) from years").fetchone()[0] == 0
    assert db.conn.in_transaction is False


def test_selectable_years_include_current_year_when_empty(db, today):
    assert YearRepository(db).selectable(today) == [2026]


def test_selectable_years_merge_table_and_movements(db, today):
    years = YearRepository(db)
    years.ensure(2020)
    years.ensure(2020)
    insert_movement(db, "2023-05-01")
    assert years.selectable(today) == [2026, 2023, 2020]


def test_years_outside_range_are_rejected(db):
    with pytest.raises(sqlite3.IntegrityError):
        YearRepository(db).ensure(1989)
    with pytest.raises(sqlite3.IntegrityError):
        YearRepository(db).ensure(2101)


def test_adjustment_roundtrip_as_domain(db):
    repo = AdjustmentRepository(db)
    batch_id = add_batch(db)
    correction = NewAdjustment(
        date(2023, 2, 28), Account.CRT, -1234, "correction", "Ajuste manual", "2023!B40"
    )
    opening = NewAdjustment(date(2022, 12, 31), Account.BANK, 150000, "opening", "", "2023!C3")
    correction_id = repo.add(correction, batch_id=batch_id)
    opening_id = repo.add(opening)
    assert repo.list() == [
        StoredAdjustment(
            opening_id, date(2022, 12, 31), Account.BANK, 150000, "opening", "", "2023!C3", None
        ),
        StoredAdjustment(
            correction_id,
            date(2023, 2, 28),
            Account.CRT,
            -1234,
            "correction",
            "Ajuste manual",
            "2023!B40",
            batch_id,
        ),
    ]
    assert repo.as_domain() == [
        Adjustment(date(2022, 12, 31), Account.BANK, 150000),
        Adjustment(date(2023, 2, 28), Account.CRT, -1234),
    ]


def test_adjustment_rejects_fractional_cents(db):
    with pytest.raises(sqlite3.IntegrityError), db.transaction() as conn:
        conn.execute(
            "insert into adjustments(date, account, cents, kind, reason, provenance)"
            " values ('2025-01-01', 'bank', 1.5, 'opening', '', '')"
        )
