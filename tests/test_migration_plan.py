from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import MappingProxyType

import pytest

from despesas.domain.movement_types import Account, MovementType
from despesas.migration.plan import (
    AcceptedDifference,
    ExcludedRow,
    IdentityDecision,
    IssueKind,
    Resolution,
    SheetSummary,
    evaluate_migration,
)
from despesas.migration.report_sheets import ExpectedValues, SheetsSeen, ValueKey
from despesas.migration.workbook_reader import (
    CategorySheet,
    ManualAdjustmentCandidate,
    OpeningCandidate,
    SourceCategory,
    SourceRow,
    WorkbookSnapshot,
    read_workbook,
)
from despesas.storage.adjustments import NewAdjustment
from tests.factories import (
    build_english_header_workbook,
    build_synthetic_workbook,
    sample_categories,
    sample_rows_by_year,
)

S25 = "2025_Movimentos"


def src(
    r: int,
    day: date | None = date(2025, 1, 10),
    amount: str | None = "-10",
    kind: str | None = "dbc",
    *,
    category: str | None = None,
    formula: str | None = None,
    year: int = 2025,
    description: str = "Movimento",
) -> SourceRow:
    return SourceRow(
        sheet=f"{year}_Movimentos",
        row=r,
        year=year,
        date=day,
        description=description,
        raw_type=kind,
        raw_category=category,
        cached_value=None if amount is None else Decimal(amount),
        formula=formula,
    )


def sheet(year: int, *names: str, group: str = "Casa") -> CategorySheet:
    return CategorySheet(year, tuple(SourceCategory(group, "expenses", n) for n in names))


def snap(
    rows=(), *, sheets=(), openings=(), adjustments=(), expected=None, problems=()
) -> WorkbookSnapshot:
    return WorkbookSnapshot(
        digest="abc",
        rows=tuple(rows),
        category_sheets=tuple(sheets),
        openings=tuple(openings),
        manual_adjustments=tuple(adjustments),
        expected=ExpectedValues(MappingProxyType(dict(expected or {}))),
        category_problems=tuple(problems),
    )


def annual(row: str, month: int | None, year: int = 2025) -> ValueKey:
    return ValueKey("annual", year, row, month)


def keys(review, *, unresolved: bool = False) -> set[str]:
    return {issue.key for issue in (review.unresolved if unresolved else review.issues)}


def issue(review, key):
    return next(item for item in review.issues if item.key == key)


def planned(review, r: int, sheet_name: str = S25):
    return next(p for p in review.planned if p.source.sheet == sheet_name and p.source.row == r)


def confirm_openings(snapshot: WorkbookSnapshot) -> list[Resolution]:
    return [Resolution(f"opening:{a}", "confirm") for a in {c.account for c in snapshot.openings}]


@pytest.fixture
def clean_snapshot():
    rows = [
        src(3, date(2025, 1, 10), "-12.5", "dbc", category="Supermercado", formula="=-10-2.5"),
        src(4, date(2025, 1, 11), "-20", "dbc", category="água"),
        src(5, date(2025, 2, 1), "900", "rbc", category="Salário"),
    ]
    categories = CategorySheet(
        2025,
        (
            SourceCategory("Casa", "expenses", "Água"),
            SourceCategory("Casa", "expenses", "Supermercado"),
            SourceCategory("Trabalho", "income", "Salário"),
        ),
    )
    expected = {
        annual("income_bank", 1): 0,
        annual("income_bank", 2): 90000,
        annual("expense_bank", 1): -3250,
        annual("expense_bank", 2): None,
        annual("accumulated_bank", 1): 96750,
        annual("accumulated_bank", 2): 186750,
    }
    return snap(
        rows,
        sheets=[categories],
        openings=[OpeningCandidate(Account.BANK, 100000, "2025!D11")],
        expected=expected,
    )


def test_clean_workbook_has_no_issues_and_can_commit(clean_snapshot):
    r = evaluate_migration(clean_snapshot, confirm_openings(clean_snapshot))
    assert not r.unresolved and r.can_commit
    assert [i.kind for i in r.issues] == [IssueKind.OPENING]  # resolved, still listed
    assert issue(r, "opening:bank") not in r.unresolved
    assert [p.category_name for p in r.planned] == ["Supermercado", "Água", "Salário"]
    assert [p.draft.cents for p in r.planned] == [-1250, -2000, 90000]
    assert r.openings == (OpeningCandidate(Account.BANK, 100000, "2025!D11"),)


def test_workbook_without_candidates_has_no_issues():
    r = evaluate_migration(snap([src(3, category=None)]), [])
    assert not r.issues and r.can_commit


def test_legacy_codes_apply_silently_and_keep_original():
    r = evaluate_migration(snap([src(3, amount="900", kind="vbc"), src(4, kind="RDP")]), [])
    assert not r.issues
    assert (planned(r, 3).draft.type, planned(r, 3).legacy_type) == (MovementType.RBC, "vbc")
    assert (planned(r, 4).draft.type, planned(r, 4).legacy_type) == (MovementType.DP, "RDP")


