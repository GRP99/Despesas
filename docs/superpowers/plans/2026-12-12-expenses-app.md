# Expenses App Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Replace `Despesas.xlsm` with a local Python web app that records, searches and reports expenses, manages year-specific categories, imports monthly statements and migrates the workbook history into SQLite.

**Architecture:** Package `despesas` in layers. `domain` is pure (money, timeline, reports). `storage` owns SQLite. `services` hold use cases. `migration` and `importing` parse files and stage reviews. `web` holds Flask blueprints and Jinja templates. Dependencies point inward. Only `storage` writes SQL. `domain` imports nothing from the other layers.

**Tech Stack:** Python 3.12+, Flask 3, Flask-WTF (CSRF only), Waitress, stdlib `sqlite3`, openpyxl, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-12-expenses-app-design.md`

## Global Constraints

- Python 3.12+. Flask with Jinja, Waitress, stdlib SQLite, openpyxl and csv, Flask-WTF CSRF. No Angular/React, Node, cloud service or Excel automation.
- Portuguese UI text, English identifiers.
- Amounts are integer cents. Decimal only at import boundaries. Never discard fractional cents silently.
- Bind to 127.0.0.1 only. Enforce Host and Origin checks and CSRF on every mutation and upload. No external font, script or image.
- Start with `python -m despesas`. Per-user data directory outside the install directory, `--data-dir` override, path shown in the UI.
- Never modify, execute or write `Despesas.xlsm`. Never use `eval`. Never commit the workbook or a populated database. Tests use synthetic fixtures. Mockup values are fictional and never imported.
- Parameterized SQL and transactions only. Schema is versioned and backed up before any schema migration.
- Signed amounts. Eight types: `rbc rcr dbc dcr fe dp crt pi`. Dates are ISO in storage and `dd/mm/yyyy` on screen. Every accepted date has a year in `MIN_YEAR..MAX_YEAR` (1990..2100), the same range as the `years` table.
- Search folds case and accents (`agua` finds `Água`). Category name uniqueness folds case only, per the spec.
- Closing balances derive from opening balances plus all earlier movements. Never store copied yearly closings.
- `Geral` shows exactly eight indicators: Rendimentos, Despesas, Investido, Lucro, Fundo de emergência, Depósitos a prazo, Certificados, Plano de investimento.
- Category rows net income and expense movements. Financial subtotals use movement types. Investments never enter income, expenses or profit.
- Annual Investido row shows the bank-side flow (`-MonthFigures.invested`). `Geral` Investido is the change in total product balances (December closing minus previous December closing, product corrections included). Both pages carry captions that name the sign.
- Categorias bottom has three blocks: `Total categorizado` (categorized rows only, matches Excel), `Sem categoria` (bridge rows) and `Total financeiro` (type-based). Identity: financial profit = categorized profit + uncategorized expenses + uncategorized income.
- The final app reproduces the workbook's displayed values for 2025, 2026, `Geral` and both `Categorias` reports, except documented divergences. `python -m despesas.migration.validate` checks this on the user's computer. No real financial value enters the repository.
- Migration targets an empty database only. It is atomic and idempotent. No silent plug amounts, no fuzzy category merges.
- Upload limits on bytes, rows and decompressed size. Previews write nothing to the database.

## Review Focus

Likeliest uncovered failure modes. Each has a named test in its owning task.

1. Fresh empty database: every page renders an empty state, including `Geral` with no years. `tests/test_empty_database.py::test_every_page_renders_on_empty_database` (created in Task 9, extended in Tasks 10, 12, 14, 20).
2. Amount typing: `1.234,56`, `12,5`, `-0,99`, `12.50 €` parse. `1.234` and `1,2345` give a field error. `test_amount_field_parsing` (Task 10).
3. Accent and case-insensitive search, and CSV formula neutralization. `test_search_is_case_insensitive_for_accents` (Task 7), `test_csv_neutralizes_formula_cells` (Task 11).
4. Portuguese bank CSV: `;`, BOM or cp1252, quoted multi-line text, comma decimals, wrong encoding shows an error. `test_portuguese_bank_csv` (Task 19).
5. Invalid inputs write nothing: lock file `~$`, corrupt, `.xls`, non-SQLite or newer-schema backup. `test_rejects_lock_file_corrupt_and_xls` (Task 15), `test_invalid_restore_leaves_database_intact` (Task 14).
6. Real-workbook parity: the migrated database reproduces the workbook's displayed reports. `test_validate_reports_match_and_divergences` (Task 21), run locally with the real workbook per Task 21 Step 6.

## Conventions

- Tests: `.venv/bin/python -m pytest <path> -q` (Windows: `.venv\Scripts\python`). Lint: `.venv/bin/ruff check despesas tests`.
- Commit steps: stage only the task's files, ask the user to confirm, subject only (no ticket), imperative, under 50 characters, trailer `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`.
- The CSP is `default-src 'self'`. Templates contain no inline `style=`, `<script>` bodies or `on*=` attributes. Behavior lives in `static/app.js`.
- Write tests first. Implement the smallest code that passes. Refactor only with green tests.

## Module Map

`despesas/domain/`: `money.py`, `movement_types.py`, `timeline.py`, `layout.py`, `reports.py`, `names.py`.
`despesas/storage/`: `database.py`, `schema.py`, `years.py`, `adjustments.py`, `categories.py`, `movements.py`, `profiles.py`.
`despesas/services/`: `category_config.py`, `movements.py`, `report_service.py`, `container.py`, `csv_export.py`, `backup.py`, `staging.py`.
`despesas/migration/`: `formula.py`, `legacy_types.py`, `workbook_reader.py`, `report_sheets.py`, `plan.py`, `commit.py`, `validate.py`.
`despesas/importing/`: `readers.py`, `mapping.py`, `duplicates.py`, `commit.py`.
`despesas/web/`: `app.py`, `security.py`, `movements.py`, `reports.py`, `categories.py`, `data.py`, `imports.py`, `templates/`, `static/`.
`despesas/`: `config.py`, `launcher.py`, `instance_lock.py`, `__main__.py`.

---

### Task 1: Scaffold

**Files:** Create `pyproject.toml`, `.gitignore`, `despesas/__init__.py`, `tests/__init__.py`, `tests/test_smoke.py`, `docs/superpowers/mockups/expense-workspace-v3.html`.

**Interfaces:** Produces `despesas.__version__ == "0.1.0"`.

- [ ] **Step 1: Write failing tests** in `tests/test_smoke.py`:
```python
def test_package_has_version():
    import despesas
    assert despesas.__version__ == "0.1.0"

def test_gitignore_protects_private_data():
    lines = Path(".gitignore").read_text().splitlines()
    for entry in ("Despesas.xlsm", "~$*", "*.db", "*.sqlite", ".superpowers/", ".venv/", "to validate/", ".idea/"):
        assert entry in lines
```
- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_smoke.py -q`. Expect FAIL (no package, no `.gitignore`).
- [ ] **Step 3: Implement.** Run `git init` (the directory is not a repository). Write `.gitignore` with the entries above plus `__pycache__/`, `*.egg-info/`, `.pytest_cache/`, `.ruff_cache/`. Write `pyproject.toml`: `requires-python >=3.12`; dependencies `Flask>=3.0`, `Flask-WTF>=1.2`, `waitress>=3.0`, `openpyxl>=3.1`; extra `dev` with `pytest>=8`, `ruff>=0.5`; setuptools package data for `web/templates/**` and `web/static/*`; pytest `testpaths=["tests"]`; ruff `line-length=100`. Add `despesas/__init__.py` with `__version__`. Copy the approved mockup from `~/.copilot/session-state/5a146d3a-5072-4735-baa8-aa9fb7c13639/files/.superpowers/brainstorm/83288-1797079053/content/expense-workspace-v3.html` into `docs/superpowers/mockups/`. `to validate/` holds screenshots of real reports and stays ignored. Run `.venv/bin/python -m pip install -e ".[dev]"`.
- [ ] **Step 4: Run** the smoke tests. Expect PASS. Run `git status --short` and confirm `Despesas.xlsm`, `~$Despesas.xlsm`, `.venv`, `.idea`, `to validate` and `.superpowers` are absent from the list.
- [ ] **Step 5: Commit** `Scaffold project and protect private data`.

---

### Task 2: Money and dates

**Files:** Create `despesas/domain/__init__.py`, `despesas/domain/money.py`. Test `tests/test_money.py`.

**Interfaces:**
```python
Cents = int
class AmountError(ValueError): ...
class AmbiguousAmount(AmountError): ...   # lone non-decimal separator + exactly 3 digits
class DateError(ValueError): ...
@dataclass(frozen=True)
class RoundedCents: cents: int; rounded: bool
def parse_amount(text: str, decimal_separator: str = ",") -> Decimal
def to_cents(value: Decimal) -> RoundedCents          # ROUND_HALF_UP
def format_eur(cents: int) -> str                      # -123456 -> "-1.234,56 €"
MIN_YEAR, MAX_YEAR = 1990, 2100
def check_year(value: date) -> date                    # DateError outside MIN_YEAR..MAX_YEAR
def parse_pt_date(text: str) -> date                   # dd/mm/yyyy only, then check_year
def format_pt_date(value: date) -> str
```
Rules: strip `€`, spaces, nbsp. Accept `−` (U+2212) as minus. A non-decimal separator is a thousands separator only before groups of exactly 3 digits. A lone one before 1 or 2 digits is read as the decimal point. A lone one before exactly 3 digits raises `AmbiguousAmount`.

- [ ] **Step 1: Write failing tests:**
```python
@pytest.mark.parametrize("text,sep,expected", [
    ("1.234,56", ",", "1234.56"), ("12,5", ",", "12.5"), ("-0,99", ",", "-0.99"),
    ("12.50 €", ",", "12.50"), ("€ 1 234,00", ",", "1234.00"),
    ("1,234.56", ".", "1234.56"), ("\u221212,00", ",", "-12.00"), ("1,2345", ",", "1.2345")])
def test_parse_amount_accepts_common_forms(text, sep, expected):
    assert parse_amount(text, sep) == Decimal(expected)

@pytest.mark.parametrize("text,sep", [("1.234", ","), ("1,234", ".")])
def test_lone_separator_with_three_digits_is_ambiguous(text, sep):
    with pytest.raises(AmbiguousAmount): parse_amount(text, sep)

@pytest.mark.parametrize("text", ["", "abc", "12,3,4", "1.2.3,4"])
def test_garbage_raises_amount_error(text):
    with pytest.raises(AmountError): parse_amount(text, ",")

def test_to_cents_rounds_half_up_and_reports_it():
    assert to_cents(Decimal("1.005")) == RoundedCents(101, True)
    assert to_cents(Decimal("-1.005")) == RoundedCents(-101, True)
    assert to_cents(Decimal("12.50")) == RoundedCents(1250, False)

def test_format_eur(): assert (format_eur(-123456), format_eur(0), format_eur(-5)) == ("-1.234,56 €", "0,00 €", "-0,05 €")

def test_pt_dates():
    assert parse_pt_date("31/12/2025") == date(2025, 12, 31)
    assert format_pt_date(date(2026, 1, 5)) == "05/01/2026"
    for bad in ("2025-12-31", "31/02/2025", "", "01/01/1989", "01/01/2101"):
        with pytest.raises(DateError): parse_pt_date(bad)
```
- [ ] **Step 2: Run** `pytest tests/test_money.py -q`. Expect FAIL (ImportError).
- [ ] **Step 3: Implement** the signatures above. Keep one level of nesting per function. Split `parse_amount` into `_clean`, `_split_sign` and `_normalize_separators` helpers.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add money parsing and Portuguese formatting`.

---

### Task 3: Movement types and timeline

**Files:** Create `despesas/domain/movement_types.py`, `despesas/domain/timeline.py`. Test `tests/test_timeline.py`.

**Interfaces:**
```python
class Account(StrEnum): BANK="bank"; CR="cr"; FE="fe"; DP="dp"; CRT="crt"; PI="pi"
PRODUCTS: tuple[Account, ...]   # FE, DP, CRT, PI
class MovementType(StrEnum): RBC="rbc"; RCR="rcr"; DBC="dbc"; DCR="dcr"; FE="fe"; DP="dp"; CRT="crt"; PI="pi"
INCOME_TYPES; EXPENSE_TYPES; INVESTMENT_TYPES: frozenset[MovementType]
LABELS_PT: dict[MovementType, str]
def effects(kind: MovementType, cents: int) -> dict[Account, int]
# rbc/dbc -> BANK +c. rcr/dcr -> CR +c. fe/dp/crt/pi -> BANK +c and product -c.
@dataclass(frozen=True) class LedgerEntry: date: date; type: MovementType; cents: int; category_id: int | None = None
@dataclass(frozen=True) class Adjustment: date: date; account: Account; cents: int
@dataclass(frozen=True)
class MonthFigures:
    income_bank: int; income_cr: int; expense_bank: int; expense_cr: int; invested: int
    closing: Mapping[Account, int]            # all six accounts present
    # properties: income, expenses, profit, available, investments_total, wealth, invested_bank_flow
    # invested_bank_flow = -invested. Annual page shows it (negative when money goes into products).
