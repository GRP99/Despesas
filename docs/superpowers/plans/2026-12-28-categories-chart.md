# Categorias Chart Tab Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `Gráfico` tab to `Categorias` with a month picker, a `Despesas`/`Rendimentos` switch, a pie by group and, after a click on a group, a second pie of its categories beside the first.

**Architecture:** A pure function in `domain` turns a `CategoryReport` into slices. A small web helper turns slices into SVG wedge paths. The existing `categories` route reads `vista`, `mes`, `tipo` and `grupo` from the query and renders server-side SVG with plain links. No script, no library.

**Tech Stack:** Python 3.12+, Flask 3 + Jinja, pytest, ruff. Inline SVG styled by CSS classes.

**Spec:** `docs/superpowers/specs/2026-12-28-categories-chart-design.md` (extends `2026-12-12-expenses-app-design.md`).

## Global Constraints

- CSP `default-src 'self'`: no inline `style=`, `<script>` bodies or `on*=` attributes. Pages work without JavaScript. No new dependency.
- GET handlers never write the database. Unconfigured years render through the existing `reports.categories(year)` (inherited layout).
- Amounts are signed integer cents. The pies show absolute values. Format money with the `eur` filter.
- UI text is Portuguese (Portugal). Identifiers, comments and docs are English.
- Every module starts with `from __future__ import annotations`. Line length 100.
- Tests use synthetic data only. Never open `Despesas.xlsm`, `to validate/` or a populated database.
- Run tests: `.venv/bin/python -m pytest <path> -q`. Lint: `.venv/bin/ruff check despesas tests`.
- Commit steps: ask the user to confirm first. Subject only (no ticket), imperative, under 50 characters, no trailing period, trailer `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`. Stage by explicit path with `git add -- <paths> && git commit -m "<subject>" -- <paths>`. Never stage `images/`.

## Review Focus

1. A month with no values: a sentence, no empty or broken SVG. `test_chart_empty_month_shows_sentence` (Task 3).
2. One surviving slice: a full circle, not a zero-length arc. `test_wedges_single_slice_is_a_full_circle` (Task 2).
3. Stale or garbage `grupo`, `mes`, `tipo`, `vista` (bookmark, other section, group with no value this month): fall back, never a 500. `test_chart_invalid_parameters_fall_back` (Task 3), `test_chart_ignores_a_group_without_a_slice` (Task 4).
4. A group or category whose net has the opposite sign (refund larger than spending): left out and named, so the category pie can sum to more than its group slice. `test_category_pie_leaves_out_opposite_sign_categories` (Task 1), `test_chart_names_left_out_items` (Task 4).
5. The chart page writes nothing and breaks no CSP rule. `test_chart_get_does_not_write`, `test_chart_page_obeys_the_content_security_policy` (Task 3).

## File Structure

- Create `despesas/domain/pies.py`: pure slice building. Test `tests/test_pies.py`.
- Create `despesas/web/charts.py`: SVG wedge geometry, no Flask. Test `tests/test_charts.py`.
- Modify `despesas/web/reports.py`: query parsing, `chart_url`, `pct` filter, route.
- Modify `despesas/web/templates/reports/categories.html`: sub-tabs, table or chart.
- Create `despesas/web/templates/reports/_chart.html` (controls and pies) and `despesas/web/templates/_pie.html` (one pie macro).
- Modify `despesas/web/static/app.css`: palette, layout, highlight.
- Modify `tests/test_reports_web.py` (web tests), `tests/test_empty_database.py`.
- Modify docs: main spec, `docs/acceptance-matrix.md`, `CHANGELOG.md`.

---

### Task 0: Commit the pending work

The working tree holds the six UI fixes and the approved design doc. The chart work edits the same files, so commit them first.

- [ ] **Step 1: Confirm with the user, then commit the UI fixes**

