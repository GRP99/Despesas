# Categorias chart tab: design

Status: Approved
Date: 2026-12-28
Extends: `2026-12-12-expenses-app-design.md`, section `Categorias`

## Intent

The `Categorias` table shows twelve months at once. It answers "how much per month" but not
"where did this month's money go". A second tab shows one month as a pie by group. Clicking a
group shows a second pie of that group's categories.

## Goals

- `Categorias` gets two tabs: `Tabela` (default, unchanged) and `Gráfico`.
- `Gráfico` has a month picker and a `Despesas` / `Rendimentos` switch (default `Despesas`).
- The first pie splits the month's amount by group. Clicking a group shows a second pie of its
  categories next to the first. The first pie stays visible with the chosen group highlighted.
- Only values above 0,00 € appear, in the pies and in the legends.
- The numbers equal the `Tabela` tab. No new calculation rules.

## Non-goals

- A slice for money without a category. A one-line note under the pies shows the amount.
- An `Ano inteiro` choice in the month picker.
- Replacing a pie without a page reload (a later script layer on top of this design).
- Charts on `Resumo anual` or `Geral`. Investment-type movements.

## Anti-goals

- A chart that disagrees with the table for the same month, group or category.
- A tab that needs JavaScript, an outside library, an inline script or an inline style.

## Constraints

- CSP `default-src 'self'`. Pages work without JavaScript. GET handlers never write.
- No new dependency. Pies are SVG written by the server.
- UI text is Portuguese (Portugal). Code and docs are English.

## Approaches

- A. Server-drawn SVG, links reload the page. Chosen: works without JavaScript, fits the
  security rules, tests read the real page. The cost is one reload per click.
- B. A plus a script that swaps the category pie in place. More code and a second path to test.
  Deferred.
- Ruled out: a chart library (needs outside code or a build step) and pies drawn by a script
  from embedded data (blank without JavaScript).

## Behavior

Address: `/ano/<year>/categorias?vista=grafico&mes=6&tipo=despesas&grupo=<group id>`.
Missing or invalid `vista`, `mes`, `tipo` or `grupo` fall back to the defaults, as the movements
filters do.

- `vista`: `tabela` (default) or `grafico`. The main navigation keeps `Categorias` current.
  The two tabs are links with `aria-current="page"` on the active one. `Gerir categorias` stays.
- `tipo`: `despesas` shows the groups whose net amount for the month is negative. `rendimentos`
  shows the groups whose net amount is positive. The section a group is stored in does not
  matter, so a group of income categories with a net spending still shows under `Despesas`.
- `mes`: 1 to 12. Default is the latest month of the year with a nonzero value of the chosen
  `tipo`, else January. The picker is a GET form that submits on change, with a `noscript` button.
- A value counts when its net amount has the sign of the `tipo`: negative for `despesas`,
  positive for `rendimentos`. The pie shows its absolute value. Zero values are left out. A
  group with the opposite sign shows in the other `tipo`, so no group is named as left out.
  Inside a group, categories with the opposite sign are left out and named in one note under the
  category pie, for example a reimbursement larger than the spending.
- Group slice = the group's net amount for the month, the same number as the `(líquido)` row.
  Category slice = the category's net amount for the month. A category pie can therefore sum to
  more than its group slice when an opposite-sign category was left out. The note explains it.
- Slices are ordered by amount, largest first. Colors come from a fixed palette of CSS classes,
  cycled when there are more slices than colors.
- Each pie has a heading with its total, such as `Despesas de junho: 1.234,56 €`. The legend
  lists name, amount and percentage with one decimal (`49,6 %`). Slice and legend row are the
  same link. The chosen group row and slice are highlighted, and a `Fechar` link clears `grupo`.
- A single slice is drawn as a full circle.
- Empty month: a sentence such as `Sem despesas categorizadas em junho.` instead of a pie.
- Note under the pies: `Sem categoria (fora do gráfico): 212,00 €`, from the report's
  uncategorized rows for the month and `tipo`. Shown only when nonzero.
- Accessibility: `<svg role="img">` with a `<title>`. The legend carries the same data as text.
  Color is never the only signal.

## Code shape (the builder may adjust)

- `despesas/domain/pies.py`: pure function building slices from a `CategoryReport`, a month and
  a section. Frozen dataclasses for a slice (label, cents, share) and for the pie (slices, total,
  left-out items). Angle and arc geometry lives here or in a small web helper, not in the template.
- `despesas/web/reports.py`: parse the query, call the pure function, render.
- `despesas/web/templates/reports/categories.html` keeps `Tabela`. The chart goes in a new
  `categories_chart.html` or a shared macro, with `_pie.html` for one pie.
- `despesas/web/static/app.css`: palette classes, layout (two pies side by side, stacked on narrow
  screens), highlight state.

## Tests

- Pure function: zeros dropped, sign filter per `tipo` that ignores the stored section, ordering, shares, left-out list, empty month.
- Web: `Tabela` stays the default and unchanged. `Gráfico` renders slices as links. Zero categories
  are absent. The group pie matches the table's `(líquido)` row for the month. Chosen group
  highlights and shows its category pie. Switch to `Rendimentos`. Invalid parameters fall back.
  Default month. Empty month. No `<script>` body, inline `style=` or `on*=` in the page.
- Add `/ano/2026/categorias?vista=grafico` to `EMPTY_DB_PAGES` in `tests/test_empty_database.py`.

## Documents to update

Main spec `Categorias` section, `docs/acceptance-matrix.md` (new criterion with its tests),
`CHANGELOG.md` under `Unreleased`.
