from __future__ import annotations

import io
import random
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from despesas.domain.movement_types import Account
from despesas.services import backup as backup_module
from despesas.services.backup import RestoreError, create_backup, restore_backup, validate_candidate
from despesas.storage.adjustments import NewAdjustment
from despesas.storage.database import Database
from despesas.storage.movements import MovementFilter
from tests.factories import insert_movement, seed_category

CONFIRM_LABEL = "Confirmo que quero substituir os dados atuais"


def snapshot(db: Database) -> list[str]:
    return sorted(db.conn.iterdump())


def schema_version(db: Database) -> str:
    return db.conn.execute(
        "select value from schema_meta where key = 'schema_version'"
    ).fetchone()[0]


def populate(services) -> None:
    seed_category(services.db, category_id=1, year=2025)
    seed_category(services.db, category_id=1, year=2026)
    services.db.conn.execute(
        "update category_years set name = 'Renomeada' where category_id = 1 and year = 2026"
    )
    services.years.ensure(2025)
    services.years.ensure(2026)
    insert_movement(services.db, "2025-03-01", category_id=1, cents=-1250)
    insert_movement(services.db, "2026-02-10", category_id=1, cents=-990, description="Água")
    insert_movement(services.db, "2026-04-01", cents=250_000, type="rbc")
    services.adjustments.add(NewAdjustment(
        date(2025, 1, 1), Account.FE, 500_000, "opening", "Saldo inicial", "manual"
    ))
    with services.db.transaction() as conn:
        conn.execute(
            "insert into import_profiles(name, mapping_json) values (?, ?)",
            ("Banco", '{"data": 0}'),
        )


def build_db(path: Path, *statements: str, foreign_keys: bool = True) -> Path:
    Database.open(path).close()
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute(f"pragma foreign_keys = {'on' if foreign_keys else 'off'}")
    for statement in statements:
        conn.execute(statement)
    conn.close()
    return path


def random_bytes(folder: Path) -> Path:
    path = folder / "aleatorio.db"
    path.write_bytes(random.Random(14).randbytes(8192))
    return path


def plain_text(folder: Path) -> Path:
    path = folder / "texto.db"
    path.write_text("Data;Descrição;Valor\n01/02/2026;Mercado;-12,50\n", encoding="utf-8")
    return path


def newer_schema_db(folder: Path) -> Path:
    return build_db(
        folder / "nova.db", "update schema_meta set value = '99' where key = 'schema_version'"
    )


def db_missing_tables(folder: Path) -> Path:
    return build_db(folder / "incompleta.db", "drop table import_profiles")


def db_failing_foreign_keys(folder: Path) -> Path:
    return build_db(
        folder / "chaves.db",
        "insert into adjustments(date, account, cents, kind, reason, provenance, batch_id)"
        " values ('2026-01-01', 'fe', 100, 'opening', 'x', 'x', 999)",
        foreign_keys=False,
    )


def db_without_schema_meta(folder: Path) -> Path:
    path = folder / "outra.db"
    conn = sqlite3.connect(path)
    conn.execute("create table notas(texto text)")
    conn.commit()
    conn.close()
    return path


def db_without_version(folder: Path) -> Path:
    return build_db(folder / "sem-versao.db", "delete from schema_meta")


def db_with_text_version(folder: Path) -> Path:
    return build_db(
        folder / "texto-versao.db", "update schema_meta set value = 'um' where key = 'schema_version'"
    )


def db_with_version_zero(folder: Path) -> Path:
    return build_db(
        folder / "versao-zero.db", "update schema_meta set value = '0' where key = 'schema_version'"
    )


BAD_CANDIDATES = (
    random_bytes,
    plain_text,
    newer_schema_db,
    db_missing_tables,
    db_failing_foreign_keys,
    db_without_schema_meta,
    db_without_version,
    db_with_text_version,
    db_with_version_zero,
)


