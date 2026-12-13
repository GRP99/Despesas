"""Named column mappings for recurring statement imports."""

from __future__ import annotations

import json
from dataclasses import asdict

from despesas.importing.mapping import ColumnMapping
from despesas.storage.database import Database


class ProfileRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def save(self, name: str, mapping: ColumnMapping) -> None:
        """Store the mapping under `name`, replacing any profile with the same name."""
        name = _clean(name)
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO import_profiles(name, mapping_json) VALUES (?, ?)"
                " ON CONFLICT(name) DO UPDATE SET mapping_json = excluded.mapping_json",
                (name, json.dumps(asdict(mapping), ensure_ascii=False)),
            )

    def list(self) -> list[str]:
        rows = self._db.conn.execute(
            "SELECT name FROM import_profiles ORDER BY fold(name), name"
        ).fetchall()
        return [row["name"] for row in rows]

    def get(self, name: str) -> ColumnMapping | None:
        row = self._db.conn.execute(
            "SELECT mapping_json FROM import_profiles WHERE name = ?", (name.strip(),)
        ).fetchone()
        return None if row is None else ColumnMapping(**json.loads(row["mapping_json"]))

    def delete(self, name: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM import_profiles WHERE name = ?", (name.strip(),))


def _clean(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("O nome do perfil é obrigatório.")
    return name
