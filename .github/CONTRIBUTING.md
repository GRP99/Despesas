# Contributing to Despesas

Thank you for helping. Despesas is a small, local, single-user app, so changes stay focused
and every change keeps the financial reports correct.

By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
Report security problems privately as described in [SECURITY.md](SECURITY.md).

## Never share real financial data

- Do not attach `Despesas.xlsm`, bank statements, backups or screenshots with real amounts
  to issues, pull requests or commits.
- Tests, examples and bug reports use synthetic values only.
- `.gitignore` already excludes the workbook, databases and the data directory files. Stage
  files by explicit path, never with `git add -A`.

## Set up

```sh
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

On Windows use `.venv\Scripts\python` instead of `.venv/bin/python`.

## Before you open a pull request

1. Read the design in `docs/superpowers/specs/2026-12-12-expenses-app-design.md` for any
   change to behavior. It is the binding source for financial rules.
2. Write a failing test first, then the code. Tests assert real behavior.
3. Run the checks. CI runs them on Ubuntu, macOS and Windows with Python 3.12 and 3.13.

   ```sh
   .venv/bin/python -m pytest -q
   .venv/bin/ruff check despesas tests
   ```

4. Update `README.md` if usage changes. Do not edit `CHANGELOG.md`: release-please writes it
   from the pull request title.

## Code rules

The full list is in [copilot-instructions.md](copilot-instructions.md). The essentials:

- Amounts are signed integer cents. Never drop fractional cents silently.
- Only `despesas/storage` writes SQL. GET requests never write to the database.
- Templates have no inline styles, scripts or event attributes.
- UI text is Portuguese (Portugal). Code, comments and docs are English.
- Every module starts with `from __future__ import annotations`.

## Commits and pull requests

- Imperative subject under 50 characters, no trailing period, one logical change per commit.
- One topic per pull request. Fill in the pull request template.
- Pull request titles follow [Conventional Commits](https://www.conventionalcommits.org/). Pull
  requests are squash-merged, so the title becomes the commit on `main` and the changelog line.
  - `feat:` releases a new minor version. `fix:`, `perf:`, `deps:`, `revert:` and `docs:`
    release a new patch version.
  - `chore:`, `ci:`, `test:`, `refactor:`, `style:` and `build:` release nothing and stay out
    of the changelog.
  - Add `!` after the type (`feat!:`) for a breaking change. It releases the next major version.

## Releases

After a pull request with a releasing type is merged, release-please opens a release pull
request on `main` and updates it after every later merge. Its checks wait for approval: open it
and select **Approve workflows to run**. Merging it bumps the version, updates `CHANGELOG.md`,
creates the `v<version>` tag and publishes the GitHub release.
