from __future__ import annotations

import re
from datetime import date

import pytest

from despesas.domain.movement_types import MovementType
from despesas.storage.movements import MovementFilter, SortKey, SortSpec
from despesas.web import movements as movements_web
from despesas.web.movement_input import parse_movement_input
from despesas.web.movements import parse_list_query
from tests.factories import draft, insert_movement

ROW_ID = re.compile(r'<tr data-id="(\d+)"')


def form(**overrides) -> dict[str, str]:
    values = {
        "date": "15/06/2026",
        "description": "Compra de teste",
        "amount": "-1,00",
        "type": "dbc",
        "category": "",
    }
    values.update(overrides)
    return values


def ok(category_id, when) -> bool:
    return True


def category_id(services, year: int, name: str) -> int:
    return next(c.category_id for c in services.categories.available_for_entry(year) if c.name == name)


def row_ids(html: str) -> list[int]:
    return [int(value) for value in ROW_ID.findall(html)]


@pytest.fixture
def seeded(services):
    services.categories.ensure_year(2025)
    services.categories.ensure_year(2026)
    market = category_id(services, 2026, "Supermercado")
    rent = category_id(services, 2026, "Renda / Prestação")
    salary = category_id(services, 2026, "Salários")
    create = services.movements.create
    ids = {
        "market": create(draft(date=date(2026, 1, 10), description="Supermercado Água",
                               cents=-15000, category_id=market)),
        "rent": create(draft(date=date(2026, 2, 5), description="Renda casa", cents=-60000,
                             category_id=rent)),
        "salary": create(draft(date=date(2026, 3, 1), description="Salário", cents=50000,
                               type=MovementType.RBC, category_id=salary)),
        "coffee": create(draft(date=date(2026, 3, 15), description="Café", cents=-5000,
                               type=MovementType.DCR)),
        "fund": create(draft(date=date(2026, 4, 20), description="Reforço fundo", cents=-20000,
                             type=MovementType.FE)),
        "old_market": create(draft(date=date(2025, 12, 1), description="supermercado agua",
                                   cents=-10000, category_id=market)),
    }
    return {"market_category": market, **ids}


# parse_movement_input


@pytest.mark.parametrize(
    "text,cents", [("1.234,56", 123456), ("12,5", 1250), ("-0,99", -99), ("12.50 €", 1250)]
)
def test_amount_field_parsing(text, cents):
    draft_, errors = parse_movement_input(form(amount=text), category_ok=ok)
    assert draft_.cents == cents and not errors


@pytest.mark.parametrize("text", ["1.234", "1,2345", "abc", ""])
def test_amount_field_rejects_ambiguous_or_rounded(text):
    draft_, errors = parse_movement_input(form(amount=text), category_ok=ok)
    assert draft_ is None and "amount" in errors


@pytest.mark.parametrize(
    "text,message",
    [
        ("1.234", "Valor ambíguo: use vírgula nos cêntimos (ex.: 1.234,00)"),
        ("1,2345", "Use no máximo 2 casas decimais"),
    ],
)
def test_amount_messages(text, message):
    assert parse_movement_input(form(amount=text), category_ok=ok)[1]["amount"] == message


def test_amount_too_large_is_rejected():
    draft_, errors = parse_movement_input(form(amount="1.000.000.000,00"), category_ok=ok)
    assert draft_ is None and "amount" in errors


def test_valid_input_builds_draft():
    draft_, errors = parse_movement_input(
        form(description="  Mercado  ", type="rbc", category="7", amount="20,00"),
        category_ok=ok,
    )
    assert errors == {}
    assert draft_ == draft(
        description="Mercado", cents=2000, type=MovementType.RBC, category_id=7
    )


@pytest.mark.parametrize("text", ["", "2026-06-15", "31/02/2026", "1/6/2026"])
def test_invalid_date_is_rejected(text):
    draft_, errors = parse_movement_input(form(date=text), category_ok=ok)
    assert draft_ is None and "date" in errors


@pytest.mark.parametrize("text", ["31/12/1989", "01/01/2101"])
def test_date_outside_range_has_range_message(text):
    errors = parse_movement_input(form(date=text), category_ok=ok)[1]
    assert errors["date"] == "Use uma data entre 1990 e 2100"


@pytest.mark.parametrize(
    "field,value", [("description", "   "), ("type", "xyz"), ("type", ""), ("category", "abc")]
)
def test_other_fields_are_validated(field, value):
    draft_, errors = parse_movement_input(form(**{field: value}), category_ok=ok)
    assert draft_ is None and field in errors


