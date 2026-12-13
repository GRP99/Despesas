"""Reports built from stored movements and adjustments."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from despesas.domain.reports import (
    AnnualReport,
    CategoryReport,
    GeneralReport,
    build_annual_report,
    build_category_report,
    build_general_report,
)
from despesas.domain.timeline import Timeline, build_timeline
from despesas.services.category_config import CategoryConfigService
from despesas.storage.adjustments import AdjustmentRepository, StoredAdjustment
from despesas.storage.movements import MovementRepository
from despesas.storage.years import YearRepository


class ReportService:
    def __init__(
        self,
        movements: MovementRepository,
        adjustments: AdjustmentRepository,
        categories: CategoryConfigService,
        years: YearRepository,
        clock: Callable[[], date],
    ) -> None:
        self._movements = movements
        self._adjustments = adjustments
        self._categories = categories
        self._years = years
        self._clock = clock

    def _timeline(self) -> Timeline:
        return build_timeline(self._movements.ledger_entries(), self._adjustments.as_domain())

    def annual(self, year: int) -> AnnualReport:
        return build_annual_report(self._timeline(), year)

    def general(self) -> GeneralReport:
        timeline = self._timeline()
        if not timeline.years:
            return GeneralReport(())
        known = self._years.selectable(self._clock())
        return build_general_report(timeline, range(min(known), max(known) + 1))

    def adjustments_for(self, year: int) -> list[StoredAdjustment]:
        opening_date = date(year - 1, 12, 31)
        return [
            item
            for item in self._adjustments.list()
            if item.date.year == year or (item.kind == "opening" and item.date == opening_date)
        ]

    def categories(self, year: int) -> CategoryReport:
        self._categories.ensure_year(year)
        return build_category_report(
            year, self._categories.layout(year), self._movements.ledger_entries()
        )
