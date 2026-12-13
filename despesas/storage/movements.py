"""Movement rows: add, read, edit, delete, search and ledger export."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum

from despesas.domain.money import check_year
from despesas.domain.movement_types import LedgerEntry, MovementType
from despesas.storage.database import Database


@dataclass(frozen=True)
class MovementDraft:
    date: date
    description: str
    cents: int
    type: MovementType
    category_id: int | None = None


@dataclass(frozen=True)
class StoredMovement(MovementDraft):
    id: int = 0
    version: int = 1
    category_name: str | None = None
    """Name of the category in the year of `date`."""


@dataclass(frozen=True)
class MovementFilter:
    year: int | None = None
    month: int | None = None
    date_from: date | None = None
    date_to: date | None = None
    text: str | None = None
    type: MovementType | None = None
    category_id: int | None = None
    uncategorized_only: bool = False


class SortKey(StrEnum):
    DATE = "date"
    DESCRIPTION = "description"
    AMOUNT = "cents"
    TYPE = "type"


@dataclass(frozen=True)
class SortSpec:
    key: SortKey = SortKey.DATE
    descending: bool = True


@dataclass(frozen=True)
class PageRequest:
    page: int
    size: int


@dataclass(frozen=True)
class MovementPage:
    rows: tuple[StoredMovement, ...]
    total_count: int
    total_cents: int


class StaleEditError(Exception):
    """The movement changed or disappeared since it was read."""

    def __init__(
        self,
        message: str = "O movimento foi alterado ou apagado entretanto. Recarregue e tente de novo.",
    ) -> None:
        super().__init__(message)


_SORT_COLUMNS: dict[SortKey, str] = {
    SortKey.DATE: "m.date",
    SortKey.DESCRIPTION: "fold(m.description)",
    SortKey.AMOUNT: "m.cents",
    SortKey.TYPE: "m.type",
}

_SELECT = """
    SELECT m.id, m.date, m.description, m.cents, m.type, m.category_id, m.version,
           cy.name AS category_name
    FROM movements m
    LEFT JOIN category_years cy
      ON cy.category_id = m.category_id
     AND cy.year = CAST(substr(m.date, 1, 4) AS INTEGER)
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _year_start(year: int) -> str:
    return f"{year:04d}-01-01"


def _stored(row) -> StoredMovement:
    return StoredMovement(
        date=date.fromisoformat(row["date"]),
        description=row["description"],
        cents=row["cents"],
        type=MovementType(row["type"]),
        category_id=row["category_id"],
        id=row["id"],
        version=row["version"],
        category_name=row["category_name"],
    )


def _values(draft: MovementDraft) -> tuple:
    check_year(draft.date)
    return (
        draft.date.isoformat(),
        draft.description,
        draft.cents,
        MovementType(draft.type).value,
        draft.category_id,
    )


def _where(flt: MovementFilter) -> tuple[str, list]:
    clauses: list[str] = []
    params: list = []
    if flt.year is not None and flt.month is not None:
        start = date(flt.year, flt.month, 1)
        end = date(flt.year + (flt.month == 12), flt.month % 12 + 1, 1)
        clauses.append("m.date >= ? AND m.date < ?")
        params += [start.isoformat(), end.isoformat()]
    elif flt.year is not None:
        clauses.append("m.date >= ? AND m.date < ?")
        params += [_year_start(flt.year), _year_start(flt.year + 1)]
    elif flt.month is not None:
        clauses.append("substr(m.date, 6, 2) = ?")
        params.append(f"{flt.month:02d}")
    if flt.date_from is not None:
        clauses.append("m.date >= ?")
        params.append(flt.date_from.isoformat())
    if flt.date_to is not None:
        clauses.append("m.date <= ?")
        params.append(flt.date_to.isoformat())
    if flt.text and flt.text.strip():
        clauses.append("fold(m.description) LIKE '%' || fold(?) || '%' ESCAPE '\\'")
        params.append(_escape_like(flt.text.strip()))
    if flt.type is not None:
        clauses.append("m.type = ?")
        params.append(MovementType(flt.type).value)
    if flt.category_id is not None:
        clauses.append("m.category_id = ?")
        params.append(flt.category_id)
    if flt.uncategorized_only:
        clauses.append("m.category_id IS NULL")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    return where, params


class MovementRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(
        self,
        draft: MovementDraft,
        *,
        batch_id: int | None = None,
        legacy_type: str | None = None,
    ) -> int:
        values = _values(draft)
        now = _now()
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO movements(date, description, cents, type, category_id,"
                " batch_id, legacy_type, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*values, batch_id, legacy_type, now, now),
            )
        return cursor.lastrowid

    def get(self, movement_id: int) -> StoredMovement | None:
        row = self._db.conn.execute(_SELECT + " WHERE m.id = ?", (movement_id,)).fetchone()
        return None if row is None else _stored(row)

    def update(
        self, movement_id: int, draft: MovementDraft, expected_version: int
    ) -> StoredMovement:
        values = _values(draft)
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE movements SET date = ?, description = ?, cents = ?, type = ?,"
                " category_id = ?, version = version + 1, updated_at = ?"
                " WHERE id = ? AND version = ?",
                (*values, _now(), movement_id, expected_version),
            )
            if cursor.rowcount != 1:
                raise StaleEditError()
            return self.get(movement_id)

    def delete(self, movement_id: int, expected_version: int) -> None:
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM movements WHERE id = ? AND version = ?",
                (movement_id, expected_version),
            )
            if cursor.rowcount != 1:
                raise StaleEditError()

    def search(
        self,
        flt: MovementFilter,
        page: PageRequest | None = None,
        sort: SortSpec = SortSpec(),
    ) -> MovementPage:
        where, params = _where(flt)
        conn = self._db.conn
        count, total = conn.execute(
            "SELECT count(*), coalesce(sum(m.cents), 0) FROM movements m" + where, params
        ).fetchone()
        direction = "DESC" if sort.descending else "ASC"
        sql = f"{_SELECT}{where} ORDER BY {_SORT_COLUMNS[SortKey(sort.key)]} {direction}, m.id DESC"
        if page is not None:
            if page.page < 1 or page.size < 1:
                raise ValueError("A página e o tamanho da página têm de ser positivos.")
            sql += " LIMIT ? OFFSET ?"
            params = [*params, page.size, (page.page - 1) * page.size]
        rows = conn.execute(sql, params).fetchall()
        return MovementPage(tuple(_stored(row) for row in rows), count, total)

    def ledger_entries(self) -> list[LedgerEntry]:
        rows = self._db.conn.execute(
            "SELECT date, type, cents, category_id FROM movements ORDER BY date, id"
        ).fetchall()
        return [
            LedgerEntry(
                date.fromisoformat(row["date"]),
                MovementType(row["type"]),
                row["cents"],
                row["category_id"],
            )
            for row in rows
        ]