def test_unavailable_category_names_the_date_year():
    seen = []

    def category_ok(category_id, when):
        seen.append((category_id, when))
        return False

    draft_, errors = parse_movement_input(
        form(date="03/02/2025", category="4"), category_ok=category_ok
    )
    assert draft_ is None
    assert errors == {"category": "Escolha uma categoria de 2025 ou Sem categoria"}
    assert seen == [(4, date(2025, 2, 3))]


def test_missing_fields_are_errors_not_exceptions():
    draft_, errors = parse_movement_input({}, category_ok=ok)
    assert draft_ is None and {"date", "description", "amount", "type"} <= set(errors)


# parse_list_query


def test_list_query_defaults():
    assert parse_list_query({}, 2026) == (MovementFilter(year=2026), SortSpec(), 1)


def test_list_query_reads_every_filter():
    flt, sort, page = parse_list_query(
        {"mes": "3", "de": "01/03/2026", "ate": "31/03/2026", "q": " agua ", "tipo": "rbc",
         "categoria": "4", "ordem": "valor", "dir": "asc", "pagina": "2"},
        2026,
    )
    assert flt == MovementFilter(
        year=2026, month=3, date_from=date(2026, 3, 1), date_to=date(2026, 3, 31),
        text="agua", type=MovementType.RBC, category_id=4,
    )
    assert (sort, page) == (SortSpec(SortKey.AMOUNT, descending=False), 2)


def test_list_query_all_years_and_uncategorized():
    flt, _, _ = parse_list_query({"todos": "1", "categoria": "sem"}, 2026)
    assert flt == MovementFilter(year=None, uncategorized_only=True)


def test_list_query_invalid_values_map_to_defaults():
    args = {"mes": "13", "de": "x", "ate": "2026-01-01", "q": "  ", "tipo": "zz",
            "categoria": "99999999999999999999", "todos": "sim", "ordem": "zz", "dir": "up",
            "pagina": "abc"}
    assert parse_list_query(args, 2026) == (MovementFilter(year=2026), SortSpec(), 1)


@pytest.mark.parametrize("value", ["0", "-1", "99999999999999999999", "²"])
def test_list_query_bad_page_is_first(value):
    assert parse_list_query({"pagina": value}, 2026)[2] == 1


# list page


def test_list_footer_reports_page_and_count_over_all_matches(client, seeded, monkeypatch):
    monkeypatch.setattr(movements_web, "PAGE_SIZE", 2)
    html = client.get("/ano/2026/movimentos").text
    assert "Página 1 de 3 (2 de 5 movimentos)" in html and html.count("<tr data-id") == 2
    assert "Página 3 de 3 (1 de 5 movimentos)" in client.get("/ano/2026/movimentos?pagina=3").text
    assert "Total filtrado" not in html


def test_list_footer_shows_on_a_single_page_and_after_the_table(client, seeded):
    html = client.get("/ano/2026/movimentos").text
    assert "Página 1 de 1 (5 de 5 movimentos)" in html
    assert html.index("Página 1 de 1") > html.rindex("</table>")
    assert "Página 1 de 1 (1 de 1 movimento)" in client.get("/ano/2026/movimentos?q=Café").text


def test_list_pages_follow_page_number_and_clamp(client, seeded, monkeypatch):
    monkeypatch.setattr(movements_web, "PAGE_SIZE", 2)
    assert row_ids(client.get("/ano/2026/movimentos?pagina=3").text) == [seeded["market"]]
    assert row_ids(client.get("/ano/2026/movimentos?pagina=99").text) == [seeded["market"]]
    assert "Página 2 de 3" in client.get("/ano/2026/movimentos?pagina=2").text


def test_list_shows_row_details(client, seeded):
    html = client.get("/ano/2026/movimentos").text
    assert "10/01/2026" in html and "-150,00 €" in html and "500,00 €" in html
    assert "Despesa bancária" in html and "Fundo de emergência" in html
    assert "Supermercado" in html and "Sem categoria" in html


def test_list_default_order_is_date_descending(client, seeded):
    ids = row_ids(client.get("/ano/2026/movimentos").text)
    assert ids == [seeded[k] for k in ("fund", "coffee", "salary", "rent", "market")]


def test_list_sorts_by_amount(client, seeded):
    ids = row_ids(client.get("/ano/2026/movimentos?ordem=valor&dir=asc").text)
    assert ids == [seeded[k] for k in ("rent", "fund", "market", "coffee", "salary")]


