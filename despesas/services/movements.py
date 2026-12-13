"""Rules for creating and editing movements."""

from __future__ import annotations

from despesas.domain.money import check_year
from despesas.services.category_config import CategoryConfigService
from despesas.storage.database import Database
from despesas.storage.movements import (
    MovementDraft,
    MovementRepository,
    StaleEditError,
    StoredMovement,
)


class CategoryNotAvailable(ValueError):
    """The category is missing or archived in the year of the movement."""


def _not_available(year: int) -> CategoryNotAvailable:
    return CategoryNotAvailable(f"A categoria escolhida não está disponível em {year}.")


class MovementService:
    """Saves register the movement's year in the same transaction, so a failed save adds no year."""

    def __init__(
        self, db: Database, repo: MovementRepository, categories: CategoryConfigService
    ) -> None:
        self._db = db
        self._repo = repo
        self._categories = categories

    def create(self, draft: MovementDraft) -> int:
        year = check_year(draft.date).year
        with self._db.transaction():
            self._categories.ensure_year(year)
            if not self._categories.is_available(draft.category_id, year):
                raise _not_available(year)
            return self._repo.add(draft)

    def edit(self, movement_id: int, draft: MovementDraft, expected_version: int) -> StoredMovement:
        year = check_year(draft.date).year
        with self._db.transaction():
            current = self._repo.get(movement_id)
            if current is None or current.version != expected_version:
                raise StaleEditError()
            self._categories.ensure_year(year)
            unchanged = draft.category_id == current.category_id and year == current.date.year
            if not unchanged and not self._categories.is_available(draft.category_id, year):
                raise _not_available(year)
            return self._repo.update(movement_id, draft, expected_version)
