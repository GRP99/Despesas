# Changelog

All notable changes to this project are documented here. The project uses
[Semantic Versioning](https://semver.org/).

Entries after 0.2.0 are written by [release-please](https://github.com/googleapis/release-please)
from the Conventional Commits titles of the merged pull requests. Earlier entries follow
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.2.1](https://github.com/GRP99/Despesas/compare/v0.2.0...v0.2.1) (2026-12-30)


### Documentation

* Say which pull request types release ([#5](https://github.com/GRP99/Despesas/issues/5)) ([db2fca5](https://github.com/GRP99/Despesas/commit/db2fca510393177a20e6fdc61ba8135d72f34950))

## [0.2.0] - 2026-12-30

### Changed

- Header: `Geral` is a button to the left of the `Ano` selector, and the three controls align on one row.
- Movements: the page, page count and record count show below the table (`Página 1 de 11 (50 de 527 movimentos)`). The filtered total is removed. The sign note is shorter.
- `Resumo anual`: `Saldos iniciais e correções` is collapsed until opened.
- `Categorias`: `Total categorizado` and `Sem categoria` are in their own `Resumo` table. `Total financeiro` is removed.

### Fixed

- Allow same-origin browser forms to submit without being rejected as cross-site requests.
- Show the resolved data directory when Windows redirects app-data paths.
- `Categorias`: `Total categorizado` counts a group as `Despesas` or `Rendimentos` by the sign of its monthly net, so it matches the `Gráfico` when a group is stored in the other section.

### Added

- `Categorias`: a `Gráfico` tab next to `Tabela`. Pick a month, switch between `Despesas` and `Rendimentos`, and see a pie by group. Negative group amounts show under `Despesas` and positive ones under `Rendimentos`. A click on a group adds a pie of its categories beside it. Zero values stay out.
- Code of conduct, security policy, contributing guide, issue and pull request templates.
- CI: lint and tests on Ubuntu, macOS and Windows with Python 3.12 and 3.13.
- Dependabot updates and CodeQL scanning.
- MIT licence.

## [0.1.0] - 2026-12-13

### Added

- Movements: add, edit, delete, filter, all-years search, sorting, pagination and CSV export.
- Reports: `Resumo anual`, `Geral` and `Categorias`, from one calculation service.
- Year-specific category and group management with stable identities.
- Backup and validated restore with a recovery copy.
- One-time migration of `Despesas.xlsm` with a review of every issue before commit.
- Monthly CSV and Excel statement import with mapping profiles and duplicate checks.
- `python -m despesas.migration.validate` to compare the migrated reports with the workbook.
- Launcher `python -m despesas` with a single-instance lock, bound to `127.0.0.1`.

[0.2.0]: https://github.com/GRP99/Despesas/releases/tag/v0.2.0
[0.1.0]: https://github.com/GRP99/Despesas/releases/tag/v0.1.0