def test_legacy_type_keeps_the_label_as_written():
    r = evaluate_migration(snap([src(3, kind=" Tele ")]), [Resolution("type:tele", "dbc")])
    assert (planned(r, 3).draft.type, planned(r, 3).legacy_type) == (MovementType.DBC, "Tele")
    assert planned(evaluate_migration(snap([src(4, kind="DBC")]), []), 4).legacy_type is None


def test_if_type_is_proposed_not_applied():
    snapshot = snap([src(3, kind="if"), src(4, kind="if")])
    r = evaluate_migration(snapshot, [])
    found = issue(r, "type:if")
    assert (found.kind, found.suggestions, found.rows) == (IssueKind.PROPOSED_TYPE, ("fe",), 2)
    assert planned(r, 3).draft is None and not r.can_commit
    r = evaluate_migration(snapshot, [Resolution("type:if", "fe")])
    assert (planned(r, 3).draft.type, planned(r, 3).legacy_type) == (MovementType.FE, "if")
    assert r.can_commit


def test_one_decision_per_legacy_code_with_row_override():
    snapshot = snap([src(3, kind="tele"), src(4, kind="tele"), src(5, kind="tele")])
    assert issue(evaluate_migration(snapshot, []), "type:tele").rows == 3
    r = evaluate_migration(
        snapshot,
        [Resolution("type:tele", "dbc"), Resolution(f"row:{S25}!4", "type:dcr")],
    )
    assert [planned(r, n).draft.type for n in (3, 4, 5)] == [
        MovementType.DBC,
        MovementType.DCR,
        MovementType.DBC,
    ]
    assert {planned(r, n).legacy_type for n in (3, 4, 5)} == {"tele"}
    assert issue(r, "type:tele").rows == 2 and r.can_commit


def test_row_override_can_exclude_with_reason_only():
    snapshot = snap([src(3), src(4)])
    ignored = evaluate_migration(snapshot, [Resolution(f"row:{S25}!4", "exclude")])
    assert not ignored.excluded and len(ignored.planned) == 2
    r = evaluate_migration(snapshot, [Resolution(f"row:{S25}!4", "exclude", reason="Duplicado")])
    assert r.excluded == (ExcludedRow(S25, 4, "Duplicado"),)
    assert [p.source.row for p in r.planned] == [3]


def test_missing_and_unknown_types_block_commit_until_resolved():
    snapshot = snap([src(3, kind=None), src(4, kind="carro")])
    r = evaluate_migration(snapshot, [])
    assert keys(r, unresolved=True) == {f"type:{S25}!3", "type:carro"}
    assert issue(r, f"type:{S25}!3").kind is IssueKind.MISSING_TYPE
    assert "exclude" in issue(r, f"type:{S25}!3").options
    assert issue(r, "type:carro").kind is IssueKind.UNKNOWN_TYPE
    assert "exclude" not in issue(r, "type:carro").options
    assert not r.can_commit
    r = evaluate_migration(
        snapshot, [Resolution(f"type:{S25}!3", "dcr"), Resolution("type:carro", "dbc")]
    )
    assert r.can_commit and not r.unresolved
    assert planned(r, 3).draft.type is MovementType.DCR


def test_excluded_row_needs_reason_and_appears_in_summary():
    snapshot = snap([src(3, kind=None), src(4, amount="-5")])
    r = evaluate_migration(snapshot, [Resolution(f"type:{S25}!3", "exclude")])
    assert f"type:{S25}!3" in keys(r, unresolved=True) and not r.excluded
    r = evaluate_migration(snapshot, [Resolution(f"type:{S25}!3", "exclude", reason="  ")])
    assert f"type:{S25}!3" in keys(r, unresolved=True)
    r = evaluate_migration(snapshot, [Resolution(f"type:{S25}!3", "exclude", reason="Lixo")])
    assert r.excluded == (ExcludedRow(S25, 3, "Lixo"),)
    assert [p.source.row for p in r.planned] == [4]
    assert r.sheet_summaries == (SheetSummary(S25, 1, -500, 1),)
    assert r.can_commit


def test_missing_date_offers_date_or_exclude():
    snapshot = snap([src(3, day=None)])
    r = evaluate_migration(snapshot, [])
    found = issue(r, f"date:{S25}!3")
    assert (found.kind, found.options) == (IssueKind.MISSING_DATE, ("date", "exclude"))
    assert planned(r, 3).draft is None
    no_date = evaluate_migration(snapshot, [Resolution(f"date:{S25}!3", "date")])
    assert not no_date.can_commit
    r = evaluate_migration(
        snapshot, [Resolution(f"date:{S25}!3", "date", effective_date=date(2025, 3, 4))]
    )
    assert planned(r, 3).draft.date == date(2025, 3, 4) and r.can_commit


