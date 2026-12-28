# Expenses application design

Date: 2026-12-12
Status: Approved by the user on 2026-12-13. Screen layout approved in conversation.

## Purpose

Replace `Despesas.xlsm` with a Python application running on Windows or macOS.
The user opens a local browser interface and works on one computer at a time.
The application stores the financial history locally and works without Internet access.

The primary workflow is recording or importing each month's movements, reviewing
previous movements, and understanding income, spending, available balances and
investments. Adding years and changing categories must not require formulas,
duplicated sheets or code changes.

The workbook remains intact. The database becomes the application's source of truth.

## Decisions made with the user

- Interface language: Portuguese, matching the workbook.
- Individual entry and monthly CSV/Excel import belong in the first version.
- Preserve existing workbook history through a separate initial migration.
- Category names and configuration belong to individual years.
- Renaming a category in one year does not rename previous years.
- A new year inherits the previous year's categories.
- Annual reports show all twelve months, including accumulated available balances.
- Show emergency fund, term deposits, certificates and investment plan balances.
- Category reports show each month, grouped categories and annual totals.
- `Geral` belongs in the year selector, not in the navigation tabs.
- `Geral` has exactly eight indicators: Rendimentos, Despesas, Investido, Lucro,
  Fundo de emergência, Depósitos a prazo, Certificados, Plano de investimento.
- Backup, restore and initial migration are occasional actions under
  `Dados e cópias`, not a separate daily-work tab.
- Mockups are discussion artifacts with fictional data, not application code.

## Technical choices proposed by the designer

These choices were not individually selected by the user.

- Python 3.12 or newer, Flask and server-rendered Jinja templates.
- Small amounts of JavaScript for forms, filters and import review.
- SQLite, using Python's standard library. No separate database installation.
- Waitress for the local HTTP server on both operating systems.
- `openpyxl` for `.xlsx` and `.xlsm`, and Python's CSV reader for CSV.
- Flask-WTF or equivalent established CSRF protection for state-changing requests.
- No Angular/React frontend, Node build pipeline, cloud service or Excel automation.
- Start with `python -m despesas`. Open the browser only after the server is ready.
- Store the database in a writable, per-user application-data directory, outside
  the installation directory. An explicit data-directory argument supports a
  portable location. The interface shows the current database path.
- EUR amounts use integer cents in storage and decimal arithmetic at import boundaries.
- UI labels follow Portuguese workbook terminology. Code identifiers use English.

These choices minimize installation requirements and keep one Python codebase.
Native executable installers are outside the first version.

## Navigation and screens

The header contains the application name, a `Geral` button, an `Ano` selector and a small
`Dados e cópias` action, aligned on one row. The current calendar year is available even when empty.
Stored historical years and workbook years, including an empty imported year, remain
selectable. Selecting a new year initializes its category configuration automatically.

With a year selected, show four tabs: `Movimentos`, `Resumo anual`, `Categorias`,
`Importar`. Initial startup opens the current year's annual summary.
Selecting `Geral` replaces the year-specific workspace and hides its tabs.
Selecting a year again restores the previous tab.

### Movimentos

The table shows date, description, signed amount, type and category.

- Add, edit and delete individual movements. Deletion requires confirmation.
- Filter by year, month, date range, description, type and category.
- Offer an explicit all-years history search, including from a selected movement's
  description or category. Description matching is case- and accent-insensitive
  text search, not an inferred merchant identity. The user controls the search text.
- Sort and paginate results. Default order is date descending, then record identifier.
- Show the current page, the page count and the filtered record count over all matching
  rows, not one page, below the table: `Página 1 de 11 (50 de 527 movimentos)`.
- Export the complete filtered result as UTF-8 CSV.
- Accept uncategorized movements. Make `Sem categoria` visible and filterable.
- Editing the date into another year switches to that year's category configuration.
  Keep the category identity if available and active there. Otherwise require a
  new selection or explicit `Sem categoria`.
- Saving updates reports. Editing an older movement recalculates subsequent balances.