class Timeline:
    years: tuple[int, ...]                    # years with entries
    def month(self, year: int, month: int) -> MonthFigures
    def opening(self, year: int) -> Mapping[Account, int]   # closing of previous December
def build_timeline(entries: Iterable[LedgerEntry], adjustments: Iterable[Adjustment]) -> Timeline
```
An adjustment counts in the month containing its date and affects balances only. Months before the first effect show zero closings. Months after the last carry the last closing.

- [ ] **Step 1: Write failing tests:**
```python
def e(d, t, c, cat=None): return LedgerEntry(date.fromisoformat(d), MovementType(t), c, cat)

def test_negative_investment_moves_bank_money_to_product():
    m = build_timeline([e("2026-01-10", "fe", -50000)], []).month(2026, 1)
    assert (m.invested, m.income, m.expenses, m.profit) == (50000, 0, 0, 0)
    assert m.invested_bank_flow == -50000
    assert m.closing[Account.BANK] == -50000 and m.closing[Account.FE] == 50000

def test_positive_withdrawal_reverses_transfer():
    m = build_timeline([e("2026-01-10", "dp", 20000)], []).month(2026, 1)
    assert (m.invested, m.closing[Account.BANK], m.closing[Account.DP]) == (-20000, 20000, -20000)

def test_income_and_expense_types_are_not_sign_constrained():
    m = build_timeline([e("2026-01-02", "rbc", -500), e("2026-01-03", "dbc", 300)], []).month(2026, 1)
    assert (m.income_bank, m.expense_bank) == (-500, 300)

def test_balances_carry_across_empty_months_and_years():
    tl = build_timeline([e("2022-04-01", "dbc", -100), e("2024-02-01", "rbc", 50)], [])
    assert tl.month(2023, 6).closing[Account.BANK] == -100
    assert tl.opening(2024)[Account.BANK] == -100 and tl.month(2024, 2).closing[Account.BANK] == -50
    assert tl.month(2021, 5).closing[Account.BANK] == 0 and tl.month(2030, 1).closing[Account.BANK] == -50

def test_opening_adjustment_dated_previous_december_31():
    tl = build_timeline([e("2022-04-01", "dbc", -100)], [Adjustment(date(2021, 12, 31), Account.BANK, 12345)])
    assert tl.opening(2022)[Account.BANK] == 12345

def test_correction_changes_balance_not_flows():
    tl = build_timeline([e("2023-01-05", "rbc", 1)], [Adjustment(date(2023, 2, 15), Account.DP, 3000)])
    assert tl.month(2023, 2).invested == 0 and tl.month(2023, 2).closing[Account.DP] == 3000
    assert tl.month(2023, 1).closing[Account.DP] == 0

def test_wealth_is_available_plus_products(): ...  # rbc 100, rcr 40, fe -30 -> wealth 140, available 110
def test_empty_timeline_is_all_zero(): assert build_timeline([], []).years == ()
```
- [ ] **Step 2: Run** `pytest tests/test_timeline.py -q`. Expect FAIL (ImportError).
- [ ] **Step 3: Implement.** Aggregate effects per `(year, month)`, then prefix sums over the span from the first to the last month. `effects` is a pure table lookup. Use the frozen dataclasses above.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add movement types and balance timeline`.

---

### Task 4: Pure reports

**Files:** Create `despesas/domain/layout.py`, `despesas/domain/reports.py`. Test `tests/test_reports.py`.

**Interfaces:**
```python
Section = Literal["expenses", "income"]
@dataclass(frozen=True) class CategoryLayout: category_id: int; name: str; sort_order: int; active: bool
@dataclass(frozen=True) class GroupLayout: group_id: int; label: str; section: Section; sort_order: int; categories: tuple[CategoryLayout, ...]
@dataclass(frozen=True) class YearLayout: year: int; groups: tuple[GroupLayout, ...]

@dataclass(frozen=True) class AnnualReport: year: int; opening: Mapping[Account, int]; months: tuple[MonthFigures, ...]; total: MonthFigures
# total: flows are year sums, closing is December's closing. months has 12 items.
def build_annual_report(timeline: Timeline, year: int) -> AnnualReport

@dataclass(frozen=True) class GeneralColumn: year: int; income: int; expenses: int; invested: int; profit: int; products: Mapping[Account, int]
# invested = sum of products at December closing minus sum of products at timeline.opening(year). Corrections included.
@dataclass(frozen=True) class GeneralReport: columns: tuple[GeneralColumn, ...]     # newest year first
def build_general_report(timeline: Timeline, years: Sequence[int]) -> GeneralReport

Row = tuple[int, ...]   # 12 month values, total is sum(row)
@dataclass(frozen=True) class CategoryRow: category_id: int; name: str; active: bool; months: Row; total: int
@dataclass(frozen=True) class GroupBlock: group_id: int; label: str; section: Section; rows: tuple[CategoryRow, ...]; months: Row; total: int
@dataclass(frozen=True)
class CategoryReport:
    year: int; groups: tuple[GroupBlock, ...]
    uncategorized_expenses: Row; uncategorized_income: Row
    investments: tuple[CategoryRow, ...]       # categorized investment types, shown apart
    expenses: Row; income: Row; profit: Row    # Total financeiro: by movement type, all entries
    categorized_expenses: Row                  # Total categorizado: sum of expenses-section group rows
    categorized_income: Row                    # sum of income-section group rows
    categorized_profit: Row                    # categorized_expenses + categorized_income, per month
def build_category_report(year: int, layout: YearLayout, entries: Iterable[LedgerEntry]) -> CategoryReport
# Test helper in tests/test_reports.py: layout_with(casa: int | None = None, salario: int | None = None) -> YearLayout
# expenses group "Casa" holding category id `casa`, income group "Receitas" holding category id `salario`.
```

- [ ] **Step 1: Write failing tests:**
```python
def test_annual_closing_column_is_december_not_a_sum():
    tl = build_timeline([e(f"2026-{m:02d}-05", "rbc", 1000) for m in range(1, 13)],
                        [Adjustment(date(2025, 12, 31), Account.BANK, 500)])
    r = build_annual_report(tl, 2026)
    assert len(r.months) == 12 and r.opening[Account.BANK] == 500
    assert r.total.income_bank == 12000 and r.total.closing[Account.BANK] == 12500

def test_general_report_has_eight_indicators_newest_first():
    r = build_general_report(tl, [2024, 2026, 2025])
    assert [c.year for c in r.columns] == [2026, 2025, 2024]
    assert set(r.columns[0].products) == set(PRODUCTS)

def test_general_invested_is_change_in_product_balances():
    tl = build_timeline([e("2025-03-01", "fe", -30000), e("2026-03-01", "dp", 20000)],
                        [Adjustment(date(2026, 2, 15), Account.DP, 3000)])
    cols = {c.year: c for c in build_general_report(tl, [2025, 2026]).columns}
    assert cols[2025].invested == 30000                    # equals the flow without corrections
    assert cols[2026].invested == -17000                   # 3000 correction minus 20000 withdrawal
    assert sum(cols[2026].products.values()) == 30000 - 17000

def test_first_year_general_invested_starts_from_opening_balances():
    tl = build_timeline([e("2022-05-01", "dp", -1000)], [Adjustment(date(2021, 12, 31), Account.DP, 100000)])
    assert build_general_report(tl, [2022]).columns[0].invested == 1000

def test_category_row_nets_expense_and_reimbursement():       # acceptance 15
    r = build_category_report(2026, layout_with(casa=1), [e("2026-03-01", "dbc", -10000, 1), e("2026-03-09", "rbc", 2000, 1)])
    assert r.groups[0].rows[0].total == -8000 and r.groups[0].total == -8000
    assert (sum(r.expenses), sum(r.income), sum(r.profit)) == (-10000, 2000, -8000)

def test_categorized_investment_is_shown_apart_and_not_in_totals():
    r = build_category_report(2026, layout_with(casa=1), [e("2026-03-01", "fe", -30000, 1)])
    assert r.investments[0].total == -30000 and sum(r.profit) == 0 and r.groups[0].total == 0

def test_uncategorized_money_stays_visible_and_empty_categories_remain():
    r = build_category_report(2026, layout_with(casa=1), [e("2026-01-01", "dbc", -500), e("2026-01-02", "rbc", 900)])
    assert r.uncategorized_expenses[0] == -500 and r.uncategorized_income[0] == 900
    assert r.groups[0].rows[0].total == 0

def test_other_years_are_ignored(): ...

def test_categorized_totals_bridge_to_financial_totals():
    r = build_category_report(2026, layout_with(casa=1, salario=2), [
        e("2026-03-01", "dbc", -10000, 1), e("2026-03-09", "rbc", 2000, 1), e("2026-03-10", "rbc", 30000, 2),
        e("2026-03-11", "dbc", -500), e("2026-03-12", "rbc", 900)])
    assert (sum(r.categorized_expenses), sum(r.categorized_income), sum(r.categorized_profit)) == (-8000, 30000, 22000)
    assert (sum(r.expenses), sum(r.income), sum(r.profit)) == (-10500, 32900, 22400)
    assert r.profit[2] == r.categorized_profit[2] + r.uncategorized_expenses[2] + r.uncategorized_income[2]

def test_categorized_investment_stays_out_of_categorized_totals():
    r = build_category_report(2026, layout_with(casa=1, salario=2), [e("2026-03-01", "pi", -30000, 1)])
    assert sum(r.categorized_expenses) == 0 and sum(r.categorized_profit) == 0
```
- [ ] **Step 2: Run** `pytest tests/test_reports.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** Annual: one `timeline.month` call per month. `total` sums flows and copies the December closing. General: `invested` is the sum of December product closings minus the sum of `timeline.opening(year)` products. Category: bucket entries by `(category_id, month)` with signed sums regardless of type for non-investment types. Investment types go to `investments`. Type-based `expenses`, `income` and `profit` rows use all entries of the year. `categorized_expenses` and `categorized_income` add the month values of the group blocks of each section. `categorized_profit` adds both.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add annual, general and category reports`.

---

### Task 5: Database, schema, adjustments, years

**Files:** Create `despesas/storage/__init__.py`, `database.py`, `schema.py`, `years.py`, `adjustments.py`, `despesas/domain/names.py`. Create `tests/conftest.py`. Test `tests/test_database.py`.

**Interfaces:**
```python
SCHEMA_VERSION = 1
class SchemaTooNewError(RuntimeError): ...
class Database:
    path: Path
    @classmethod
    def open(cls, path: Path, *, target: int = SCHEMA_VERSION, migrations: Mapping[int, Callable[[sqlite3.Connection], None]] = MIGRATIONS) -> "Database"
    @property
    def conn(self) -> sqlite3.Connection        # isolation_level=None (no implicit transactions), foreign_keys ON, Row factory, check_same_thread False
    def transaction(self) -> ContextManager[sqlite3.Connection]   # BEGIN IMMEDIATE. Re-entrant: inner calls join the outer one. The only way to open a transaction.
    def close(self) -> None
    def reopen(self) -> None
class YearRepository:
    def __init__(self, db: Database)
    def ensure(self, year: int) -> None
    def selectable(self, today: date) -> list[int]     # years table + movement years + today.year, newest first
@dataclass(frozen=True) class NewAdjustment: date: date; account: Account; cents: int; kind: Literal["opening", "correction"]; reason: str; provenance: str
class AdjustmentRepository:
    def __init__(self, db: Database)
    def add(self, adjustment: NewAdjustment, *, batch_id: int | None = None) -> int
    def list(self) -> list[StoredAdjustment]
    def as_domain(self) -> list[Adjustment]
```
Schema (default journal mode, not WAL):
- `schema_meta(key PK, value)`. `years(year PK CHECK 1990..2100)`. `groups(id PK)`. `categories(id PK)`.
- `group_years(group_id, year, label, section CHECK in expenses/income, sort_order, PK(group_id, year))`.
- `category_years(category_id, year, name, name_key, group_id, sort_order, active, PK(category_id, year), FK(group_id, year) to group_years, UNIQUE(year, name_key))`.
- `import_batches(id, kind CHECK migration/statement, file_name, file_digest, imported_at, result_json)`. Partial unique index on `file_digest WHERE kind='migration'`.
- `movements(id, date, description, cents, type CHECK 8 codes, category_id NULL FK, version DEFAULT 1, batch_id NULL FK, legacy_type NULL, created_at, updated_at)`. Indexes on date, type, category_id.
- `import_sources(movement_id PK FK ON DELETE CASCADE, batch_id FK, kind, sheet, row, raw_type, raw_category, raw_value, formula)`. `raw_value` keeps the original amount text. Partial unique index on `(sheet, row) WHERE kind='migration'`.
- `adjustments(id, date, account CHECK 6 codes, cents, kind CHECK opening/correction, reason, provenance, batch_id NULL)`. `import_profiles(name PK, mapping_json)`.
- Trigger `movements_category_year` (insert and update) aborts when `category_id` has no `category_years` row for the year of `date`. Trigger `category_years_in_use` aborts a delete when movements use that category in that year.
- SQL function `fold(text)`: NFKD, drop combining marks, `casefold`. Registered on every connection, including reopened and copied ones. Implement it as `fold(text: str) -> str` in `despesas/domain/names.py`, created in this task and extended in Task 6.

