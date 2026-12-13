"""Consistent backups of the SQLite database and validated restores."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from despesas.storage.database import Database
from despesas.storage.schema import SCHEMA_VERSION, STATEMENTS

REQUIRED_TABLES = frozenset(
    match.group(1)
    for statement in STATEMENTS
    if (match := re.match(r"CREATE TABLE (\w+)", statement))
)
RECOVERY_PREFIX = "despesas-antes-de-restaurar-"
INVALID_FILE = "O ficheiro não é uma cópia de segurança válida da aplicação Despesas."


class RestoreError(Exception):
    """A backup was refused or could not be restored. The message is in Portuguese."""


def _temp_beside(path: Path, label: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=f".{path.name}.{label}.", suffix=".tmp", dir=path.parent)
    os.close(handle)
    return Path(name)


def create_backup(db: Database, dest: Path) -> Path:
    """Write a consistent copy of `db` to `dest`, replacing it atomically."""
    dest = Path(dest)
    temp = _temp_beside(dest, "copia")
    try:
        target = sqlite3.connect(temp)
        try:
            db.backup_to(target)
        finally:
            target.close()
        os.replace(temp, dest)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return dest


def _check_candidate(conn: sqlite3.Connection) -> None:
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RestoreError("O ficheiro de cópia está danificado e não pode ser restaurado.")
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    missing = sorted(REQUIRED_TABLES - tables)
    if missing:
        raise RestoreError(f"{INVALID_FILE} Faltam tabelas: {', '.join(missing)}.")
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    if row is None:
        raise RestoreError(f"{INVALID_FILE} Falta a versão da base de dados.")
    try:
        version = int(row[0])
    except (TypeError, ValueError):
        raise RestoreError(f"{INVALID_FILE} A versão da base de dados não é válida.") from None
    if version > SCHEMA_VERSION:
        raise RestoreError(
            f"A cópia tem a versão {version} da base de dados; "
            f"esta aplicação suporta até {SCHEMA_VERSION}. Atualize a aplicação primeiro."
        )
    if version < 1:
        raise RestoreError(f"{INVALID_FILE} A versão da base de dados não é válida.")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise RestoreError(
            "A cópia tem registos que apontam para dados inexistentes e não pode ser restaurada."
        )


def validate_candidate(path: Path) -> None:
    """Refuse anything but an intact database of a supported version. Opens it read-only."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as error:
        raise RestoreError(INVALID_FILE) from error
    try:
        _check_candidate(conn)
    except sqlite3.Error as error:
        raise RestoreError(INVALID_FILE) from error
    finally:
        conn.close()


def _recovery_path(folder: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = folder / f"{RECOVERY_PREFIX}{stamp}.db"
    counter = 2
    while path.exists():
        path = folder / f"{RECOVERY_PREFIX}{stamp}-{counter}.db"
        counter += 1
    return path


def _replace_file(db: Database, source: Path) -> None:
    db.path.with_name(db.path.name + "-journal").unlink(missing_ok=True)
    os.replace(source, db.path)


def _put_back(db: Database, recovery: Path) -> None:
    db.close()
    temp = _temp_beside(db.path, "repor")
    try:
        shutil.copyfile(recovery, temp)
        _replace_file(db, temp)
    finally:
        temp.unlink(missing_ok=True)
    db.reopen()


def _swap(db: Database, staged: Path, recovery: Path) -> None:
    # Close first: Windows refuses to replace a file that has an open connection.
    db.close()
    try:
        _replace_file(db, staged)
        db.reopen()
    except Exception as error:
        try:
            _put_back(db, recovery)
        except Exception as second:
            raise RestoreError(
                "Não foi possível restaurar a cópia nem repor os dados anteriores. "
                f"Os dados anteriores estão guardados em {recovery}."
            ) from second
        raise RestoreError(
            "Não foi possível restaurar a cópia. Os dados anteriores foram repostos."
        ) from error


def restore_backup(db: Database, candidate: Path, recovery_dir: Path) -> Path:
    """Replace the data of `db` with `candidate` after saving the current data.

    Returns the recovery backup of the data that was replaced.
    """
    # Validate a private copy beside the database, so the file swapped in is the one checked.
    staged = _temp_beside(db.path, "restaurar")
    try:
        shutil.copyfile(candidate, staged)
        validate_candidate(staged)
        recovery = create_backup(db, _recovery_path(Path(recovery_dir)))
        _swap(db, staged, recovery)
    finally:
        staged.unlink(missing_ok=True)
    return recovery