Entry fields: date, description, signed amount, type and optional category.
Month and year are derived from the date. They are not independently editable.
Dates use Portuguese presentation and ISO date storage.

### Resumo anual

A horizontally scrollable table has a frozen first column, twelve month columns
and a `Total / Fecho` column. Balance rows additionally show opening values.
Keep headers visible and make scrolling keyboard accessible.

Rows:

- Rendimentos: Banco, Cr/Car and Total.
- Despesas: Banco, Cr/Car and Total.
- Investido: bank-side investment flow for each month, with the workbook's annual
  sign. It is negative when money moves into products and positive on withdrawals.
  Caption: `Fluxo no banco: negativo quando o dinheiro vai para produtos`.
- Lucro: income plus signed expenses.
- Acumulado: Banco, Cr/Car and total available balance.
- Four investment products: accumulated balance at each month-end.
- Investment balance subtotal and total wealth, matching the workbook's combined total.

`Cr/Car` is the workbook's second liquidity bucket, described as cartão in the
approved mockup. Preserve the two existing buckets, not an invented account list.
Final display labels must retain the workbook's meaning and stable type identifiers.
This is a tracking balance, not an automatically synchronized bank balance.

Flow rows total the year. Balance rows show December's closing balance, never the
sum of twelve balances. Months without movements retain the preceding balances.

### Geral

Years appear as columns and the eight agreed indicators as rows.

- Rendimentos, Despesas and Lucro are annual flows.
- Investido is the change in total product balances during the year: the December
  closing total minus the previous December closing total, as in the workbook.
  It is positive when money is invested. Caption:
  `Variação dos produtos: positivo quando se investe`.
  The annual page shows the opposite sign, so both pages label their meaning.
- Each investment product is its year-end balance.
- No additional accumulated, available-balance or wealth rows.
- No year-specific filter applies while `Geral` is selected.
- New years appear without manually updating the report. Columns span every year
  from the earliest to the latest selectable year, including empty imported years.

### Categorias

Show twelve month columns and a total column. Rows use that year's category names,
group membership and order. Include group subtotals, total expenses, total income
and profit. Categories without movements remain visible.

Keep uncategorized income and expenses visible in their appropriate report sections,
so missing classification never hides money. Income-category movements, including
reimbursements assigned to expense categories, retain their signed amounts.
Show investment-type movements separately if categorized. They do not inflate
spending, income or profit subtotals.

As in the workbook's category formulas, a category row nets its income and expense
movements regardless of their type. A -100 EUR bank expense and a +20 EUR bank
income reimbursement in the same category produce a -80 EUR category value.
Group subtotals sum these net category values. Label them as net group amounts.

The category table ends with the groups. A second table, `Resumo`, below it has three
blocks, each with an explanatory caption:

1. `Total categorizado`: Despesas, Rendimentos and Lucro. Each group counts as Despesas
   in a month when its net is negative and as Rendimentos when it is positive, whatever
   section it is stored in, as in the `Gráfico`. Lucro is their sum. Only categorized
   movements count. Migration validation still compares the workbook's totals by stored
   section.
2. `Sem categoria`: uncategorized expenses and uncategorized income, as bridge rows.
3. `Total financeiro`: type-based totals. In the example above, expenses are
   -100 EUR, income +20 EUR and profit -80 EUR.

Financial profit equals categorized profit plus uncategorized expenses plus
uncategorized income. The bridge rows make the difference to the annual profit visible.

`Categorias` has two views, `Tabela` (default) and `Gráfico`. `Gráfico` shows a pie by
group for one month and, after a click on a group, a second pie of its categories. Zero
values are dropped. The design is in
[2026-12-28-categories-chart-design.md](2026-12-28-categories-chart-design.md).

`Gerir categorias` opens a management form for the selected year:

1. Select an existing category or add a new one.
2. Edit name, group, display order and active/archived status.
3. Review the affected year and save.

Group definitions are also year-specific. Renaming or reordering a group changes
only that year's organization. Category names are unique within a year after
trimmed, case-insensitive normalization.

