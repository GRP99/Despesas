# Copilot instructions for Despesas

Despesas is a local, single-user, offline web app that replaces the Excel workbook
`Despesas.xlsm`. It runs with `python -m despesas` (Waitress on `127.0.0.1`) and stores
data in SQLite in a per-user data directory.

Read these before changing behavior:

- Design (binding): `docs/superpowers/specs/2026-12-12-expenses-app-design.md`
- Implementation plan: `docs/superpowers/plans/2026-12-12-expenses-app.md`
- Acceptance criteria → tests: `docs/acceptance-matrix.md`

## Privacy (absolute)

- Never open, read, copy, print or commit `Despesas.xlsm`, `~$Despesas.xlsm`, anything
  under `to validate/`, or a populated database. They hold real financial data.
- Tests, docs, commit messages and examples use synthetic values only.

## Stack

Python 3.12+, Flask 3 + Jinja, Flask-WTF (CSRF only), Waitress, stdlib `sqlite3`,
openpyxl, pytest, ruff. No JS framework, no Node build, no cloud service, no Excel
automation, no external fonts, scripts or images.

## Architecture

Dependencies point inward. Keep each module focused.

| Package | Responsibility |
| --- | --- |
| `despesas/domain` | Pure logic: money parsing/formatting, movement types, balance timeline, reports, name folding. Imports nothing from other layers. |
| `despesas/storage` | The only layer that writes SQL. `Database` (single connection, re-entrant `transaction()`), repositories, schema and migrations. |
| `despesas/services` | Use cases: category configuration, movements, reports, backup/restore, CSV export, staging, `build_services`. |
| `despesas/migration` | One-time workbook migration: reader, review evaluation, commit, local validation CLI. |
| `despesas/importing` | Monthly statement import: CSV/xlsx readers, column mapping, duplicates, commit. |
| `despesas/web` | Flask app factory, security, blueprints, templates, static files. Import blueprints inside `create_app`. |

## Financial rules

- Amounts are signed integer cents. Use `Decimal` only at input boundaries
  (`parse_amount`, `to_cents`). Never discard fractional cents silently: report them.
- Movement types: `rbc rcr dbc dcr fe dp crt pi`. Income and expense types are not
  sign-constrained. Investment types move money between the bank and a product and
  never count as income, expenses or profit.
- Closing balances are always derived from openings plus every earlier movement and
  correction. Never store yearly closing totals.
- Annual `Investido` shows the bank-side flow (`invested_bank_flow`, negative when
  investing). `Geral` `Investido` is the change in product balances (positive when
  investing). Both pages keep their captions.
- Category rows net income and expense movements. `Total financeiro` is type-based.
  Financial profit = categorized profit + uncategorized expenses + uncategorized income.
- Categories and groups are year-specific versions of stable identities. Name uniqueness
  uses `name_key` (case-insensitive, accents kept). Search uses `fold` (case- and
  accent-insensitive).
- Every accepted date has a year in `MIN_YEAR..MAX_YEAR` (1990..2100).

## Web and security rules

- Bind to loopback only. Keep the Host allow-list, Origin check, `Sec-Fetch-Site:
  cross-site` refusal and CSRF on every POST.
- CSP is `default-src 'self'`: no inline `style=`, `<script>` bodies or `on*=` attributes.
  Behavior goes in `despesas/web/static/app.js`; pages must work without JavaScript.
- GET handlers never write to the database. Year configuration (`ensure_year`) happens
  only on write paths; GET pages show the inherited layout (`preview_layout`).
- Uploads go through `StagingStore` with fixed file names, size limits and token checks.
  The user's file name is display-only.
- UI text is Portuguese (Portugal). Code identifiers, comments and docs are English.
- Form and import errors name the field or row and the required correction, and keep
  the typed values.

## Code conventions

- Every module starts with `from __future__ import annotations`.
- Parameterized SQL only. Multi-step writes run inside one `db.transaction()`.
- Prefer small pure functions and frozen dataclasses. Match the existing style.
- Line length 100 (`ruff`).

## Tests

- TDD: write the failing test first. Tests assert real behavior, not mocks.
- Run: `python -m pytest -q` and `python -m ruff check despesas tests`.
- Fixtures live in `tests/conftest.py` (`db`, `today` = 2026-06-15, `app`, `client`,
  `services`, `csrf_post`). The test client defaults to host `127.0.0.1:8765`.
- Helpers and synthetic workbook builders live in `tests/factories.py`.
- `EMPTY_DB_PAGES` in `tests/test_empty_database.py` is a single literal list: add new
  pages there.
- CI runs on Ubuntu, macOS and Windows with Python 3.12 and 3.13.

## Commits

Imperative subject under 50 characters, no trailing period, one logical change per
commit. Stage files by explicit path; never stage private files. Pull request titles follow
Conventional Commits (`feat:`, `fix:`, `docs:`, `chore:`, `ci:`); release-please writes
`CHANGELOG.md` from them, so never edit it by hand. Contribution rules are in
`.github/CONTRIBUTING.md`.