def test_row_outside_sheet_year_is_an_issue():
    rows = [
        src(3, day=date(2026, 1, 5), category="Luz"),
        src(4, day=date(2026, 1, 6), category="Gás"),
    ]
    snapshot = snap(rows, sheets=[sheet(2025, "Gás"), sheet(2026, "Luz")])
    r = evaluate_migration(snapshot, [])
    year_issue = issue(r, f"year:{S25}!3")
    assert (year_issue.kind, year_issue.options) == (
        IssueKind.YEAR_MISMATCH,
        ("keep_date", "date", "exclude"),
    )
    assert planned(r, 3).draft is None
    keep = [Resolution(f"year:{S25}!3", "keep_date"), Resolution(f"year:{S25}!4", "keep_date")]
    r = evaluate_migration(snapshot, keep)
    assert planned(r, 3).draft.date == date(2026, 1, 5)
    assert planned(r, 3).category_name == "Luz"
    assert keys(r, unresolved=True) == {"category:2026:gás"}
    assert issue(r, "category:2026:gás").kind is IssueKind.UNMATCHED_CATEGORY
    moved = [
        keep[0],
        Resolution(f"year:{S25}!4", "date", effective_date=date(2025, 12, 31)),
    ]
    r = evaluate_migration(snapshot, moved)
    assert planned(r, 4).draft.date == date(2025, 12, 31)
    assert planned(r, 4).category_name == "Gás" and r.can_commit


def test_formula_matches_cached_is_clean_and_mismatch_is_flagged():
    rows = [
        src(3, amount="12.5", formula="=10+2.5"),
        src(4, amount="13", formula="=10+2"),
        src(5, amount="7", formula="=SUM(A1:A2)"),
        src(6, amount=None, formula="=1+2"),
    ]
    snapshot = snap(rows)
    r = evaluate_migration(snapshot, [])
    assert f"formula:{S25}!3" not in keys(r)
    mismatch = issue(r, f"formula:{S25}!4")
    assert mismatch.kind is IssueKind.FORMULA
    assert mismatch.options == ("use_cached", "use_formula", "value", "exclude")
    note = issue(r, f"formula:{S25}!5")
    assert note.options == () and note not in r.unresolved
    assert planned(r, 5).draft.cents == 700
    assert issue(r, f"formula:{S25}!6").options == ("use_formula", "value", "exclude")
    assert keys(r, unresolved=True) == {f"formula:{S25}!4", f"formula:{S25}!6"}
    r = evaluate_migration(
        snapshot,
        [
            Resolution(f"formula:{S25}!4", "use_formula"),
            Resolution(f"formula:{S25}!6", "value", cents=-321),
        ],
    )
    assert [planned(r, n).draft.cents for n in (3, 4, 5, 6)] == [1250, 1200, 700, -321]
    r = evaluate_migration(snapshot, [Resolution(f"formula:{S25}!4", "use_cached")])
    assert planned(r, 4).draft.cents == 1300


def test_binary_float_noise_in_the_cache_is_not_a_mismatch():
    r = evaluate_migration(snap([src(3, amount="15.299999999999999", formula="=12.1+3.2")]), [])
    assert not r.issues and planned(r, 3).draft.cents == 1530


def test_fractional_cents_need_a_decision():
    snapshot = snap([src(3, amount="-1.005")])
    r = evaluate_migration(snapshot, [])
    found = issue(r, f"amount:{S25}!3")
    assert (found.kind, found.options) == (IssueKind.ROUNDING, ("use_rounded", "value", "exclude"))
    assert planned(r, 3).draft is None
    r = evaluate_migration(snapshot, [Resolution(f"amount:{S25}!3", "use_rounded")])
    assert planned(r, 3).draft.cents == -101
    r = evaluate_migration(snapshot, [Resolution(f"amount:{S25}!3", "value", cents=-100)])
    assert planned(r, 3).draft.cents == -100


def test_missing_amount_needs_value_or_exclusion():
    r = evaluate_migration(snap([src(3, amount=None)]), [])
    found = issue(r, f"amount:{S25}!3")
    assert (found.kind, found.options) == (IssueKind.MISSING_AMOUNT, ("value", "exclude"))
    assert not r.can_commit


def test_unmatched_category_offers_suggestions_and_no_automatic_merge():
    snapshot = snap(
        [src(3, category="Agua"), src(4, category="agua")],
        sheets=[sheet(2025, "Água", "Luz")],
    )
    r = evaluate_migration(snapshot, [])
    found = issue(r, "category:2025:agua")
    assert found.kind is IssueKind.UNMATCHED_CATEGORY and found.rows == 2
    assert found.suggestions == ("Água",)
    assert found.options == ("map:Água", "map:Luz", "new", "uncategorized")
    assert planned(r, 3).category_name is None and not r.can_commit
    r = evaluate_migration(snapshot, [Resolution("category:2025:agua", "map:Água")])
    assert [planned(r, n).category_name for n in (3, 4)] == ["Água", "Água"] and r.can_commit
    r = evaluate_migration(snapshot, [Resolution("category:2025:agua", "new")])
    assert planned(r, 3).category_name == "Agua"
    r = evaluate_migration(snapshot, [Resolution("category:2025:agua", "uncategorized")])
    assert planned(r, 3).category_name is None and r.can_commit