Renaming retains the category's stable identity across years. Creating a genuinely
different category creates a new identity. Archiving removes it from new-entry
choices but retains existing assignments and historical totals.
Deleting an unused category version requires confirmation. Used categories are
archived rather than deleted.

Existing future-year configurations never change silently when an older year is edited.
When a previously unconfigured year is first used, copy the nearest earlier
configuration, retaining category identities. If none exists, use the starter list.

### Importar

This is monthly statement import, distinct from initial workbook migration.

1. Choose a CSV, `.xlsx` or `.xlsm` file and an Excel sheet where applicable.
2. Review headers and map date, description and amount columns. Support either
   a signed amount or separate debit/credit columns. Declare decimal separator,
   date format and bank/Cr origin. Remember mappings as named import profiles.
3. Preview normalized rows. Correct dates, descriptions and amounts, assign types
   and categories, and select rows to include.
4. Review invalid rows, missing categories and possible duplicates.
5. Confirm the final valid selection. Save the batch atomically.

CSV handling supports common separators, UTF-8 with or without BOM, and an explicit
alternative encoding when needed. Show decoding errors rather than guessing away data.
Legacy binary `.xls` is not supported initially. Ask the user to save it as `.xlsx`.

Determine year from each row's date, including statements spanning December/January.
Assign categories using that date's year. The year selector does not rewrite dates.
Type suggestions based on source and sign are editable, particularly for
reimbursements and investment transfers.

Duplicates are candidates matching date, normalized description, amount and type
against existing records or other rows in the batch. Do not silently delete them.
Identical legitimate movements remain possible. Record the user's keep/exclude decision.

Blank amount/date, invalid dates, ambiguous numeric formats, unsupported types and
missing formula results require correction or explicit exclusion.
Empty category is permitted. No application database writes occur before confirmation.
Protect previews with limits on upload bytes, workbook rows and decompressed archive size.

### Dados e cópias

A compact dialog or menu provides:

- Migrate `Despesas.xlsm` into a new database.
- Create a consistent SQLite backup.
- Restore a backup after validation and explicit confirmation.
- Show the active database location.

Use SQLite's backup API, not a raw copy of an actively written database.
Validate restored databases and schema versions before replacing the active file.
Create a recovery backup of the current database first. Close active connections
and reopen after restore. Failures leave the existing database usable.
Moving computers means creating a backup on one computer and restoring it on the
other. Concurrent editing or live multi-computer synchronization is outside scope.

## Financial rules

Keep the workbook's signed amount convention and normalized movement types:

| Type | Meaning | Effect |
| --- | --- | --- |
| `rbc` | Bank income | Income and bank balance |
| `rcr` | Cr income | Income and Cr balance |
| `dbc` | Bank expense | Signed expense and bank balance |
| `dcr` | Cr expense | Signed expense and Cr balance |
| `fe` | Emergency-fund transfer | Bank and emergency-fund balances |
| `dp` | Term-deposit transfer | Bank and term-deposit balances |
| `crt` | Certificate transfer | Bank and certificate balances |
| `pi` | Investment-plan transfer | Bank and investment-plan balances |

Positive amounts credit a liquidity bucket. Negative amounts debit it.
A negative investment movement removes money from the bank bucket and adds its
opposite to the selected product. A positive withdrawal reverses this.
Investment transfers are neither income nor expenses.
Do not constrain income types to positive values or expense types to negative
values: corrections and reimbursements must preserve their intended classification.

For month M:

- Income = sum of `rbc` and `rcr`.
- Expenses = signed sum of `dbc` and `dcr`.
- Profit = income + expenses.
- Net invested = negative sum of `fe`, `dp`, `crt`, `pi`. This is the change in
  products and is positive when investing. The annual page shows its negation, the
  bank-side flow, to match the workbook. `Geral` shows the change in total product
  balances, which equals the sum of net invested plus any product corrections.
- Bank closing = bank opening + `rbc` + `dbc` + investment signed amounts.
- Cr closing = Cr opening + `rcr` + `dcr`.
- Product closing = product opening - its signed investment amounts.
- Available accumulated = bank closing + Cr closing.
- Wealth = available accumulated + all product balances.