def test_filters_and_all_years_search(client, seeded):
    def ids(query):
        return set(row_ids(client.get(f"/ano/2026/movimentos?{query}").text))

    assert ids("q=agua") == {seeded["market"]}
    assert ids("q=agua&todos=1") == {seeded["market"], seeded["old_market"]}
    assert ids("tipo=rbc") == {seeded["salary"]}
    assert ids("categoria=sem") == {seeded["coffee"], seeded["fund"]}
    category = seeded["market_category"]
    assert ids(f"categoria={category}&todos=1") == {seeded["market"], seeded["old_market"]}
    assert ids("mes=3") == {seeded["salary"], seeded["coffee"]}
    assert ids("de=01/02/2026&ate=01/03/2026") == {seeded["rent"], seeded["salary"]}
    assert len(ids("tipo=zz&mes=13&pagina=abc&ordem=zz")) == 5


def test_rows_link_to_all_years_search(client, seeded):
    html = client.get("/ano/2026/movimentos").text
    assert "/ano/2026/movimentos?todos=1&amp;q=Supermercado+%C3%81gua" in html
    assert f"/ano/2026/movimentos?todos=1&amp;categoria={seeded['market_category']}" in html
    assert "/ano/2026/movimentos?todos=1&amp;categoria=sem" in html


def test_empty_list_explains_filters_and_new_movement(client):
    html = client.get("/ano/2026/movimentos?q=nada").text
    assert "Nenhum movimento corresponde aos filtros" in html and "limpe os filtros" in html
    assert "Novo movimento" in html and "/ano/2026/movimentos/novo" in html


def test_empty_database_list_shows_empty_state(client):
    html = client.get("/ano/2026/movimentos").text
    assert "<tr data-id" not in html and "Página" not in html
    assert "Ainda não há movimentos em 2026." in html and "Todos os anos" in html
    assert "/ano/2026/movimentos/novo" in html


def test_list_remembers_tab(client):
    client.get("/ano/2026/movimentos")
    assert client.get("/ano/2025").headers["Location"].endswith("/ano/2025/movimentos")


# create


def test_new_form_lists_categories_of_the_url_year(client, services):
    services.categories.ensure_year(2026)
    html = client.get("/ano/2026/movimentos/novo").text
    assert 'name="date"' in html and 'name="amount"' in html and 'name="version"' not in html
    assert "Supermercado" in html and '<option value="">Sem categoria</option>' in html


def test_create_valid_movement_redirects_and_persists(client, services, csrf_post):
    r = csrf_post(client, "/ano/2026/movimentos/novo", form(date="12/12/2025", amount="-31,50",
                                                          description="Jantar", type="dcr"))
    assert r.status_code == 302 and r.headers["Location"].endswith("/ano/2025/movimentos")
    (row,) = services.movement_repo.search(MovementFilter()).rows
    assert (row.date, row.description, row.cents, row.type, row.category_id) == (
        date(2025, 12, 12), "Jantar", -3150, MovementType.DCR, None
    )


def test_create_with_category(client, services, csrf_post):
    services.categories.ensure_year(2026)
    market = category_id(services, 2026, "Supermercado")
    r = csrf_post(client, "/ano/2026/movimentos/novo", form(category=str(market)))
    assert r.status_code == 302
    assert services.movement_repo.search(MovementFilter()).rows[0].category_id == market


def test_create_invalid_keeps_values_and_shows_field_error(client, services, csrf_post):
    r = csrf_post(client, "/ano/2026/movimentos/novo",
                  form(amount="1.234", description="Compra & teste", date="12/12/2026"))
    html = r.text
    assert r.status_code == 200
    assert "Valor ambíguo: use vírgula nos cêntimos (ex.: 1.234,00)" in html
    assert 'value="1.234"' in html and 'value="Compra &amp; teste"' in html
    assert 'value="12/12/2026"' in html and 'aria-invalid="true"' in html
    assert services.movement_repo.search(MovementFilter()).total_count == 0


def test_create_with_overlong_amount_is_a_field_error(client, services, csrf_post):
    amount = "1" * 30
    r = csrf_post(client, "/ano/2026/movimentos/novo",
                  form(amount=amount, description="Compra longa"))
    assert r.status_code == 200
    assert "Use um valor inferior a 1.000.000.000,00 €" in r.text
    assert f'value="{amount}"' in r.text and 'value="Compra longa"' in r.text
    assert services.movement_repo.search(MovementFilter()).total_count == 0


