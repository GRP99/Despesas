"""SQLite connection, versioned schema and transactions."""

import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from despesas.domain.names import fold
from despesas.storage.schema import BASE_VERSION, MIGRATIONS, SCHEMA_VERSION, create_schema

__all__ = [
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "Database",
    "SchemaTooNewError",
    "TransactionRolledBack",
    "connect",
]


class SchemaTooNewError(RuntimeError):
    """The database was written by a newer version of the app."""


class TransactionRolledBack(RuntimeError):
    """An inner block failed, so the whole outer transaction was rolled back."""


def _sql_fold(value):
    return None if value is None else fold(str(value))


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.create_function("fold", 1, _sql_fold, deterministic=True)
    return conn


def _schema_version(conn: sqlite3.Connection) -> int:
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'"
    ).fetchone()
    if has_meta is None:
        return 0
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    return 0 if row is None else int(row[0])


def _backup_path(path: Path, version: int) -> Path:
    candidate = path.with_name(f"{path.name}.pre-v{version}.bak")
    counter = 2
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.pre-v{version}-{counter}.bak")
        counter += 1
    return candidate


class Database:
    def __init__(self, path: Path, conn: sqlite3.Connection) -> None:
        self.path = path
        self._conn: sqlite3.Connection | None = conn
        self._lock = threading.RLock()
        self._depth = 0
        self._doomed = False
        self._target = SCHEMA_VERSION
        self._migrations: Mapping[int, Callable[[sqlite3.Connection], None]] = MIGRATIONS

    @classmethod
    def open(
        cls,
        path: Path,
        *,
        target: int = SCHEMA_VERSION,
        migrations: Mapping[int, Callable[[sqlite3.Connection], None]] = MIGRATIONS,
    ) -> "Database":
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        database = cls(path, connect(path))
        database._target, database._migrations = target, migrations
        try:
            database._upgrade(target, migrations)
        except BaseException:
            database.close()
            raise
        return database

    def _upgrade(self, target: int, migrations: Mapping[int, Callable]) -> None:
        current = _schema_version(self.conn)
        if current > target:
            raise SchemaTooNewError(
                f"A base de dados tem a versão {current}; esta aplicação suporta até {target}."
            )
        if current == 0:
            with self.transaction() as conn:
                create_schema(conn)
                conn.execute(
                    "INSERT INTO schema_meta(key, value) VALUES ('schema_version', ?)",
                    (str(BASE_VERSION),),
                )
            current = BASE_VERSION
        steps = range(current + 1, target + 1)
        missing = [version for version in steps if version not in migrations]
        if missing:
            raise RuntimeError(f"Missing migration steps: {missing}")
        if not steps:
            return
        backup = sqlite3.connect(_backup_path(self.path, target))
        try:
            self.conn.backup(backup)
        finally:
            backup.close()
        for version in steps:
            with self.transaction() as conn:
                migrations[version](conn)
                conn.execute(
                    "UPDATE schema_meta SET value = ? WHERE key = 'schema_version'",
                    (str(version),),
                )

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("Database is closed.")
        return self._conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if self._depth:
                yield from self._join()
            else:
                yield from self._begin()

    def _join(self) -> Iterator[sqlite3.Connection]:
        self._depth += 1
        try:
            yield self.conn
        except BaseException:
            self._doomed = True
            raise
        finally:
            self._depth -= 1

    def _begin(self) -> Iterator[sqlite3.Connection]:
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE")
        self._depth, self._doomed = 1, False
        try:
            yield conn
        except BaseException:
            self._finish(conn, "ROLLBACK")
            raise
        if self._doomed:
            self._finish(conn, "ROLLBACK")
            raise TransactionRolledBack("Uma operação interna falhou; nada foi gravado.")
        self._finish(conn, "COMMIT")

    def _finish(self, conn: sqlite3.Connection, statement: str) -> None:
        self._depth, self._doomed = 0, False
        try:
            conn.execute(statement)
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def backup_to(self, target: sqlite3.Connection) -> None:
        """Copy the committed database into `target` while no transaction can start."""
        with self._lock:
            # SQLite never finishes a backup whose source connection has an open write.
            if self.conn.in_transaction:
                raise RuntimeError("Cannot back up inside a transaction.")
            self.conn.backup(target)

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def reopen(self) -> None:
        """Reconnect to `path` and apply any pending schema migrations."""
        self.close()
        self._conn = connect(self.path)
        try:
            self._upgrade(self._target, self._migrations)
        except BaseException:
            self.close()
            raise