- [ ] **Step 1: Write failing tests** (fixtures `db` = `Database.open(tmp_path/"t.db")`, `today` = `date(2026, 6, 15)` in `conftest.py`, plus helpers `seed_category(db, category_id, year)` and `insert_movement(db, iso_date, category_id=None)` that write raw rows):
```python
def test_fresh_database_has_schema_and_foreign_keys(db):
    assert db.conn.execute("select value from schema_meta where key='schema_version'").fetchone()[0] == "1"
    assert db.conn.execute("pragma foreign_keys").fetchone()[0] == 1

def test_newer_schema_is_refused_and_file_untouched(tmp_path):
    path = make_db_with_version(tmp_path, 99); before = sha256(path)
    with pytest.raises(SchemaTooNewError): Database.open(path)
    assert sha256(path) == before

def test_pre_migration_backup_is_written(tmp_path):
    Database.open(tmp_path/"a.db").close()
    Database.open(tmp_path/"a.db", target=2, migrations={2: lambda c: c.execute("create table x(i)")}).close()
    assert list(tmp_path.glob("a.db.pre-v2*.bak"))

def test_movement_category_must_exist_in_its_year(db):
    seed_category(db, category_id=1, year=2025)
    with pytest.raises(sqlite3.IntegrityError): insert_movement(db, "2026-01-01", category_id=1)

def test_category_year_in_use_cannot_be_deleted(db): ...
def test_fold_matches_case_and_accents(db):
    assert db.conn.execute("select fold('ÁGUA') = fold('água'), fold('agua') = fold('Água')").fetchone() == (1, 1)
def test_migration_source_row_is_unique(db): ...   # same (sheet,row) twice with kind='migration' -> IntegrityError
def test_deleting_migrated_movement_removes_its_source(db): ...   # movement with an import_sources row deletes cleanly, source row gone
def test_nested_transaction_rolls_back_with_outer(db): ...
def test_selectable_years_include_current_year_when_empty(db, today):
    assert YearRepository(db).selectable(today) == [2026]
def test_adjustment_roundtrip_as_domain(db): ...
```
- [ ] **Step 2: Run** `pytest tests/test_database.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** Connect with `sqlite3.connect(path, isolation_level=None)` so `transaction()` controls every `BEGIN`. `Database.open` creates the parent directory, creates the schema on an empty file, raises `SchemaTooNewError` before any write, copies the file to `<name>.pre-v<N>.bak` with the SQLite backup API before running migration steps in order, and records the version. The `years` CHECK uses `MIN_YEAR` and `MAX_YEAR` from `domain/money.py`.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add SQLite schema, years and adjustments`.

---

### Task 6: Category configuration service

**Files:** Modify `despesas/domain/names.py`. Create `despesas/storage/categories.py`, `despesas/services/__init__.py`, `despesas/services/category_config.py`. Test `tests/test_category_config.py`.

**Interfaces:**
```python
def name_key(text: str) -> str      # NFC, trim, collapse whitespace, casefold
class DuplicateNameError(ValueError): ...
class UnknownGroupError(ValueError): ...
class DeleteOutcome(StrEnum): DELETED="deleted"; ARCHIVED="archived"
@dataclass(frozen=True) class CategoryChoice: category_id: int; name: str; group_label: str
STARTER_GROUPS: tuple[tuple[str, Section, tuple[str, ...]], ...]   # short generic list: Casa, Carro, Educação, Saúde, Lazer, Receitas
class CategoryConfigService:
    def __init__(self, db: Database, years: YearRepository)
    def ensure_year(self, year: int, *, template_year: int | None = None) -> None
    # no-op when configured. Else copy template_year when given, else the nearest earlier year, else the starter list.
    def clear_unused_years(self) -> None        # deletes group and category versions of years without movements, then orphan identities. Used by migration only.
    def layout(self, year: int) -> YearLayout
    def add_group(self, year: int, label: str, section: Section) -> int
    def update_group(self, year: int, group_id: int, *, label: str | None = None, sort_order: int | None = None) -> None
    def add_category(self, year: int, name: str, group_id: int) -> int
    def update_category(self, year: int, category_id: int, *, name: str | None = None, group_id: int | None = None, sort_order: int | None = None, active: bool | None = None) -> None
    def delete_if_unused(self, year: int, category_id: int) -> DeleteOutcome   # used -> archive instead
    def available_for_entry(self, year: int) -> list[CategoryChoice]            # active only
    def is_available(self, category_id: int | None, year: int) -> bool
```
Copies keep category and group identities. Editing one year never touches another.

- [ ] **Step 1: Write failing tests:**
```python
def test_first_year_uses_starter_list_and_is_idempotent(svc):
    svc.ensure_year(2026); first = svc.layout(2026); svc.ensure_year(2026)
    assert svc.layout(2026) == first and first.groups

def test_new_year_copies_nearest_earlier_with_same_identities(svc):
    svc.ensure_year(2022); svc.ensure_year(2025)
    svc.ensure_year(2024)
    assert ids(svc.layout(2024)) == ids(svc.layout(2022))

def test_template_year_overrides_nearest_earlier(svc):
    svc.ensure_year(2025); svc.ensure_year(2022, template_year=2025)
    assert ids(svc.layout(2022)) == ids(svc.layout(2025))

def test_clear_unused_years_keeps_years_with_movements(svc, db): ...   # insert_movement(db, "2025-03-01") from conftest. 2026 only browsed -> 2026 versions gone, 2025 kept

def test_rename_in_2026_keeps_2025_name(svc):        # acceptance 8
    svc.ensure_year(2025); svc.ensure_year(2026)
    cid = first_category_id(svc, 2026)
    svc.update_category(2026, cid, name="Habitação")
    assert name_of(svc, 2025, cid) != "Habitação" and name_of(svc, 2026, cid) == "Habitação"

def test_editing_older_year_never_changes_configured_newer_year(svc): ...
def test_archived_category_leaves_entry_choices_but_stays_in_layout(svc): ...
def test_duplicate_names_are_rejected_after_normalization(svc):
    with pytest.raises(DuplicateNameError): svc.add_category(2026, "  ÁGUA ", gid)  # after adding "água"
def test_delete_unused_removes_and_delete_used_archives(svc): ...
def test_group_rename_is_year_specific(svc): ...
```
- [ ] **Step 2: Run** `pytest tests/test_category_config.py -q`. Expect FAIL.
- [ ] **Step 3: Implement** with `storage/categories.py` holding all SQL. The service holds the rules. `ensure_year` runs in one transaction and registers the year.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add year-specific category configuration`.

---

### Task 7: Movement repository and service

**Files:** Create `despesas/storage/movements.py`, `despesas/services/movements.py`, `tests/factories.py`. Test `tests/test_movements.py`.

**Interfaces:**
```python
@dataclass(frozen=True) class MovementDraft: date: date; description: str; cents: int; type: MovementType; category_id: int | None = None
@dataclass(frozen=True) class StoredMovement(MovementDraft): id: int = 0; version: int = 1; category_name: str | None = None   # name in the year of `date`
@dataclass(frozen=True) class MovementFilter: year: int | None = None; month: int | None = None; date_from: date | None = None; date_to: date | None = None; text: str | None = None; type: MovementType | None = None; category_id: int | None = None; uncategorized_only: bool = False
class SortKey(StrEnum): DATE="date"; DESCRIPTION="description"; AMOUNT="cents"; TYPE="type"
@dataclass(frozen=True) class SortSpec: key: SortKey = SortKey.DATE; descending: bool = True   # ties: id descending
@dataclass(frozen=True) class PageRequest: page: int; size: int
@dataclass(frozen=True) class MovementPage: rows: tuple[StoredMovement, ...]; total_count: int; total_cents: int
class StaleEditError(Exception): ...
class CategoryNotAvailable(ValueError): ...
class MovementRepository:
    def __init__(self, db: Database)
    def add(self, draft: MovementDraft, *, batch_id: int | None = None) -> int
    def get(self, movement_id: int) -> StoredMovement | None
    def update(self, movement_id: int, draft: MovementDraft, expected_version: int) -> StoredMovement   # StaleEditError
    def delete(self, movement_id: int) -> None
    def search(self, flt: MovementFilter, page: PageRequest | None = None, sort: SortSpec = SortSpec()) -> MovementPage
    def ledger_entries(self) -> list[LedgerEntry]
class MovementService:
    def __init__(self, repo: MovementRepository, categories: CategoryConfigService)
    def create(self, draft: MovementDraft) -> int      # ensure_year, category must be available that year
    def edit(self, movement_id: int, draft: MovementDraft, expected_version: int) -> StoredMovement
    # edit keeps an unchanged archived category. Any other category must be active in the draft's year.
```
Text filter: `fold(description) LIKE '%'||fold(?)||'%' ESCAPE '\'` with `%`, `_` and `\` escaped.

- [ ] **Step 1: Write failing tests** (`factories.draft(**overrides)` builds a draft):
```python
def test_add_get_update_bumps_version_and_stale_update_fails(repo):
    mid = repo.add(draft()); assert repo.get(mid).version == 1
    assert repo.update(mid, draft(cents=-2), 1).version == 2
    with pytest.raises(StaleEditError): repo.update(mid, draft(cents=-3), 1)
    assert repo.get(mid).cents == -2

def test_search_orders_by_date_then_id_descending(repo): ...
def test_totals_cover_all_matches_not_one_page(repo):
    for i in range(5): repo.add(draft(cents=-100))
    p = repo.search(MovementFilter(), PageRequest(1, 2))
    assert (len(p.rows), p.total_count, p.total_cents) == (2, 5, -500)

def test_search_is_case_insensitive_for_accents(repo):
    repo.add(draft(description="Conta de água"))
    assert repo.search(MovementFilter(text="ÁGUA")).total_count == 1
    assert repo.search(MovementFilter(text="agua")).total_count == 1

def test_percent_and_underscore_are_literal(repo): ...
def test_filters_combine_month_type_category_and_uncategorized(repo): ...
def test_sort_by_amount_ascending(repo): ...
def test_create_requires_category_available_in_year_and_configures_year(service):
    with pytest.raises(CategoryNotAvailable): service.create(draft(category_id=999))
def test_edit_date_into_other_year_requires_available_category(service): ...
def test_edit_keeps_unchanged_archived_category(service): ...
```
- [ ] **Step 2: Run** `pytest tests/test_movements.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** `search` joins `category_years` on the year of the date for `category_name`. Page size `None` returns all rows. Update uses `WHERE id=? AND version=?` and checks `rowcount`.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add movement repository and service`.

---

### Task 8: Report service and service container

**Files:** Create `despesas/services/report_service.py`, `despesas/services/container.py`. Test `tests/test_report_service.py`.

**Interfaces:**
```python
class ReportService:
    def __init__(self, movements: MovementRepository, adjustments: AdjustmentRepository, categories: CategoryConfigService, clock: Callable[[], date])
    def annual(self, year: int) -> AnnualReport
    def general(self) -> GeneralReport
    # years: every year from min to max of (years table, movement years, clock().year). Empty when there are no movements.
    def adjustments_for(self, year: int) -> list[StoredAdjustment]   # openings dated Dec 31 of year-1 and corrections dated in year, by date
    def categories(self, year: int) -> CategoryReport   # calls ensure_year
@dataclass(frozen=True) class Services: db; years; adjustments; categories; movements; movement_repo; reports; staging   # staging: StagingStore | None, filled from Task 18
def build_services(db: Database, clock: Callable[[], date] = date.today, *, staging_dir: Path | None = None) -> Services
```