def test_backup_restore_round_trips_all_records(services, tmp_path):
    populate(services)
    before = snapshot(services.db)
    backup = create_backup(services.db, tmp_path / "copias" / "copia.db")
    assert backup == tmp_path / "copias" / "copia.db"
    assert list(backup.parent.iterdir()) == [backup]

    insert_movement(services.db, "2026-05-05", cents=-1)
    with services.db.transaction() as conn:
        conn.execute("delete from import_profiles")
        conn.execute("delete from adjustments")
    assert snapshot(services.db) != before

    restore_backup(services.db, backup, tmp_path / "recuperacao")

    assert snapshot(services.db) == before
    assert schema_version(services.db) == "1"
    found = services.movement_repo.search(MovementFilter(text="agua"), None).rows
    assert [(m.description, m.cents) for m in found] == [("Água", -990)]
    assert [a.cents for a in services.adjustments.list()] == [500_000]
    names = services.db.conn.execute(
        "select year, name from category_years order by year"
    ).fetchall()
    assert [tuple(row) for row in names] == [(2025, "Categoria 1"), (2026, "Renomeada")]
    assert services.db.conn.execute("select name from import_profiles").fetchone()[0] == "Banco"
    assert services.db.conn.execute("select fold('Água')").fetchone()[0] == "agua"


@pytest.mark.parametrize("make_bad", BAD_CANDIDATES, ids=lambda f: f.__name__)
def test_invalid_restore_leaves_database_intact(services, tmp_path, make_bad):
    populate(services)
    candidates = tmp_path / "candidatos"
    candidates.mkdir()
    bad = make_bad(candidates)
    recovery = tmp_path / "recuperacao"
    before = snapshot(services.db)

    with pytest.raises(RestoreError) as caught:
        restore_backup(services.db, bad, recovery)

    assert str(caught.value)
    assert snapshot(services.db) == before
    assert not recovery.exists() or list(recovery.iterdir()) == []
    assert sorted(p.name for p in services.db.path.parent.iterdir()) == ["despesas.db"]


@pytest.mark.parametrize("make_bad", BAD_CANDIDATES, ids=lambda f: f.__name__)
def test_validate_candidate_refuses_bad_files(tmp_path, make_bad):
    with pytest.raises(RestoreError):
        validate_candidate(make_bad(tmp_path))


def test_validate_candidate_does_not_touch_a_file_without_schema(tmp_path):
    path = db_without_schema_meta(tmp_path)
    before = path.read_bytes()
    with pytest.raises(RestoreError):
        validate_candidate(path)
    assert path.read_bytes() == before
    conn = sqlite3.connect(path)
    tables = [row[0] for row in conn.execute("select name from sqlite_master")]
    conn.close()
    assert tables == ["notas"]


def test_validate_candidate_accepts_a_backup(services, tmp_path):
    populate(services)
    validate_candidate(create_backup(services.db, tmp_path / "copia.db"))


def test_restore_writes_recovery_backup_first(services, tmp_path):
    backup = create_backup(services.db, tmp_path / "vazia.db")
    populate(services)
    current = snapshot(services.db)
    recovery_dir = tmp_path / "copias"

    recovery = restore_backup(services.db, backup, recovery_dir)

    assert recovery.parent == recovery_dir
    assert recovery.name.startswith("despesas-antes-de-restaurar-")
    assert recovery.suffix == ".db"
    assert len(recovery.stem) == len("despesas-antes-de-restaurar-20261213-120000")
    saved = Database.open(recovery)
    assert snapshot(saved) == current
    saved.close()
    assert services.db.conn.execute("select count(*) from movements").fetchone()[0] == 0


def test_two_restores_in_the_same_second_keep_both_recovery_files(services, tmp_path):
    backup = create_backup(services.db, tmp_path / "vazia.db")
    first = restore_backup(services.db, backup, tmp_path / "copias")
    second = restore_backup(services.db, backup, tmp_path / "copias")
    assert first != second
    assert first.exists() and second.exists()


def test_failed_swap_reopens_the_original_data(services, tmp_path, monkeypatch):
    backup = create_backup(services.db, tmp_path / "vazia.db")
    populate(services)
    before = snapshot(services.db)
    real_reopen = Database.reopen
    calls = []

    def failing_reopen(self):
        calls.append(self)
        if len(calls) == 1:
            raise sqlite3.OperationalError("disk I/O error")
        real_reopen(self)

    monkeypatch.setattr(Database, "reopen", failing_reopen)
    with pytest.raises(RestoreError):
        restore_backup(services.db, backup, tmp_path / "copias")

    assert len(calls) == 2
    assert snapshot(services.db) == before