def test_category_in_year_without_categorias_sheet_is_unmatched():
    snapshot = snap(
        [src(3, day=date(2022, 3, 1), category="Água", year=2022)], sheets=[sheet(2025, "Água")]
    )
    r = evaluate_migration(snapshot, [])
    found = issue(r, "category:2022:água")
    assert found.suggestions == ("Água",) and "map:Água" in found.options


def test_category_spelling_variant_between_years_needs_identity_decision():
    sheets = [
        CategorySheet(
            2025,
            (SourceCategory("Casa", "expenses", "Agua"), SourceCategory("Casa", "expenses", "Luz")),
        ),
        CategorySheet(
            2026,
            (
                SourceCategory("casa", "expenses", "Água"),
                SourceCategory("Casa", "expenses", "LUZ"),
                SourceCategory("Casa", "expenses", "Internet"),
            ),
        ),
    ]
    snapshot = snap(sheets=sheets)
    r = evaluate_migration(snapshot, [])
    assert keys(r) == {"identity:2026:category:água"}
    found = issue(r, "identity:2026:category:água")
    assert found.kind is IssueKind.CATEGORY_IDENTITY
    assert found.options == ("same:Agua", "new")
    assert not r.can_commit
    assert evaluate_migration(snapshot, [Resolution(found.key, "same:Agua")]).can_commit
    assert evaluate_migration(snapshot, [Resolution(found.key, "new")]).can_commit
    assert not evaluate_migration(snapshot, [Resolution(found.key, "same:Luz")]).can_commit


def test_identities_link_every_name_after_the_first_categorias_year():
    sheets = [
        CategorySheet(
            2025,
            (SourceCategory("Casa", "expenses", "Agua"), SourceCategory("Casa", "expenses", "Luz")),
        ),
        CategorySheet(
            2026,
            (
                SourceCategory("casa", "expenses", "Água"),
                SourceCategory("casa", "expenses", "LUZ"),
                SourceCategory("Lazer", "expenses", "Internet"),
            ),
        ),
    ]
    snapshot = snap(sheets=sheets)
    linked = [
        IdentityDecision(2026, "group", "casa", "Casa", "expenses"),
        IdentityDecision(2026, "group", "Lazer", None, "expenses"),
        IdentityDecision(2026, "category", "Água", "Agua"),
        IdentityDecision(2026, "category", "LUZ", "Luz"),
        IdentityDecision(2026, "category", "Internet", None),
    ]
    undecided = evaluate_migration(snapshot, [])
    assert undecided.identities == tuple(i for i in linked if i.name != "Água")
    same = [Resolution("identity:2026:category:água", "same:Agua")]
    assert evaluate_migration(snapshot, same).identities == tuple(linked)
    new = evaluate_migration(snapshot, [Resolution("identity:2026:category:água", "new")])
    assert IdentityDecision(2026, "category", "Água", None) in new.identities
    assert evaluate_migration(snap(sheets=sheets[:1]), []).identities == ()


def test_two_names_cannot_take_the_same_earlier_identity():
    sheets = [sheet(2025, "Agua"), sheet(2026, "Água", "Aguas")]
    snapshot = snap(sheets=sheets)
    both = [
        Resolution("identity:2026:category:água", "same:Agua"),
        Resolution("identity:2026:category:aguas", "same:Agua"),
    ]
    r = evaluate_migration(snapshot, both)
    assert keys(r, unresolved=True) == {
        "identity:2026:category:água",
        "identity:2026:category:aguas",
    }
    assert "Agua" in issue(r, "identity:2026:category:água").message_pt
    assert "já está ligado" in issue(r, "identity:2026:category:aguas").message_pt
    assert [i.name for i in r.identities if i.kind == "category"] == []
    r = evaluate_migration(snapshot, [both[0], Resolution("identity:2026:category:aguas", "new")])
    assert r.can_commit
    assert [(i.name, i.same_as) for i in r.identities if i.kind == "category"] == [
        ("Água", "Agua"),
        ("Aguas", None),
    ]
    exact = snap(sheets=[sheet(2025, "Agua"), sheet(2026, "Agua", "Água")])
    r = evaluate_migration(exact, [Resolution("identity:2026:category:água", "same:Agua")])
    assert keys(r, unresolved=True) == {"identity:2026:category:água"}
    assert [(i.name, i.same_as) for i in r.identities if i.kind == "category"] == [("Agua", "Agua")]


