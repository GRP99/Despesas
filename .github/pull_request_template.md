## Summary

<!-- What changes and why. Link the issue, e.g. "Closes #12". -->

## How it was tested

<!-- New or changed tests, and anything checked by hand. -->

## Checklist

- [ ] A failing test was written first, and `python -m pytest -q` passes.
- [ ] `python -m ruff check despesas tests` passes.
- [ ] Financial rules still match the design (`docs/superpowers/specs/`).
- [ ] UI text is Portuguese; no inline styles, scripts or event attributes in templates.
- [ ] The title follows Conventional Commits, and `README.md` is updated if usage changed.
- [ ] No real financial data (workbook, statements, backups, databases, screenshots) is included.