def test_restore_removes_a_stale_journal(services, tmp_path, monkeypatch):
    backup = create_backup(services.db, tmp_path / "vazia.db")
    populate(services)
    journal = services.db.path.with_name(services.db.path.name + "-journal")
    seen = []

    def backup_then_leave_journal(db, dest):
        result = create_backup(db, dest)
        journal.write_bytes(b"lixo")
        return result

    def replace_and_record(source, target):
        if Path(target) == services.db.path:
            seen.append(journal.exists())
        real_replace(source, target)

    real_replace = backup_module.os.replace
    monkeypatch.setattr(backup_module, "create_backup", backup_then_leave_journal)
    monkeypatch.setattr(backup_module.os, "replace", replace_and_record)
    restore_backup(services.db, backup, tmp_path / "copias")

    assert seen == [False]
    assert services.db.conn.execute("select count(*) from movements").fetchone()[0] == 0


def upload(content: bytes, name: str = "copia.db") -> tuple[io.BytesIO, str]:
    return io.BytesIO(content), name


def test_restore_without_confirmation_is_rejected(client, services, csrf_post, tmp_path):
    backup = create_backup(services.db, tmp_path / "vazia.db")
    populate(services)
    before = snapshot(services.db)

    response = csrf_post(client, "/dados/restaurar", {"ficheiro": upload(backup.read_bytes())})

    assert response.status_code == 400
    assert "Confirme que quer substituir os dados atuais" in response.text
    assert snapshot(services.db) == before
    assert not (services.db.path.parent / "copias").exists()
    assert list((services.db.path.parent / "tmp").glob("*")) == []


def test_restore_without_file_is_rejected(client, services, csrf_post):
    response = csrf_post(client, "/dados/restaurar", {"confirmar": "1"})
    assert response.status_code == 400
    assert "Escolha o ficheiro da cópia" in response.text


def test_restore_without_csrf_is_rejected(client, services, tmp_path):
    backup = create_backup(services.db, tmp_path / "vazia.db")
    populate(services)
    before = snapshot(services.db)
    response = client.post(
        "/dados/restaurar", data={"ficheiro": upload(backup.read_bytes()), "confirmar": "1"}
    )
    assert response.status_code == 400
    assert snapshot(services.db) == before


def test_web_restore_replaces_data_and_shows_recovery_path(client, services, csrf_post, tmp_path):
    backup = create_backup(services.db, tmp_path / "vazia.db")
    populate(services)
    data_dir = services.db.path.parent

    response = csrf_post(
        client,
        "/dados/restaurar",
        {"ficheiro": upload(backup.read_bytes()), "confirmar": "1"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    recovery = next((data_dir / "copias").glob("despesas-antes-de-restaurar-*.db"))
    assert f"Cópia restaurada. Cópia de segurança dos dados anteriores: {recovery}" in response.text
    assert services.db.conn.execute("select count(*) from movements").fetchone()[0] == 0
    assert list((data_dir / "tmp").glob("*")) == []


def test_web_restore_of_invalid_file_shows_error_and_keeps_data(client, services, csrf_post):
    populate(services)
    before = snapshot(services.db)

    response = csrf_post(
        client,
        "/dados/restaurar",
        {"ficheiro": upload(b"isto nao e uma base de dados"), "confirmar": "1"},
    )

    assert response.status_code == 400
    assert "não é uma cópia de segurança válida" in response.text
    assert snapshot(services.db) == before
    assert list((services.db.path.parent / "tmp").glob("*")) == []


def test_dados_page_shows_path_and_download_works(client, services, tmp_path):
    populate(services)
    page = client.get("/dados")
    assert page.status_code == 200
    assert str(services.db.path) in page.text
    assert 'href="/dados/copia"' in page.text
    assert 'action="/dados/restaurar"' in page.text
    assert 'enctype="multipart/form-data"' in page.text
    assert 'name="confirmar"' in page.text and "required" in page.text
    assert CONFIRM_LABEL in page.text
    assert 'href="/dados/migracao"' in page.text
    assert "Migrar Despesas.xlsm" in page.text

    with client.get("/dados/copia") as response:
        assert response.status_code == 200
        assert response.headers["Content-Disposition"] == (
            "attachment; filename=despesas-2026-06-15.db"
        )
        body = response.get_data()
    assert body.startswith(b"SQLite format 3\x00")
    assert list((services.db.path.parent / "tmp").glob("*")) == []

    downloaded = tmp_path / "descarregada.db"
    downloaded.write_bytes(body)
    validate_candidate(downloaded)
    copy = Database.open(downloaded)
    assert snapshot(copy) == snapshot(services.db)
    copy.close()