Opening balances plus every earlier movement determine subsequent closing balances,
including across gaps between years. Do not store annually copied closing totals.
Balance corrections, if explicitly accepted during migration, also affect the
appropriate bucket from their effective date forward.

Store corrections separately from movements, with date, bucket, signed cents,
reason and source reference. They do not count as income, expenses or invested.
Show corrections in migration reconciliation and the opening/closing explanation,
never as unexplained extra transactions.

Use one calculation service for annual, category and `Geral` reports.
Use decimal conversion and explicit rounding to cents. Preview any import value
requiring rounding. Do not silently discard fractional cents.

## Local data model

The implementation may refine table names, but must retain these relationships.

| Record | Essential information |
| --- | --- |
| Years | Year, including configured empty years |
| Movements | ID, ISO date, description, signed integer cents, normalized type, optional category ID, source/batch reference, timestamps |
| Categories | Stable ID across years |
| Category-year versions | Category ID + year, name, group-year reference, order, active status |
| Group-year versions | Group identity + year, label and order |
| Initial balances | Effective date, bucket, signed cents, provenance |
| Balance corrections | Effective date, bucket, signed cents, reason, provenance |
| Import batches | ID, source kind, file digest, import time and result counts |
| Import sources | Batch + sheet/row identity, raw type/category, original formula or numeric text where relevant |
| Import profiles | Named column mapping, source bucket, format settings |
| Schema metadata | Database schema version |

Enforce foreign keys and category-year membership when saving a categorized movement.
Index movement dates, type and category for filtering. Use parameterized SQL and
transactions. Prevent repeated initial migration of the same workbook using its
digest and source sheet/row identifiers, independently of fuzzy duplicate matching.

Keep transport routes, financial calculations, persistence and file parsing
separate. Do not introduce microservices or a generalized accounting framework.

## Initial workbook migration

### Observed workbook structure

Inspection was read-only.

- Seventeen sheets, covering 2022 through 2027, plus `Geral` and `aux`.
- 2022-2024 movement sheets have month in column F, not category.
- 2025-2027 sheets have category in F and derived month in G.
- Category-report sheets exist for 2025-2027 only.
- 2027 movements are empty templates, not zero-valued transactions.
- 2026 contains ten arithmetic formulas in amount cells with numeric cached results.
- Earliest bank opening constant: a numeric operand in the first 2022 accumulated formula.
- Earliest term-deposit opening constant: a literal value on the 2022 product row.
- Real amounts stay in the local workbook. This document records cell locations only.
- 2023 includes a manual February adjustment in an investment-summary formula.
- Older type codes differ from current codes. Some rows have missing or extra codes.
- VBA is navigation-only and is not needed by the application.

### Migration procedure

1. Read workbook values and formulas without modifying or executing the workbook.
2. Identify layouts from headers, not one fixed set of column offsets.
3. Import each real movement once, with source sheet/row provenance.
4. Normalize confirmed legacy types: `vbc` to `rbc`, `vcr` to `rcr`,
   `rdp` to `dp`. Present `if` as a proposed emergency-fund mapping because the
   older product label is `Férias`. Preserve the original historical label.
5. Require review of missing types and legacy extras such as `tele` and `carro`.
   Do not infer their financial role from their name or silently omit them.
6. Preserve existing category assignments and year-specific category organization.
   Earlier uncategorized rows remain uncategorized. Do not interpret numeric month
   values as category names. Permit later historical categorization by the user.
   Years before the first `Categorias` sheet receive a copy of the earliest workbook
   category layout, with the same identities, so history uses real categories.
7. Match category and group identities across years by normalized exact names where
   unambiguous. Present spelling variants between years, missing list entries and
   ambiguous matches for review. No automatic fuzzy merge.
8. Recover opening balance candidates from the earliest year's constants and
   references, display them for confirmation, and keep source provenance. Constants
   in later years are manual adjustments, not openings.