```bash
git add -- CHANGELOG.md despesas/storage/movements.py despesas/web/static/app.css \
  despesas/web/templates/base.html despesas/web/templates/movements/list.html \
  despesas/web/templates/reports/annual.html despesas/web/templates/reports/categories.html \
  docs/acceptance-matrix.md docs/superpowers/specs/2026-12-12-expenses-app-design.md \
  tests/test_movements.py tests/test_movements_web.py tests/test_reports_web.py \
  tests/test_web_foundation.py
git commit -m "Refine header, movements and Categorias pages" -- <same paths>
```

- [ ] **Step 2: Commit the design and this plan**

```bash
git add -- docs/superpowers/specs/2026-12-28-categories-chart-design.md \
  docs/superpowers/plans/2026-12-28-categories-chart.md
git commit -m "Add Categorias chart design and plan" -- <same paths>
```

- [ ] **Step 3: Verify**

Run: `git --no-pager status --short`
Expected: only the staged `images/*.png` remain.

---

### Task 1: Pie data (pure)

**Files:**
- Create: `despesas/domain/pies.py`
- Test: `tests/test_pies.py`

**Interfaces:**
- Consumes: `CategoryReport`, `GroupBlock`, `CategoryRow` from `despesas.domain.reports`; `Section` from `despesas.domain.layout`.
- Produces (all in `despesas/domain/pies.py`):
  - `@dataclass(frozen=True) Slice(key: int, label: str, cents: int, permille: int)`. `key` is the group or category id. `cents` is positive.
  - `@dataclass(frozen=True) LeftOut(label: str, cents: int)`. `cents` is the signed net value.
  - `@dataclass(frozen=True) Pie(slices: tuple[Slice, ...], total: int, left_out: tuple[LeftOut, ...], uncategorized: int = 0)`.
  - `group_pie(report: CategoryReport, section: Section, month: int) -> Pie`
  - `category_pie(group: GroupBlock, month: int) -> Pie`
  - `default_month(report: CategoryReport, section: Section) -> int`
  - `format_permille(permille: int) -> str`

Rules: `month` is 1 to 12. For `"expenses"` a value counts when it is negative, for `"income"` when positive. Slice `cents` is the absolute value. Zero values vanish. Opposite-sign nonzero values go to `left_out` with their signed value, in layout order. Slices sort by `cents` descending, ties keep layout order. `permille` is `(cents * 2000 + total) // (2 * total)`. `uncategorized` (group pie only) is the report's `uncategorized_expenses` or `uncategorized_income` value for the month, negated for expenses so spending reads positive. `category_pie` uses `group.section`. `default_month` returns the latest month whose `group_pie` has a slice, else 1. `format_permille(496)` returns `"49,6 %"` with a plain space.

- [ ] **Step 1: Write the failing tests**

`tests/test_pies.py` builds its own layout with `build_category_report`: groups `Casa` (id 10, expenses; `Renda` 1, `Luz` 2, `Água` 3), `Lazer` (11, expenses; `Cinema` 4), `Saúde` (12, expenses; `Consultas` 7), `Receitas` (20, income; `Salário` 5). Entries use `LedgerEntry(date, MovementType, cents, category_id)`. Tests (June is month 6):

