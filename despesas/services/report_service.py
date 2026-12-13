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
        adjustment_years = {_report_year(item) for item in self._adjustments.list()}
        if not timeline.years and not adjustment_years:
            return GeneralReport(())
        known = set(self._years.selectable(self._clock())) | adjustment_years
        return build_general_report(timeline, range(min(known), max(known) + 1))

    def adjustments_for(self, year: int) -> list[StoredAdjustment]:
        opening_date = date(year - 1, 12, 31)
        return [
            item
            for item in self._adjustments.list()
            if item.date.year == year or (item.kind == "opening" and item.date == opening_date)
        ]

    def categories(self, year: int) -> CategoryReport:
        """An unconfigured year shows the categories it would inherit. Writes nothing."""
        return build_category_report(
            year, self._categories.preview_layout(year), self._movements.ledger_entries()
        )


def _report_year(adjustment: StoredAdjustment) -> int:
    """An opening dated 31 December opens the following year."""
    when = adjustment.date
    if adjustment.kind == "opening" and (when.month, when.day) == (12, 31):
        return when.year + 1
    return when.year