9. Compare imported movement counts and signed sums by sheet, then monthly financial
   totals and closing balances against workbook reference values.
10. Present every unresolved issue and discrepancy before committing migration.
    A row whose date falls outside its sheet's year is an issue. A row resolution
    may exclude the row with a recorded reason. One decision per legacy type code
    applies to all rows with that code, with optional per-row overrides.
11. Commit confirmed records, metadata and any accepted corrections atomically.
    Repeating the same migration must not duplicate records.

Use numeric cached results for formula-valued amounts and retain the source formula.
For simple arithmetic expressions, independently validate with a restricted arithmetic
parser, never `eval`, VBA or shell execution. A missing result or disagreement blocks
that row pending review.

Workbook formula caches are reference evidence, not guaranteed current truth.
If necessary, request a recalculated and saved copy from Excel. Do not require
Excel to run the finished application.

The goal is correct, understandable reports, not reproducing accidental bad references.
Reconciliation offers correction of movement classification, corrected opening values,
or documented dated balance corrections. Each resolution requires explicit approval.
There is no silent plug amount or silent fallback to zero.

The workbook's annual sheets show the bank-side investment flow, and its `Geral`
sheet shows differences in product balances, with the opposite sign. The application
copies both conventions with clear labels, derived from one calculation service.
Reconciliation explains historical differences, such as manual adjustments.

### Local validation against the workbook

The final result must reproduce the workbook's displayed values, except for the
divergences documented below. A validation command runs only on the user's computer:

`python -m despesas.migration.validate --workbook PATH --data-dir DIR`

- It reads the workbook's cached values without modifying or executing it, and
  compares them with the migrated database's reports.
- It covers every annual row for each year, every `Geral` cell and the `Categorias`
  totals and per-category totals.
- It prints expected value, actual value and difference. Known divergences and
  differences accepted during migration review are listed, not failed. An accepted
  balance difference also explains the same offset in every later balance cell.
- No financial value is stored in the repository, tests or documentation.
  Tests use synthetic workbooks. The workbook stays the single local source.

Documented divergences:

- A year without products and without opening balances in the workbook (a template
  year) can show an artificial `Geral` Investido. The application carries balances, so
  it shows the products it carries and no artificial flow.
- A blank `Geral` Investido for the first year. The application shows the change from
  the opening balances.
- Manual adjustments in the workbook's formulas and small differences between the
  annual flow and the product change. These need dated corrections or reclassification
  approved in the migration review. Each approved resolution is listed by validation.
- Annual and `Geral` Investido use opposite signs by design.
- Workbook `Categorias` totals count categorized rows only. The application shows
  both `Total categorizado` and `Total financeiro`.
- The workbook adds categorized investment-type rows into category totals. The
  application shows them in a separate block. Validation reports the difference.

Initial migration targets a new database. Importing the old workbook into an existing
working database is not an automatic merge operation in the first version.
A database is new when it has no movements, balance records or import batches.
Category configurations created by browsing a new database are replaced by migration.

## Visual design and accessibility

An offline financial workspace, not a promotional dashboard.

- White surfaces, pale blue background, navy text, teal actions and muted red negatives.
- System sans-serif fonts, clear Portuguese labels and tabular numeric figures.
- Left-aligned descriptions, right-aligned amounts.
- Tables are the primary information structure.
- Responsive layout, visible keyboard focus, accessible dialogs and keyboard tabs.
- Horizontally scrollable monthly matrices preserve readable column widths.
- Signed values and text convey meaning without relying on color.
- Empty views explain how to change filters or add a movement.
- Form and import errors identify the field/row and the required correction.
- No external font, script or image service.

Latest approved navigation mockup:
`expense-workspace-v3.html`, in the session's visual-companion content directory.
Mockup values and example opening balances are fictional and must never be imported.

## Safety and reliability

- Bind only to loopback. Do not expose the application to the local network by default.
- Enforce allowed hosts/origins and CSRF protection for all mutation and upload flows.
- No accounts/login in the first version. Local OS permissions protect the data directory.
- Do not send financial files or data to external services.
- Restrict upload formats and size, clean temporary previews and escape imported content.
- Protect CSV export cells against spreadsheet-formula injection without changing
  the stored description or numeric amount.