```python
def test_group_pie_drops_zero_groups_and_orders_largest_first():
    # Lazer -10000, Casa Renda -30000 and Luz -5000, Saúde nothing
    pie = group_pie(report, "expenses", 6)
    assert [s.label for s in pie.slices] == ["Casa", "Lazer"]
    assert [s.cents for s in pie.slices] == [35000, 10000]
    assert [s.permille for s in pie.slices] == [778, 222]
    assert pie.total == 45000 and pie.left_out == ()

def test_sections_use_their_own_sign():
    # Receitas +200000 in June
    assert [s.label for s in group_pie(report, "income", 6).slices] == ["Receitas"]
    assert "Receitas" not in [s.label for s in group_pie(report, "expenses", 6).slices]

def test_group_with_opposite_sign_net_is_left_out():
    # Lazer Cinema +2000 (refund only)
    pie = group_pie(report, "expenses", 6)
    assert pie.left_out == (LeftOut("Lazer", 2000),)
    assert "Lazer" not in [s.label for s in pie.slices]

def test_category_pie_leaves_out_opposite_sign_categories():
    # Renda -10000, Luz -1000 then +4000, Água -500
    pie = category_pie(casa_block, 6)
    assert [(s.label, s.cents) for s in pie.slices] == [("Renda", 10000), ("Água", 500)]
    assert pie.total == 10500 and pie.left_out == (LeftOut("Luz", 3000),)

def test_uncategorized_amount_follows_the_section():
    # uncategorized dbc -21200 and rbc +900 in June
    assert group_pie(report, "expenses", 6).uncategorized == 21200
    assert group_pie(report, "income", 6).uncategorized == 900
    assert group_pie(report, "expenses", 7).uncategorized == 0

def test_month_without_values_gives_an_empty_pie():
    pie = group_pie(report, "expenses", 2)
    assert pie.slices == () and pie.total == 0

def test_default_month_is_the_latest_with_a_slice():
    # expenses in March and May, income in February only
    assert default_month(report, "expenses") == 5
    assert default_month(report, "income") == 2
    assert default_month(empty_report, "expenses") == 1

def test_format_permille_uses_comma_and_one_decimal():
    assert [format_permille(v) for v in (496, 1000, 5)] == ["49,6 %", "100,0 %", "0,5 %"]
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/python -m pytest tests/test_pies.py -q`
Expected: FAIL, `ModuleNotFoundError: despesas.domain.pies`.

- [ ] **Step 3: Implement `despesas/domain/pies.py`** with the signatures above. One private helper turns `(label, key, signed cents)` triples into a `Pie`, shared by both builders.

- [ ] **Step 4: Run to verify pass**

Run: `.venv/bin/python -m pytest tests/test_pies.py -q && .venv/bin/ruff check despesas tests`
Expected: all pass, ruff clean.

- [ ] **Step 5: Commit** `Add pie data for category groups` with `despesas/domain/pies.py tests/test_pies.py`.

---

### Task 2: SVG wedge geometry

**Files:**
- Create: `despesas/web/charts.py`
- Test: `tests/test_charts.py`

**Interfaces:**
- Consumes: `Pie`, `Slice` from Task 1.
- Produces in `despesas/web/charts.py`:
  - `VIEW_BOX = "-100 -100 200 200"`, `RADIUS = 100`, `PALETTE_SIZE = 8`.
  - `@dataclass(frozen=True) Wedge(slice: Slice, path: str, css_class: str)`.
  - `wedges(pie: Pie) -> tuple[Wedge, ...]`, one per slice, in order.

Rules: center is `(0, 0)`. Slices run clockwise from 12 o'clock, with angles from cumulative `cents / total` (not from `permille`). Path is `M 0.00 0.00 L x0 y0 A 100 100 0 <large> 1 x1 y1 Z`, with coordinates rounded to 2 decimals and `-0.00` never emitted. `large` is 1 only when the slice is over half. A single slice is a full circle: `M 0.00 -100.00 A 100 100 0 1 1 0.00 100.00 A 100 100 0 1 1 0.00 -100.00 Z`. `css_class` is `slice-<index % PALETTE_SIZE>`.

- [ ] **Step 1: Write the failing tests**

