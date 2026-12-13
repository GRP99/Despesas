"""Flag preview rows that repeat a stored movement or an earlier row of the same statement."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from despesas.domain.movement_types import MovementType
from despesas.domain.names import fold
from despesas.importing.mapping import PreviewRow
from despesas.storage.movements import StoredMovement

DuplicateKey = tuple[date, str, int, MovementType]


def duplicate_key(when: date, description: str, cents: int, kind: MovementType) -> DuplicateKey:
    """Descriptions compare folded, with whitespace runs (line breaks too) as one space."""
    return when, " ".join(fold(description).split()), cents, MovementType(kind)


def mark_duplicates(rows: list[PreviewRow], existing: Iterable[StoredMovement]) -> None:
    """Set `duplicate_of` on every row and clear `duplicate_decision`.

    `duplicate_of` is the id of the matching stored movement, or `-(index + 1)` of the earlier
    preview row it repeats, or None. Flagged rows need a keep/exclude decision before commit.
    Rows without a date, amount or type are never flagged.
    """
    stored: dict[DuplicateKey, int] = {}
    for movement in existing:
        key = duplicate_key(movement.date, movement.description, movement.cents, movement.type)
        stored.setdefault(key, movement.id)
    earlier: dict[DuplicateKey, int] = {}
    for row in rows:
        row.duplicate_of, row.duplicate_decision = None, None
        if row.date is None or row.cents is None or row.type is None:
            continue
        key = duplicate_key(row.date, row.description, row.cents, row.type)
        if key in stored:
            row.duplicate_of = stored[key]
        elif key in earlier:
            row.duplicate_of = -(earlier[key] + 1)
        else:
            earlier[key] = row.index
