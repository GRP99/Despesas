"""Opening balances and balance corrections."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from despesas.domain.money import check_year
from despesas.domain.movement_types import Account, Adjustment
from despesas.storage.database import Database

AdjustmentKind = Literal["opening", "correction"]


@dataclass(frozen=True)
class NewAdjustment:
    date: date
    account: Account
    cents: int
    kind: AdjustmentKind
    reason: str
    provenance: str


@dataclass(frozen=True)
class StoredAdjustment:
    id: int
    date: date
    account: Account
    cents: int
    kind: AdjustmentKind
    reason: str
    provenance: str
    batch_id: int | None


class AdjustmentRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, adjustment: NewAdjustment, *, batch_id: int | None = None) -> int:
        check_year(adjustment.date)
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO adjustments(date, account, cents, kind, reason, provenance, batch_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    adjustment.date.isoformat(),
                    Account(adjustment.account).value,
                    adjustment.cents,
                    adjustment.kind,
                    adjustment.reason,
                    adjustment.provenance,
                    batch_id,
                ),
            )
        return cursor.lastrowid

    def list(self) -> list[StoredAdjustment]:
        rows = self._db.conn.execute(
            "SELECT id, date, account, cents, kind, reason, provenance, batch_id"
            " FROM adjustments ORDER BY date, id"
        ).fetchall()
        return [
            StoredAdjustment(
                id=row["id"],
                date=date.fromisoformat(row["date"]),
                account=Account(row["account"]),
                cents=row["cents"],
                kind=row["kind"],
                reason=row["reason"],
                provenance=row["provenance"],
                batch_id=row["batch_id"],
            )
            for row in rows
        ]

    def as_domain(self) -> list[Adjustment]:
        return [Adjustment(item.date, item.account, item.cents) for item in self.list()]