def test_create_date_out_of_range_shows_message(client, services, csrf_post):
    html = csrf_post(client, "/ano/2026/movimentos/novo", form(date="01/01/1989")).text
    assert "Use uma data entre 1990 e 2100" in html and 'value="01/01/1989"' in html


def test_create_archived_category_shows_category_error(client, services, csrf_post):
    services.categories.ensure_year(2026)
    market = category_id(services, 2026, "Supermercado")
    services.categories.update_category(2026, market, active=False)
    html = csrf_post(client, "/ano/2026/movimentos/novo", form(category=str(market))).text
    assert "Escolha uma categoria de 2026 ou Sem categoria" in html
    assert services.movement_repo.search(MovementFilter()).total_count == 0


def test_category_choices_follow_the_submitted_date_year(client, services, csrf_post):
    services.categories.ensure_year(2020)
    services.categories.ensure_year(2026)
    services.categories.add_category(2026, "Só em 2026", 1)
    html = csrf_post(client, "/ano/2026/movimentos/novo", form(date="01/01/2020", amount="")).text
    assert "Só em 2026" not in html and "Supermercado" in html
    html = csrf_post(client, "/ano/2026/movimentos/novo", form(date="01/01/2027", amount="")).text
    assert "Só em 2026" in html


def year_state(services, today):
    counts = [
        services.db.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in ("years", "group_years", "category_years")
    ]
    return services.years.selectable(today), counts


def test_invalid_post_in_unconfigured_year_writes_no_year(client, services, csrf_post, today):
    services.categories.ensure_year(2026)
    market = category_id(services, 2026, "Supermercado")
    before = year_state(services, today)
    url = "/ano/2026/movimentos/novo"
    html = csrf_post(client, url, form(date="01/01/2099", amount="abc")).text
    assert "Valor inválido" in html
    html = csrf_post(client, url, form(date="01/01/2027", amount="", category=str(market))).text
    assert f'<option value="{market}" selected>Supermercado' in html
    html = csrf_post(client, url, form(date="01/01/2010", category=str(market))).text
    assert "Escolha uma categoria de 2010 ou Sem categoria" in html
    assert client.get("/ano/2030/movimentos/novo").status_code == 200
    movement_id = services.movements.create(draft())
    after_create = year_state(services, today)
    csrf_post(client, f"/movimentos/{movement_id}/editar",
              form(date="01/01/2028", amount="", version="1"))
    assert year_state(services, today) == after_create == before
    assert 2099 not in before[0] and 2027 not in before[0]


def test_create_in_later_unconfigured_year_keeps_nearest_year_category(
    client, services, csrf_post, today
):
    services.categories.ensure_year(2026)
    market = category_id(services, 2026, "Supermercado")
    r = csrf_post(client, "/ano/2026/movimentos/novo",
                  form(date="15/03/2027", category=str(market)))
    assert r.status_code == 302 and r.headers["Location"].endswith("/ano/2027/movimentos")
    assert services.movement_repo.search(MovementFilter()).rows[0].category_id == market
    assert 2027 in services.years.selectable(today)
    assert services.categories.is_available(market, 2027)


# edit


def test_edit_form_shows_stored_values(client, services):
    movement_id = services.movements.create(draft(description="Mercado", cents=-1250))
    html = client.get(f"/movimentos/{movement_id}/editar").text
    assert 'value="15/06/2026"' in html and 'value="-12,50"' in html
    assert 'value="Mercado"' in html and 'name="version" value="1"' in html
    assert 'aria-current="page">Movimentos' in html


def test_edit_valid_saves_and_redirects(client, services, csrf_post):
    movement_id = services.movements.create(draft())
    r = csrf_post(client, f"/movimentos/{movement_id}/editar",
                  form(description="Novo texto", date="01/02/2025", version="1"))
    assert r.status_code == 302 and r.headers["Location"].endswith("/ano/2025/movimentos")
    stored = services.movement_repo.get(movement_id)
    assert (stored.description, stored.date, stored.version) == ("Novo texto", date(2025, 2, 1), 2)


def test_edit_stale_version_shows_message_and_keeps_data(client, services, csrf_post):
    movement_id = services.movements.create(draft(description="Original"))
    services.movements.edit(movement_id, draft(description="Alterado"), 1)
    r = csrf_post(client, f"/movimentos/{movement_id}/editar",
                  form(description="Minha versão", version="1"))
    assert r.status_code == 200
    assert "Este movimento foi alterado entretanto" in r.text
    assert 'value="Minha versão"' in r.text
    assert f'href="/movimentos/{movement_id}/editar"' in r.text
    assert services.movement_repo.get(movement_id).description == "Alterado"


