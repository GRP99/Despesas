"""Writes a reviewed workbook migration into an empty database, in one transaction."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace

from despesas.domain.layout import Section
from despesas.domain.movement_types import INCOME_TYPES, MovementType
from despesas.domain.names import name_key
from despesas.migration.plan import (
    IdentityDecision,
    MigrationReview,
    PlannedMovement,
    Resolution,
    evaluate_migration,
    opening_date,
)
from despesas.migration.workbook_reader import CategorySheet, SourceRow, WorkbookSnapshot
from despesas.services.category_config import CategoryConfigService
from despesas.storage.adjustments import AdjustmentRepository, NewAdjustment
from despesas.storage.batches import BatchRepository, ImportSource
from despesas.storage.database import Database
from despesas.storage.movements import MovementRepository
from despesas.storage.years import YearRepository

DEFAULT_FILE_NAME = "Despesas.xlsm"
NEW_CATEGORIES_GROUP = "Novas categorias"
OPENING_REASON = "Saldo inicial do livro"


@dataclass(frozen=True)
class CommitResult:
    batch_id: int
    movements: int
    adjustments: int
    excluded: int
    years: tuple[int, ...]


class AlreadyMigrated(Exception):
    """This workbook was migrated before. `result` holds the earlier counts."""

    def __init__(self, result: CommitResult) -> None:
        self.result = result
        super().__init__(
            f"Este livro já foi migrado: {result.movements} movimentos,"
            f" {result.adjustments} ajustes e {result.excluded} linhas excluídas."
            " Nada foi alterado."
        )


class MigrationNotAllowed(Exception):
    """The database is not empty, or the review still has unresolved issues."""


def commit_migration(
    db: Database,
    snapshot: WorkbookSnapshot,
    resolutions: Sequence[Resolution],
    *,
    file_name: str = DEFAULT_FILE_NAME,
    _after_row: Callable[[int], None] | None = None,
) -> CommitResult:
    review = evaluate_migration(snapshot, resolutions)
    batches = BatchRepository(db)
    with db.transaction():
        earlier = batches.migration_result(snapshot.digest)
        if earlier is not None:
            raise AlreadyMigrated(_stored_result(*earlier))
        if batches.has_records():
            raise MigrationNotAllowed(
                "A base de dados já tem dados. A migração só é feita numa base de dados vazia."
            )
        if not review.can_commit or any(p.draft is None for p in review.planned):
            open_count = len(review.unresolved)
            noun = "questão" if open_count == 1 else "questões"
            raise MigrationNotAllowed(f"A migração tem {open_count} {noun} por resolver.")
        years_repo = YearRepository(db)
        categories = CategoryConfigService(db, years_repo)
        categories.clear_unused_years()
        batch_id = batches.create("migration", file_name, snapshot.digest)
        years = _years(snapshot, review)
        for year in years:
            years_repo.ensure(year)
        _configure_categories(categories, snapshot.category_sheets, review.identities, years)
        new_names = _new_category_keys(resolutions)
        movements = _insert_movements(
            db, categories, review.planned, new_names, batch_id, _after_row
        )
        adjustments = _insert_adjustments(db, snapshot, review, batch_id)
        result = CommitResult(batch_id, movements, adjustments, len(review.excluded), years)
        batches.set_result(batch_id, _result_json(result, review, resolutions))
    return result


def _stored_result(batch_id: int, data: Mapping) -> CommitResult:
    counts = data.get("counts", {})
    return CommitResult(
        batch_id=batch_id,
        movements=counts.get("movements", 0),
        adjustments=counts.get("adjustments", 0),
        excluded=counts.get("excluded", 0),
        years=tuple(counts.get("years", ())),
    )


def _years(snapshot: WorkbookSnapshot, review: MigrationReview) -> tuple[int, ...]:
    """Annual and movement sheet years, Categorias years and the years of planned dates."""
    years = {key.year for key in snapshot.expected.values if key.area == "annual"}
    years |= {row.year for row in snapshot.rows}
    years |= {sheet.year for sheet in snapshot.category_sheets}
    years |= {p.draft.date.year for p in review.planned if p.draft is not None}
    return tuple(sorted(years))


# Categories


_GroupKey = tuple[Section, str]  # (section, name_key): one label may sit in both sections
_LinkKey = tuple[int, str, Section | None, str]  # (year, kind, section, name_key)


@dataclass(frozen=True)
class _SheetIds:
    """Identity ids of one configured Categorias year: groups by (section, name_key),
    categories by name_key."""

    groups: Mapping[_GroupKey, int]
    categories: Mapping[str, int]


def _configure_categories(
    categories: CategoryConfigService,
    sheets: Sequence[CategorySheet],
    identities: Sequence[IdentityDecision],
    years: Sequence[int],
) -> None:
    """The first Categorias year first, so earlier years can copy it. Then later years in order."""
    by_year = {sheet.year: sheet for sheet in sheets}
    if not by_year:
        for year in years:
            categories.ensure_year(year)
        return
    links = {(d.year, d.kind, d.section, name_key(d.name)): d.same_as for d in identities}
    first = min(by_year)
    previous = _apply_sheet(categories, by_year[first], links, _SheetIds({}, {}))
    for year in years:
        if year < first:
            categories.ensure_year(year, template_year=first)
    for year in years:
        if year <= first:
            continue
        if year in by_year:
            previous = _apply_sheet(categories, by_year[year], links, previous)
        else:
            categories.ensure_year(year)


def _apply_sheet(
    categories: CategoryConfigService,
    sheet: CategorySheet,
    links: Mapping[_LinkKey, str | None],
    previous: _SheetIds,
) -> _SheetIds:
    """Groups and categories in sheet order. A repeated name keeps its first occurrence."""
    groups: dict[_GroupKey, int] = {}
    names: dict[str, int] = {}

    for item in sheet.categories:
        group_key = (item.section, name_key(item.group))
        if group_key not in groups:
            same_as = links.get((sheet.year, "group", item.section, group_key[1]))
            groups[group_key] = categories.add_group(
                sheet.year,
                item.group,
                item.section,
                group_id=(
                    None if same_as is None else previous.groups[(item.section, name_key(same_as))]
                ),
            )
        key = name_key(item.name)
        if key not in names:
            same_as = links.get((sheet.year, "category", None, key))
            names[key] = categories.add_category(
                sheet.year,
                item.name,
                groups[group_key],
                category_id=None if same_as is None else previous.categories[name_key(same_as)],
            )
    return _SheetIds(groups, names)


def _new_category_keys(resolutions: Sequence[Resolution]) -> frozenset[str]:
    """Issue keys `category:{year}:{name_key}` the user resolved with `new`."""
    return frozenset(
        item.issue_key
        for item in resolutions
        if item.issue_key.startswith("category:") and item.choice == "new"
    )


class _CategoryIds:
    """Category ids by year and name. A name missing from the year's layout must come from a
    `new` decision: it is created in the "Novas categorias" group, one identity per name."""

    def __init__(self, categories: CategoryConfigService, new_names: frozenset[str]) -> None:
        self._categories = categories
        self._new_names = new_names
        self._by_year: dict[int, dict[str, int]] = {}
        self._new_groups: dict[tuple[int, Section], int] = {}
        self._group_identity: dict[Section, int] = {}
        self._category_identity: dict[str, int] = {}

    def get(self, year: int, name: str, kind: MovementType) -> int:
        ids = self._by_year.get(year)
        if ids is None:
            ids = self._by_year[year] = {
                name_key(category.name): category.category_id
                for group in self._categories.layout(year).groups
                for category in group.categories
            }
        key = name_key(name)
        if key not in ids:
            if f"category:{year}:{key}" not in self._new_names:
                raise RuntimeError(
                    f'A categoria "{name}" não existe em {year} e não tem decisão "new":'
                    " o plano e a migração não coincidem."
                )
            ids[key] = self._create(year, name, "income" if kind in INCOME_TYPES else "expenses")
        return ids[key]

    def _create(self, year: int, name: str, section: Section) -> int:
        group_id = self._new_groups.get((year, section))
        if group_id is None:
            group_id = self._categories.add_group(
                year, NEW_CATEGORIES_GROUP, section, group_id=self._group_identity.get(section)
            )
            self._new_groups[(year, section)] = self._group_identity[section] = group_id
        key = name_key(name)
        category_id = self._categories.add_category(
            year, name, group_id, category_id=self._category_identity.get(key)
        )
        self._category_identity[key] = category_id
        return category_id


# Movements and adjustments


def _insert_movements(
    db: Database,
    categories: CategoryConfigService,
    planned: Sequence[PlannedMovement],
    new_names: frozenset[str],
    batch_id: int,
    after_row: Callable[[int], None] | None,
) -> int:
    movements, batches = MovementRepository(db), BatchRepository(db)
    category_ids = _CategoryIds(categories, new_names)
    for count, item in enumerate(planned, start=1):
        draft = item.draft
        if item.category_name is not None:
            category_id = category_ids.get(draft.date.year, item.category_name, draft.type)
            draft = replace(draft, category_id=category_id)
        movement_id = movements.add(draft, batch_id=batch_id, legacy_type=item.legacy_type)
        batches.add_source(movement_id, batch_id, "migration", _source(item.source))
        if after_row is not None:
            after_row(count)
    return len(planned)


def _source(row: SourceRow) -> ImportSource:
    """`raw_value` is the original amount text: the formula, else the cached value."""
    if row.formula is not None:
        raw_value: str | None = row.formula
    else:
        raw_value = None if row.cached_value is None else str(row.cached_value)
    return ImportSource(
        sheet=row.sheet,
        row=row.row,
        raw_type=row.raw_type,
        raw_category=row.raw_category,
        raw_value=raw_value,
        formula=row.formula,
    )


def _insert_adjustments(
    db: Database, snapshot: WorkbookSnapshot, review: MigrationReview, batch_id: int
) -> int:
    """Openings dated Dec 31 before the first workbook year, then the review's corrections."""
    repo = AdjustmentRepository(db)
    start = opening_date(snapshot)
    added = 0
    for opening in review.openings:
        if start is None or opening.cents is None:
            raise RuntimeError(
                f"O saldo inicial de {opening.account} não tem data ou valor:"
                " o plano e a migração não coincidem."
            )
        adjustment = NewAdjustment(
            start, opening.account, opening.cents, "opening", OPENING_REASON, opening.source
        )
        repo.add(adjustment, batch_id=batch_id)
        added += 1
    for correction in review.corrections:
        repo.add(correction, batch_id=batch_id)
        added += 1
    return added


def _result_json(
    result: CommitResult, review: MigrationReview, resolutions: Sequence[Resolution]
) -> dict:
    return {
        "counts": {
            "movements": result.movements,
            "adjustments": result.adjustments,
            "excluded": result.excluded,
            "years": list(result.years),
        },
        "resolutions": [
            {
                "issue_key": item.issue_key,
                "choice": item.choice,
                "value": item.value,
                "reason": item.reason,
                "effective_date": (
                    None if item.effective_date is None else item.effective_date.isoformat()
                ),
                "cents": item.cents,
            }
            for item in resolutions
        ],
        "excluded": [
            {"sheet": item.sheet, "row": item.row, "reason": item.reason}
            for item in review.excluded
        ],
        "accepted": [
            {**asdict(item.key), "cents": item.cents, "reason": item.reason}
            for item in review.accepted
        ],
        "sheet_summaries": [asdict(summary) for summary in review.sheet_summaries],
    }
