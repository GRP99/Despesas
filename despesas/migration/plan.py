"""Stateless review of a workbook migration: planned rows, decisions still needed, discrepancies."""

from __future__ import annotations

import calendar
import difflib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from enum import StrEnum
from itertools import pairwise
from typing import Literal

from despesas.domain.layout import Section
from despesas.domain.money import DateError, check_year, format_eur, format_pt_date, to_cents
from despesas.domain.movement_types import Account, Adjustment, LedgerEntry, MovementType
from despesas.domain.names import clean_name, fold, name_key
from despesas.domain.timeline import MonthFigures, Timeline, build_timeline
from despesas.migration.formula import FormulaError, evaluate_arithmetic
from despesas.migration.legacy_types import LEGACY_TYPE_MAP, PROPOSED_TYPE_MAP
from despesas.migration.report_sheets import ValueKey
from despesas.migration.workbook_reader import (
    CategorySheet,
    ManualAdjustmentCandidate,
    OpeningCandidate,
    SourceRow,
    WorkbookSnapshot,
)
from despesas.storage.adjustments import NewAdjustment
from despesas.storage.movements import MovementDraft


class IssueKind(StrEnum):
    MISSING_TYPE = "missing_type"
    UNKNOWN_TYPE = "unknown_type"
    PROPOSED_TYPE = "proposed_type"
    FORMULA = "formula"
    ROUNDING = "rounding"
    MISSING_AMOUNT = "missing_amount"
    MISSING_DATE = "missing_date"
    YEAR_MISMATCH = "year_mismatch"
    UNMATCHED_CATEGORY = "unmatched_category"
    CATEGORY_IDENTITY = "category_identity"
    CATEGORY_SHEET = "category_sheet"
    MANUAL_ADJUSTMENT = "manual_adjustment"
    OPENING = "opening"
    DISCREPANCY = "discrepancy"
    SHEET_LAYOUT = "sheet_layout"


@dataclass(frozen=True)
class Issue:
    """An issue without options is a note: it is listed but never blocks the commit."""

    key: str
    kind: IssueKind
    sheet: str
    row: int | None
    message_pt: str
    options: tuple[str, ...]
    suggestions: tuple[str, ...] = ()
    rows: int = 1  # how many source rows the decision covers


@dataclass(frozen=True)
class Resolution:
    issue_key: str
    choice: str
    value: str | None = None
    reason: str | None = None
    effective_date: date | None = None
    cents: int | None = None


@dataclass(frozen=True)
class PlannedMovement:
    source: SourceRow
    draft: MovementDraft | None  # None while a decision on the row is missing
    legacy_type: str | None
    category_name: str | None


@dataclass(frozen=True)
class ExcludedRow:
    sheet: str
    row: int
    reason: str


@dataclass(frozen=True)
class AcceptedDifference:
    key: ValueKey
    # Flow rows: expected minus actual at that cell. Balance rows: the increment accepted at
    # that month. Consumers add balance increments up for the later months.
    cents: int
    reason: str


@dataclass(frozen=True)
class IdentityDecision:
    year: int
    kind: Literal["category", "group"]
    name: str
    same_as: str | None  # the earlier year's name it links to, None for a new identity
    # Groups only: a group identity lives in one section, so the same label under
    # Despesas and Receitas gives two groups. None for categories.
    section: Section | None = None


@dataclass(frozen=True)
class SheetSummary:
    sheet: str
    count: int
    total_cents: int
    excluded: int


@dataclass(frozen=True)
class MigrationReview:
    issues: tuple[Issue, ...]  # every issue raised, resolved or not, and notes
    planned: tuple[PlannedMovement, ...]
    excluded: tuple[ExcludedRow, ...]
    sheet_summaries: tuple[SheetSummary, ...]
    openings: tuple[OpeningCandidate, ...]  # confirmed, one per account
    corrections: tuple[NewAdjustment, ...]
    accepted: tuple[AcceptedDifference, ...]
    identities: tuple[IdentityDecision, ...]  # every Categorias name after the first year
    unresolved: tuple[Issue, ...]  # the blocking subset of issues
    can_commit: bool