def test_edit_date_to_year_without_category_shows_category_error(client, services, csrf_post):
    services.categories.ensure_year(2026)
    market = category_id(services, 2026, "Supermercado")
    movement_id = services.movements.create(draft(category_id=market))
    url = f"/movimentos/{movement_id}/editar"
    r = csrf_post(client, url, form(date="15/06/2020", category=str(market), version="1"))
    assert r.status_code == 200
    assert "Escolha uma categoria de 2020 ou Sem categoria" in r.text
    assert services.movement_repo.get(movement_id).date == date(2026, 6, 15)
    r = csrf_post(client, url, form(date="15/06/2020", category="", version="1"))
    assert r.status_code == 302 and r.headers["Location"].endswith("/ano/2020/movimentos")
    assert services.movement_repo.get(movement_id).category_id is None


def test_edit_keeps_category_archived_in_same_year(client, services, csrf_post):
    services.categories.ensure_year(2026)
    market = category_id(services, 2026, "Supermercado")
    movement_id = services.movements.create(draft(category_id=market))
    services.categories.update_category(2026, market, active=False)
    url = f"/movimentos/{movement_id}/editar"
    assert f'<option value="{market}" selected>Supermercado (arquivada)' in client.get(url).text
    r = csrf_post(client, url, form(category=str(market), description="Outro", version="1"))
    assert r.status_code == 302
    assert services.movement_repo.get(movement_id).category_id == market


def test_edit_missing_movement_is_404(client):
    assert client.get("/movimentos/999/editar").status_code == 404
    assert client.get("/movimentos/99999999999999999999/editar").status_code == 404


# delete


def test_delete_needs_post_confirmation(client, services, csrf_post):
    movement_id = services.movements.create(draft(date=date(2025, 3, 2), description="Apagar-me"))
    url = f"/movimentos/{movement_id}/apagar"
    html = client.get(url).text
    assert "Apagar-me" in html and "02/03/2025" in html
    assert '<input type="hidden" name="version" value="1">' in html
    assert services.movement_repo.get(movement_id) is not None
    r = csrf_post(client, url, {"version": "1"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/ano/2025/movimentos")
    assert services.movement_repo.get(movement_id) is None
    assert client.get(url).status_code == 404


def test_delete_with_stale_version_keeps_the_row(client, services, csrf_post):
    movement_id = services.movements.create(draft(date=date(2025, 3, 2), description="Antes"))
    services.movement_repo.update(movement_id, draft(date=date(2025, 3, 2), description="Depois"), 1)
    r = csrf_post(client, f"/movimentos/{movement_id}/apagar", {"version": "1"})
    assert r.status_code == 200
    assert "Este movimento foi alterado entretanto" in r.text and "Depois" in r.text
    assert '<input type="hidden" name="version" value="2">' in r.text
    assert services.movement_repo.get(movement_id).description == "Depois"
    r = csrf_post(client, f"/movimentos/{movement_id}/apagar")
    assert r.status_code == 200 and services.movement_repo.get(movement_id) is not None


def test_mutations_require_csrf(client, services):
    movement_id = services.movements.create(draft())
    assert client.post("/ano/2026/movimentos/novo", data=form()).status_code == 400
    edit = client.post(f"/movimentos/{movement_id}/editar", data=form(version="1"))
    assert edit.status_code == 400
    assert client.post(f"/movimentos/{movement_id}/apagar").status_code == 400
    page = services.movement_repo.search(MovementFilter())
    assert page.total_count == 1 and page.rows[0].version == 1


def test_imported_text_is_escaped(client, services):
    movement_id = insert_movement(services.db, "2026-06-01", description="<b>x</b>")
    for url in ("/ano/2026/movimentos", f"/movimentos/{movement_id}/editar",
                f"/movimentos/{movement_id}/apagar"):
        html = client.get(url).text
        assert "&lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html


@pytest.mark.parametrize(
    "url", ["/ano/2026/movimentos", "/ano/2026/movimentos/novo", "/movimentos/{id}/editar",
            "/movimentos/{id}/apagar"],
)
def test_pages_have_no_inline_markup(client, services, url):
    movement_id = services.movements.create(draft())
    html = client.get(url.format(id=movement_id)).text
    assert not re.search(r'\sstyle=|<script>|<script(?![^>]*\ssrc=)|\son[a-z]+=', html)