- [ ] **Step 1: Write failing tests:**
```python
def test_empty_database_reports_are_empty_not_errors(services):
    assert services.reports.general().columns == ()
    assert services.reports.annual(2026).total.income == 0
    assert services.reports.categories(2026).groups          # starter list appears

def test_general_spans_gap_years_up_to_current_year(services):   # movements 2022 and 2024, today 2026
    assert [c.year for c in services.reports.general().columns] == [2026, 2025, 2024, 2023, 2022]

def test_general_includes_registered_empty_later_year(services):  # movements 2025, years.ensure(2027), today 2026
    assert [c.year for c in services.reports.general().columns] == [2027, 2026, 2025]

def test_adjustments_for_year_lists_opening_and_corrections(services): ...

def test_editing_older_movement_recalculates_later_balances(services): ...
def test_balances_carry_across_year_boundary_with_empty_months(services): ...
def test_acceptance_15_end_to_end(services): ...        # -100 dbc and +20 rbc same category
def test_acceptance_12_investment_transfer(services): ...
def test_annual_and_general_investido_follow_their_own_signs(services):   # one fe -30000 in 2026
    assert services.reports.annual(2026).total.invested_bank_flow == -30000
    assert services.reports.general().columns[0].invested == 30000
```
- [ ] **Step 2: Run** `pytest tests/test_report_service.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** Each method builds the timeline from `ledger_entries()` and `adjustments.as_domain()` and delegates to the pure builders. Add `services` and `today` fixtures to `conftest.py`.
- [ ] **Step 4: Run** the tests plus the full suite. Expect PASS.
- [ ] **Step 5: Commit** `Add report service and service container`.

### Task 9: Web foundation

**Files:** Create `despesas/config.py`, `despesas/web/__init__.py`, `app.py`, `security.py`, `templates/base.html`, `templates/data.html`, `static/app.css`, `static/app.js`. Test `tests/test_web_foundation.py`, `tests/test_empty_database.py`. Extend `conftest.py` with `app`, `client`, `csrf_post(client, url, data)` (reads `<meta name="csrf-token">`). The `client` fixture sets `app.test_client_class` to a `FlaskClient` subclass whose `open` calls `kwargs.setdefault("base_url", "http://127.0.0.1:8765")` when the first argument is a URL string, because the default test host `localhost` has no port and the Host check rejects it. `environ_base={"HTTP_HOST": ...}` does not work: Flask 3.1 still sends `localhost`. An explicit `headers={"Host": ...}` still overrides the default, so `test_unknown_host_is_rejected` keeps working.

**Interfaces:**
```python
@dataclass(frozen=True) class AppConfig: data_dir: Path; port: int = 8765; testing: bool = False   # database at data_dir/"despesas.db"
def create_app(config: AppConfig, *, clock: Callable[[], date] = date.today) -> Flask   # app.extensions["services"]: Services
class YearConverter(BaseConverter)    # name "year", accepts 1990..2100 only
def remember_tab(name: str) -> None   # stores the last tab in the signed session
```
Routes: `GET /` redirects to `/ano/<current year>`. `GET /ano/<year:year>` redirects to the remembered tab or `resumo`. `GET /ir?valor=geral|<year>` redirects to `/geral` or `/ano/<year>`, bad values go to `/`. `GET /dados` shows the database path (extended in Task 14). `GET /saude` returns `ok`.
Security: allow `Host` only `127.0.0.1:<port>` and `localhost:<port>` (else 400). A POST with an `Origin` outside that set gets 403. `CSRFProtect` on all POSTs, `CSRFError` renders a Portuguese page with status 400. Headers `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`. Config: random `SECRET_KEY`, `SESSION_COOKIE_SAMESITE="Strict"`, `MAX_CONTENT_LENGTH` 50 MB, `MAX_FORM_PARTS` 100000. `base.html`: header (name, `<form action="/ir">` selector with a `noscript` button, `Dados e cópias` link), nav tabs with `aria-current="page"` when a year is selected, CSRF meta tag. CSS follows the approved mockup: white surfaces, pale blue page, navy text, teal actions, muted red negatives, system fonts, tabular numerals, visible focus.

- [ ] **Step 1: Write failing tests:**
```python
def test_root_redirects_to_current_year(client): r = client.get("/"); assert (r.status_code, r.headers["Location"].endswith("/ano/2026")) == (302, True)
def test_year_index_defaults_to_resumo(client): assert client.get("/ano/2026").headers["Location"].endswith("/ano/2026/resumo")
@pytest.mark.parametrize("path", ["/ano/1800", "/ano/2101", "/ano/abc"])
def test_invalid_year_is_404(client, path): assert client.get(path).status_code == 404
def test_unknown_host_is_rejected(client): assert client.get("/saude", headers={"Host": "evil.example"}).status_code == 400
def test_foreign_origin_post_is_forbidden(app): ...         # throwaway POST rule registered before first request, Origin http://evil.example -> 403
def test_post_without_csrf_token_is_400_with_portuguese_message(app): ...
def test_security_headers(client): assert client.get("/saude").headers["Content-Security-Policy"] == "default-src 'self'; frame-ancestors 'none'"
def test_base_template_has_no_external_resources(client): assert not re.search(r'(src|href)="https?://', client.get("/dados").text)
def test_year_selector_redirects(client): assert client.get("/ir?valor=geral").headers["Location"].endswith("/geral")
EMPTY_DB_PAGES = ["/dados"]
@pytest.mark.parametrize("url", EMPTY_DB_PAGES)
def test_every_page_renders_on_empty_database(client, url): assert client.get(url).status_code == 200
```
- [ ] **Step 2: Run** `pytest tests/test_web_foundation.py tests/test_empty_database.py -q`. Expect FAIL.
- [ ] **Step 3: Implement** with a context processor that supplies `years` (from `selectable`), `year`, `active_tab` and `db_path`. No inline `style=` or scripts. `app.js` submits the selector form on `change`.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add Flask app foundation with local security`.

---

### Task 10: Movimentos pages

**Files:** Create `despesas/web/movements.py` (blueprint), `web/movement_input.py`, `templates/movements/list.html`, `form.html`, `confirm_delete.html`. Test `tests/test_movements_web.py`.

**Interfaces:**
```python
PAGE_SIZE = 50
def parse_movement_input(raw: Mapping[str, str], *, category_ok: Callable[[int | None, date], bool]) -> tuple[MovementDraft | None, dict[str, str]]   # draft, or per-field Portuguese errors
```
Routes: `GET /ano/<year>/movimentos` with query `mes, de, ate, q, tipo, categoria` (empty, `sem` or id), `todos=1` (all years), `ordem` (`data|descricao|valor|tipo`), `dir`, `pagina`. `GET|POST /ano/<year>/movimentos/novo`. `GET|POST /movimentos/<id>/editar` (hidden `version`). `GET|POST /movimentos/<id>/apagar` (GET confirms, POST deletes). The list shows signed amount, type label, category name or `Sem categoria`, a filtered count and signed total over all matches, links that search the same description or category across all years, and an empty state that explains filters and `Novo movimento`. Month and year come from the date. Form errors keep the typed values. Amount rule: `to_cents(parse_amount(text, ","))`. `AmbiguousAmount` gives `Valor ambíguo: use vírgula nos cêntimos (ex.: 1.234,00)`. `rounded` gives `Use no máximo 2 casas decimais`. A stale version re-renders with `Este movimento foi alterado entretanto` and a reload link. A category unavailable in the date's year gives `Escolha uma categoria de <ano> ou Sem categoria`. A date outside 1990..2100 gives `Use uma data entre 1990 e 2100`.

- [ ] **Step 1: Write failing tests:**
```python
@pytest.mark.parametrize("text,cents", [("1.234,56", 123456), ("12,5", 1250), ("-0,99", -99), ("12.50 €", 1250)])
def test_amount_field_parsing(text, cents): draft, errors = parse_movement_input(form(amount=text), category_ok=ok); assert draft.cents == cents and not errors
@pytest.mark.parametrize("text", ["1.234", "1,2345", "abc", ""])
def test_amount_field_rejects_ambiguous_or_rounded(text): draft, errors = parse_movement_input(form(amount=text), category_ok=ok); assert draft is None and "amount" in errors

def test_list_pages_report_totals_over_all_matches(client, seeded, monkeypatch):
    monkeypatch.setattr(movements_web, "PAGE_SIZE", 2); html = client.get("/ano/2026/movimentos").text
    assert "5 movimentos" in html and "-500,00 €" in html and html.count("<tr data-id") == 2
def test_filters_and_all_years_search(client, seeded): ...     # q, tipo, categoria=sem, todos=1
def test_create_valid_movement_redirects_and_persists(client): ...
def test_create_invalid_keeps_values_and_shows_field_error(client): ...
def test_edit_stale_version_shows_message_and_keeps_data(client, services): ...
def test_edit_date_to_year_without_category_shows_category_error(client, services): ...
def test_delete_needs_post_confirmation(client, services): ...  # GET leaves row, POST removes
def test_mutations_require_csrf(client): ...
def test_imported_text_is_escaped(client, services): ...         # description "<b>x</b>" appears as &lt;b&gt;
EMPTY_DB_PAGES.append("/ano/2026/movimentos")   # empty state text present
```
- [ ] **Step 2: Run** `pytest tests/test_movements_web.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** Views call `remember_tab("movimentos")`. Map invalid query values to defaults. The form's category choices come from the year of the submitted date.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add movements list and entry pages`.

---

### Task 11: CSV export

**Files:** Create `despesas/services/csv_export.py`. Modify `web/movements.py`. Test `tests/test_csv_export.py`.

**Interfaces:**
```python
def neutralize(cell: str) -> str                  # prefix "'" when the first char is = + - @ tab or CR
def rows_to_csv(rows: Iterable[StoredMovement]) -> Iterator[bytes]   # UTF-8 BOM, ";" delimiter, header Data;Descrição;Valor;Tipo;Categoria, amount like -12,50
```
Route `GET /ano/<year>/movimentos.csv` accepts the same query as the list, exports every matching row, and sends `Content-Disposition: attachment`.

- [ ] **Step 1: Write failing tests:**
```python
@pytest.mark.parametrize("raw", ["=1+1", "+x", "-x", "@x", "\tx", "\rx"])
def test_csv_neutralizes_formula_cells(raw): assert neutralize(raw) == "'" + raw
def test_plain_text_is_unchanged(): assert neutralize("Mercado") == "Mercado"
def test_export_neutralizes_text_but_not_amount_or_stored_data(client, services): ...   # amount cell "-12,50", stored description unchanged
def test_export_contains_all_filtered_rows_not_one_page(client, services, monkeypatch): ...
def test_export_has_bom_header_and_attachment(client): ...
```
- [ ] **Step 2: Run** `pytest tests/test_csv_export.py -q`. Expect FAIL.
- [ ] **Step 3: Implement** with `csv.writer` over an in-memory buffer, streaming per row, reusing the list view's filter parser.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add safe CSV export of filtered movements`.

---

### Task 12: Resumo anual, Geral and Categorias views

**Files:** Create `despesas/web/reports.py`, `templates/reports/annual.html`, `general.html`, `categories.html`, `templates/_matrix.html` (macros). Test `tests/test_reports_web.py`.

**Interfaces:** Routes `GET /ano/<year>/resumo`, `GET /geral`, `GET /ano/<year>/categorias` (each of the first and last calls `remember_tab`). Jinja filters `eur` (`format_eur`) and `neg` (CSS class for negatives). Tables use `<div role="region" aria-label="..." tabindex="0" class="scroll">`, `<th scope="col|row">`, a sticky first column, a sticky header row and month headers `Jan` to `Dez` plus `Total / Fecho`. The annual table has an `Abertura` column before `Jan`, filled from `AnnualReport.opening` on balance rows (Acumulado, products, `Investimentos`, `Património total`) and blank on flow rows. Annual rows: Rendimentos (Banco, Cr/Car, Total), Despesas (Banco, Cr/Car, Total), Investido (`-invested`, the bank-side flow), Lucro, Acumulado (Banco, Cr/Car, Total), four products, `Investimentos` subtotal and `Património total`. Below the annual table a caption reads `Fluxo no banco: negativo quando o dinheiro vai para produtos`. Under it, a `Saldos iniciais e correções` table lists `ReportService.adjustments_for(year)` with date, account, signed amount and reason, or the text `Sem saldos iniciais nem correções neste ano`. `Geral` lists exactly the eight row labels, with Investido from `GeneralColumn.invested`, and a caption below the table reads `Variação dos produtos: positivo quando se investe`. Captions are `<p class="caption">`, never table rows. Categories, in order: expense and income group blocks with net subtotals labelled `líquido`, a `<tbody id="total-categorizado">` block (Despesas, Rendimentos, Lucro from `categorized_*`), a `<tbody id="sem-categoria">` block (the uncategorized expense and income rows, rendered once), an investments block, a `<tbody id="total-financeiro">` block (Despesas, Rendimentos, Lucro from `expenses`, `income`, `profit`), and a caption explaining reimbursements and the three blocks. A link `Gerir categorias` points to Task 13's page. Empty states: `Ainda não há movimentos` on `Geral` with no years.

Test helpers in `tests/test_reports_web.py`: `row_headers(html) -> list[str]`, `row_cells(html, label) -> list[str]` (the cells of the first row with that header) and `block_totals(html) -> dict[str, dict[str, str]]` (block id to row label to total cell text).