def test_group_spelling_variant_between_years_needs_identity_decision():
    sheets = [sheet(2025, "Luz", group="Saude"), sheet(2026, "Luz", group="Saúde")]
    r = evaluate_migration(snap(sheets=sheets), [])
    assert keys(r) == {"identity:2026:group:expenses:saúde"}
    assert issue(r, "identity:2026:group:expenses:saúde").options == ("same:Saude", "new")


def test_same_group_name_in_both_sections_keeps_two_identities():
    sheets = [
        CategorySheet(
            2025,
            (
                SourceCategory("Outros", "expenses", "Diversos"),
                SourceCategory("Outros", "income", "Prémios"),
            ),
        ),
        CategorySheet(
            2026,
            (
                SourceCategory("outros", "expenses", "Diversos"),
                SourceCategory("Outro", "income", "Prémios"),
                SourceCategory("Saude", "income", "Reembolsos"),
            ),
        ),
    ]
    snapshot = snap(sheets=sheets)
    r = evaluate_migration(snapshot, [])
    assert keys(r) == {"identity:2026:group:income:outro"}
    found = issue(r, "identity:2026:group:income:outro")
    assert found.options == ("same:Outros", "new")
    assert "receitas" in found.message_pt
    r = evaluate_migration(snapshot, [Resolution(found.key, "same:Outros")])
    assert r.can_commit
    assert [i for i in r.identities if i.kind == "group"] == [
        IdentityDecision(2026, "group", "outros", "Outros", "expenses"),
        IdentityDecision(2026, "group", "Outro", "Outros", "income"),
        IdentityDecision(2026, "group", "Saude", None, "income"),
    ]


def test_category_sheet_problems_need_acknowledgement():
    problem = '2025_Categorias!C9: a categoria "Luz" não tem grupo.'
    snapshot = snap(problems=[problem])
    r = evaluate_migration(snapshot, [])
    found = issue(r, "catsheet:0")
    assert found.kind is IssueKind.CATEGORY_SHEET and problem in found.message_pt
    assert found.sheet == "2025_Categorias" and not r.can_commit
    assert not evaluate_migration(snapshot, [Resolution("catsheet:0", "acknowledge")]).can_commit
    r = evaluate_migration(snapshot, [Resolution("catsheet:0", "acknowledge", reason="Sem uso")])
    assert r.can_commit


def test_openings_require_confirmation():
    openings = [
        OpeningCandidate(Account.BANK, 100000, "2022!D11"),
        OpeningCandidate(Account.BANK, -500, "2022!D11"),
        OpeningCandidate(Account.CR, None, "2022!D12"),
        OpeningCandidate(Account.FE, 30001, "2022!C15", rounded=True),
    ]
    snapshot = snap(openings=openings)
    r = evaluate_migration(snapshot, [])
    assert keys(r, unresolved=True) == {"opening:bank", "opening:cr", "opening:fe"}
    assert all(i.options == ("confirm",) for i in r.issues)
    assert "2022!D11" in issue(r, "opening:bank").message_pt
    assert r.openings == ()
    confirm = [Resolution(f"opening:{a}", "confirm") for a in ("bank", "cr", "fe")]
    r = evaluate_migration(snapshot, confirm)
    assert keys(r, unresolved=True) == {"opening:cr", "opening:fe"}
    assert r.openings == (OpeningCandidate(Account.BANK, 99500, "2022!D11"),)
    confirm[1:] = [
        Resolution("opening:cr", "confirm", cents=5000),
        Resolution("opening:fe", "confirm", cents=30000),
    ]
    r = evaluate_migration(snapshot, confirm)
    assert r.can_commit
    assert r.openings == (
        OpeningCandidate(Account.BANK, 99500, "2022!D11"),
        OpeningCandidate(Account.CR, 5000, "2022!D12"),
        OpeningCandidate(Account.FE, 30000, "2022!C15"),
    )


def test_manual_adjustment_can_become_dated_balance_correction():
    candidate = ManualAdjustmentCandidate("2026", "E15", "=D15-X+150", 2026, 2, Account.FE, 15000)
    snapshot = snap(adjustments=[candidate])
    r = evaluate_migration(snapshot, [])
    found = issue(r, "adjust:2026!E15")
    assert found.kind is IssueKind.MANUAL_ADJUSTMENT
    assert found.options == ("balance_correction", "acknowledge")
    no_reason = evaluate_migration(snapshot, [Resolution(found.key, "balance_correction")])
    assert not no_reason.can_commit and not no_reason.corrections
    r = evaluate_migration(snapshot, [Resolution(found.key, "balance_correction", reason="Juros")])
    assert r.corrections == (
        NewAdjustment(
            date(2026, 2, 28), Account.FE, 15000, "correction", "Juros", "adjust:2026!E15"
        ),
    )
    assert r.can_commit
    edited = Resolution(
        found.key,
        "balance_correction",
        reason="Juros",
        effective_date=date(2026, 2, 10),
        cents=14000,
    )
    r = evaluate_migration(snapshot, [edited])
    assert (r.corrections[0].date, r.corrections[0].cents) == (date(2026, 2, 10), 14000)
    r = evaluate_migration(snapshot, [Resolution(found.key, "acknowledge", reason="Já incluído")])
    assert r.can_commit and not r.corrections