```python
def test_two_equal_slices_split_the_circle_in_halves():
    first, second = wedges(pie_of(5000, 5000))
    assert first.path == "M 0.00 0.00 L 0.00 -100.00 A 100 100 0 0 1 0.00 100.00 Z"
    assert second.path == "M 0.00 0.00 L 0.00 100.00 A 100 100 0 0 1 0.00 -100.00 Z"

def test_quarter_slice_ends_at_three_and_six_oclock():
    second = wedges(pie_of(2500, 2500, 5000))[1]
    assert second.path == "M 0.00 0.00 L 100.00 0.00 A 100 100 0 0 1 0.00 100.00 Z"

def test_slice_over_half_uses_the_large_arc():
    assert " A 100 100 0 1 1 " in wedges(pie_of(6000, 4000))[0].path

def test_wedges_single_slice_is_a_full_circle():
    (only,) = wedges(pie_of(9000))
    assert only.path == (
        "M 0.00 -100.00 A 100 100 0 1 1 0.00 100.00 A 100 100 0 1 1 0.00 -100.00 Z"
    )

def test_palette_classes_cycle():
    assert [w.css_class for w in wedges(pie_of(*[100] * 9))][-2:] == ["slice-7", "slice-0"]
```
`pie_of(*cents)` is a local test helper building a `Pie` of `Slice`s.

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/python -m pytest tests/test_charts.py -q`
Expected: FAIL, import error.

- [ ] **Step 3: Implement `wedges`** with `math.sin`/`math.cos`. Add `+ 0.0` after `round` to normalize negative zero.

- [ ] **Step 4: Run to verify pass**

Run: `.venv/bin/python -m pytest tests/test_charts.py -q && .venv/bin/ruff check despesas tests`
Expected: all pass.

- [ ] **Step 5: Commit** `Add SVG wedge geometry for pies` with `despesas/web/charts.py tests/test_charts.py`.

---

### Task 3: `Gráfico` tab with the group pie

**Files:**
- Modify: `despesas/web/reports.py` (route `categories`, about line 128)
- Modify: `despesas/web/templates/reports/categories.html`
- Create: `despesas/web/templates/reports/_chart.html`, `despesas/web/templates/_pie.html`
- Modify: `despesas/web/static/app.css`
- Modify: `tests/test_reports_web.py`, `tests/test_empty_database.py`

**Interfaces:**
- Consumes: `group_pie`, `default_month`, `format_permille`, `Pie` (Task 1); `wedges`, `VIEW_BOX` (Task 2); `MONTHS_PT` from `despesas.web.movements`; `parse_id` from `despesas.web.movement_input`.
- Produces in `despesas/web/reports.py`:
  - `@dataclass(frozen=True) ChartRequest(section: Section, month: int)`. `month` is always resolved to 1 to 12.
  - `parse_chart_request(args: Mapping[str, str], report: CategoryReport) -> ChartRequest`: `tipo` is `despesas` or `rendimentos` (else `despesas`); `mes` is 1 to 12 (else `default_month`).
  - `chart_url(year: int, section: Section, month: int, group_id: int | None = None) -> str`: `/ano/<year>/categorias?vista=grafico&mes=<m>&tipo=<despesas|rendimentos>` plus `&grupo=<id>` when given, in that order.
  - Jinja filter `pct` wrapping `format_permille`.

Page hooks (tests rely on these):
- Sub-tabs: `<nav class="subtabs" aria-label="Vista das categorias">` with `<a href="/ano/Y/categorias" aria-current="page">Tabela</a>` and `<a href="/ano/Y/categorias?vista=grafico">Gráfico</a>`. `aria-current="page"` sits on the active one. `?vista=grafico` shows the chart and not the tables. Any other `vista` shows `Tabela`.
- Controls: a GET form to `/ano/Y/categorias` with hidden `vista=grafico` and `tipo`, `<select name="mes" data-auto-submit>` with `Janeiro` to `Dezembro` (`<option value="6" selected>Junho</option>`), and a `<noscript>` submit button. Two links `Despesas` and `Rendimentos` built with `chart_url` for the current month, `aria-current="page"` on the active one.
- Pie: `<figure class="pie" id="pie-grupos">`, a `<figcaption>` `Despesas de junho: 450,00 €` (or `Rendimentos de junho: …`), `<svg role="img" viewBox="…" aria-labelledby>` with a `<title>`, one `<a href aria-label>` wrapping a `<path class="slice-N" d>` per slice, and `<ul class="legend">` whose `<li>` holds the same link with `<span class="swatch slice-N"></span><span class="name">…</span> <span class="amount">…</span> <span class="share">77,8 %</span>`. A swatch and its wedge share the class so one CSS rule colors both.
- Slice links use `chart_url(..., group_id=slice.key)` (the chosen group is wired in Task 4).
- Empty pie: `<p>Sem despesas categorizadas em junho.</p>` (`Sem rendimentos categorizados em junho.` for income) and no `<svg`.
- Uncategorized note, only when `pie.uncategorized` is nonzero: `<p class="note">Sem categoria (fora do gráfico): 212,00 €</p>`.
- Left-out note (groups), only when `pie.left_out` is non-empty: `<p class="note left-out">Fora do gráfico, com sinal contrário: Lazer (20,00 €).</p>`, items joined by `, `.

- [ ] **Step 1: Write the failing tests** in `tests/test_reports_web.py`. Add a `_seed_chart_month(services)` helper and a `_legend(html, figure_id)` helper (regex over the `<figure id="…">` block returning `(name, amount, share)` tuples). Seed for June 2026: Casa `Renda / Prestação` -30000 and `Eletricidade` -5000 (dbc), Lazer `Comer fora` -10000 (dcr), Receitas `Salários` +200000 (rbc), one uncategorized dbc -21200. Tests:

```python
def test_category_view_defaults_to_the_table_with_tabs(client):
    html = client.get("/ano/2026/categorias").text
    assert '<a href="/ano/2026/categorias" aria-current="page">Tabela</a>' in html
    assert '<a href="/ano/2026/categorias?vista=grafico">Gráfico</a>' in html
    assert 'id="total-financeiro"' in html and 'id="pie-grupos"' not in html