TYPE_CODES: tuple[str, ...] = tuple(kind.value for kind in MovementType)
EXCLUDE = "exclude"
NEEDS_REASON = frozenset({EXCLUDE, "acknowledge", "balance_correction", "accept_difference"})
_IDENTITY_CUTOFF = 0.8
_SECTIONS: tuple[Section, ...] = ("expenses", "income")
_SECTION_PT: Mapping[Section, str] = {"expenses": "despesas", "income": "receitas"}
# Excel caches binary floats, e.g. 15.299999999999999 for =12.1+3.2.
_CACHE_TOLERANCE = Decimal("1e-9")
_ACCOUNT_PT: Mapping[Account, str] = {
    Account.BANK: "Banco",
    Account.CR: "Cr/Car",
    Account.FE: "Fundo de emergência",
    Account.DP: "Depósitos a prazo",
    Account.CRT: "Certificados",
    Account.PI: "Plano de investimento",
}
_FLOW_ROWS: Mapping[str, tuple[str, Callable[[MonthFigures], int]]] = {
    "income_bank": ("Rendimentos Bc", lambda m: m.income_bank),
    "income_cr": ("Rendimentos Cr", lambda m: m.income_cr),
    "expense_bank": ("Despesas Bc", lambda m: m.expense_bank),
    "expense_cr": ("Despesas Cr", lambda m: m.expense_cr),
    "invested": ("Investido", lambda m: m.invested_bank_flow),
}
_TEMPLATE_ROWS = frozenset(
    {
        "income_bank",
        "income_cr",
        "income",
        "expense_bank",
        "expense_cr",
        "expenses",
        "invested",
        "profit",
    }
)
_BALANCE_ROWS: Mapping[str, Account] = {
    "accumulated_bank": Account.BANK,
    "accumulated_cr": Account.CR,
    "fe": Account.FE,
    "dp": Account.DP,
    "crt": Account.CRT,
    "pi": Account.PI,
}
_MONTHLY_BALANCES = frozenset({"accumulated_bank", "accumulated_cr"})
_BALANCE_CHOICES = ("balance_correction", "accept_difference")


def evaluate_migration(
    snapshot: WorkbookSnapshot, resolutions: Sequence[Resolution]
) -> MigrationReview:
    review = _Issues({item.issue_key: item for item in resolutions})
    openings = _openings(snapshot.openings, review)
    corrections = _manual_adjustments(snapshot.manual_adjustments, review)
    _category_problems(snapshot.category_problems, review)
    _sheet_layouts(snapshot, review)
    categories = _Categories(snapshot.category_sheets)
    identities = _identities(snapshot.category_sheets, review)
    planned, excluded = _plan_rows(snapshot.rows, categories, review)
    accepted: list[AcceptedDifference] = []
    if not review.open:
        entries = [_ledger(p.draft) for p in planned if p.draft is not None]
        start = opening_date(snapshot)
        base = [Adjustment(start, o.account, o.cents) for o in openings if start is not None]
        base += [Adjustment(c.date, c.account, c.cents) for c in corrections]
        extra, accepted = _discrepancies(snapshot, entries, base, review)
        corrections += extra
    issues = tuple(review.issues.values())
    unresolved = tuple(issue for issue in issues if issue.key in review.open)
    return MigrationReview(
        issues=issues,
        planned=tuple(planned),
        excluded=tuple(excluded),
        sheet_summaries=_summaries(snapshot.rows, planned, excluded),
        openings=tuple(openings),
        corrections=tuple(corrections),
        accepted=tuple(accepted),
        identities=identities,
        unresolved=unresolved,
        can_commit=not unresolved,
    )


class _Issues:
    """Raised issues in order, with the keys that still need a valid resolution."""

    def __init__(self, resolutions: Mapping[str, Resolution]) -> None:
        self.resolutions = resolutions
        self.issues: dict[str, Issue] = {}
        self.open: set[str] = set()

    def check(
        self, issue: Issue, accept: Callable[[Resolution], bool] | None = None
    ) -> Resolution | None:
        found = self.resolutions.get(issue.key)
        if found is None or found.choice not in issue.options:
            return None
        if found.choice in NEEDS_REASON and not (found.reason and found.reason.strip()):
            return None
        if found.choice == "date" and not _valid_date(found.effective_date):
            return None
        if found.choice == "value" and found.cents is None:
            return None
        if accept is not None and not accept(found):
            return None
        return found

    def record(self, issue: Issue, resolution: Resolution | None) -> None:
        earlier = self.issues.get(issue.key)
        self.issues[issue.key] = (
            issue if earlier is None else replace(earlier, rows=earlier.rows + issue.rows)
        )
        if resolution is None and issue.options:
            self.open.add(issue.key)

    def decide(
        self, issue: Issue, accept: Callable[[Resolution], bool] | None = None
    ) -> Resolution | None:
        resolution = self.check(issue, accept)
        self.record(issue, resolution)
        return resolution


