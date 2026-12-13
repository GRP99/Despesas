"""One set of repositories and services sharing a database."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from despesas.services.category_config import CategoryConfigService
from despesas.services.movements import MovementService
from despesas.services.report_service import ReportService
from despesas.services.staging import StagingStore
from despesas.storage.adjustments import AdjustmentRepository
from despesas.storage.database import Database
from despesas.storage.movements import MovementRepository
from despesas.storage.years import YearRepository


@dataclass(frozen=True)
class Services:
    db: Database
    years: YearRepository
    adjustments: AdjustmentRepository
    categories: CategoryConfigService
    movements: MovementService
    movement_repo: MovementRepository
    reports: ReportService
    staging: StagingStore | None = None


def build_services(
    db: Database,
    clock: Callable[[], date] = date.today,
    *,
    staging_dir: Path | None = None,
) -> Services:
    years = YearRepository(db)
    adjustments = AdjustmentRepository(db)
    categories = CategoryConfigService(db, years)
    movement_repo = MovementRepository(db)
    return Services(
        db=db,
        years=years,
        adjustments=adjustments,
        categories=categories,
        movements=MovementService(db, movement_repo, categories),
        movement_repo=movement_repo,
        reports=ReportService(movement_repo, adjustments, categories, years, clock),
        staging=None if staging_dir is None else StagingStore(staging_dir),
    )
