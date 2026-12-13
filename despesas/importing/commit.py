"""Write a reviewed statement preview into the database, in one transaction."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from despesas.importing.mapping import PreviewRow
from despesas.services.category_config import CategoryConfigService
from despesas.storage.batches import BatchRepository, ImportSource
from despesas.storage.database import Database
from despesas.storage.movements import MovementDraft, MovementRepository
from despesas.storage.years import YearRepository

CSV_SHEET = "csv"
DUPLICATE_DECISION = "Escolha se quer manter ou excluir o duplicado."


@dataclass(frozen=True)
class ImportResult:
    batch_id: int
    inserted: int
    skipped: int


class ImportRejected(Exception):
    """Nothing was written. `problems` maps each invalid row index to a Portuguese reason."""

    def __init__(self, problems: Mapping[int, str], message: str | None = None) -> None:
        self.problems = dict(problems)
        self.rows = tuple(sorted(self.problems))
        super().__init__(message or "A importação tem linhas por corrigir.")


def row_problem(row: PreviewRow) -> str | None:
    """Why a selected row cannot be imported as it stands, or None."""
    if row.issues:
        return row.issues[0]
    if row.date is None or row.cents is None or row.type is None or not row.description.strip():
        return "A linha tem campos por preencher."
    if row.duplicate_of is not None and row.duplicate_decision not in ("keep", "exclude"):
        return DUPLICATE_DECISION
    return None


def commit_import(
    db: Database,
    rows: Sequence[PreviewRow],
    *,
    file_name: str,
    file_digest: str,
    source_kind: str,
    sheet: str | None,
) -> ImportResult:
    """Insert the selected rows not excluded as duplicates. Any invalid row aborts the batch.

    Categories are checked in each row's own year, after `ensure_year` for that year.
    """
    if source_kind not in ("csv", "xlsx"):
        raise ValueError(f"Unknown source kind: {source_kind!r}")
    source_sheet = CSV_SHEET if source_kind == "csv" else sheet
    if not source_sheet:
        raise ValueError("Excel imports need the sheet name.")
    selected = [row for row in rows if row.selected]
    problems = {row.index: p for row in selected if (p := row_problem(row)) is not None}
    if problems:
        raise ImportRejected(problems)
    accepted = [row for row in selected if row.duplicate_decision != "exclude"]
    if not accepted:
        raise ImportRejected(
            {}, "Não há linhas para importar. Marque pelo menos uma linha que não seja excluída."
        )

    batches = BatchRepository(db)
    movements = MovementRepository(db)
    categories = CategoryConfigService(db, YearRepository(db))
    with db.transaction():
        for year in sorted({row.date.year for row in accepted}):
            categories.ensure_year(year)
        problems = {
            row.index: f"Escolha uma categoria de {row.date.year} ou Sem categoria"
            for row in accepted
            if not categories.is_available(row.category_id, row.date.year)
        }
        if problems:
            raise ImportRejected(problems)
        batch_id = batches.create("statement", file_name, file_digest)
        for row in accepted:
            draft = MovementDraft(
                row.date, row.description.strip(), row.cents, row.type, row.category_id
            )
            movement_id = movements.add(draft, batch_id=batch_id)
            batches.add_source(
                movement_id,
                batch_id,
                "statement",
                ImportSource(sheet=source_sheet, row=row.source_row, raw_value=row.raw_amount),
            )
        unselected = len(rows) - len(selected)
        excluded = len(selected) - len(accepted)
        batches.set_result(
            batch_id,
            {
                "source_kind": source_kind,
                "sheet": source_sheet,
                "inserted": len(accepted),
                "unselected": unselected,
                "excluded": excluded,
                "duplicates": [
                    {
                        "source_row": row.source_row,
                        "duplicate_of": row.duplicate_of,
                        "decision": row.duplicate_decision,
                    }
                    for row in rows
                    if row.duplicate_of is not None and row.duplicate_decision is not None
                ],
                "excluded_problems": [
                    {"source_row": row.source_row, "issues": list(row.issues)}
                    for row in rows
                    if not row.selected and row.issues
                ],
            },
        )
    return ImportResult(batch_id, len(accepted), unselected + excluded)
