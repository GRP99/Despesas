"""Monthly flows and carried-forward balances built from ledger entries."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from despesas.domain.movement_types import (
    INVESTMENT_TYPES,
    PRODUCTS,
    Account,
    Adjustment,
    LedgerEntry,
    MovementType,
    effects,
)

_FLOW_FIELDS: dict[MovementType, str] = {
    MovementType.RBC: "income_bank",
    MovementType.RCR: "income_cr",
    MovementType.DBC: "expense_bank",
    MovementType.DCR: "expense_cr",
}


def _frozen_balances(balances: Mapping[Account, int]) -> Mapping[Account, int]:
    return MappingProxyType({account: balances.get(account, 0) for account in Account})


_ZERO_BALANCES = _frozen_balances({})


@dataclass(frozen=True)
class MonthFigures:
    income_bank: int
    income_cr: int
    expense_bank: int
    expense_cr: int
    invested: int
    closing: Mapping[Account, int]

    @property
    def income(self) -> int:
        return self.income_bank + self.income_cr

    @property
    def expenses(self) -> int:
        return self.expense_bank + self.expense_cr

    @property
    def profit(self) -> int:
        return self.income + self.expenses

    @property
    def available(self) -> int:
        return self.closing[Account.BANK] + self.closing[Account.CR]

    @property
    def investments_total(self) -> int:
        return sum(self.closing[product] for product in PRODUCTS)

    @property
    def wealth(self) -> int:
        return self.available + self.investments_total

    @property
    def invested_bank_flow(self) -> int:
        return -self.invested


def _quiet_month(closing: Mapping[Account, int]) -> MonthFigures:
    return MonthFigures(0, 0, 0, 0, 0, closing)


def _month_index(year: int, month: int) -> int:
    if not 1 <= month <= 12:
        raise ValueError(f"Invalid month: {month}")
    return year * 12 + month - 1


class Timeline:
    def __init__(self, years: tuple[int, ...], start: int, months: tuple[MonthFigures, ...]):
        self.years = years
        self._start = start
        self._months = months

    def month(self, year: int, month: int) -> MonthFigures:
        offset = _month_index(year, month) - self._start
        if not self._months or offset < 0:
            return _quiet_month(_ZERO_BALANCES)
        if offset >= len(self._months):
            return _quiet_month(self._months[-1].closing)
        return self._months[offset]

    def opening(self, year: int) -> Mapping[Account, int]:
        return self.month(year - 1, 12).closing


def build_timeline(entries: Iterable[LedgerEntry], adjustments: Iterable[Adjustment]) -> Timeline:
    flows: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    deltas: dict[int, dict[Account, int]] = defaultdict(lambda: defaultdict(int))
    years: set[int] = set()
    for entry in entries:
        index = _month_index(entry.date.year, entry.date.month)
        years.add(entry.date.year)
        if entry.type in INVESTMENT_TYPES:
            flows[index]["invested"] -= entry.cents
        else:
            flows[index][_FLOW_FIELDS[entry.type]] += entry.cents
        for account, cents in effects(entry.type, entry.cents).items():
            deltas[index][account] += cents
    for adjustment in adjustments:
        index = _month_index(adjustment.date.year, adjustment.date.month)
        deltas[index][adjustment.account] += adjustment.cents
    indexes = flows.keys() | deltas.keys()
    if not indexes:
        return Timeline((), 0, ())
    start, end = min(indexes), max(indexes)
    balances = dict.fromkeys(Account, 0)
    months = []
    for index in range(start, end + 1):
        for account, cents in deltas.get(index, {}).items():
            balances[account] += cents
        month_flows = flows.get(index, {})
        months.append(
            MonthFigures(
                income_bank=month_flows.get("income_bank", 0),
                income_cr=month_flows.get("income_cr", 0),
                expense_bank=month_flows.get("expense_bank", 0),
                expense_cr=month_flows.get("expense_cr", 0),
                invested=month_flows.get("invested", 0),
                closing=_frozen_balances(balances),
            )
        )
    return Timeline(tuple(sorted(years)), start, tuple(months))