def test_manual_adjustment_without_amount_or_account_needs_them():
    candidate = ManualAdjustmentCandidate(
        "2026", "F9", "=X+'2026_Movimentos'!C3", 2026, 3, None, None
    )
    snapshot = snap(adjustments=[candidate])
    key = "adjust:2026!F9"
    partial = Resolution(key, "balance_correction", reason="Ajuste", cents=500)
    assert not evaluate_migration(snapshot, [partial]).can_commit
    bad_account = Resolution(key, "balance_correction", reason="Ajuste", cents=500, value="xx")
    assert not evaluate_migration(snapshot, [bad_account]).can_commit
    full = Resolution(key, "balance_correction", reason="Ajuste", cents=500, value="bank")
    r = evaluate_migration(snapshot, [full])
    assert r.corrections == (
        NewAdjustment(date(2026, 3, 31), Account.BANK, 500, "correction", "Ajuste", key),
    )
    assert evaluate_migration(snapshot, [Resolution(key, "acknowledge", reason="Ok")]).can_commit


@pytest.fixture
def snapshot_with_expected():
    """2025: salary 1000,00 in January and March, expenses 100,00 every month to April.

    The workbook's bank balance has a 150,00 plug from February on.
    """
    rows = [
        src(3, date(2025, 1, 5), "1000", "rbc"),
        src(4, date(2025, 3, 5), "1000", "rbc"),
        *(src(10 + m, date(2025, m, 20), "-100", "dbc") for m in range(1, 5)),
    ]
    bank = {1: 90000, 2: 95000, 3: 185000, 4: 175000}
    expected = {
        **{annual("income_bank", m): {1: 100000, 3: 100000}.get(m, 0) for m in range(1, 13)},
        **{annual("expense_bank", m): (-10000 if m <= 4 else 0) for m in range(1, 13)},
        **{annual("accumulated_bank", m): cents for m, cents in bank.items()},
    }
    return snap(rows, expected=expected)


def test_monthly_flow_mismatch_is_reported(snapshot_with_expected):
    expected = dict(snapshot_with_expected.expected.values)
    expected[annual("income_bank", 1)] = 110000
    expected[annual("income_bank", 3)] = 90000
    r = evaluate_migration(snap(snapshot_with_expected.rows, expected=expected), [])
    assert keys(r, unresolved=True) >= {"diff:2025-01:income_bank", "diff:2025-03:income_bank"}
    found = issue(r, "diff:2025-01:income_bank")
    assert found.kind is IssueKind.DISCREPANCY and found.options == ("accept_difference",)
    reasons = [
        Resolution("diff:2025-01:income_bank", "accept_difference", reason="Prémio"),
        Resolution("diff:2025-03:income_bank", "accept_difference", reason="Erro Excel"),
    ]
    r = evaluate_migration(snap(snapshot_with_expected.rows, expected=expected), reasons)
    assert set(r.accepted) >= {
        AcceptedDifference(annual("income_bank", 1), 10000, "Prémio"),
        AcceptedDifference(annual("income_bank", 3), -10000, "Erro Excel"),
    }


def test_discrepancy_reports_first_changing_month_only(snapshot_with_expected):
    r = evaluate_migration(snapshot_with_expected, [])
    assert keys(r) == {"diff:2025-02:accumulated_bank"}
    found = issue(r, "diff:2025-02:accumulated_bank")
    assert found.options == ("balance_correction", "accept_difference")
    assert "150,00 €" in found.message_pt and not r.can_commit


def test_balance_correction_resolution_clears_the_discrepancy(snapshot_with_expected):
    fix = Resolution("diff:2025-02:accumulated_bank", "balance_correction", reason="Juros")
    r = evaluate_migration(snapshot_with_expected, [fix])
    assert r.corrections == (
        NewAdjustment(
            date(2025, 2, 28),
            Account.BANK,
            15000,
            "correction",
            "Juros",
            "diff:2025-02:accumulated_bank",
        ),
    )
    assert not r.unresolved and r.can_commit and not r.accepted
    assert issue(r, fix.issue_key) not in r.unresolved  # resolved, still listed