- [ ] **Step 1: Write failing tests:**
```python
def test_annual_closing_column_is_december_not_sum(client, services): ...   # Acumulado Banco total equals December cell
def test_annual_shows_opening_column_and_corrections(client, services): ... # opening 100,00 € in Abertura of Acumulado Banco, blank for Rendimentos. A DP correction appears with its reason.
def test_annual_page_has_twelve_months_and_total_header(client): ...
def test_geral_has_exactly_eight_indicator_rows(client, services):
    labels = row_headers(client.get("/geral").text)
    assert labels == ["Rendimentos", "Despesas", "Investido", "Lucro", "Fundo de emergência", "Depósitos a prazo", "Certificados", "Plano de investimento"]
def test_investido_signs_and_captions(client, services):                      # one fe -30000 in 2026
    annual, geral = client.get("/ano/2026/resumo").text, client.get("/geral").text
    assert row_cells(annual, "Investido")[-1] == "-300,00 €" and "Fluxo no banco: negativo quando o dinheiro vai para produtos" in annual
    assert row_cells(geral, "Investido")[0] == "300,00 €" and "Variação dos produtos: positivo quando se investe" in geral
def test_category_page_shows_net_row_and_type_totals(client, services): ...   # acceptance 15: row -80,00 €. total-financeiro: -100,00 €, 20,00 €, -80,00 €
def test_category_page_shows_three_total_blocks(client, services):
    # casa: dbc -10000 and rbc +2000. salario: rbc +30000. Uncategorized: dbc -500 and rbc +900.
    t = block_totals(client.get("/ano/2026/categorias").text)
    assert t["total-categorizado"] == {"Despesas": "-80,00 €", "Rendimentos": "300,00 €", "Lucro": "220,00 €"}
    assert t["sem-categoria"] == {"Despesas": "-5,00 €", "Rendimentos": "9,00 €"}
    assert t["total-financeiro"] == {"Despesas": "-105,00 €", "Rendimentos": "329,00 €", "Lucro": "224,00 €"}
def test_category_page_shows_uncategorized_and_empty_categories(client, services): ...
def test_tables_are_keyboard_scrollable_and_tab_is_current(client): ...      # tabindex="0", aria-current="page"
def test_year_selector_restores_previous_tab(client): ...                    # /ano/2025/movimentos, /geral, /ano/2025 -> .../movimentos
EMPTY_DB_PAGES.extend(["/ano/2026/resumo", "/geral", "/ano/2026/categorias"])
```
- [ ] **Step 2: Run** `pytest tests/test_reports_web.py tests/test_empty_database.py -q`. Expect FAIL.
- [ ] **Step 3: Implement** with shared matrix macros. Negative values keep the `-` sign. Color is never the only signal.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add annual, general and category report pages`.

---

### Task 13: Gerir categorias

**Files:** Create `despesas/web/categories.py`, `templates/categories/manage.html`, `review.html`, `confirm_delete.html`. Test `tests/test_categories_web.py`.

**Interfaces:** Routes `GET /ano/<year>/categorias/gerir` (lists groups and categories, `?categoria=<id>` or `?nova=1` opens the form). `POST` same path with `acao=revisar` shows a review page for the selected year with no write. `POST` with `acao=confirmar` saves. Group add and rename follow the same two steps. `GET|POST /ano/<year>/categorias/<id>/apagar` confirms, then calls `delete_if_unused` and reports `apagada` or `arquivada`. Fields: name, group, order, active.

- [ ] **Step 1: Write failing tests:**
```python
def test_review_step_writes_nothing(client, services): ...                  # layout unchanged after acao=revisar
def test_rename_in_one_year_keeps_other_year_name(client, services): ...    # acceptance 8 over HTTP
def test_archive_keeps_historical_totals_and_hides_from_entry_form(client, services): ...
def test_duplicate_name_after_normalization_shows_field_error(client, services): ...   # "água " vs "ÁGUA"
def test_delete_unused_removes_and_used_archives_with_message(client, services): ...
def test_group_rename_is_year_specific(client, services): ...
def test_changes_require_csrf(client): ...
```
- [ ] **Step 2: Run** `pytest tests/test_categories_web.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** Views stay thin and call `CategoryConfigService`. Errors name the field and the fix.
- [ ] **Step 4: Run** the tests plus the full suite. Expect PASS. The app is now usable for daily entry and reports.
- [ ] **Step 5: Commit** `Add category management pages`.

---

### Task 14: Backup, restore and Dados e cópias

**Files:** Create `despesas/services/backup.py`, `despesas/web/data.py`. Replace `templates/data.html`. Test `tests/test_backup.py`.

**Interfaces:**
```python
class RestoreError(Exception): ...         # message in Portuguese
def create_backup(db: Database, dest: Path) -> Path             # sqlite3 backup API into a temp file beside dest, then os.replace
def validate_candidate(path: Path) -> None                      # integrity_check, foreign_key_check, required tables, schema_version <= SCHEMA_VERSION. Raises RestoreError.
def restore_backup(db: Database, candidate: Path, recovery_dir: Path) -> Path   # validate, recovery backup, close, os.replace, reopen. Returns the recovery file.
```
Routes: `GET /dados` (path, buttons), `GET /dados/copia` (download `despesas-AAAA-MM-DD.db`), `POST /dados/restaurar` (upload plus a required confirmation checkbox). Uploads go to `data_dir/tmp` first.

- [ ] **Step 1: Write failing tests:**
```python
def test_backup_restore_round_trips_all_records(services, tmp_path): ...    # movements, category versions, adjustments, profiles, schema version
def test_invalid_restore_leaves_database_intact(services, tmp_path):
    for bad in (random_bytes(), plain_text(), newer_schema_db(), db_missing_tables(), db_failing_foreign_keys()):
        before = snapshot(services.db)
        with pytest.raises(RestoreError): restore_backup(services.db, bad, tmp_path)
        assert snapshot(services.db) == before
def test_restore_writes_recovery_backup_first(services, tmp_path): ...
def test_restore_without_confirmation_is_rejected(client): ...
def test_dados_page_shows_path_and_download_works(client): ...
EMPTY_DB_PAGES.append("/dados")  # already listed. Keep it passing.
```
- [ ] **Step 2: Run** `pytest tests/test_backup.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** Close the connection before `os.replace` (Windows holds locks), then `reopen()`. A failed restore reopens the original file.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add backup and restore`.

### Task 15: Workbook reader

**Files:** Create `despesas/migration/__init__.py`, `formula.py`, `legacy_types.py`, `workbook_reader.py`, `report_sheets.py`. Extend `tests/factories.py`. Test `tests/test_formula.py`, `tests/test_workbook_reader.py`, `tests/test_report_sheets.py`.

**Interfaces:**
```python
class FormulaError(ValueError): ...
def evaluate_arithmetic(expr: str) -> Decimal          # ast-based: numbers, + - * /, unary, parentheses. Never eval.
LEGACY_TYPE_MAP = {"vbc": "rbc", "vcr": "rcr", "rdp": "dp"}
PROPOSED_TYPE_MAP = {"if": "fe"}                      # needs confirmation
@dataclass(frozen=True) class SourceRow: sheet: str; row: int; year: int; date: date | None; description: str; raw_type: str | None; raw_category: str | None; cached_value: Decimal | None; formula: str | None
@dataclass(frozen=True) class SourceCategory: group: str; section: Section; name: str
@dataclass(frozen=True) class CategorySheet: year: int; categories: tuple[SourceCategory, ...]
@dataclass(frozen=True) class OpeningCandidate: account: Account; cents: int; source: str      # earliest annual sheet only, e.g. "2022!D12"
@dataclass(frozen=True) class ManualAdjustmentCandidate: sheet: str; cell: str; formula: str; year: int; month: int; account: Account | None; cents: int | None
# month comes from the cell's month column. account comes from the row label. cents is the formula's numeric constant when exactly one is found.
# report_sheets.py, shared by Task 16 (migration review) and Task 21 (validation):
Area = Literal["annual", "general", "categories"]
@dataclass(frozen=True) class ValueKey: area: Area; year: int; row: str; month: int | None = None   # None = Total column, or the year column for Geral
@dataclass(frozen=True) class ExpectedValues: values: Mapping[ValueKey, int | None]              # cents. None = blank cell
def parse_report_sheets(values_wb: openpyxl.Workbook) -> ExpectedValues                    # data_only workbook
@dataclass(frozen=True) class WorkbookSnapshot: digest: str; rows: tuple[SourceRow, ...]; category_sheets: tuple[CategorySheet, ...]; openings: tuple[OpeningCandidate, ...]; manual_adjustments: tuple[ManualAdjustmentCandidate, ...]; expected: ExpectedValues
class WorkbookError(Exception): ...                    # Portuguese message
def read_workbook_bytes(path: Path) -> bytes           # all guards below. Reused by Task 21.
def read_workbook(path: Path) -> WorkbookSnapshot      # calls read_workbook_bytes
```
Reader rules: `read_workbook_bytes` refuses names starting with `~$`, `.xls`, unreadable or encrypted files, with Portuguese text that tells the user to close Excel and use a copy. It wraps `PermissionError` and returns the bytes of one read. `read_workbook` hashes those bytes, then loads `BytesIO` twice (formulas and `data_only=True`). Never save or create a file. Find `YYYY_Movimentos` sheets and detect the layout from the header on row 2: `Mês` is the last column and never a category. Skip rows with no date, description and value. A date cell is a `datetime` or a `dd/mm/yyyy` text checked with `check_year`. Anything else gives `date=None`, and Task 16 raises an issue. Opening candidates come from the earliest annual sheet only: numeric operands of its first `Acumulado` Bc and Car formulas (tokenized with `openpyxl.formula.tokenizer.Tokenizer`) and literal column C values on its product rows (`Fundo de Emergência` and `Férias` map to FE, `Dep Prazo` and `Reforço Dep Prazo` to DP, `Certificados` to CRT, `Plano de Investimento` to PI). Manual adjustment candidates: numeric constants in later years' accumulated or product formulas, and summary formulas that reference `'YYYY_Movimentos'!` cells. `expected` is `parse_report_sheets` on the `data_only` workbook. Skip anything absent. `YYYY_Categorias`: section from column B, group from column C (trim), category rows carry a `SUMIFS` in column D, `Total desp.` rows are skipped.

**Report sheet rules** (`parse_report_sheets`). Unrecognized rows and columns are ignored. Blank cells read as `None`. Text in a value cell reads as `None`. Cents come from `to_cents(Decimal(str(v)))`. Locate everything by label, never by fixed address:
- Annual sheets are the sheets with a four-digit name. The month header row is the row with month names (Portuguese, folded with `fold`), so a year that starts in April has only months 4 to 12. The Total column is the cell labelled `Total` in that row (column Q in 2025, P in the 2027 template).
- Row labels are in column B (carried down over blank cells) and column C. Rows: `Rendimentos` or `Vencimento` with `Bc`, `Cr`, `TT` map to `income_bank`, `income_cr`, `income`. `Despesas` with the same three map to `expense_bank`, `expense_cr`, `expenses`. `Investido` maps to `invested`, `Lucro` to `profit`. `Acumulado` with `Bc`, `Car`, `TT` maps to `accumulated_bank`, `accumulated_cr`, `accumulated`. Product rows by column B: `Fundo de Emergência` or `Férias` to `fe`, `Dep Prazo` or `Reforço Dep Prazo` to `dp`, `Certificados` to `crt`, `Plano de Investimento` to `pi`. The first `TT` row after the product rows is `wealth`.
- `Geral`: labels in column B, one year column per four-digit sheet in descending order starting at column C. Rows `Rendimentos`, `Despesas`, `Investido`, `Lucro`, `Fundo de Emergência`, `Dep Prazo`, `Certificados`, `Plano de Investimento` map to `income, expenses, invested, profit, fe, dp, crt, pi` with `month=None`.
- `YYYY_Categorias`: a left block (label column C, months D to O, total P) and a right block (label column R, months S to AD, total AE), so the total column is the label column plus 13. A row whose first month cell is blank is a group header (trim its label). A row with a number in the first month cell is `category:<name_key(label)>`, except labels starting `Total desp.`, which are `group:<name_key(group)>`. In column R, `Total Despesas`, `Total Receitas` and `Lucro` map to `total_expenses`, `total_income`, `profit`. Read the total column only, with `month=None`.

Synthetic workbook helpers in `factories.py`:
```python
@dataclass(frozen=True) class SynthRow: date: date | None; description: str; amount: str | Decimal; type: str | None; category: str | None = None; cached: Decimal | None = None
def build_synthetic_workbook(path: Path, rows_by_year: Mapping[int, Sequence[SynthRow]], *, categories: Mapping[int, Sequence[tuple[str, str, str]]] = {}, opening_formula: bool = True, manual_adjustment: bool = False) -> Path
def inject_cached_values(path: Path, values: Mapping[tuple[str, str], Decimal]) -> None   # patches sheet XML with <v>. Read back with data_only=True
def build_expected_workbook(path: Path, sheets: Mapping[str, Mapping[str, object]]) -> Path   # sheet name to cell address to constant, no formulas, so data_only reads the constants
```
The synthetic workbook includes: a formula amount (`=10+2.5`), types `tele`, `carro` and `if`, the 2022 layout (`Mês` in column F, no category) and the 2025 layout (category in column F), a template row with only the month formula, a row dated outside its sheet's year, a row with a description and amount but no date, a `Categorias` sheet, one manual adjustment, opening constants in the first year and a later-year constant.

