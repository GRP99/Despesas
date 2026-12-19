# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- Allow same-origin browser forms to submit without being rejected as cross-site requests.
- Show the resolved data directory when Windows redirects app-data paths.

### Added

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

[Unreleased]: https://github.com/GRP99/Despesas/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/GRP99/Despesas/releases/tag/v0.1.0