def _valid_date(value: date | None) -> bool:
    if value is None:
        return False
    try:
        check_year(value)
    except DateError:
        return False
    return True


def _reason(resolution: Resolution) -> str:
    return (resolution.reason or "").strip()


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _close_matches(name: str, candidates: Iterable[str], cutoff: float) -> tuple[str, ...]:
    """Candidates similar to name, compared without case and accents, best first."""
    by_folded: dict[str, list[str]] = {}
    for candidate in candidates:
        by_folded.setdefault(fold(clean_name(candidate)), []).append(candidate)
    found = difflib.get_close_matches(fold(clean_name(name)), list(by_folded), n=5, cutoff=cutoff)
    return tuple(dict.fromkeys(original for key in found for original in by_folded[key]))


# Openings, manual adjustments and category sheets


def _openings(candidates: Sequence[OpeningCandidate], review: _Issues) -> list[OpeningCandidate]:
    by_account: dict[Account, list[OpeningCandidate]] = {}
    for candidate in candidates:
        by_account.setdefault(candidate.account, []).append(candidate)
    confirmed: list[OpeningCandidate] = []
    for account in Account:
        items = by_account.get(account)
        if not items:
            continue
        sources = ", ".join(dict.fromkeys(item.source for item in items))
        exact = all(item.cents is not None and not item.rounded for item in items)
        default = sum(item.cents or 0 for item in items) if exact else None
        if default is None:
            detail = "não tem um valor exato em cêntimos. Indique o valor ao confirmar."
        else:
            detail = f"é {format_eur(default)}. Confirme ou corrija o valor."
        issue = Issue(
            key=f"opening:{account}",
            kind=IssueKind.OPENING,
            sheet=items[0].source.split("!")[0],
            row=None,
            message_pt=f"O saldo inicial de {_ACCOUNT_PT[account]} ({sources}) {detail}",
            options=("confirm",),
        )
        found = review.decide(issue, lambda r, d=default: r.cents is not None or d is not None)
        if found is not None:
            cents = found.cents if found.cents is not None else default
            confirmed.append(OpeningCandidate(account, cents, sources))
    return confirmed


def _manual_adjustments(
    candidates: Sequence[ManualAdjustmentCandidate], review: _Issues
) -> list[NewAdjustment]:
    corrections: list[NewAdjustment] = []
    for candidate in candidates:
        default = None if candidate.rounded else candidate.cents
        amount = "sem valor exato" if default is None else format_eur(default)
        account = _ACCOUNT_PT[candidate.account] if candidate.account else "conta por indicar"
        issue = Issue(
            key=f"adjust:{candidate.sheet}!{candidate.cell}",
            kind=IssueKind.MANUAL_ADJUSTMENT,
            sheet=candidate.sheet,
            row=None,
            message_pt=(
                f"A célula {candidate.sheet}!{candidate.cell} ({candidate.formula}) tem um ajuste"
                f" manual em {candidate.month:02d}/{candidate.year}: {amount}, {account}."
                " Crie uma correção de saldo ou registe que foi verificado."
            ),
            options=("balance_correction", "acknowledge"),
        )
        found = review.decide(
            issue,
            lambda r, c=candidate: (
                r.choice != "balance_correction" or _adjustment_correction(c, r) is not None
            ),
        )
        if found is not None and found.choice == "balance_correction":
            corrections.append(_adjustment_correction(candidate, found))
    return corrections


def _adjustment_correction(
    candidate: ManualAdjustmentCandidate, found: Resolution
) -> NewAdjustment | None:
    """Defaults: the candidate's account and exact cents, dated the last day of its month."""
    account = _account(found.value) if found.value else candidate.account
    default = None if candidate.rounded else candidate.cents
    cents = found.cents if found.cents is not None else default
    day = found.effective_date or _month_end(candidate.year, candidate.month)
    if account is None or cents is None or not _valid_date(day):
        return None
    key = f"adjust:{candidate.sheet}!{candidate.cell}"
    return NewAdjustment(day, account, cents, "correction", _reason(found), key)


def _account(code: str) -> Account | None:
    try:
        return Account(code)
    except ValueError:
        return None