def test_edited_balance_correction_keeps_the_residual_visible(snapshot_with_expected):
    key = "diff:2025-02:accumulated_bank"
    partial = Resolution(key, "balance_correction", reason="Juros", cents=10000)
    r = evaluate_migration(snapshot_with_expected, [partial])
    assert keys(r, unresolved=True) == {f"{key}:resto"}
    rest = issue(r, f"{key}:resto")
    assert rest.kind is IssueKind.DISCREPANCY
    assert rest.options == ("balance_correction", "accept_difference")
    assert "50,00 €" in rest.message_pt and not r.can_commit
    assert [c.cents for c in r.corrections] == [10000]
    accept = Resolution(f"{key}:resto", "accept_difference", reason="Excel")
    r = evaluate_migration(snapshot_with_expected, [partial, accept])
    assert r.can_commit and not r.unresolved
    assert r.accepted == (AcceptedDifference(annual("accumulated_bank", 2), 5000, "Excel"),)
    second = Resolution(f"{key}:resto", "balance_correction", reason="Comissão")
    r = evaluate_migration(snapshot_with_expected, [partial, second])
    assert r.can_commit and not r.accepted
    assert r.corrections == (
        NewAdjustment(date(2025, 2, 28), Account.BANK, 10000, "correction", "Juros", key),
        NewAdjustment(
            date(2025, 2, 28), Account.BANK, 5000, "correction", "Comissão", f"{key}:resto"
        ),
    )
    short = Resolution(f"{key}:resto", "balance_correction", reason="Comissão", cents=2000)
    r = evaluate_migration(snapshot_with_expected, [partial, short])
    assert keys(r, unresolved=True) == {f"{key}:resto"}


def test_balance_correction_date_must_fall_in_its_month(snapshot_with_expected):
    key = "diff:2025-02:accumulated_bank"
    inside = Resolution(key, "balance_correction", reason="Juros", effective_date=date(2025, 2, 10))
    r = evaluate_migration(snapshot_with_expected, [inside])
    assert r.can_commit and [c.date for c in r.corrections] == [date(2025, 2, 10)]
    for day in (date(2025, 3, 5), date(2025, 1, 31)):
        outside = replace(inside, effective_date=day)
        r = evaluate_migration(snapshot_with_expected, [outside])
        assert keys(r, unresolved=True) == {key} and not r.corrections
        assert "A data da correção tem de estar em 02/2025." in issue(r, key).message_pt


def test_accepted_difference_is_listed_and_clears_later_months(snapshot_with_expected):
    accept = Resolution("diff:2025-02:accumulated_bank", "accept_difference", reason="Excel")
    r = evaluate_migration(snapshot_with_expected, [accept])
    assert r.accepted == (AcceptedDifference(annual("accumulated_bank", 2), 15000, "Excel"),)
    assert not r.unresolved and r.can_commit and not r.corrections
    expected = dict(snapshot_with_expected.expected.values)
    expected[annual("accumulated_bank", 4)] = 170000
    r = evaluate_migration(snap(snapshot_with_expected.rows, expected=expected), [accept])
    assert keys(r, unresolved=True) == {"diff:2025-04:accumulated_bank"}


def test_product_balance_compares_december_only():
    rows = [src(3, date(2025, 2, 1), "-300", "fe")]
    expected = {
        annual("expense_bank", 1): 0,
        annual("invested", 2): -30000,
        annual("fe", 11): 99,
        annual("fe", 12): 25000,
    }
    r = evaluate_migration(snap(rows, expected=expected), [])
    assert keys(r) == {"diff:2025-12:fe"}
    assert "-50,00 €" in issue(r, "diff:2025-12:fe").message_pt


def test_template_years_are_not_compared():
    expected = {
        annual("income_bank", 1, 2026): 0,
        annual("expense_bank", 1, 2026): None,
        annual("accumulated_bank", 1, 2026): 123,
    }
    rows = [src(3, date(2026, 1, 5), "10", "rbc", year=2026)]
    assert evaluate_migration(snap(rows, expected=expected), []).can_commit


def test_discrepancies_wait_for_other_blocking_issues(snapshot_with_expected):
    rows = (*snapshot_with_expected.rows, src(30, kind="tele"))
    snapshot = snap(rows, expected=snapshot_with_expected.expected.values)
    assert keys(evaluate_migration(snapshot, [])) == {"type:tele"}
    r = evaluate_migration(snapshot, [Resolution(f"row:{S25}!30", "exclude", reason="Teste")])
    assert "diff:2025-02:accumulated_bank" in keys(r)


def test_openings_and_corrections_feed_the_comparison():
    rows = [src(3, date(2025, 1, 5), "-100", "dbc")]
    adjustment = ManualAdjustmentCandidate("2025", "E11", "=D11+50", 2025, 2, Account.BANK, 5000)
    expected = {
        annual("expense_bank", 1): -10000,
        annual("accumulated_bank", 1): 90000,
        annual("accumulated_bank", 2): 95000,
    }
    snapshot = snap(
        rows,
        openings=[OpeningCandidate(Account.BANK, 100000, "2025!D11")],
        adjustments=[adjustment],
        expected=expected,
    )
    resolutions = [
        Resolution("opening:bank", "confirm"),
        Resolution("adjust:2025!E11", "balance_correction", reason="Juros"),
    ]
    assert evaluate_migration(snapshot, resolutions).can_commit


