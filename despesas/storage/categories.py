"""Year-specific versions of category and group identities."""

from __future__ import annotations

from dataclasses import dataclass

from despesas.domain.layout import Section
from despesas.domain.names import name_key
from despesas.storage.database import Database

_MOVEMENT_YEARS = "SELECT DISTINCT CAST(substr(date, 1, 4) AS INTEGER) FROM movements"


@dataclass(frozen=True)
class GroupVersion:
    group_id: int
    year: int
    label: str
    section: Section
    sort_order: int


@dataclass(frozen=True)
class CategoryVersion:
    category_id: int
    year: int
    name: str
    group_id: int
    sort_order: int
    active: bool


def _group(row) -> GroupVersion:
    return GroupVersion(
        row["group_id"], row["year"], row["label"], row["section"], row["sort_order"]
    )


def _category(row) -> CategoryVersion:
    return CategoryVersion(
        row["category_id"],
        row["year"],
        row["name"],
        row["group_id"],
        row["sort_order"],
        bool(row["active"]),
    )


class CategoryRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def is_configured(self, year: int) -> bool:
        row = self._db.conn.execute(
            "SELECT 1 FROM group_years WHERE year = ? LIMIT 1", (year,)
        ).fetchone()
        return row is not None

    def nearest_configured_before(self, year: int) -> int | None:
        row = self._db.conn.execute(
            "SELECT max(year) FROM group_years WHERE year < ?", (year,)
        ).fetchone()
        return row[0]

    def copy_year(self, source: int, target: int) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO group_years(group_id, year, label, section, sort_order)"
                " SELECT group_id, ?, label, section, sort_order FROM group_years"
                " WHERE year = ?",
                (target, source),
            )
            conn.execute(
                "INSERT INTO category_years"
                "(category_id, year, name, name_key, group_id, sort_order, active)"
                " SELECT category_id, ?, name, name_key, group_id, sort_order, active"
                " FROM category_years WHERE year = ?",
                (target, source),
            )

    def groups(self, year: int) -> list[GroupVersion]:
        rows = self._db.conn.execute(
            "SELECT group_id, year, label, section, sort_order FROM group_years"
            " WHERE year = ? ORDER BY sort_order, group_id",
            (year,),
        ).fetchall()
        return [_group(row) for row in rows]

    def group(self, year: int, group_id: int) -> GroupVersion | None:
        row = self._db.conn.execute(
            "SELECT group_id, year, label, section, sort_order FROM group_years"
            " WHERE year = ? AND group_id = ?",
            (year, group_id),
        ).fetchone()
        return None if row is None else _group(row)

    def categories(self, year: int) -> list[CategoryVersion]:
        rows = self._db.conn.execute(
            "SELECT category_id, year, name, group_id, sort_order, active FROM category_years"
            " WHERE year = ? ORDER BY sort_order, category_id",
            (year,),
        ).fetchall()
        return [_category(row) for row in rows]

    def category(self, year: int, category_id: int) -> CategoryVersion | None:
        row = self._db.conn.execute(
            "SELECT category_id, year, name, group_id, sort_order, active FROM category_years"
            " WHERE year = ? AND category_id = ?",
            (year, category_id),
        ).fetchone()
        return None if row is None else _category(row)

    def category_id_by_name(self, year: int, name: str) -> int | None:
        row = self._db.conn.execute(
            "SELECT category_id FROM category_years WHERE year = ? AND name_key = ?",
            (year, name_key(name)),
        ).fetchone()
        return None if row is None else row[0]

    def next_group_order(self, year: int) -> int:
        row = self._db.conn.execute(
            "SELECT coalesce(max(sort_order), 0) + 1 FROM group_years WHERE year = ?", (year,)
        ).fetchone()
        return row[0]

    def next_category_order(self, year: int) -> int:
        row = self._db.conn.execute(
            "SELECT coalesce(max(sort_order), 0) + 1 FROM category_years WHERE year = ?", (year,)
        ).fetchone()
        return row[0]

    def add_group(
        self,
        year: int,
        label: str,
        section: Section,
        sort_order: int,
        *,
        group_id: int | None = None,
    ) -> int:
        """A new identity, or a version of the existing `group_id`."""
        with self._db.transaction() as conn:
            if group_id is None:
                group_id = conn.execute("INSERT INTO groups DEFAULT VALUES").lastrowid
            conn.execute(
                "INSERT INTO group_years(group_id, year, label, section, sort_order)"
                " VALUES (?, ?, ?, ?, ?)",
                (group_id, year, label, section, sort_order),
            )
        return group_id

    def add_category(
        self,
        year: int,
        name: str,
        group_id: int,
        sort_order: int,
        *,
        category_id: int | None = None,
    ) -> int:
        """A new identity, or a version of the existing `category_id`."""
        with self._db.transaction() as conn:
            if category_id is None:
                category_id = conn.execute("INSERT INTO categories DEFAULT VALUES").lastrowid
            conn.execute(
                "INSERT INTO category_years"
                "(category_id, year, name, name_key, group_id, sort_order, active)"
                " VALUES (?, ?, ?, ?, ?, ?, 1)",
                (category_id, year, name, name_key(name), group_id, sort_order),
            )
        return category_id

    def save_group(self, version: GroupVersion) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE group_years SET label = ?, sort_order = ? WHERE group_id = ? AND year = ?",
                (version.label, version.sort_order, version.group_id, version.year),
            )

    def save_category(self, version: CategoryVersion) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE category_years"
                " SET name = ?, name_key = ?, group_id = ?, sort_order = ?, active = ?"
                " WHERE category_id = ? AND year = ?",
                (
                    version.name,
                    name_key(version.name),
                    version.group_id,
                    version.sort_order,
                    int(version.active),
                    version.category_id,
                    version.year,
                ),
            )

    def is_used(self, year: int, category_id: int) -> bool:
        row = self._db.conn.execute(
            "SELECT 1 FROM movements WHERE category_id = ? AND date >= ? AND date < ? LIMIT 1",
            (category_id, f"{year:04d}-01-01", f"{year + 1:04d}-01-01"),
        ).fetchone()
        return row is not None

    def delete_category(self, year: int, category_id: int) -> None:
        """Delete one year's version, then the identity if no year uses it."""
        with self._db.transaction() as conn:
            conn.execute(
                "DELETE FROM category_years WHERE category_id = ? AND year = ?",
                (category_id, year),
            )
            conn.execute(
                "DELETE FROM categories WHERE id = ? AND NOT EXISTS"
                " (SELECT 1 FROM category_years WHERE category_id = ?)",
                (category_id, category_id),
            )

    def clear_unused_years(self) -> None:
        with self._db.transaction() as conn:
            conn.execute(f"DELETE FROM category_years WHERE year NOT IN ({_MOVEMENT_YEARS})")
            conn.execute(f"DELETE FROM group_years WHERE year NOT IN ({_MOVEMENT_YEARS})")
            conn.execute(
                "DELETE FROM categories WHERE id NOT IN (SELECT category_id FROM category_years)"
            )
            conn.execute("DELETE FROM groups WHERE id NOT IN (SELECT group_id FROM group_years)")