def _category_problems(problems: Sequence[str], review: _Issues) -> None:
    for index, problem in enumerate(problems):
        review.decide(
            Issue(
                key=f"catsheet:{index}",
                kind=IssueKind.CATEGORY_SHEET,
                sheet=problem.split("!")[0],
                row=None,
                message_pt=f"{problem} Esta linha não será migrada como categoria.",
                options=("acknowledge",),
            )
        )


def _sheet_layouts(snapshot: WorkbookSnapshot, review: _Issues) -> None:
    """Annual sheets of years with movements whose values cannot all be read and compared."""
    layouts = snapshot.expected.sheets.annual
    for year in sorted({row.year for row in snapshot.rows}):
        problems = layouts.get(year)
        if not problems:
            continue
        review.decide(
            Issue(
                key=f"layout:{year}",
                kind=IssueKind.SHEET_LAYOUT,
                sheet=str(year),
                row=None,
                message_pt=(
                    f"A folha {year} não tem o formato esperado: {'; '.join(problems)}."
                    " Os valores desta folha não podem ser comparados com a migração."
                    " Corrija a folha e carregue o livro de novo, ou registe que foi verificado."
                ),
                options=("acknowledge",),
            )
        )


def _identities(sheets: Sequence[CategorySheet], review: _Issues) -> tuple[IdentityDecision, ...]:
    """Exact name_key matches keep the identity, close matches need a decision."""
    decisions: list[IdentityDecision] = []
    ordered = sorted(sheets, key=lambda item: item.year)
    for previous, current in pairwise(ordered):
        for section in _SECTIONS:
            decisions += _year_identities(previous, current, "group", review, section)
        decisions += _year_identities(previous, current, "category", review)
    return tuple(decisions)


def _year_identities(
    previous: CategorySheet,
    current: CategorySheet,
    kind: Literal["category", "group"],
    review: _Issues,
    section: Section | None = None,
) -> list[IdentityDecision]:
    """One earlier name links to at most one name: clashing `same:` decisions stay open.

    Groups are matched within `section` only. Their issue keys carry it:
    `identity:{year}:group:{section}:{name}`.
    """
    if section is None:
        label, similar_word, scope = "A categoria", "parecida", kind
    else:
        label, similar_word = f"O grupo de {_SECTION_PT[section]}", "parecido"
        scope = f"{kind}:{section}"
    before = _names(previous, kind, section)
    links: dict[str, str | None] = {}  # name -> earlier name, None for new
    asked: dict[str, tuple[Issue, Resolution | None]] = {}
    for key, name in _names(current, kind, section).items():
        if key in before:
            links[name] = before[key]
            continue
        matches = _close_matches(name, before.values(), _IDENTITY_CUTOFF)
        if not matches:
            links[name] = None
            continue
        similar = ", ".join(f'"{match}"' for match in matches)
        issue = Issue(
            key=f"identity:{current.year}:{scope}:{key}",
            kind=IssueKind.CATEGORY_IDENTITY,
            sheet=f"{current.year}_Categorias",
            row=None,
            message_pt=(
                f'{label} "{name}" de {current.year} é {similar_word} com'
                f" {similar} de {previous.year}."
                " Indique se é a mesma ou uma nova."
            ),
            options=(*(f"same:{m}" for m in matches), "new"),
            suggestions=matches,
        )
        found = review.check(issue)
        asked[name] = (issue, found)
        if found is not None:
            links[name] = None if found.choice == "new" else found.choice.removeprefix("same:")
    taken = [earlier for earlier in links.values() if earlier is not None]
    for name, (issue, found) in asked.items():
        earlier = links.get(name)
        if earlier is not None and taken.count(earlier) > 1:
            note = f' Outro nome de {current.year} já está ligado a "{earlier}".'
            issue, found = replace(issue, message_pt=issue.message_pt + note), None
            del links[name]
        review.record(issue, found)
    names = _names(current, kind, section).values()
    return [
        IdentityDecision(current.year, kind, n, links[n], section) for n in names if n in links
    ]


def _names(sheet: CategorySheet, kind: str, section: Section | None = None) -> dict[str, str]:
    """name_key -> first spelling. Groups are read from one section."""
    names: dict[str, str] = {}
    for item in sheet.categories:
        if section is not None and item.section != section:
            continue
        name = clean_name(item.group if kind == "group" else item.name)
        names.setdefault(name_key(name), name)
    return names