def test_sheet_summaries_count_and_sum_signed_amounts():
    rows = [
        src(3, amount="900", kind="rbc"),
        src(4, amount="-12.5"),
        src(5, amount="-7"),
        src(3, date(2026, 1, 2), "-1", year=2026),
    ]
    resolutions = [Resolution(f"row:{S25}!5", "exclude", reason="Duplicado")]
    r = evaluate_migration(snap(rows), resolutions)
    assert r.sheet_summaries == (
        SheetSummary(S25, 2, 88750, 1),
        SheetSummary("2026_Movimentos", 1, -100, 0),
    )


def test_unknown_keys_and_invalid_choices_are_ignored():
    snapshot = snap([src(3, kind="tele")])
    r = evaluate_migration(
        snapshot, [Resolution("type:gone", "dbc"), Resolution("type:tele", "nope")]
    )
    assert keys(r) == {"type:tele"} and keys(r, unresolved=True) == {"type:tele"}


def test_evaluation_is_stateless(clean_snapshot):
    before = (clean_snapshot.rows, dict(clean_snapshot.expected.values), clean_snapshot.openings)
    resolutions = confirm_openings(clean_snapshot)
    saved = list(resolutions)
    first = evaluate_migration(clean_snapshot, resolutions)
    second = evaluate_migration(clean_snapshot, resolutions)
    assert first == second
    assert resolutions == saved
    assert (
        clean_snapshot.rows,
        dict(clean_snapshot.expected.values),
        clean_snapshot.openings,
    ) == before
    assert evaluate_migration(clean_snapshot, []) != first


def test_synthetic_workbook_end_to_end(tmp_path):
    path = build_synthetic_workbook(
        tmp_path / "sintetico.xlsx",
        sample_rows_by_year(),
        categories=sample_categories(),
        manual_adjustment=True,
    )
    snapshot = read_workbook(path)
    old = "2022_Movimentos"
    r = evaluate_migration(snapshot, [])
    assert keys(r, unresolved=True) == {
        "type:tele",
        "type:carro",
        "type:if",
        f"year:{old}!7",
        f"date:{old}!8",
        "opening:bank",
        "opening:cr",
        "opening:fe",
        "opening:dp",
        "adjust:2025!E15",
        "adjust:2025!F9",
    }
    resolutions = [
        Resolution("type:tele", "dbc"),
        Resolution("type:carro", "dbc"),
        Resolution("type:if", "fe"),
        Resolution(f"year:{old}!7", "keep_date"),
        Resolution(f"date:{old}!8", "exclude", reason="Sem data"),
        *confirm_openings(snapshot),
        Resolution("adjust:2025!E15", "balance_correction", reason="Reforço"),
        Resolution("adjust:2025!F9", "acknowledge", reason="Referência a movimento"),
    ]
    r = evaluate_migration(snapshot, resolutions)
    assert r.can_commit and not r.unresolved
    assert r.sheet_summaries == (
        SheetSummary(old, 5, 100000 - 3000 - 4000 - 10000 - 500, 1),
        SheetSummary("2025_Movimentos", 3, 1250 - 2000 + 90000, 0),
    )
    assert [p.category_name for p in r.planned if p.source.sheet != old] == [
        "Supermercado",
        "Água",
        "Salário",
    ]
    assert r.corrections == (
        NewAdjustment(
            date(2025, 2, 28), Account.FE, 15000, "correction", "Reforço", "adjust:2025!E15"
        ),
    )
    assert {o.account: o.cents for o in r.openings} == {
        Account.BANK: 100000,
        Account.CR: 5000,
        Account.FE: 30000,
        Account.DP: 200000,
    }


def test_unrecognized_annual_sheet_layout_blocks_until_acknowledged(tmp_path):
    snapshot = read_workbook(build_english_header_workbook(tmp_path / "ingles.xlsx"))
    r = evaluate_migration(snapshot, [])
    assert keys(r, unresolved=True) == {"layout:2026"}
    found = issue(r, "layout:2026")
    assert found.kind == IssueKind.SHEET_LAYOUT and found.options == ("acknowledge",)
    assert found.sheet == "2026" and "o cabeçalho dos meses não foi reconhecido" in found.message_pt
    assert "layout:2027" not in keys(r)

    r = evaluate_migration(snapshot, [Resolution("layout:2026", "acknowledge")])
    assert not r.can_commit
    r = evaluate_migration(
        snapshot, [Resolution("layout:2026", "acknowledge", reason="Cabeçalhos em inglês")]
    )
    assert r.can_commit and not r.unresolved


def test_annual_sheet_without_accumulated_rows_is_a_layout_issue():
    values = {annual("income_bank", 1): 0}
    sheets = SheetsSeen(annual=MappingProxyType({2025: ("falta a linha Acumulado Bc",)}))
    snapshot = replace(
        snap([src(3)]), expected=ExpectedValues(MappingProxyType(values), sheets)
    )
    r = evaluate_migration(snapshot, [])
    assert keys(r, unresolved=True) == {"layout:2025"}
    assert "falta a linha Acumulado Bc" in issue(r, "layout:2025").message_pt
