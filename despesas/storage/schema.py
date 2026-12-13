"""Schema version 1 and the migration steps that follow it."""

import sqlite3
from collections.abc import Callable, Mapping
from types import MappingProxyType

from despesas.domain.money import MAX_YEAR, MIN_YEAR
from despesas.domain.movement_types import Account, MovementType

BASE_VERSION = 1
"""The version `STATEMENTS` builds. Later versions come from `MIGRATIONS`."""
SCHEMA_VERSION = 1

Migration = Callable[[sqlite3.Connection], None]
MIGRATIONS: Mapping[int, Migration] = MappingProxyType({})


def _sql_list(values) -> str:
    return ", ".join(f"'{value}'" for value in values)


_TYPES = _sql_list(MovementType)
_ACCOUNTS = _sql_list(Account)
_IN_MOVEMENT_YEAR = (
    "category_id = {row}.category_id AND year = CAST(substr({row}.date, 1, 4) AS INTEGER)"
)

STATEMENTS: tuple[str, ...] = (
    "CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    f"""CREATE TABLE years (
        year INTEGER PRIMARY KEY CHECK (year BETWEEN {MIN_YEAR} AND {MAX_YEAR})
    )""",
    "CREATE TABLE groups (id INTEGER PRIMARY KEY)",
    "CREATE TABLE categories (id INTEGER PRIMARY KEY)",
    """CREATE TABLE group_years (
        group_id INTEGER NOT NULL REFERENCES groups(id),
        year INTEGER NOT NULL,
        label TEXT NOT NULL,
        section TEXT NOT NULL CHECK (section IN ('expenses', 'income')),
        sort_order INTEGER NOT NULL,
        PRIMARY KEY (group_id, year)
    )""",
    """CREATE TABLE category_years (
        category_id INTEGER NOT NULL REFERENCES categories(id),
        year INTEGER NOT NULL,
        name TEXT NOT NULL,
        name_key TEXT NOT NULL,
        group_id INTEGER NOT NULL,
        sort_order INTEGER NOT NULL,
        active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
        PRIMARY KEY (category_id, year),
        FOREIGN KEY (group_id, year) REFERENCES group_years(group_id, year),
        UNIQUE (year, name_key)
    )""",
    """CREATE TABLE import_batches (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('migration', 'statement')),
        file_name TEXT NOT NULL,
        file_digest TEXT NOT NULL,
        imported_at TEXT NOT NULL,
        result_json TEXT
    )""",
    """CREATE UNIQUE INDEX import_batches_migration_digest
        ON import_batches(file_digest) WHERE kind = 'migration'""",
    f"""CREATE TABLE movements (
        id INTEGER PRIMARY KEY,
        date TEXT NOT NULL,
        description TEXT NOT NULL,
        cents INTEGER NOT NULL CHECK (typeof(cents) = 'integer'),
        type TEXT NOT NULL CHECK (type IN ({_TYPES})),
        category_id INTEGER REFERENCES categories(id),
        version INTEGER NOT NULL DEFAULT 1,
        batch_id INTEGER REFERENCES import_batches(id),
        legacy_type TEXT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    )""",
    "CREATE INDEX movements_date ON movements(date)",
    "CREATE INDEX movements_type ON movements(type)",
    "CREATE INDEX movements_category_id ON movements(category_id)",
    """CREATE TABLE import_sources (
        movement_id INTEGER PRIMARY KEY REFERENCES movements(id) ON DELETE CASCADE,
        batch_id INTEGER NOT NULL REFERENCES import_batches(id),
        kind TEXT NOT NULL CHECK (kind IN ('migration', 'statement')),
        sheet TEXT,
        row INTEGER,
        raw_type TEXT,
        raw_category TEXT,
        raw_value TEXT,
        formula TEXT
    )""",
    """CREATE UNIQUE INDEX import_sources_migration_cell
        ON import_sources(sheet, row) WHERE kind = 'migration'""",
    f"""CREATE TABLE adjustments (
        id INTEGER PRIMARY KEY,
        date TEXT NOT NULL,
        account TEXT NOT NULL CHECK (account IN ({_ACCOUNTS})),
        cents INTEGER NOT NULL CHECK (typeof(cents) = 'integer'),
        kind TEXT NOT NULL CHECK (kind IN ('opening', 'correction')),
        reason TEXT NOT NULL,
        provenance TEXT NOT NULL,
        batch_id INTEGER REFERENCES import_batches(id)
    )""",
    "CREATE TABLE import_profiles (name TEXT PRIMARY KEY, mapping_json TEXT NOT NULL)",
    f"""CREATE TRIGGER movements_category_year_insert BEFORE INSERT ON movements
        WHEN NEW.category_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM category_years WHERE {_IN_MOVEMENT_YEAR.format(row="NEW")}
        )
        BEGIN SELECT RAISE(ABORT, 'categoria não configurada no ano do movimento'); END""",
    f"""CREATE TRIGGER movements_category_year_update
        BEFORE UPDATE OF date, category_id ON movements
        WHEN NEW.category_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM category_years WHERE {_IN_MOVEMENT_YEAR.format(row="NEW")}
        )
        BEGIN SELECT RAISE(ABORT, 'categoria não configurada no ano do movimento'); END""",
    """CREATE TRIGGER category_years_in_use BEFORE DELETE ON category_years
        WHEN EXISTS (
            SELECT 1 FROM movements
            WHERE category_id = OLD.category_id
              AND date >= printf('%04d-01-01', OLD.year)
              AND date < printf('%04d-01-01', OLD.year + 1)
        )
        BEGIN SELECT RAISE(ABORT, 'categoria usada por movimentos neste ano'); END""",
)


def create_schema(conn: sqlite3.Connection) -> None:
    for statement in STATEMENTS:
        conn.execute(statement)
