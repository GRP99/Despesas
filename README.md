# Despesas

[![Tests](https://github.com/GRP99/Despesas/actions/workflows/tests.yml/badge.svg)](https://github.com/GRP99/Despesas/actions/workflows/tests.yml)
[![CodeQL](https://github.com/GRP99/Despesas/actions/workflows/codeql.yml/badge.svg)](https://github.com/GRP99/Despesas/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A local web app that replaces the `Despesas.xlsm` workbook. It records movements, shows the
annual reports, `Geral` and `Categorias`, imports monthly bank statements, and keeps everything
in one SQLite file on your computer. The interface is in Portuguese.

The app runs only on `127.0.0.1`. It needs no internet connection, no account and no cloud
service. It never modifies, executes or saves `Despesas.xlsm`.

## Requirements

- Python 3.12 or newer.
- Windows or macOS (Linux also works).
- A web browser.

## Install

From the project folder:

```sh
python -m venv .venv
.venv/bin/python -m pip install .
```

On Windows, use `.venv\Scripts\python` instead of `.venv/bin/python`:

```bat
python -m venv .venv
.venv\Scripts\python -m pip install .
```

After installation, every daily workflow works offline.

## Run

```sh
.venv/bin/python -m despesas
```

The app prints its address and data directory, then opens the browser when it is ready.
Press `Ctrl+C` in the terminal to stop it.

Options:

| Option           | Effect                                                                                          |
| ---------------- | ----------------------------------------------------------------------------------------------- |
| `--data-dir DIR` | Use `DIR` for the database, backups and temporary uploads.                                      |
| `--port PORT`    | Preferred local port. Default `8765`. When it is busy, the app picks a free port and prints it. |
| `--no-browser`   | Do not open the browser. Open the printed address yourself.                                     |

Only one app instance runs per data directory. A second start with the same directory stops with
`A aplicação já está aberta com esta pasta de dados: <dir>` and exit code 1.

## Data directory

| Platform | Default location                         |
| -------- | ---------------------------------------- |
| macOS    | `~/Library/Application Support/Despesas` |
| Windows  | `%APPDATA%\Despesas`                     |
| Other    | `~/.local/share/despesas`                |

`--data-dir` overrides the default. The page `Dados e cópias` shows the active database path.
The startup message shows the resolved on-disk path. Microsoft Store Python may redirect this directory into the interpreter package's `LocalCache`.

The directory holds:

- `despesas.db`: all movements, categories, balances, settings and import profiles.
- `copias/`: recovery copies written before each restore.
- `tmp/`: short-lived upload previews. The app removes expired previews on start.
- `despesas.lock`: the single-instance lock.
- `despesas.db.pre-v<N>.bak`: a copy written before each database schema upgrade.

Keep the data directory outside the project folder. Never commit a database to the repository.

## Backup and restore

On `Dados e cópias`:

- `Descarregar cópia` downloads a consistent copy of the whole database (SQLite backup API).
- `Restaurar cópia` replaces all current data with a copy, after validation and explicit
  confirmation. The app first saves the current data in `copias/`. An invalid file leaves the
  current data intact.

To move to another computer, download a copy on the first computer and restore it on the second.

## Migrate the workbook

Migration targets an empty database only. It runs once and is atomic: either every confirmed
record is saved, or nothing is.

1. Copy `Despesas.xlsm` to a separate file. Work on the copy.
2. Close Excel. If the workbook had unsaved changes, save them and repeat step 1.
3. Start the app and open `Dados e cópias`, then `Migrar Despesas.xlsm`. Upload the copy.
4. Resolve every issue on the review page: legacy or missing types, formula amounts, category
   matches between years, opening balances, manual adjustments, balance differences and annual
   sheets whose month header or `Acumulado` rows are not recognized. Each issue needs an
   explicit decision. Nothing is written yet.
5. Confirm. The app saves the movements, categories, opening balances and accepted corrections.

Repeating the migration on a migrated database is refused and changes nothing.

## Validate against the workbook

After the migration, compare the app's reports with the values the workbook displays:

```sh
.venv/bin/python -m despesas.migration.validate --workbook Despesas.xlsm --data-dir <dir>
```

- `<dir>` is the data directory that holds `despesas.db`.
- The command reads both files without changing them. It works on a private copy of the
  database.
- It checks every annual row for each year, every `Geral` cell and the `Categorias` totals.
  It prints the expected value, the actual value and the difference. Documented divergences and
  differences accepted during migration review are listed, not failed.
- It prints how many values it compared per sheet. The annual sheet of every year with
  movements, `Geral` and every `Categorias` sheet must have recognized values. A sheet without
  any is listed under `Áreas sem valores reconhecidos` and fails the check.
- Exit code `0`: no unexplained difference. `1`: at least one difference or one sheet without
  recognized values. `2`: a usage error, such as a missing database or an unreadable workbook.

The output contains your financial values. Read it in the terminal only. Do not paste it into
issues, commits, documentation or chat tools.

See [docs/acceptance-matrix.md](docs/acceptance-matrix.md) for the documented divergences.

## Development

Install the development dependencies in editable mode:

```sh
.venv/bin/python -m pip install -e ".[dev]"
```

Run the tests and the linter:

```sh
.venv/bin/python -m pytest -q
.venv/bin/ruff check despesas tests
```

Tests use synthetic data only. Never add the workbook, a populated database or real amounts to
the repository.

The acceptance criteria and their covering tests are in
[docs/acceptance-matrix.md](docs/acceptance-matrix.md).

## Contributing

See [CONTRIBUTING.md](.github/CONTRIBUTING.md) and the [Code of Conduct](.github/CODE_OF_CONDUCT.md).
Report security problems privately as described in [SECURITY.md](.github/SECURITY.md).
Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)