- Save atomically, report failures, and retain entered form values for correction.
- Avoid concurrent application instances using the same database.
- Detect stale edits to the same movement rather than silently overwriting newer data.
- Version the database schema and back up before schema migrations.

## Non-goals

Cloud hosting, shared simultaneous access, bank APIs, live account synchronization,
multi-currency conversion, budgets, recurring-entry automation, tax calculation,
investment market prices, arbitrary Excel formula execution and native installers.
Further features are separate design decisions, not hidden first-version scope.

## Acceptance criteria

1. Launch on Windows and macOS. After initial dependency installation, all daily
   workflows work offline and persist across application restarts.
2. Migrate every source movement or present its explicit unresolved issue.
   Preserve descriptions, dates, amounts, original codes and provenance.
3. Formula-valued amounts are not lost. Numeric month fields are not categories.
4. Review handles legacy types and manual balance adjustments without silent data loss.
   Reconciliation records accepted differences and original workbook hashes remain unchanged.
5. Repeating a migrated workbook does not duplicate data.
6. Add, edit, delete, search, filter and export movements. Filtered counts
   match the entire result set.
7. A new year needs no code or manual formula changes. Balances carry across year
   boundaries and empty months. Category configurations inherit without overwriting
   already configured years.
8. Rename a 2026 category while preserving its 2025 name. Archive it without losing
   historical assignments. Date edits resolve category membership in the new year.
9. Annual reports show all twelve months, bank/Cr accumulated balances and all four
   investment products. Closing columns do not sum balances.
10. `Geral` appears in the year selector with exactly the eight agreed indicators.
    Category reports include monthly values, groups, annual totals, `Total categorizado`,
    `Sem categoria` and `Total financeiro`.
11. Monthly CSV/Excel imports support mapping, review, corrections and explicit
    duplicate decisions. Unconfirmed previews do not mutate the database.
12. Negative investment transfers reduce available bank balance and increase their
    product by the same amount, without changing income, spending or profit.
    Withdrawals and signed reimbursements behave consistently.
13. Backup and restore round-trip all records, category versions, settings and balances.
    Invalid restores leave the working database intact.
14. Keyboard navigation, responsive tables and actionable validation errors work
    without external resources.
15. A category with a -100 EUR expense and +20 EUR income reimbursement shows -80 EUR.
    Financial subtotals show -100 EUR expenses, +20 EUR income and -80 EUR profit.
    Categorized investment transfers remain outside these subtotals.
16. After migrating the user's real workbook, the validation command reproduces the
    displayed 2025 and 2026 annual reports, `Geral` and both `Categorias` reports.
    Every remaining difference is a documented divergence or an approved resolution.
17. Annual Investido shows the bank-side flow and `Geral` Investido shows the change in
    products. Both carry clear labels. Categorias shows `Total categorizado`,
    `Sem categoria` and `Total financeiro`, and the identity between them holds.
18. `Categorias` has a `Gráfico` view for a chosen month. It shows a pie by group without
    zero values: negative group amounts under expenses and positive ones under income,
    whatever section the group is stored in. A click on a group adds a pie of its
    categories beside it. Every slice matches the table, and the page works without
    JavaScript.

## Builder review

A fresh software-engineering reviewer checked the document for consequential gaps.
The sole question concerned mixed expense/reimbursement category rows.
The workbook's type-independent category sums answer it: use a net category value,
with type-based financial subtotals. The example above makes this behavior explicit.
No financial correction has been selected on the user's behalf.

## Left to the builder

Exact module/file organization, route names, pagination size, local port selection,
upload limit values, detailed form spacing, SQL migration implementation and
test-tool selection. Choose conservative defaults without expanding scope.

Use synthetic fixtures for automated tests, including the legacy sheet layouts.
Keep the user's workbook and populated database out of source-control fixtures.
Implementation begins only after this design is approved and a build plan is written.