- [ ] **Step 1: Write failing tests:**
```python
@pytest.mark.parametrize("expr,expected", [("10+2.5", "12.5"), ("-(3-1)*2", "-4"), ("7/2", "3.5")])
def test_arithmetic_formulas(expr, expected): assert evaluate_arithmetic(expr) == Decimal(expected)
@pytest.mark.parametrize("expr", ["__import__('os')", "A1+2", "2**3", "SUM(1,2)", ""])
def test_non_arithmetic_is_refused(expr):
    with pytest.raises(FormulaError): evaluate_arithmetic(expr)

def test_reads_rows_with_both_layouts(synth): ...                    # 2022 layout and 2025 layout, Mês never a category
def test_template_rows_are_skipped(synth): ...
def test_formula_amount_keeps_formula_and_cached_value(synth): ...
def test_reads_category_sheet_groups_and_names(synth): ...          # leading spaces trimmed, Total rows skipped
def test_finds_opening_candidates_and_manual_adjustments(synth): ...
def test_later_year_constants_are_manual_adjustments_not_openings(synth): ...   # openings only from the earliest sheet. Later constant carries year, month, account, cents
def test_expected_values_are_optional(synth_without_cache):
    assert all(v is None for v in read_workbook(synth_without_cache).expected.values.values())
def test_rejects_lock_file_corrupt_and_xls(tmp_path):                # Review Focus 5
    for name, data in (("~$Despesas.xlsm", b"x"), ("old.xls", b"x"), ("bad.xlsx", b"not a zip")):
        p = tmp_path / name; p.write_bytes(data)
        with pytest.raises(WorkbookError): read_workbook(p)
    lock = tmp_path / "~$Despesas.xlsm"
    with pytest.raises(WorkbookError): read_workbook_bytes(lock)
def test_permission_error_is_reported_in_portuguese(synth, monkeypatch): ...
def test_reading_does_not_change_file_or_directory(synth):
    before = (sha256(synth), synth.stat().st_mtime_ns, sorted(os.listdir(synth.parent))); read_workbook(synth)
    assert (sha256(synth), synth.stat().st_mtime_ns, sorted(os.listdir(synth.parent))) == before
def test_inject_cached_values_round_trip(tmp_path): ...
```
In `tests/test_report_sheets.py`:
```python
def test_report_sheets_locate_rows_by_label(tmp_path):
    # build_expected_workbook sheets: "2026" (months in D2..O2, Total in Q2), "2022" (header starts at "Abril", row "Vencimento", an unrecognized "$" row),
    #         "Geral" (C = 2026, D = 2022, one blank cell), "2026_Categorias" (header "   Casa", category "Água", "Total desp. Casa", R44 "Total Despesas", AE44)
    # asserts: annual keys for 2022 months 4..12 only, income = Vencimento, Geral blank is None, "category:agua", "group:casa", "total_expenses", cents from Decimal(str(v))
```
- [ ] **Step 2: Run** `pytest tests/test_formula.py tests/test_workbook_reader.py tests/test_report_sheets.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** Parse with `ast.parse(expr, mode="eval")` and walk only `Expression`, `BinOp`, `UnaryOp`, `Constant`. Use `Decimal(str(value))` for numbers. Keep layout detection in small pure helpers.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add read-only workbook reader`.

---

### Task 16: Migration evaluation

**Files:** Create `despesas/migration/plan.py`. Test `tests/test_migration_plan.py`.