class _Categories:
    def __init__(self, sheets: Sequence[CategorySheet]) -> None:
        self.years = {sheet.year: _names(sheet, "category") for sheet in sheets}
        self.all_names = tuple(
            dict.fromkeys(name for year in sorted(self.years) for name in self.years[year].values())
        )

    def layout(self, year: int) -> Mapping[str, str]:
        """Names the year will get: its own sheet, the nearest earlier one, or the first."""
        earlier = [y for y in self.years if y <= year]
        if earlier:
            return self.years[max(earlier)]
        return self.years[min(self.years)] if self.years else {}

    def resolve(
        self, row: SourceRow, year: int, raw: str, ask: Callable[[Issue], Resolution | None]
    ) -> str | None:
        key = name_key(raw)
        names = self.years.get(year)
        if names is not None and key in names:
            return names[key]
        pool = names.values() if names is not None else self.all_names
        options = (*(f"map:{name}" for name in self.layout(year).values()), "new", "uncategorized")
        if names is not None:
            problem = f'A categoria "{clean_name(raw)}" não existe em {year}_Categorias.'
        else:
            problem = (
                f'A categoria "{clean_name(raw)}" está em {year}, que não tem folha Categorias.'
            )
        issue = Issue(
            key=f"category:{year}:{key}",
            kind=IssueKind.UNMATCHED_CATEGORY,
            sheet=row.sheet,
            row=None,
            message_pt=(
                f"{problem} Associe a uma categoria existente, crie uma nova"
                " ou deixe sem categoria."
            ),
            options=options,
            suggestions=_close_matches(raw, pool, 0.6),
        )
        found = ask(issue)
        if found is None or found.choice == "uncategorized":
            return None
        return clean_name(raw) if found.choice == "new" else found.choice.removeprefix("map:")


# Movement rows


@dataclass(frozen=True)
class _Excluded:
    reason: str


def _plan_rows(
    rows: Sequence[SourceRow], categories: _Categories, review: _Issues
) -> tuple[list[PlannedMovement], list[ExcludedRow]]:
    planned: list[PlannedMovement] = []
    excluded: list[ExcludedRow] = []
    for row in rows:
        result = _plan_row(row, categories, review)
        if isinstance(result, ExcludedRow):
            excluded.append(result)
        else:
            planned.append(result)
    return planned, excluded


def _plan_row(
    row: SourceRow, categories: _Categories, review: _Issues
) -> PlannedMovement | ExcludedRow:
    """Steps that may exclude the row run before the steps shared by many rows."""
    ref = f"{row.sheet}!{row.row}"
    asked: list[tuple[Issue, Resolution | None]] = []

    def ask(issue: Issue) -> Resolution | None:
        found = review.check(issue)
        asked.append((issue, found))
        return found

    def exclude(reason: str) -> ExcludedRow:
        for issue, found in asked:
            if found is not None:
                review.record(issue, found)
        return ExcludedRow(row.sheet, row.row, reason)

    override = _row_override(review.resolutions.get(f"row:{ref}"))
    if isinstance(override, _Excluded):
        return ExcludedRow(row.sheet, row.row, override.reason)
    day = _row_date(row, ref, ask)
    if isinstance(day, _Excluded):
        return exclude(day.reason)
    kind: MovementType | None = override
    code = None if row.raw_type is None else row.raw_type.strip().casefold() or None
    if kind is None and code is None:
        found = ask(
            Issue(
                f"type:{ref}",
                IssueKind.MISSING_TYPE,
                row.sheet,
                row.row,
                f"A linha {ref} não tem tipo. Escolha o tipo ou exclua a linha.",
                (*TYPE_CODES, EXCLUDE),
            )
        )
        if found is not None and found.choice == EXCLUDE:
            return exclude(_reason(found))
        kind = None if found is None else MovementType(found.choice)
    cents = _row_cents(row, ref, ask)
    if isinstance(cents, _Excluded):
        return exclude(cents.reason)
    if kind is None and code is not None:
        kind = _code_type(row, code, ask)
    category = None
    if row.raw_category:
        year = day.year if day is not None else row.year
        category = categories.resolve(row, year, row.raw_category, ask)
    for issue, found in asked:
        review.record(issue, found)
    draft = None
    if day is not None and kind is not None and cents is not None:
        draft = MovementDraft(day, row.description, cents, kind)
    legacy = row.raw_type.strip() if code is not None and code not in TYPE_CODES else None
    return PlannedMovement(row, draft, legacy, category)


