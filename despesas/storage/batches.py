"""Import batches and the source cell of each imported movement."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from despesas.storage.database import Database

BatchKind = Literal["migration", "statement"]


@dataclass(frozen=True)
class ImportSource:
    sheet: str | None
    row: int | None
    raw_type: str | None = None
    raw_category: str | None = None
    raw_value: str | None = None
    formula: str | None = None


class BatchRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def migration_result(self, digest: str) -> tuple[int, dict] | None:
        """The batch id and decoded result of an earlier migration of this file."""
        row = self._db.conn.execute(
            "SELECT id, result_json FROM import_batches"
            " WHERE kind = 'migration' AND file_digest = ?",
            (digest,),
        ).fetchone()
        if row is None:
            return None
        return row["id"], json.loads(row["result_json"] or "{}")

    def migration_results(self) -> list[tuple[int, dict]]:
        """The id and decoded result of every migration batch, oldest first."""
        rows = self._db.conn.execute(
            "SELECT id, result_json FROM import_batches WHERE kind = 'migration' ORDER BY id"
        ).fetchall()
        return [(row["id"], json.loads(row["result_json"] or "{}")) for row in rows]

    def has_records(self) -> bool:
        """Any movement, adjustment or import batch. Category configurations do not count."""
        row = self._db.conn.execute(
            "SELECT EXISTS (SELECT 1 FROM movements)"
            " OR EXISTS (SELECT 1 FROM adjustments)"
            " OR EXISTS (SELECT 1 FROM import_batches)"
        ).fetchone()
        return bool(row[0])

    def create(self, kind: BatchKind, file_name: str, file_digest: str) -> int:
        imported_at = datetime.now(UTC).isoformat(timespec="seconds")
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO import_batches(kind, file_name, file_digest, imported_at)"
                " VALUES (?, ?, ?, ?)",
                (kind, file_name, file_digest, imported_at),
            )
        return cursor.lastrowid

    def add_source(
        self, movement_id: int, batch_id: int, kind: BatchKind, source: ImportSource
    ) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO import_sources(movement_id, batch_id, kind, sheet, row, raw_type,"
                " raw_category, raw_value, formula) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    movement_id,
                    batch_id,
                    kind,
                    source.sheet,
                    source.row,
                    source.raw_type,
                    source.raw_category,
                    source.raw_value,
                    source.formula,
                ),
            )

    def set_result(self, batch_id: int, result: object) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE import_batches SET result_json = ? WHERE id = ?",
                (json.dumps(result, ensure_ascii=False), batch_id),
            )
