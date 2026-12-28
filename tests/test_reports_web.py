from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser

from despesas.domain.movement_types import Account, MovementType
from despesas.storage.adjustments import NewAdjustment
from tests.factories import draft

MONTHS = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]
COLUMN_HEADER = re.compile(r'<th scope="col"[^>]*>([^<]*)</th>')
BANK_FLOW_CAPTION = "Fluxo no banco: negativo quando o dinheiro vai para produtos"
PRODUCT_CHANGE_CAPTION = "Variação dos produtos: positivo quando se investe"


class _Rows(HTMLParser):
    """Collects every table row: its tbody id, its row header and its other cell texts."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict] = []
        self._block: str | None = None
        self._row: dict | None = None
        self._cell: list[str] | None = None
        self._row_header = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "tbody":
            self._block = values.get("id")
        elif tag == "tr":
            self._row = {"block": self._block, "header": None, "cells": []}
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
            self._row_header = tag == "th" and values.get("scope") == "row"

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            text = " ".join("".join(self._cell).split())
            if self._row_header and self._row["header"] is None:
                self._row["header"] = text
            else:
                self._row["cells"].append(text)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None
        elif tag == "tbody":
            self._block = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def _rows(html: str) -> list[dict]:
    parser = _Rows()
    parser.feed(html)
    return parser.rows


def row_headers(html: str) -> list[str]:
    return [row["header"] for row in _rows(html) if row["header"] is not None]


def row_cells(html: str, label: str) -> list[str]:
    return next(row["cells"] for row in _rows(html) if row["header"] == label)


def block_totals(html: str) -> dict[str, dict[str, str]]:
    blocks: dict[str, dict[str, str]] = {}
    for row in _rows(html):
        if row["block"] and row["header"] is not None:
            blocks.setdefault(row["block"], {})[row["header"]] = row["cells"][-1]
    return blocks


def _add(services, iso_date: str, cents: int, kind: MovementType, category_id=None) -> int:
    return services.movements.create(
        draft(date=date.fromisoformat(iso_date), cents=cents, type=kind, category_id=category_id)
    )


def _adjust(services, iso_date, account, cents, kind, reason="Teste") -> int:
    return services.adjustments.add(
        NewAdjustment(date.fromisoformat(iso_date), account, cents, kind, reason, "manual")
    )


def _category(services, year: int, name: str) -> int:
    services.categories.ensure_year(year)
    return next(
        c.category_id for c in services.categories.available_for_entry(year) if c.name == name
    )


def test_annual_closing_column_is_december_not_sum(client, services):
    _add(services, "2026-03-10", 10000, MovementType.RBC)
    _add(services, "2026-07-02", -2000, MovementType.DBC)
    html = client.get("/ano/2026/resumo").text

    bank = row_cells(html, "Acumulado · Banco")
    assert bank[1:3] == ["0,00 €", "0,00 €"]
    assert bank[3] == "100,00 €" and bank[7] == "80,00 €"
    assert bank[12] == "80,00 €" and bank[-1] == "80,00 €"
    assert row_cells(html, "Rendimentos · Banco")[-1] == "100,00 €"
    assert row_cells(html, "Despesas · Banco")[-1] == "-20,00 €"
    assert row_cells(html, "Lucro")[-1] == "80,00 €"
    assert row_cells(html, "Património total")[-1] == "80,00 €"


def test_annual_shows_opening_column_and_corrections(client, services):
    _adjust(services, "2025-12-31", Account.BANK, 10000, "opening", "Saldo de abertura")
    _adjust(services, "2026-05-10", Account.DP, -2500, "correction", "Juros capitalizados")
    _adjust(services, "2026-12-31", Account.CR, 500, "opening", "Abertura de 2027")
    html = client.get("/ano/2026/resumo").text

    assert row_cells(html, "Acumulado · Banco")[0] == "100,00 €"
    assert row_cells(html, "Acumulado · Total")[0] == "100,00 €"
    assert row_cells(html, "Património total")[0] == "100,00 €"
    assert row_cells(html, "Rendimentos · Banco")[0] == ""
    assert row_cells(html, "Investido")[0] == ""
    deposits = row_cells(html, "Depósitos a prazo")
    assert deposits[0] == "0,00 €"
    assert deposits[5] == "-25,00 €" and deposits[-1] == "-25,00 €"
    assert row_cells(html, "Investimentos")[-1] == "-25,00 €"

    assert "Saldos iniciais e correções" in html
    assert "<details" in html and "<details open" not in html
    assert html.index("<details") < html.index("Saldos iniciais e correções")
    listed = [row["cells"] for row in _rows(html) if row["header"] is None]
    opening = ["31/12/2025", "Banco", "100,00 €", "Saldo inicial", "Saldo de abertura"]
    correction = [
        "10/05/2026", "Depósitos a prazo", "-25,00 €", "Correção", "Juros capitalizados"
    ]
    assert opening in listed and correction in listed
    assert ["31/12/2026", "Cr/Car", "5,00 €", "Saldo inicial", "Abertura de 2027"] in listed
    assert "Sem saldos iniciais nem correções neste ano" not in html


def test_annual_without_adjustments_says_so(client):
    assert "Sem saldos iniciais nem correções neste ano" in client.get("/ano/2026/resumo").text


def test_annual_page_has_twelve_months_and_total_header(client):
    html = client.get("/ano/2026/resumo").text
    assert COLUMN_HEADER.findall(html)[:15] == ["Indicador", "Abertura", *MONTHS, "Total / Fecho"]
    assert row_headers(html) == [
        "Rendimentos · Banco", "Rendimentos · Cr/Car", "Rendimentos · Total",
        "Despesas · Banco", "Despesas · Cr/Car", "Despesas · Total",
        "Investido", "Lucro",
        "Acumulado · Banco", "Acumulado · Cr/Car", "Acumulado · Total",
        "Fundo de emergência", "Depósitos a prazo", "Certificados", "Plano de investimento",
        "Investimentos", "Património total",
    ]
    assert all(len(row_cells(html, label)) == 14 for label in row_headers(html))


def test_geral_has_exactly_eight_indicator_rows(client, services):
    _add(services, "2025-04-01", -1000, MovementType.DBC)
    html = client.get("/geral").text
    labels = row_headers(html)
    assert labels == [
        "Rendimentos", "Despesas", "Investido", "Lucro",
        "Fundo de emergência", "Depósitos a prazo", "Certificados", "Plano de investimento",
    ]
    assert COLUMN_HEADER.findall(html) == ["Indicador", "2026", "2025"]
    assert row_cells(html, "Despesas") == ["0,00 €", "-10,00 €"]


def test_geral_without_movements_shows_empty_state(client):
    html = client.get("/geral").text
    assert "Ainda não há movimentos" in html
    assert row_headers(html) == []


def test_investido_signs_and_captions(client, services):
    _add(services, "2026-02-01", -30000, MovementType.FE)
    annual, geral = client.get("/ano/2026/resumo").text, client.get("/geral").text
    assert row_cells(annual, "Investido")[-1] == "-300,00 €"
    assert row_cells(geral, "Investido")[0] == "300,00 €"
    assert f'<p class="caption">{BANK_FLOW_CAPTION}</p>' in annual
    assert f'<p class="caption">{PRODUCT_CHANGE_CAPTION}</p>' in geral
    assert row_cells(annual, "Fundo de emergência")[-1] == "300,00 €"
    assert row_cells(geral, "Fundo de emergência")[0] == "300,00 €"


def test_negative_values_keep_sign_and_get_a_class(client, services):
    _add(services, "2026-02-01", -30000, MovementType.FE)
    html = client.get("/ano/2026/resumo").text
    assert '<td class="money negative">-300,00 €</td>' in html
    assert '<td class="money">300,00 €</td>' in html
    assert "+300,00 €" not in html


def test_category_page_shows_net_row(client, services):
    rent = _category(services, 2026, "Renda / Prestação")
    _add(services, "2026-03-05", -10000, MovementType.DBC, rent)
    _add(services, "2026-03-20", 2000, MovementType.RBC, rent)
    html = client.get("/ano/2026/categorias").text

    assert row_cells(html, "Renda / Prestação")[2] == "-80,00 €"
    assert row_cells(html, "Renda / Prestação")[-1] == "-80,00 €"
    assert row_cells(html, "Casa (líquido)")[-1] == "-80,00 €"
    assert COLUMN_HEADER.findall(html)[:14] == ["Categoria", *MONTHS, "Total"]


def test_category_page_shows_two_total_blocks(client, services):
    rent = _category(services, 2026, "Renda / Prestação")
    salary = _category(services, 2026, "Salários")
    _add(services, "2026-01-05", -10000, MovementType.DBC, rent)
    _add(services, "2026-01-06", 2000, MovementType.RBC, rent)
    _add(services, "2026-01-25", 30000, MovementType.RBC, salary)
    _add(services, "2026-02-01", -500, MovementType.DBC)
    _add(services, "2026-02-02", 900, MovementType.RBC)
    html = client.get("/ano/2026/categorias").text

    t = block_totals(html)
    assert t["total-categorizado"] == {
        "Despesas": "-80,00 €", "Rendimentos": "300,00 €", "Lucro": "220,00 €"
    }
    assert t["sem-categoria"] == {"Despesas": "-5,00 €", "Rendimentos": "9,00 €"}
    assert "financeiro" not in html
    blocks = ("total-categorizado", "sem-categoria")
    order = [html.index(f'id="{block}"') for block in blocks]
    assert order == sorted(order)
    assert html.index("Receitas (líquido)") > html.index("Lazer (líquido)")
    assert html.index("Receitas (líquido)") < order[0]
    assert '<p class="caption">' in html[html.index('id="sem-categoria"') :]
    assert "reembolsos" in html


def test_category_page_puts_the_totals_in_their_own_table(client, services):
    rent = _category(services, 2026, "Renda / Prestação")
    _add(services, "2026-01-05", -10000, MovementType.DBC, rent)
    html = client.get("/ano/2026/categorias").text

    categories_end = html.index("</table>")
    totals = html[categories_end:]
    assert html.count("<table") == 2
    assert "Casa (líquido)" in html[:categories_end]
    for block in ("total-categorizado", "sem-categoria"):
        assert f'id="{block}"' not in html[:categories_end]
        assert f'id="{block}"' in totals
    assert COLUMN_HEADER.findall(totals)[:14] == ["Resumo", *MONTHS, "Total"]


def test_category_page_shows_uncategorized_and_empty_categories(client, services):
    _add(services, "2026-03-15", -1234, MovementType.DCR)
    html = client.get("/ano/2026/categorias").text

    assert html.count('id="sem-categoria"') == 1
    assert row_cells(html, "Despesas")[2] == "0,00 €"
    uncategorized = [r for r in _rows(html) if r["block"] == "sem-categoria" and r["header"]]
    assert [r["header"] for r in uncategorized] == ["Despesas", "Rendimentos"]
    assert uncategorized[0]["cells"][2] == "-12,34 €"
    assert row_cells(html, "Internet") == ["0,00 €"] * 13
    assert "Internet" in row_headers(html) and "Outras receitas" in row_headers(html)


def test_category_page_lists_categorized_investments_outside_totals(client, services):
    trips = _category(services, 2026, "Viagens")
    _add(services, "2026-04-01", -5000, MovementType.FE, trips)
    html = client.get("/ano/2026/categorias").text

    t = block_totals(html)
    assert t["investimentos"] == {"Viagens": "-50,00 €"}
    assert t["total-categorizado"]["Despesas"] == "0,00 €"
    blocks = ("sem-categoria", "investimentos")
    order = [html.index(f'id="{block}"') for block in blocks]
    assert order == sorted(order)
    assert "Investimentos categorizados" in html
    assert "fora dos totais" in html


def test_category_page_links_to_category_management(client):
    html = client.get("/ano/2026/categorias").text
    assert '<a class="button" href="/ano/2026/categorias/gerir">Gerir categorias</a>' in html


def test_tables_are_keyboard_scrollable_and_tab_is_current(client, services):
    _add(services, "2026-01-01", -100, MovementType.DBC)
    region = re.compile(r'<div role="region" aria-label="[^"]+" tabindex="0" class="scroll">')
    for url, tab in (("/ano/2026/resumo", "resumo"), ("/ano/2026/categorias", "categorias")):
        html = client.get(url).text
        assert region.search(html)
        assert f'<a href="/ano/2026/{tab}" aria-current="page">' in html
        assert '<th scope="col">Jan</th>' in html
    html = client.get("/geral").text
    assert region.search(html)
    assert 'aria-label="Áreas da aplicação"' not in html


def test_year_selector_restores_previous_tab(client):
    client.get("/ano/2025/movimentos")
    client.get("/geral")
    assert client.get("/ano/2025").headers["Location"].endswith("/ano/2025/movimentos")
    client.get("/ano/2025/categorias")
    assert client.get("/ano/2025").headers["Location"].endswith("/ano/2025/categorias")
    client.get("/ano/2025/resumo")
    assert client.get("/ano/2025").headers["Location"].endswith("/ano/2025/resumo")


def test_resumo_and_geral_do_not_write(client, services, today):
    assert client.get("/ano/2030/resumo").status_code == 200
    assert client.get("/geral").status_code == 200
    assert services.years.selectable(today) == [2026]
    assert services.categories.source_year(2030) is None


def _seed_chart_month(services):
    rent = _category(services, 2026, "Renda / Prestação")
    power = _category(services, 2026, "Eletricidade")
    dining = _category(services, 2026, "Comer fora")
    salary = _category(services, 2026, "Salários")
    _add(services, "2026-06-05", -30000, MovementType.DBC, rent)
    _add(services, "2026-06-10", -5000, MovementType.DBC, power)
    _add(services, "2026-06-12", -10000, MovementType.DCR, dining)
    _add(services, "2026-06-25", 200000, MovementType.RBC, salary)
    _add(services, "2026-06-20", -21200, MovementType.DBC)


def _legend(html: str, figure_id: str) -> list[tuple[str, str, str]]:
    start = html.index(f'id="{figure_id}"')
    block = html[start : html.index("</figure>", start)]
    return re.findall(
        r'<span class="name">([^<]*)</span>\s*<span class="amount">([^<]*)</span>'
        r'\s*<span class="share">([^<]*)</span>',
        block,
    )


def test_category_view_defaults_to_the_table_with_tabs(client):
    html = client.get("/ano/2026/categorias").text
    assert '<a href="/ano/2026/categorias" aria-current="page">Tabela</a>' in html
    assert '<a href="/ano/2026/categorias?vista=grafico">Gráfico</a>' in html
    assert 'id="total-categorizado"' in html and 'id="pie-grupos"' not in html


def test_chart_tab_shows_group_pie_without_zero_groups(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=6").text
    assert _legend(html, "pie-grupos") == [
        ("Casa", "350,00 €", "77,8 %"),
        ("Lazer", "100,00 €", "22,2 %"),
    ]
    assert "Despesas de junho: 450,00 €" in html and "Saúde" not in html
    assert 'id="total-categorizado"' not in html
    assert '<option value="6" selected>Junho</option>' in html
    assert '<a href="/ano/2026/categorias?vista=grafico" aria-current="page">Gráfico</a>' in html


def test_chart_splits_groups_by_sign_whatever_their_section(client, services):
    _seed_chart_month(services)
    salary = _category(services, 2026, "Salários")  # in an income group
    dining = _category(services, 2026, "Comer fora")  # in an expenses group
    _add(services, "2026-10-05", -7046, MovementType.DBC, salary)
    _add(services, "2026-10-06", 217600, MovementType.RBC, dining)
    spending = client.get("/ano/2026/categorias?vista=grafico&mes=10").text
    income = client.get("/ano/2026/categorias?vista=grafico&mes=10&tipo=rendimentos").text
    assert [row[:2] for row in _legend(spending, "pie-grupos")] == [("Receitas", "70,46 €")]
    assert [row[:2] for row in _legend(income, "pie-grupos")] == [("Lazer", "2.176,00 €")]
    assert "com sinal contrário" not in spending


def test_chart_matches_the_table(client, services):
    _seed_chart_month(services)
    table = client.get("/ano/2026/categorias").text
    chart = client.get("/ano/2026/categorias?vista=grafico&mes=6").text
    assert row_cells(table, "Casa (líquido)")[5] == "-350,00 €"
    assert _legend(chart, "pie-grupos")[0][:2] == ("Casa", "350,00 €")


def test_chart_default_month_is_the_latest_with_values(client, services):
    rent = _category(services, 2026, "Renda / Prestação")
    _add(services, "2026-03-05", -1000, MovementType.DBC, rent)
    _add(services, "2026-05-05", -2000, MovementType.DBC, rent)
    assert "Despesas de maio:" in client.get("/ano/2026/categorias?vista=grafico").text


def test_chart_switch_shows_income(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=6&tipo=rendimentos").text
    assert _legend(html, "pie-grupos") == [("Receitas", "2.000,00 €", "100,0 %")]
    assert "Rendimentos de junho: 2.000,00 €" in html and "Casa" not in html
    assert "Sem categoria (fora do gráfico)" not in html


def test_chart_invalid_parameters_fall_back(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=13&tipo=xx&grupo=abc").text
    assert "Despesas de junho: 450,00 €" in html
    assert 'id="total-categorizado"' in client.get("/ano/2026/categorias?vista=nope").text


def test_chart_notes_uncategorized_money_outside_the_pie(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=6").text
    assert "Sem categoria (fora do gráfico): 212,00 €" in html


def test_chart_empty_month_shows_sentence(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=2").text
    assert "Sem despesas categorizadas em fevereiro." in html and "<svg" not in html


def test_chart_get_does_not_write(client, services):
    html = client.get("/ano/2030/categorias?vista=grafico").text
    assert 'aria-current="page">Gráfico</a>' in html
    assert services.categories.source_year(2030) is None


class _InlineCode(HTMLParser):
    """Finds what the CSP forbids: style and event attributes, and script bodies."""

    def __init__(self) -> None:
        super().__init__()
        self.violations: list[str] = []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        self.violations += [
            f"<{tag} {name}>" for name, _ in attrs if name == "style" or name.startswith("on")
        ]
        self._in_script = tag == "script"

    def handle_endtag(self, tag):
        self._in_script = self._in_script and tag != "script"

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.violations.append("<script> body")


def test_chart_page_obeys_the_content_security_policy(client, services):
    _seed_chart_month(services)
    html = client.get("/ano/2026/categorias?vista=grafico&mes=6").text
    assert 'id="pie-grupos"' in html
    inline = _InlineCode()
    inline.feed(html)
    assert inline.violations == []


def _group_id(services, label: str) -> int:
    return next(g.group_id for g in services.reports.categories(2026).groups if g.label == label)


def test_chart_group_click_opens_category_pie_beside_group_pie(client, services):
    _seed_chart_month(services)
    casa = _group_id(services, "Casa")
    html = client.get(f"/ano/2026/categorias?vista=grafico&mes=6&grupo={casa}").text
    assert html.index('id="pie-grupos"') < html.index('id="pie-categorias"')
    assert _legend(html, "pie-categorias") == [
        ("Renda / Prestação", "300,00 €", "85,7 %"),
        ("Eletricidade", "50,00 €", "14,3 %"),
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
    for name in ("Saúde", "Receitas"):  # no value this month, and the other section
        grupo = _group_id(services, name)
        html = client.get(f"/ano/2026/categorias?vista=grafico&mes=6&grupo={grupo}").text
        assert 'id="pie-categorias"' not in html and "chosen" not in html


def test_chart_ignores_numbers_too_long_to_convert(client, services):
    _seed_chart_month(services)
    response = client.get(f"/ano/2026/categorias?vista=grafico&mes={'9' * 5000}&grupo={'9' * 5000}")
    assert response.status_code == 200
    assert "Despesas de junho: 450,00 €" in response.text


def test_chart_month_form_keeps_the_chosen_group(client, services):
    _seed_chart_month(services)
    casa = _group_id(services, "Casa")
    html = client.get(f"/ano/2026/categorias?vista=grafico&mes=6&grupo={casa}").text
    assert f'<input type="hidden" name="grupo" value="{casa}">' in html
    assert 'tipo=rendimentos">Rendimentos</a>' in html