def _row_override(found: Resolution | None) -> MovementType | _Excluded | None:
    """A `row:` resolution has no issue. An invalid one is ignored."""
    if found is None:
        return None
    if found.choice == EXCLUDE:
        return _Excluded(_reason(found)) if _reason(found) else None
    code = found.choice.removeprefix("type:")
    if found.choice.startswith("type:") and code in TYPE_CODES:
        return MovementType(code)
    return None


def _row_date(
    row: SourceRow, ref: str, ask: Callable[[Issue], Resolution | None]
) -> date | _Excluded | None:
    if row.date is None:
        issue = Issue(
            f"date:{ref}",
            IssueKind.MISSING_DATE,
            row.sheet,
            row.row,
            f"A linha {ref} ({row.description}) não tem uma data válida."
            " Indique a data ou exclua a linha.",
            ("date", EXCLUDE),
        )
    elif row.date.year != row.year:
        issue = Issue(
            f"year:{ref}",
            IssueKind.YEAR_MISMATCH,
            row.sheet,
            row.row,
            f"A linha {ref} tem a data {format_pt_date(row.date)}, fora do ano {row.year}."
            " Mantenha a data, corrija-a ou exclua a linha.",
            ("keep_date", "date", EXCLUDE),
        )
    else:
        return row.date
    found = ask(issue)
    if found is None:
        return None
    if found.choice == EXCLUDE:
        return _Excluded(_reason(found))
    return row.date if found.choice == "keep_date" else found.effective_date


def _row_cents(
    row: SourceRow, ref: str, ask: Callable[[Issue], Resolution | None]
) -> int | _Excluded | None:
    value = row.cached_value
    if row.formula is not None:
        chosen = _formula_value(row, row.formula, ref, ask)
        if not isinstance(chosen, Decimal):
            return chosen
        value = chosen
    elif value is None:
        found = ask(
            Issue(
                f"amount:{ref}",
                IssueKind.MISSING_AMOUNT,
                row.sheet,
                row.row,
                f"A linha {ref} ({row.description}) não tem valor."
                " Indique o valor ou exclua a linha.",
                ("value", EXCLUDE),
            )
        )
        return _chosen_cents(found)
    rounded = to_cents(value)
    if not rounded.rounded:
        return rounded.cents
    found = ask(
        Issue(
            f"amount:{ref}",
            IssueKind.ROUNDING,
            row.sheet,
            row.row,
            f"O valor {value} da linha {ref} tem frações de cêntimo."
            f" Arredondado fica {format_eur(rounded.cents)}.",
            ("use_rounded", "value", EXCLUDE),
        )
    )
    if found is not None and found.choice == "use_rounded":
        return rounded.cents
    return _chosen_cents(found)


def _chosen_cents(found: Resolution | None) -> int | _Excluded | None:
    if found is None:
        return None
    return _Excluded(_reason(found)) if found.choice == EXCLUDE else found.cents


def _formula_value(
    row: SourceRow, formula: str, ref: str, ask: Callable[[Issue], Resolution | None]
) -> Decimal | int | _Excluded | None:
    """The amount to round, or final cents from a `value` decision."""
    try:
        evaluated: Decimal | None = evaluate_arithmetic(formula)
    except FormulaError:
        evaluated = None
    cached = row.cached_value
    if evaluated is None and cached is not None:
        ask(
            Issue(
                f"formula:{ref}",
                IssueKind.FORMULA,
                row.sheet,
                row.row,
                f"A fórmula {formula} da linha {ref} não é aritmética."
                f" Usado o valor calculado pelo Excel: {cached}.",
                (),
            )
        )
        return cached
    if evaluated is not None and cached is not None and abs(evaluated - cached) < _CACHE_TOLERANCE:
        return evaluated
    options = (
        *(("use_cached",) if cached is not None else ()),
        *(("use_formula",) if evaluated is not None else ()),
        "value",
        EXCLUDE,
    )
    shown = "sem valor guardado" if cached is None else f"valor guardado {cached}"
    found = ask(
        Issue(
            f"formula:{ref}",
            IssueKind.FORMULA,
            row.sheet,
            row.row,
            f"A fórmula {formula} da linha {ref} dá"
            f" {'um resultado não calculável' if evaluated is None else evaluated}, {shown}.",
            options,
        )
    )
    if found is None or found.choice in ("value", EXCLUDE):
        return _chosen_cents(found)
    return cached if found.choice == "use_cached" else evaluated