**Interfaces:**
```python
class IssueKind(StrEnum): MISSING_TYPE; UNKNOWN_TYPE; PROPOSED_TYPE; FORMULA; MISSING_DATE; YEAR_MISMATCH; UNMATCHED_CATEGORY; CATEGORY_IDENTITY; MANUAL_ADJUSTMENT; OPENING; DISCREPANCY
@dataclass(frozen=True) class Issue: key: str; kind: IssueKind; sheet: str; row: int | None; message_pt: str; options: tuple[str, ...]; suggestions: tuple[str, ...] = (); rows: int = 1   # rows = how many source rows the decision covers
@dataclass(frozen=True) class Resolution: issue_key: str; choice: str; value: str | None = None; reason: str | None = None; effective_date: date | None = None; cents: int | None = None
@dataclass(frozen=True) class PlannedMovement: source: SourceRow; draft: MovementDraft | None; legacy_type: str | None; category_name: str | None
@dataclass(frozen=True) class ExcludedRow: sheet: str; row: int; reason: str
@dataclass(frozen=True) class AcceptedDifference: key: ValueKey; cents: int; reason: str     # expected minus actual, accepted at that cell
@dataclass(frozen=True) class SheetSummary: sheet: str; count: int; total_cents: int; excluded: int
@dataclass(frozen=True) class MigrationReview: issues: tuple[Issue, ...]; planned: tuple[PlannedMovement, ...]; excluded: tuple[ExcludedRow, ...]; sheet_summaries: tuple[SheetSummary, ...]; openings: tuple[OpeningCandidate, ...]; corrections: tuple[NewAdjustment, ...]; accepted: tuple[AcceptedDifference, ...]; unresolved: tuple[Issue, ...]; can_commit: bool
def evaluate_migration(snapshot: WorkbookSnapshot, resolutions: Sequence[Resolution]) -> MigrationReview   # stateless
```
Issue keys and choices:
- `type:{raw_code}` (PROPOSED_TYPE or UNKNOWN_TYPE, one issue per raw code, `rows` = its row count): a `MovementType` code.
- `type:{sheet}!{row}` (MISSING_TYPE): a `MovementType` code or `exclude`.
- `row:{sheet}!{row}` is a resolution without an issue. It overrides one row: `type:<code>` or `exclude`. It lets the user correct rows the per-code decision or a flow discrepancy points at.
- `formula:{sheet}!{row}`: `use_cached`, `use_formula`, `value` (cents) or `exclude`.
- `date:{sheet}!{row}` (MISSING_DATE): `date` (in `effective_date`) or `exclude`.
- `year:{sheet}!{row}` (YEAR_MISMATCH, date year differs from the sheet year): `keep_date`, `date` or `exclude`. With `keep_date` the category resolves in the date's year, and a missing name raises that year's UNMATCHED_CATEGORY.
- `category:{year}:{name}`: `map:<name>`, `new` or `uncategorized`.
- `identity:{year}:category:{name}` and `identity:{year}:group:{section}:{name}` (CATEGORY_IDENTITY): `same:<earlier name>` or `new`. Groups match within their section (`expenses` or `income`), and `IdentityDecision.section` holds it.
- `opening:{account}`: `confirm` with an optional `cents`.
- `adjust:{sheet}!{cell}`: `balance_correction` (defaults: `effective_date` = last day of the candidate's month, `cents` = candidate cents, both editable) or `acknowledge`.
- `diff:{year}-{month:02d}:{row}` (DISCREPANCY): flow rows take `accept_difference`. Balance rows take `balance_correction` (defaults: last day of that month, the delta) or `accept_difference`.
- Every `exclude`, `acknowledge`, `balance_correction` and `accept_difference` requires `reason`.
Rules:
- `vbc vcr rdp` apply silently, and the planned movement keeps `legacy_type`. `if` becomes one PROPOSED_TYPE issue with default `fe`. Unknown codes such as `tele` and `carro` give one UNKNOWN_TYPE issue per code. A missing type is a per-row issue. All block commit until resolved.
- Excluded rows leave `planned`, appear in `excluded` and in their sheet summary, and never vanish silently.
- Formula: cached equals the evaluated value is clean. A mismatch or missing cache is an issue. A non-arithmetic formula with a cached value is accepted with a note.
- Category names are matched by normalized exact name per year. Unmatched names give `difflib` suggestions and options only. No automatic merge.
- Category and group identity across `Categorias` years: an exact `name_key` match in the previous `Categorias` year keeps the identity. A name with no exact match but a `difflib` match (ratio 0.8 or more) in the previous year is a CATEGORY_IDENTITY issue. Other names are new identities.
- Openings need `confirm` and an editable value. Manual adjustments need `balance_correction` or `acknowledge`.
- Discrepancies compare the `annual` area of `snapshot.expected` only. `Geral` and `Categorias` belong to Task 21. Skip template years (expected income and expenses all zero or blank). Build the timeline with the resolved plan, openings and corrections. Flow rows (`income_bank`, `income_cr`, `expense_bank`, `expense_cr`, `invested` against `invested_bank_flow`) report every mismatched month. Balance rows (`accumulated_bank`, `accumulated_cr` per month, product rows at month 12) report only the first month where expected minus actual, net of accepted differences, changes.

- [ ] **Step 1: Write failing tests:**
```python
def test_clean_workbook_has_no_issues_and_can_commit(clean_snapshot): r = evaluate_migration(clean_snapshot, confirm_openings(clean_snapshot)); assert not r.issues and r.can_commit
def test_legacy_codes_apply_silently_and_keep_original(snapshot_with_vbc): ...
def test_if_type_is_proposed_not_applied(snapshot_with_if): ...
def test_one_decision_per_legacy_code_with_row_override(snapshot): ...   # type:tele -> dbc covers all tele rows. row:{sheet}!{row} -> type:dcr wins for one row
def test_missing_and_unknown_types_block_commit_until_resolved(snapshot): ...
def test_excluded_row_needs_reason_and_appears_in_summary(snapshot): ...
def test_missing_date_offers_date_or_exclude(snapshot): ...
def test_row_outside_sheet_year_is_an_issue(snapshot): ...               # keep_date resolves the category in the date's year
def test_formula_matches_cached_is_clean_and_mismatch_is_flagged(snapshot): ...
def test_unmatched_category_offers_suggestions_and_no_automatic_merge(snapshot): ...   # "Agua" suggests "Água"
def test_category_spelling_variant_between_years_needs_identity_decision(snapshot): ...   # 2025 "Agua", 2026 "Água"
def test_openings_require_confirmation(snapshot): ...
def test_manual_adjustment_can_become_dated_balance_correction(snapshot): ...   # default date = last day of the month, editable cents, reason required
def test_monthly_flow_mismatch_is_reported(snapshot_with_expected): ...
def test_discrepancy_reports_first_changing_month_only(snapshot_with_expected): ...
def test_balance_correction_resolution_clears_the_discrepancy(snapshot_with_expected): ...
def test_accepted_difference_is_listed_and_clears_later_months(snapshot_with_expected): ...
def test_sheet_summaries_count_and_sum_signed_amounts(snapshot): ...
def test_evaluation_is_stateless(snapshot): ...         # same inputs, same output, snapshot untouched
```
- [ ] **Step 2: Run** `pytest tests/test_migration_plan.py -q`. Expect FAIL.
- [ ] **Step 3: Implement** as small pure functions per issue kind, composed by `evaluate_migration`. A discrepancy is raised only after other blocking issues are resolved. Task 17 persists `excluded`, `corrections` and `accepted`. Task 21 reads them back.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add migration review evaluation`.

---

### Task 17: Migration commit

**Files:** Create `despesas/migration/commit.py`. Test `tests/test_migration_commit.py`.

**Interfaces:**
```python
class AlreadyMigrated(Exception): ...          # Portuguese message, carries the earlier counts
class MigrationNotAllowed(Exception): ...      # database is not empty, or the review has unresolved issues
@dataclass(frozen=True) class CommitResult: batch_id: int; movements: int; adjustments: int; excluded: int; years: tuple[int, ...]
def commit_migration(db: Database, snapshot: WorkbookSnapshot, resolutions: Sequence[Resolution], *, _after_row: Callable[[int], None] | None = None) -> CommitResult
```
One transaction:
1. Check the digest (`AlreadyMigrated`), then emptiness. Empty means no rows in `movements`, `adjustments` and `import_batches`. Category configurations from browsing do not count. A review with unresolved issues raises `MigrationNotAllowed`.
2. Call `CategoryConfigService.clear_unused_years()`, so starter lists created by browsing give way to the workbook's layout.
3. Create the batch. Register every annual sheet year with `YearRepository.ensure`, including empty template years.
4. Configure categories in year order. `Categorias` years apply their sheet layout, with identities from exact `name_key` matches and the CATEGORY_IDENTITY decisions. Years before the first `Categorias` year call `ensure_year(year, template_year=<first Categorias year>)`. Other years call `ensure_year(year)`, which copies the nearest earlier year.
5. Insert movements with exact descriptions and `import_sources` (`raw_value` holds the original amount text or formula result).
6. Add openings (dated Dec 31 of the year before the first workbook year) and corrections as adjustments.
7. Write `result_json`: counts, every resolution (`issue_key`, `choice`, `value`, `reason`, `effective_date`, `cents`), `excluded` rows and `accepted` differences (`ValueKey` fields, `cents`, `reason`).

- [ ] **Step 1: Write failing tests:**
```python
def test_counts_and_signed_sums_match_sheets(db, resolved): ...
def test_provenance_and_legacy_type_are_recorded(db, resolved): ...
def test_descriptions_are_preserved_exactly(db, resolved): ...
def test_failure_midway_leaves_database_empty(db, resolved):
    def boom(n): 
        if n == 3: raise RuntimeError
    with pytest.raises(RuntimeError): commit_migration(db, snap, res, _after_row=boom)
    assert count(db, "movements") == 0 and count(db, "import_batches") == 0
def test_repeat_raises_already_migrated_with_counts_and_changes_nothing(db, resolved): ...
def test_workbook_digest_and_mtime_unchanged(db, synth, resolved): ...     # acceptance 4
def test_non_empty_database_is_blocked(db, resolved): ...                  # one movement or adjustment present
def test_starter_config_from_browsing_is_replaced(db, resolved): ...       # ensure_year(2026) before migration, then the 2026 layout equals the workbook's
def test_unresolved_issues_block_commit(db, snapshot): ...
def test_category_years_use_sheet_layout_or_nearest_earlier(db, resolved): ...
def test_years_before_first_categorias_copy_its_layout(db, resolved): ...  # 2022 layout ids == 2025 layout ids
def test_empty_template_year_is_registered(db, resolved): ...              # 2027 selectable with no movements
def test_identity_decision_links_categories_across_years(db, resolved): ...
def test_excluded_rows_and_accepted_differences_are_recorded(db, resolved): ...   # result_json holds both
```
- [ ] **Step 2: Run** `pytest tests/test_migration_commit.py -q`. Expect FAIL.
- [ ] **Step 3: Implement** with `Database.transaction()`. The hook runs after each inserted row.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add atomic idempotent migration commit`.

---

### Task 18: Migration review UI

**Files:** Create `despesas/services/staging.py`, templates `migration/upload.html`, `review.html`, `done.html`. Modify `web/data.py`, `web/app.py` (passes `staging_dir=config.data_dir / "tmp"` to `build_services`) and `services/container.py` (builds `Services.staging` from `staging_dir`). Test `tests/test_migration_web.py`, `tests/test_staging.py`.

**Interfaces:**
```python
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{16,}")
class StagingStore:
    def __init__(self, base_dir: Path, *, ttl_seconds: int = 3600, clock: Callable[[], float] = time.time)
    def new_token(self) -> str                                 # secrets.token_urlsafe(16)
    def save_upload(self, token: str, stream: IO[bytes], *, max_bytes: int, name: str) -> Path
    def path(self, token: str, name: str) -> Path              # ValueError for a bad token or name (no traversal)
    def save_json(self, token: str, name: str, data: object) -> None
    def load_json(self, token: str, name: str) -> object | None
    def delete(self, token: str) -> None
    def purge_expired(self) -> int                             # also called at startup
```
Routes under `/dados/migracao`: `GET|POST` upload, `GET /<token>` review (issue list with options plus per-sheet counts and signed totals), `POST /<token>/resolver`, `POST /<token>/confirmar`. Each request reads the workbook again from the staged file and loads resolutions from JSON. Errors show Portuguese text. The result page shows counts, years and the message about categories for years without a `Categorias` sheet. A second attempt shows `A base de dados já tem dados` and writes nothing. Confirm is disabled and refused while issues are open.

- [ ] **Step 1: Write failing tests:**
```python
@pytest.mark.parametrize("name,data", [("~$Despesas.xlsm", b"x"), ("old.xls", b"x"), ("bad.xlsx", b"nope")])
def test_bad_uploads_show_portuguese_error_and_write_nothing(client, services, name, data): ...
def test_review_lists_issues_and_sheet_totals(client, uploaded): ...
def test_resolving_all_issues_enables_confirm_and_migrates(client, uploaded, services): ...
def test_confirm_is_refused_while_issues_are_open(client, uploaded, services): ...
def test_second_migration_is_blocked_with_message(client, uploaded, services): ...
def test_migration_posts_require_csrf(client): ...
def test_staging_rejects_traversal_tokens_and_names(tmp_path): ...
def test_staging_purges_expired_directories(tmp_path): ...       # fake clock
def test_staged_file_is_deleted_after_success(client, uploaded, services): ...
```
- [ ] **Step 2: Run** `pytest tests/test_migration_web.py tests/test_staging.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** Save uploads with `max_bytes`. Keep the original name only for display, never for paths.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add migration upload and review pages`.

### Task 19: Import readers, mapping and duplicates

**Files:** Create `despesas/importing/__init__.py`, `readers.py`, `mapping.py`, `duplicates.py`, `despesas/storage/profiles.py`. Test `tests/test_import_readers.py`, `tests/test_import_mapping.py`, `tests/test_profiles.py`.

**Interfaces:**
```python
@dataclass(frozen=True) class UploadLimits: max_bytes: int = 10_000_000; max_rows: int = 20_000; max_uncompressed_bytes: int = 100_000_000
Cell = str | Decimal | date
@dataclass(frozen=True) class RawTable: headers: tuple[str, ...]; rows: tuple[tuple[Cell, ...], ...]; sheets: tuple[str, ...] = (); kind: str = "csv"; preamble: tuple[tuple[str, ...], ...] = ()   # lines above the header, shown in the mapping step
class ImportFileError(Exception): ...                  # Portuguese
def detect_kind(name: str) -> Literal["csv", "xlsx"]   # .xls says to save as .xlsx
def read_table(path: Path, kind: str, *, sheet: str | None = None, encoding: str = "utf-8-sig", header_row: int = 1, limits: UploadLimits = UploadLimits()) -> RawTable   # header_row is 1-based
@dataclass(frozen=True) class ColumnMapping: header_row: int; date_column: str; description_column: str; amount_column: str | None; debit_column: str | None; credit_column: str | None; decimal_separator: str; date_format: str; account: Literal["bank", "cr"]
@dataclass class PreviewRow: index: int; source_row: int; raw_amount: str; date: date | None; description: str; cents: int | None; type: MovementType | None; category_id: int | None; issues: list[str]; selected: bool; rounded: bool; duplicate_of: int | None; duplicate_decision: Literal["keep", "exclude"] | None
def build_preview(table: RawTable, mapping: ColumnMapping) -> list[PreviewRow]
def suggest_type(account: str, cents: int) -> MovementType     # bank +rbc -dbc, cr +rcr -dcr
def mark_duplicates(rows: list[PreviewRow], existing: Iterable[StoredMovement]) -> None   # key (date, fold(description), cents, type), also against earlier rows in the batch
class ProfileRepository:
    def __init__(self, db: Database)
    def save(self, name: str, mapping: ColumnMapping) -> None
    def list(self) -> list[str]
    def get(self, name: str) -> ColumnMapping | None
    def delete(self, name: str) -> None
```
Rules: CSV delimiter sniffed among `, ; \t |`, quoted multi-line cells supported, a decode failure raises an error that mentions `codificação` and shows no garbled text. Rows above `header_row` go to `preamble` and never become data. Excel: `read_only=True, data_only=True`, a zip uncompressed size check before loading, row limit. Excel number cells become `Decimal(str(v))` and date cells become `date`. Text cells stay `str`. `build_preview` parses only `str` cells with `decimal_separator` and `date_format`. `Decimal` and `date` cells skip text parsing, so an ISO date never meets a `dd/mm/yyyy` format. Every date passes `check_year`. Amount is credit minus debit when split columns exist. `raw_amount` keeps the original cell text. A blank date or amount adds an issue and deselects the row. Rounded cents are flagged. Row limits and size limits raise `ImportFileError`.

- [ ] **Step 1: Write failing tests:**
```python
def test_portuguese_bank_csv(tmp_path):                       # Review Focus 4
    raw = 'Data;Descrição;Montante\r\n05/01/2026;"Pingo Doce\nLoja 4";-12,50\r\n'.encode("utf-8-sig")
    t = read_table(write(tmp_path, raw), "csv"); assert t.rows[0][1] == "Pingo Doce\nLoja 4" and t.rows[0][2] == "-12,50"
    latin = 'Data;Descrição;Montante\r\n05/01/2026;Água;-3,00\r\n'.encode("cp1252")
    assert read_table(write(tmp_path, latin), "csv", encoding="cp1252").rows[0][1] == "Água"
    with pytest.raises(ImportFileError, match="codificação"): read_table(write(tmp_path, latin), "csv")
def test_header_row_skips_preamble_lines(tmp_path): ...    # 3 account-info lines, header on row 4: headers and first row correct, preamble has 3 lines
def test_xls_is_rejected_with_save_as_xlsx_hint(): ...
def test_row_limit_and_byte_limit_and_zip_size_limit(tmp_path): ...
def test_xlsx_cells_keep_number_and_date_types(tmp_path): ...   # Decimal("12.5"), date(2026, 1, 5), text stays str
def test_xlsx_date_cells_ignore_text_date_format(): ...        # date cell with date_format "%d/%m/%Y" -> no issue
def test_dates_outside_supported_years_are_issues(): ...
def test_signed_amount_column_vs_debit_credit_columns(): ...
def test_rounding_is_flagged_and_blank_rows_are_deselected(): ...
def test_statement_spanning_december_and_january_keeps_each_date(): ...
def test_suggest_type(): assert (suggest_type("bank", 5), suggest_type("bank", -5), suggest_type("cr", 5), suggest_type("cr", -5)) == ("rbc", "dbc", "rcr", "dcr")
def test_duplicate_against_existing_and_within_batch_needs_decision(): ...
def test_profile_roundtrip_list_delete(db): ...
```
- [ ] **Step 2: Run** `pytest tests/test_import_readers.py tests/test_import_mapping.py tests/test_profiles.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** Keep readers free of Flask and the database. `mapping.py` calls `parse_amount`, `to_cents`, `parse_pt_date` or `datetime.strptime` with the profile's format.
- [ ] **Step 4: Run** the tests. Expect PASS.
- [ ] **Step 5: Commit** `Add statement readers, mapping and duplicate checks`.

---

### Task 20: Import commit and wizard

**Files:** Create `despesas/importing/commit.py`, `despesas/web/imports.py`, `templates/imports/upload.html`, `mapping.html`, `preview.html`. Test `tests/test_import_commit.py`, `tests/test_imports_web.py`.

**Interfaces:**
```python
@dataclass(frozen=True) class ImportResult: batch_id: int; inserted: int; skipped: int
class ImportRejected(Exception): ...          # carries the invalid row indexes
def commit_import(db: Database, rows: Sequence[PreviewRow], *, file_name: str, file_digest: str, source_kind: str, sheet: str | None) -> ImportResult
```
Behavior: one transaction, selected rows only, categories resolved for each row's own year with `ensure_year`, any invalid row aborts the whole batch, flagged duplicates need an explicit decision. The batch row has `kind='statement'`. Each inserted movement gets an `import_sources` row (`kind='statement'`, `sheet` = sheet name or `csv`, `row` = `source_row`, `raw_value` = `raw_amount`). `result_json` holds inserted, unselected and excluded counts plus every duplicate decision (`source_row`, `duplicate_of`, `keep` or `exclude`). Routes: `GET|POST /ano/<year>/importar` (upload plus profile select, calls `remember_tab("importar")`), `GET|POST /ano/<year>/importar/<token>/mapeamento` (shows the first raw lines to choose the header row, sheet choice for Excel), `GET|POST /ano/<year>/importar/<token>/previa` (`acao=recalcular` or `confirmar`). Preview edits (date, description, amount, type, category, selection, duplicate decision) are stored in the staging JSON. The URL year is a default only and never rewrites dates. The staged file is deleted after commit. The mapping step can save a profile. The default decimal separator is `,` for CSV and `.` for xlsx.

- [ ] **Step 1: Write failing tests:**
```python
def test_row_dated_next_year_lands_in_next_year_with_its_categories(client, services): ...   # 2026-01-02 posted from /ano/2025/importar
def test_unconfirmed_preview_leaves_database_unchanged(client, services): ...
def test_invalid_row_aborts_whole_batch(db): ...
def test_commit_records_sources_and_duplicate_decisions(db): ...   # import_sources row per movement, result_json lists keep/exclude decisions
def test_flagged_duplicate_without_decision_blocks_commit(client, services): ...
def test_four_hundred_row_preview_post_is_accepted(client, services): ...     # MAX_FORM_PARTS
def test_script_in_description_is_escaped_in_preview(client, services): ...
def test_staging_file_deleted_after_commit(client, services): ...
def test_profile_saved_and_reused(client, services): ...
def test_import_posts_require_csrf(client): ...
EMPTY_DB_PAGES.append("/ano/2026/importar")
```
- [ ] **Step 2: Run** `pytest tests/test_import_commit.py tests/test_imports_web.py tests/test_empty_database.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** The wizard loads the staged JSON on each request. Row cells use indexed field names (`rows-<i>-date`).
- [ ] **Step 4: Run** the tests plus the full suite. Expect PASS.
- [ ] **Step 5: Commit** `Add statement import wizard`.

---

### Task 21: Local validation against the workbook

**Files:** Create `despesas/migration/validate.py`. Test `tests/test_validate.py`. Extend `tests/factories.py` with `seed_validation_scenario(services) -> None` (the scenario in Step 1). `build_expected_workbook` comes from Task 15.

**Interfaces:**
- Consumes: `read_workbook_bytes`, `WorkbookError`, `ValueKey`, `ExpectedValues`, `parse_report_sheets` (Task 15), `AcceptedDifference` (Task 16), `to_cents`, `format_eur` (Task 2), `Account` (Task 3), `Database` (Task 5), `name_key` (Task 6), `build_services`, `Services` (Task 8), `import_batches.result_json` (Task 17).
- Produces:
```python
class Status(StrEnum): MATCH = "match"; DIFFERENCE = "difference"; DIVERGENCE = "divergence"; ACCEPTED = "accepted"
@dataclass(frozen=True) class Check: key: ValueKey; expected: int | None; actual: int | None; status: Status; note_pt: str | None = None
@dataclass(frozen=True) class ValidationReport:
    checks: tuple[Check, ...]; resolutions: tuple[str, ...]
    # properties: matches, divergences, accepted, differences (tuples of Check) and ok (no differences)
def read_expected(path: Path) -> ExpectedValues        # read_workbook_bytes, BytesIO, load data_only, parse_report_sheets. Never saved
def accepted_differences(db: Database) -> tuple[AcceptedDifference, ...]   # from import_batches.result_json
def compare(expected: ExpectedValues, services: Services, accepted: Sequence[AcceptedDifference] = ()) -> ValidationReport   # iterates the expected keys only
def describe_resolutions(db: Database) -> tuple[str, ...]   # Portuguese lines from import_batches.result_json and correction adjustments
def format_report(report: ValidationReport) -> str     # Portuguese. Differences, divergences and accepted checks show expected, actual and difference. Matches are counted only.
def open_private_copy(data_dir: Path) -> ContextManager[Database]   # sqlite3 backup into a TemporaryDirectory, Database.open on the copy
def main(argv: Sequence[str] | None = None, out: TextIO = sys.stdout) -> int   # --workbook PATH --data-dir DIR. 0 no differences, 1 differences, 2 usage error or WorkbookError
```

**Reading the workbook** follows the report sheet rules of Task 15 (`parse_report_sheets`). Validation adds no parsing rules of its own.

**Comparison rules** (`compare`). Build the actual values from `services.reports.annual(year)`, `.general()` and `.categories(year)`:
- Annual flow rows `income_bank, income_cr, income, expense_bank, expense_cr, expenses, invested, profit`: every expected month and the Total (year sum). `invested` compares with `invested_bank_flow`.
- Annual `accumulated_bank`, `accumulated_cr`, `accumulated` compare months only, with `closing[BANK]`, `closing[CR]` and `available`. `wealth` compares months only with `MonthFigures.wealth`. A blank expected month is skipped. Product rows compare the Total column only with `total.closing[product]`.
- Geral rows compare with the `GeneralColumn` of that year. Products use `products[Account.X]`.
- Categories: `category:*` with `CategoryRow.total` found by `name_key` in `groups[*].rows`. A category the app lacks is a DIFFERENCE with `actual=None`. `group:*` with `GroupBlock.total`. `total_expenses`, `total_income`, `profit` with the sums of `categorized_expenses`, `categorized_income`, `categorized_profit`.
- A blank expected cell compares as 0, except the Geral Investido of the oldest Geral year (the last column of `services.reports.general()`, because columns run newest first).
- Equal values are MATCH. A mismatch is DIVERGENCE, with a Portuguese note, only in these cases:
  1. Template year (annual and general areas): the workbook's income and expenses for the year are both zero, blank or absent from `ExpectedValues`, and the app's are both 0. Note: `Ano modelo: o Excel não leva saldos.`
  2. Blank Geral Investido in the oldest Geral year with an app value other than 0. Note: `Excel em branco no primeiro ano.` With an app value of 0 it is a MATCH.
  3. A categories mismatch equal to the signed sum of the app's `investments` rows for the same scope. A category uses its own investments row by `category_id`, a group sums its categories, `total_expenses` and `total_income` sum the groups of that section, `profit` sums both. Note: `O Excel soma investimentos categorizados.`
- A mismatch is ACCEPTED, with the decision's reason as note, when expected minus actual equals the accepted offset for that cell:
  - Flow rows: the sum of accepted differences with the same area, year, row and month. The Total column sums the accepted differences of that row and year.
  - Balance rows (`accumulated_*`, products, `wealth`, Geral products): the sum of accepted differences for the same balance row dated at or before that month, across years, because an accepted balance gap carries into every later balance. `accumulated` and `wealth` sum the offsets of their component rows.
- Every other mismatch is a DIFFERENCE. Approved balance corrections change the app's values, so their cells MATCH. `format_report` prints the resolutions in a separate section `Decisões aprovadas na migração`.

- [ ] **Step 1: Write failing tests** in `tests/test_validate.py`. The scenario (`seed_validation_scenario(services)`, built with `build_services(db, clock=lambda: date(2027, 3, 1))` so `Geral` has the columns 2027 and 2026): `add_group(2026, "Casa", "expenses")`, `add_category(2026, "Água", gid)`, then movements `2026-01-10 rbc 1000.00`, `2026-01-12 dbc -250.50`, `2026-01-15 fe -300.00`, `2026-02-03 pi -200.00` (category Água).
```python
def test_validate_reports_match_and_divergences(db):
    services = build_services(db, clock=lambda: date(2027, 3, 1))
    seed_validation_scenario(services)
    A = lambda row, month=None: ValueKey("annual", 2026, row, month)
    G = lambda year, row: ValueKey("general", year, row)
    C = lambda row: ValueKey("categories", 2026, row)
    report = compare(ExpectedValues({
        A("income", 1): 100000, A("income"): 100000, A("expenses"): -25050, A("invested"): -50000, A("profit"): 74950,
        A("accumulated_bank", 1): 44950, A("accumulated_bank", 2): 24950, A("fe"): 30000, A("pi"): 20000,
        G(2026, "income"): 100000, G(2026, "invested"): None, G(2027, "invested"): -50000, G(2027, "fe"): 0,
        C("category:agua"): -20000, C("group:casa"): -20000, C("total_expenses"): -20000, C("profit"): -20000, C("total_income"): 0,
    }), services)
    by_key = {c.key: c for c in report.checks}
    assert report.differences == () and report.ok
    assert {k for k, c in by_key.items() if c.status is Status.DIVERGENCE} == {
        G(2026, "invested"), G(2027, "invested"), G(2027, "fe"),
        C("category:agua"), C("group:casa"), C("total_expenses"), C("profit")}
    assert by_key[G(2026, "invested")].actual == 50000
    assert by_key[C("total_income")].status is Status.MATCH
def test_difference_is_reported_with_expected_actual_and_exit_code_1(tmp_path, capsys):
    # synthetic database and workbook with annual income 1000.00 vs 1001.00. main(...) returns 1 and the output has
    # format_eur(100100), format_eur(100000) and format_eur(-100)
def test_validate_does_not_modify_database(tmp_path):
    # sha256, mtime and the directory listing of the real database file and its directory are identical after main(...)
def test_read_expected_uses_shared_parser_without_writing(tmp_path): ...   # build_expected_workbook file: read_expected equals parse_report_sheets on the same file, file hash unchanged
def test_accepted_balance_difference_carries_to_later_months_and_is_not_a_failure(db):
    # seed_validation_scenario, then expected accumulated_bank month 1 = 45050 and month 2 = 25050 (app 44950, 24950)
    # accepted = (AcceptedDifference(ValueKey("annual", 2026, "accumulated_bank", 1), 100, "Diferença do Excel"),)
    # both checks are ACCEPTED, report.ok is True. Without `accepted` both are DIFFERENCE.
def test_main_rejects_lock_file_with_exit_code_2(tmp_path, capsys):
    # workbook path named "~$Despesas.xlsm": returns 2 and prints the Portuguese WorkbookError message
```
- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_validate.py -q`. Expect FAIL (module missing).
- [ ] **Step 3: Implement** `despesas/migration/validate.py` and `seed_validation_scenario` per the interfaces and rules above. `open_private_copy` uses `sqlite3.Connection.backup` from `data_dir/"despesas.db"` opened read-only (`file:...?mode=ro`) into a copy inside `tempfile.TemporaryDirectory`, then `Database.open` on the copy, so the real database is never written, not even a migration or a `.pre-vN.bak`. `main` parses with `argparse`, runs `read_expected`, `accepted_differences`, `describe_resolutions`, `compare` and prints `format_report`. The module ends with `if __name__ == "__main__": sys.exit(main())`.
- [ ] **Step 4: Run** `.venv/bin/python -m pytest tests/test_validate.py -q` and `.venv/bin/ruff check despesas tests`. Expect PASS.
- [ ] **Step 5: Commit** `Add local workbook validation`.
- [ ] **Step 6: Manual local check, never committed.** After a real migration, run `.venv/bin/python -m despesas.migration.validate --workbook Despesas.xlsm --data-dir <data dir>`. The output stays in the terminal. Expect 2025 and 2026 to MATCH in every annual, `Geral` and `Categorias` row, except documented divergences. Expect the Geral template-year Investido artifact and the blank Geral Investido of the oldest year listed as DIVERGENCE. Manual adjustments and gaps resolved with `balance_correction` MATCH. Gaps resolved with `accept_difference` are ACCEPTED in their month and every later balance, with the approved decision printed below. Expect exit code 0. Any DIFFERENCE means a missed rule or a wrong migration decision. If a real row is not recognized, fix the label mapping in `parse_report_sheets` with a synthetic test. Never paste real values into the repository, plans or commit messages.

---

### Task 22: Launcher, instance lock, README and acceptance

**Files:** Create `despesas/launcher.py`, `despesas/instance_lock.py`, `despesas/__main__.py`, `docs/acceptance-matrix.md`. Modify `README.md` (exists, empty). Test `tests/test_launcher.py`.

**Interfaces:**
```python
def default_data_dir(platform: str, env: Mapping[str, str], home: Path) -> Path
# darwin: ~/Library/Application Support/Despesas. win32: %APPDATA%\Despesas. other: ~/.local/share/despesas
def pick_port(preferred: int) -> int            # preferred when free, else a free port on 127.0.0.1
def main(argv: Sequence[str] | None = None) -> int     # --data-dir, --port (default 8765), --no-browser. Returns 1 when already running. Builds AppConfig with the port pick_port returns, so the Host check allows it.
def serve(config: AppConfig, *, open_browser: bool, opener: Callable[[str], object] = webbrowser.open) -> None   # Waitress create_server on 127.0.0.1, threads=1, a thread polls /saude then calls opener
class AlreadyRunning(Exception): ...           # Portuguese message
class InstanceLock:
    def __init__(self, data_dir: Path)
    def acquire(self) -> None                  # fcntl.flock on POSIX, msvcrt.locking on Windows
    def release(self) -> None
```
Startup purges expired staging directories. The URL printed on start includes the data directory path.

- [ ] **Step 1: Write failing tests:**
```python
def test_default_data_dirs(tmp_path):
    assert default_data_dir("darwin", {}, Path("/Users/a")) == Path("/Users/a/Library/Application Support/Despesas")
    assert default_data_dir("win32", {"APPDATA": r"C:\Users\a\AppData\Roaming"}, Path("C:/x")) == Path(r"C:\Users\a\AppData\Roaming") / "Despesas"
    assert default_data_dir("linux", {}, Path("/home/a")) == Path("/home/a/.local/share/despesas")
def test_pick_port_falls_back_when_busy(): ...
def test_fallback_port_passes_host_check(tmp_path): ...  # preferred port busy: server on the picked port answers /saude with Host 127.0.0.1:<picked>
def test_second_lock_on_same_directory_raises(tmp_path): ...
def test_main_returns_one_with_portuguese_message_when_running(tmp_path, capsys): ...
def test_server_answers_saude_over_loopback(tmp_path):
    with run_server(tmp_path) as port: assert urllib.request.urlopen(f"http://127.0.0.1:{port}/saude").read() == b"ok"
def test_injected_opener_is_called_with_the_local_url(tmp_path): ...
def test_data_survives_restart(tmp_path): ...            # create movement, stop, start, find it
```
- [ ] **Step 2: Run** `pytest tests/test_launcher.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.** `__main__.py` calls `sys.exit(main())`. Write `README.md` in English: install (`python -m venv .venv`, `pip install .`), run (`python -m despesas`), data directory per platform, backup and restore, migration (copy `Despesas.xlsm`, close Excel, upload on `Dados e cópias`, resolve issues, confirm), and validation (`python -m despesas.migration.validate --workbook Despesas.xlsm --data-dir <dir>`, terminal output only, keep it private). Write `docs/acceptance-matrix.md`: a table that maps each of the 17 spec acceptance criteria to test names from Tasks 2 to 21, with criteria 16 and 17 pointing to Tasks 4, 8, 12 and 21, plus the list of documented divergences from the spec's validation section. Mark Windows launch and Task 21 Step 6 as manual checks.
- [ ] **Step 4: Run** the full suite `.venv/bin/python -m pytest -q` and `.venv/bin/ruff check despesas tests`. Expect PASS. Then smoke test: start `python -m despesas --no-browser --data-dir /tmp/despesas-smoke --port 8799` in the background, run `curl -s http://127.0.0.1:8799/saude` (expect `ok`) and `curl -s -H "Host: evil.example" -o /dev/null -w "%{http_code}" http://127.0.0.1:8799/saude` (expect 400), then stop the server and remove `/tmp/despesas-smoke`.
- [ ] **Step 5: Commit** `Add launcher, README and acceptance matrix`.

