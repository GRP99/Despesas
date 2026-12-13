# Security Policy

## Supported versions

Only the latest commit on `main` receives security fixes.

## Reporting a vulnerability

Please do not open a public issue for security problems.

Report it privately through GitHub:
[Report a vulnerability](https://github.com/GRP99/Despesas/security/advisories/new)
(repository **Security** tab → **Report a vulnerability**).

Include the steps to reproduce, the affected version or commit, and the impact.
Never attach real financial data: use synthetic examples only.

## Scope

Despesas is a single-user application that binds to `127.0.0.1` only. Reports about
these areas are especially welcome:

- Host, Origin, CSRF or `Sec-Fetch-Site` checks that can be bypassed
- Uploads (workbook migration, statement import, backup restore) that escape the
  staging directory, exceed the size limits or execute content
- CSV export formula injection
- Data loss or silent changes to amounts during migration, import or restore