def _code_type(
    row: SourceRow, code: str, ask: Callable[[Issue], Resolution | None]
) -> MovementType | None:
    if code in TYPE_CODES:
        return MovementType(code)
    if code in LEGACY_TYPE_MAP:
        return MovementType(LEGACY_TYPE_MAP[code])
    proposed = PROPOSED_TYPE_MAP.get(code)
    if proposed is not None:
        issue = Issue(
            f"type:{code}",
            IssueKind.PROPOSED_TYPE,
            row.sheet,
            None,
            f'O tipo antigo "{code}" parece corresponder a "{proposed}". Confirme o tipo.',
            TYPE_CODES,
            suggestions=(proposed,),
        )
    else:
        issue = Issue(
            f"type:{code}",
            IssueKind.UNKNOWN_TYPE,
            row.sheet,
            None,
            f'O tipo "{code}" não é conhecido. Escolha o tipo para todas estas linhas.',
            TYPE_CODES,
        )
    found = ask(issue)
    return None if found is None else MovementType(found.choice)


def _ledger(draft: MovementDraft) -> LedgerEntry:
    return LedgerEntry(draft.date, draft.type, draft.cents)


def _summaries(
    rows: Sequence[SourceRow], planned: Sequence[PlannedMovement], excluded: Sequence[ExcludedRow]
) -> tuple[SheetSummary, ...]:
    sheets = dict.fromkeys(row.sheet for row in rows)
    return tuple(
        SheetSummary(
            sheet=name,
            count=sum(1 for p in planned if p.source.sheet == name),
            total_cents=sum(p.draft.cents for p in planned if p.source.sheet == name and p.draft),
            excluded=sum(1 for e in excluded if e.sheet == name),
        )
        for name in sheets
    )


# Discrepancies against the annual sheets


def opening_date(snapshot: WorkbookSnapshot) -> date | None:
    """Dec 31 before the first workbook year."""
    years = {row.year for row in snapshot.rows}
    years |= {key.year for key in snapshot.expected.values if key.area == "annual"}
    years |= {int(head) for o in snapshot.openings if (head := o.source.split("!")[0]).isdigit()}
    return date(min(years) - 1, 12, 31) if years else None


def _active_years(values: Mapping[ValueKey, int | None]) -> list[int]:
    """Annual years with a non-zero flow value. Template years carry no balances."""
    return sorted(
        {
            key.year
            for key, cents in values.items()
            if key.area == "annual" and key.row in _TEMPLATE_ROWS and cents
        }
    )


def _discrepancies(
    snapshot: WorkbookSnapshot,
    entries: Sequence[LedgerEntry],
    adjustments: Sequence[Adjustment],
    review: _Issues,
) -> tuple[list[NewAdjustment], list[AcceptedDifference]]:
    values = snapshot.expected.values
    years = _active_years(values)
    timeline = build_timeline(entries, adjustments)
    accepted = _flow_discrepancies(values, years, timeline, review)
    corrections: list[NewAdjustment] = []
    for row_key, account in _BALANCE_ROWS.items():
        fixes, offsets = _balance_discrepancies(values, years, timeline, row_key, account, review)
        corrections += fixes
        accepted += offsets
    return corrections, accepted


def _flow_discrepancies(
    values: Mapping[ValueKey, int | None],
    years: Sequence[int],
    timeline: Timeline,
    review: _Issues,
) -> list[AcceptedDifference]:
    """Every mismatched month. A blank expected cell counts as zero."""
    accepted: list[AcceptedDifference] = []
    for year in years:
        for month in range(1, 13):
            figures = timeline.month(year, month)
            for row_key, (label, actual_of) in _FLOW_ROWS.items():
                key = ValueKey("annual", year, row_key, month)
                if key not in values:
                    continue
                expected, actual = values[key] or 0, actual_of(figures)
                if expected == actual:
                    continue
                issue = _discrepancy(
                    key, label, expected, actual, expected - actual, ("accept_difference",)
                )
                found = review.decide(issue)
                if found is not None:
                    accepted.append(AcceptedDifference(key, expected - actual, _reason(found)))
    return accepted