def test_chart_tab_shows_group_pie_without_zero_groups(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=6").text
    assert _legend(html, "pie-grupos") == [
        ("Casa", "350,00 €", "77,8 %"), ("Lazer", "100,00 €", "22,2 %")
    ]
    assert "Despesas de junho: 450,00 €" in html and "Saúde" not in html
    assert 'id="total-financeiro"' not in html
    assert '<option value="6" selected>Junho</option>' in html

def test_chart_matches_the_table(client, services):
    _seed_chart_month(services)
    table = client.get("/ano/2026/categorias").text
    chart = client.get("/ano/2026/categorias?vista=grafico&mes=6").text
    assert row_cells(table, "Casa (líquido)")[5] == "-350,00 €"
    assert _legend(chart, "pie-grupos")[0][:2] == ("Casa", "350,00 €")

def test_chart_default_month_is_the_latest_with_values(client, services):
    # expenses in March and May only
    assert "Despesas de maio:" in client.get("/ano/2026/categorias?vista=grafico").text

def test_chart_switch_shows_income(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=6&tipo=rendimentos").text
    assert _legend(html, "pie-grupos") == [("Receitas", "2.000,00 €", "100,0 %")]
    assert "Rendimentos de junho: 2.000,00 €" in html and "Casa" not in html
    assert 'Sem categoria (fora do gráfico)' not in html

def test_chart_invalid_parameters_fall_back(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=13&tipo=xx&grupo=abc").text
    assert "Despesas de junho: 450,00 €" in html
    assert "id=\"total-financeiro\"" in client.get("/ano/2026/categorias?vista=nope").text

def test_chart_notes_uncategorized_money_outside_the_pie(client, services):
    _seed_chart_month(services)
    assert "Sem categoria (fora do gráfico): 212,00 €" in client.get(
        "/ano/2026/categorias?vista=grafico&mes=6").text

def test_chart_empty_month_shows_sentence(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=2").text
    assert "Sem despesas categorizadas em fevereiro." in html and "<svg" not in html

def test_chart_get_does_not_write(client, services):
    assert client.get("/ano/2030/categorias?vista=grafico").status_code == 200
    assert services.categories.source_year(2030) is None

def test_chart_page_obeys_the_content_security_policy(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=6").text
    assert 'style="' not in html and not re.search(r"\son[a-z]+=", html)
    assert all(not body.strip() for body in re.findall(r"<script[^>]*>(.*?)</script>", html, re.S))
```
Group links in attributes are escaped, so a link reads `…?vista=grafico&amp;mes=6&amp;tipo=despesas&amp;grupo=<id>`. Add `"/ano/2026/categorias?vista=grafico"` to `EMPTY_DB_PAGES` in `tests/test_empty_database.py`.

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/python -m pytest tests/test_reports_web.py tests/test_empty_database.py -q`
Expected: the new tests FAIL (no tabs, no `pie-grupos`). Existing tests pass.

- [ ] **Step 3: Implement the route and templates.** In `categories(year)`: parse `vista`; when it is `grafico`, build `request = parse_chart_request(request.args, report)`, `pie = group_pie(report, request.section, request.month)`, `wedges(pie)`, per-slice URLs, switch URLs and pass them to the template. Keep passing `report`, `sections` and `months` so the table view is unchanged. Wrap the two table panels in `categories.html` in `{% if not chart %}`; include `_chart.html` otherwise. `_pie.html` holds one reusable pie macro. Task 4 reuses it.

- [ ] **Step 4: Style in `app.css`.** Eight `.slice-0` to `.slice-7` rules, each setting `fill` and `background` to one hue (each at least 3:1 against white, first is `var(--accent)`), a white `stroke` on wedges, `.swatch` as a 12px rounded square, `.legend` as a plain list with the amount and share right-aligned, `.subtabs` reusing the header tab look, `.chart-controls` as a wrapping flex row, `.pies` as a flex container. No inline styles.

- [ ] **Step 5: Run to verify pass**

Run: `.venv/bin/python -m pytest -q && .venv/bin/ruff check despesas tests`
Expected: all pass (597 existing plus the new ones), ruff clean.

- [ ] **Step 6: Commit** `Add Gráfico tab to Categorias` with the files above.

---

### Task 4: Category pie beside the group pie, docs and visual check

**Files:**
- Modify: `despesas/web/reports.py`, `despesas/web/templates/reports/_chart.html`, `despesas/web/static/app.css`
- Modify: `tests/test_reports_web.py`
- Modify: `docs/superpowers/specs/2026-12-12-expenses-app-design.md`, `docs/acceptance-matrix.md`, `CHANGELOG.md`

**Interfaces:**
- Consumes: `category_pie` (Task 1), `wedges`, the pie macro and `ChartRequest` (Task 3).
- Produces: `ChartRequest` gains `group_id: int | None`. `parse_chart_request` keeps `grupo` only when it is a positive integer, names a group of the chosen section and that group has a slice in the month (`parse_id(args.get("grupo", ""))`, then check against `group_pie(...).slices` keys). Anything else gives `None`.

Page hooks:
- With a group chosen: the group pie stays, its chosen legend link has `aria-current="true"` and its `<path>` has class `slice-N chosen`. A second `<figure class="pie" id="pie-categorias">` follows it with `<figcaption>` `Casa em junho: 350,00 €` (group label, month, pie total), the same legend structure, no slice links, and a `Fechar` link `<a class="button" href="…">` to `chart_url(year, section, month)` (no `grupo`).
- The category pie reuses the left-out note. It has no uncategorized note.
- Hint under the group pie when no group is chosen: `<p class="note">Clique num grupo para ver as suas categorias.</p>`. This line is the plan's call, outside the spec text.
- Month form keeps `grupo` as a hidden input when a group is chosen. Switch links drop it.
- `.pies` is two columns on wide screens and one column from the existing `max-width: 760px` breakpoint.

- [ ] **Step 1: Write the failing tests**

```python
def test_chart_group_click_opens_category_pie_beside_group_pie(client, services):
    _seed_chart_month(services)
    casa = _group_id(services, "Casa")
    html = client.get(f"/ano/2026/categorias?vista=grafico&mes=6&grupo={casa}").text
    assert html.index('id="pie-grupos"') < html.index('id="pie-categorias"')
    assert _legend(html, "pie-categorias") == [
        ("Renda / Prestação", "300,00 €", "85,7 %"), ("Eletricidade", "50,00 €", "14,3 %")
    ]
    assert "Casa em junho: 350,00 €" in html and "Supermercado" not in html
    assert 'aria-current="true"' in html and "slice-0 chosen" in html
    assert 'tipo=despesas">Fechar</a>' in html
    assert "Clique num grupo" not in html

def test_chart_without_group_shows_hint_and_links(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=6").text
    assert "Clique num grupo" in html and 'id="pie-categorias"' not in html
    assert f"tipo=despesas&amp;grupo={_group_id(services, 'Casa')}" in html

def test_chart_names_left_out_items(client, services):
    _seed_chart_month(services)
    internet = _category(services, 2026, "Internet")
    _add(services, "2026-06-08", -1000, MovementType.DBC, internet)
    _add(services, "2026-06-09", 4000, MovementType.RBC, internet)
    casa = _group_id(services, "Casa")
    html = client.get(f"/ano/2026/categorias?vista=grafico&mes=6&grupo={casa}").text
    assert ("Casa", "320,00 €", "76,2 %") in _legend(html, "pie-grupos")
    assert "Casa em junho: 350,00 €" in html
    assert "Fora do gráfico, com sinal contrário: Internet (30,00 €)." in html

def test_chart_ignores_a_group_without_a_slice(client, services):
    _seed_chart_month(services)
    for name in ("Saúde", "Receitas"):  # no value this month; other section
        grupo = _group_id(services, name)
        html = client.get(f"/ano/2026/categorias?vista=grafico&mes=6&grupo={grupo}").text
        assert 'id="pie-categorias"' not in html and "chosen" not in html
```
`_group_id(services, label)` reads `services.reports.categories(2026).groups`. In `test_chart_names_left_out_items` Casa nets -32000 (Renda -30000, Eletricidade -5000, Internet +3000); the group slice is 320,00 € of 420,00 € (76,2 %) and the category pie sums 350,00 €.

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/python -m pytest tests/test_reports_web.py -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement** `group_id` parsing, the category pie, highlight, `Fechar`, the hint and the hidden `grupo` input. Add the `.pies` two-column layout and the `.chosen` highlight (a thicker ink stroke on the wedge, bold legend row) to `app.css`.

- [ ] **Step 4: Update the docs.**
  - Main spec `Categorias` section: a short `Gráfico` paragraph that points to `2026-12-28-categories-chart-design.md`. New acceptance criterion 18: `Categorias` has a `Gráfico` tab with a month picker, a `Despesas`/`Rendimentos` switch, a group pie and a category pie for the chosen group, showing only nonzero values that match the table.
  - `docs/acceptance-matrix.md`: row 18 listing the new web tests, `tests/test_pies.py` and `tests/test_charts.py`.
  - `CHANGELOG.md`: under `Unreleased`, `### Added`, one line for the `Gráfico` tab.

- [ ] **Step 5: Run the full suite**

Run: `.venv/bin/python -m pytest -q && .venv/bin/ruff check despesas tests`
Expected: all pass, ruff clean.

- [ ] **Step 6: Check the look.** Write `/tmp/seed-chart.py` (with the `create` tool) that builds a temp data dir with synthetic movements for several groups. Start the app with `--data-dir` on a free port. Take a headless Brave or Chrome `--screenshot` of `/ano/2026/categorias?vista=grafico&mes=6&grupo=<id>` at 1280 px and at 600 px. View both images. Confirm the pies sit side by side on wide screens, stack on narrow ones, the chosen group stands out and the legend text is readable. Stop the server and delete `/tmp/seed-chart.py`, the temp data dir and the screenshots.

- [ ] **Step 7: Commit** `Add category pie beside the group pie` with the files above.

---

## Self-Review

- Spec coverage: tabs and default (Task 3), month picker and default month (Tasks 1, 3), switch (Task 3), group pie with nonzero values (Tasks 1, 3), category pie beside it with highlight and `Fechar` (Task 4), left-out and uncategorized notes (Tasks 3, 4), empty month (Task 3), parameter fallbacks (Tasks 3, 4), CSP and no-write (Task 3), `EMPTY_DB_PAGES` (Task 3), docs (Task 4). The hint line is the only addition beyond the spec.
- Names match across tasks: `Pie`, `Slice`, `LeftOut`, `group_pie`, `category_pie`, `default_month`, `format_permille`, `Wedge`, `wedges`, `ChartRequest`, `parse_chart_request`, `chart_url`, `pie-grupos`, `pie-categorias`.
