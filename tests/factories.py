"""Raw-row helpers and builders shared by tests. Raw helpers bypass repositories on purpose."""

from __future__ import annotations

from datetime import date

from despesas.domain.movement_types import MovementType
from despesas.domain.names import fold
from despesas.storage.movements import MovementDraft


def seed_category(db, category_id: int, year: int, *, group_id: int = 1) -> None:
    name = f"Categoria {category_id}"
    with db.transaction() as conn:
        conn.execute("insert or ignore into groups(id) values (?)", (group_id,))
        conn.execute("insert or ignore into categories(id) values (?)", (category_id,))
        conn.execute(
            "insert or ignore into group_years(group_id, year, label, section, sort_order)"
            " values (?, ?, ?, 'expenses', ?)",
            (group_id, year, f"Grupo {group_id}", group_id),
        )
        conn.execute(
            "insert into category_years"
            "(category_id, year, name, name_key, group_id, sort_order, active)"
            " values (?, ?, ?, ?, ?, ?, 1)",
            (category_id, year, name, fold(name), group_id, category_id),
        )


def insert_movement(
    db,
    iso_date: str,
    category_id: int | None = None,
    *,
    cents: int = -100,
    type: str = "dbc",
    description: str = "Movimento de teste",
) -> int:
    with db.transaction() as conn:
        cursor = conn.execute(
            "insert into movements(date, description, cents, type, category_id)"
            " values (?, ?, ?, ?, ?)",
            (iso_date, description, cents, type, category_id),
        )
    return cursor.lastrowid


def draft(**overrides) -> MovementDraft:
    values = {
        "date": date(2026, 6, 15),
        "description": "Movimento de teste",
        "cents": -100,
        "type": MovementType.DBC,
        "category_id": None,
    }
    values.update(overrides)
    return MovementDraft(**values)