def _balance_discrepancies(
    values: Mapping[ValueKey, int | None],
    years: Sequence[int],
    timeline: Timeline,
    row_key: str,
    account: Account,
    review: _Issues,
) -> tuple[list[NewAdjustment], list[AcceptedDifference]]:
    """Each month where expected minus actual, net of accepted differences, becomes non-zero.

    Every resolution closes the month's gap, so later months are compared from zero again.
    A correction smaller or larger than the gap leaves a `:resto` issue on the same cell.
    """
    months = range(1, 13) if row_key in _MONTHLY_BALANCES else (12,)
    label = _ACCOUNT_PT[account]
    if row_key in _MONTHLY_BALANCES:
        label = f"Acumulado {label}"
    corrections: list[NewAdjustment] = []
    accepted: list[AcceptedDifference] = []

    def gap(key: ValueKey, expected: int) -> tuple[int, int]:
        actual = _closing(timeline, account, _month_end(key.year, key.month or 12), corrections)
        return actual, expected - actual - sum(item.cents for item in accepted)

    for year in years:
        for month in months:
            key = ValueKey("annual", year, row_key, month)
            expected = values.get(key)
            if expected is None:
                continue
            actual, delta = gap(key, expected)
            if delta == 0:
                continue
            issue = _discrepancy(key, label, expected, actual, delta, _BALANCE_CHOICES)
            if not _resolve_balance(issue, key, account, delta, review, corrections, accepted):
                return corrections, accepted
            actual, rest = gap(key, expected)
            if rest == 0:
                continue
            issue = _discrepancy(
                key, label, expected, actual, rest, _BALANCE_CHOICES, suffix=":resto"
            )
            issue = replace(
                issue,
                message_pt=f"{issue.message_pt} Ainda falta resolver esta diferença depois"
                f" da correção de {format_eur(delta - rest)}.",
            )
            resolved = _resolve_balance(
                issue, key, account, rest, review, corrections, accepted, exact=True
            )
            if not resolved:
                return corrections, accepted
    return corrections, accepted


def _resolve_balance(
    issue: Issue,
    key: ValueKey,
    account: Account,
    delta: int,
    review: _Issues,
    corrections: list[NewAdjustment],
    accepted: list[AcceptedDifference],
    *,
    exact: bool = False,
) -> bool:
    """A correction is dated inside the cell's month. With `exact` it must close the gap."""
    month = key.month or 12

    def in_month(day: date | None) -> bool:
        return day is None or (_valid_date(day) and (day.year, day.month) == (key.year, month))

    def accept(found: Resolution) -> bool:
        if found.choice != "balance_correction":
            return True
        return in_month(found.effective_date) and (
            not exact or found.cents is None or found.cents == delta
        )

    given = review.resolutions.get(issue.key)
    if given is not None and given.choice == "balance_correction":
        if not in_month(given.effective_date):
            note = f" A data da correção tem de estar em {month:02d}/{key.year}."
            issue = replace(issue, message_pt=issue.message_pt + note)
        elif exact and given.cents not in (None, delta):
            note = f" A correção tem de ser de {format_eur(delta)}."
            issue = replace(issue, message_pt=issue.message_pt + note)
    found = review.decide(issue, accept)
    if found is None:
        return False
    if found.choice == "accept_difference":
        accepted.append(AcceptedDifference(key, delta, _reason(found)))
    else:
        cents = delta if found.cents is None else found.cents
        day = found.effective_date or _month_end(key.year, month)
        corrections.append(
            NewAdjustment(day, account, cents, "correction", _reason(found), issue.key)
        )
    return True


def _closing(
    timeline: Timeline, account: Account, end: date, corrections: Sequence[NewAdjustment]
) -> int:
    """Closing balance at a month end, with the corrections decided so far on that account."""
    closing = timeline.month(end.year, end.month).closing[account]
    return closing + sum(c.cents for c in corrections if c.date <= end)


def _discrepancy(
    key: ValueKey,
    label: str,
    expected: int,
    actual: int,
    delta: int,
    options: tuple[str, ...],
    suffix: str = "",
) -> Issue:
    month = key.month or 12
    return Issue(
        key=f"diff:{key.year}-{month:02d}:{key.row}{suffix}",
        kind=IssueKind.DISCREPANCY,
        sheet=str(key.year),
        row=None,
        message_pt=(
            f"{label} em {month:02d}/{key.year}: o Excel mostra {format_eur(expected)}"
            f" e a migração dá {format_eur(actual)}. Diferença: {format_eur(delta)}."
        ),
        options=options,
    )
