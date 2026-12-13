from __future__ import annotations

from datetime import date

import pytest

from tests.factories import draft
from tests.test_reports_web import row_cells

MANAGE = "/ano/2026/categorias/gerir"


def category(services, year: int, name: str):
    services.categories.ensure_year(year)
    for group in services.categories.layout(year).groups:
        for item in group.categories:
            if item.name == name:
                return group, item
    return None, None


def group_of(services, year: int, label: str):
    services.categories.ensure_year(year)
    return next(g for g in services.categories.layout(year).groups if g.label == label)


def category_form(item, group, **overrides) -> dict[str, str]:
    values = {
        "alvo": "categoria",
        "id": str(item.category_id),
        "nome": item.name,
        "grupo": str(group.group_id),
        "ordem": str(item.sort_order),
        "ativa": "1",
    }
    values.update(overrides)
    return {key: value for key, value in values.items() if value is not None}


def group_form(group, **overrides) -> dict[str, str]:
    values = {
        "alvo": "grupo",
        "id": str(group.group_id),
        "nome": group.label,
        "ordem": str(group.sort_order),
    }
    values.update(overrides)
    return values


def add_movement(services, iso_date: str, category_id: int, cents: int = -1000) -> int:
    return services.movements.create(
        draft(date=date.fromisoformat(iso_date), cents=cents, category_id=category_id)
    )


def test_manage_page_lists_groups_by_section_and_links_forms(client, services):
    services.categories.ensure_year(2026)
    html = client.get(MANAGE).text
    layout = services.categories.layout(2026)

    assert "Gerir categorias de 2026" in html
    assert html.index("Lazer") < html.index("Receitas")
    assert html.index("Casa") < html.index("Carro")
    for group in layout.groups:
        assert f"{MANAGE}?grupo={group.group_id}" in html
        for item in group.categories:
            assert f"{MANAGE}?categoria={item.category_id}" in html
            assert f"/ano/2026/categorias/{item.category_id}/apagar" in html
    assert f"{MANAGE}?nova=1" in html and f"{MANAGE}?novo_grupo=1" in html
    assert 'aria-current="page">Categorias<' in html


def test_forms_open_from_query_and_unknown_ids_are_404(client, services):
    group, market = category(services, 2026, "Supermercado")
    html = client.get(f"{MANAGE}?categoria={market.category_id}").text
    assert 'value="Supermercado"' in html
    assert f'<option value="{group.group_id}" selected>' in html
    assert 'name="ativa" value="1" checked' in html
    assert "Nova categoria" in client.get(f"{MANAGE}?nova=1").text
    assert 'value="Casa"' in client.get(f"{MANAGE}?grupo={group.group_id}").text
    assert 'name="seccao"' in client.get(f"{MANAGE}?novo_grupo=1").text

    assert client.get(f"{MANAGE}?categoria=99999").status_code == 404
    assert client.get(f"{MANAGE}?grupo=99999").status_code == 404
    assert client.get(f"{MANAGE}?categoria=abc").status_code == 404
    assert client.get("/ano/2026/categorias/99999/apagar").status_code == 404


def test_review_step_writes_nothing(client, services, csrf_post):
    group, market = category(services, 2026, "Supermercado")
    leisure = group_of(services, 2026, "Lazer")
    before = services.categories.layout(2026)

    html = csrf_post(client, MANAGE, category_form(
        market, group, acao="revisar", nome="Mercado", grupo=str(leisure.group_id),
        ordem="40", ativa=None,
    )).text
    assert "Rever alterações de 2026" in html
    for text in ("Supermercado", "Mercado", "Casa", "Lazer", "40", "Ativa", "Arquivada"):
        assert text in html
    assert '<input type="hidden" name="nome" value="Mercado">' in html
    assert '<input type="hidden" name="ativa"' not in html
    assert 'name="acao" value="confirmar"' in html

    html = csrf_post(client, MANAGE, category_form(
        market, group, acao="corrigir", nome="Mercado", ativa=None,
    )).text
    assert 'value="Mercado"' in html and 'name="acao" value="revisar"' in html
    assert 'name="ativa" value="1" checked' not in html

    csrf_post(client, MANAGE, {"alvo": "categoria", "id": "", "acao": "revisar",
                               "nome": "Ginásio", "grupo": str(leisure.group_id),
                               "ordem": "50", "ativa": "1"})
    csrf_post(client, MANAGE, {"alvo": "grupo", "id": "", "acao": "revisar",
                               "nome": "Animais", "seccao": "expenses", "ordem": "9"})
    csrf_post(client, MANAGE, group_form(group, acao="revisar", nome="Habitação"))
    assert services.categories.layout(2026) == before


def test_confirm_saves_and_shows_success(client, services, csrf_post):
    group, market = category(services, 2026, "Supermercado")
    leisure = group_of(services, 2026, "Lazer")

    r = csrf_post(client, MANAGE, category_form(
        market, group, acao="confirmar", nome=" Mercado  local ", grupo=str(leisure.group_id),
        ordem="40",
    ))
    assert r.status_code == 302 and r.headers["Location"].endswith(MANAGE)
    moved_group, moved = category(services, 2026, "Mercado local")
    assert (moved_group.label, moved.sort_order, moved.active) == ("Lazer", 40, True)
    assert "Categoria guardada" in client.get(MANAGE).text

    r = csrf_post(client, MANAGE, {"alvo": "categoria", "id": "", "acao": "confirmar",
                                   "nome": "Ginásio", "grupo": str(leisure.group_id),
                                   "ordem": "55", "ativa": "1"})
    assert r.status_code == 302
    new_group, gym = category(services, 2026, "Ginásio")
    assert (new_group.label, gym.sort_order, gym.active) == ("Lazer", 55, True)
    assert "Categoria criada" in client.get(MANAGE).text

    r = csrf_post(client, MANAGE, {"alvo": "grupo", "id": "", "acao": "confirmar",
                                   "nome": "Animais", "seccao": "expenses", "ordem": "3"})
    assert r.status_code == 302
    pets = group_of(services, 2026, "Animais")
    assert (pets.section, pets.sort_order, pets.categories) == ("expenses", 3, ())
    assert "Grupo criado" in client.get(MANAGE).text


def test_rename_in_one_year_keeps_other_year_name(client, services, csrf_post):
    services.categories.ensure_year(2025)
    group, market = category(services, 2026, "Supermercado")

    r = csrf_post(client, MANAGE, category_form(market, group, acao="confirmar", nome="Mercado"))
    assert r.status_code == 302

    assert category(services, 2026, "Mercado")[1].category_id == market.category_id
    assert category(services, 2025, "Supermercado")[1].category_id == market.category_id
    assert category(services, 2025, "Mercado") == (None, None)
    assert "Supermercado" in client.get("/ano/2025/categorias/gerir").text
    assert "Supermercado" not in client.get(MANAGE).text


def test_archive_keeps_historical_totals_and_hides_from_entry_form(client, services, csrf_post):
    group, market = category(services, 2026, "Supermercado")
    add_movement(services, "2026-03-10", market.category_id, -2500)

    r = csrf_post(client, MANAGE, category_form(market, group, acao="confirmar", ativa=None))
    assert r.status_code == 302

    assert category(services, 2026, "Supermercado")[1].active is False
    report = client.get("/ano/2026/categorias").text
    assert row_cells(report, "Supermercado")[-1] == "-25,00 €"
    assert row_cells(report, "Casa (líquido)")[-1] == "-25,00 €"
    entry = client.get("/ano/2026/movimentos/novo").text
    assert f'<option value="{market.category_id}"' not in entry
    assert "Arquivada" in client.get(MANAGE).text


def test_duplicate_name_after_normalization_shows_field_error(client, services, csrf_post):
    casa = group_of(services, 2026, "Casa")
    services.categories.add_category(2026, "água ", casa.group_id)
    before = services.categories.layout(2026)
    new = {"alvo": "categoria", "id": "", "nome": "ÁGUA", "grupo": str(casa.group_id),
           "ordem": "30", "ativa": "1"}

    for action in ("revisar", "confirmar"):
        html = csrf_post(client, MANAGE, {**new, "acao": action}).text
        assert "Já existe uma categoria com este nome em 2026" in html
        assert 'id="nome" aria-invalid="true" aria-describedby="nome-error"' in html
        assert 'value="ÁGUA"' in html
        assert "Rever alterações de 2026" not in html

    html = csrf_post(client, MANAGE, {"alvo": "grupo", "id": "", "acao": "revisar",
                                      "nome": " CASA ", "seccao": "income", "ordem": "1"}).text
    assert "Já existe um grupo com este nome em 2026" in html
    html = csrf_post(client, MANAGE, {**new, "acao": "revisar", "nome": "   "}).text
    assert "Indique um nome" in html
    html = csrf_post(client, MANAGE, {**new, "acao": "revisar", "nome": "Gás",
                                      "grupo": "99999", "ordem": "x"}).text
    assert "Escolha um grupo de 2026" in html
    assert "Indique a ordem como número inteiro positivo" in html
    assert services.categories.layout(2026) == before


def test_unknown_target_in_form_is_404(client, services, csrf_post):
    services.categories.ensure_year(2026)
    for data in (
        {"alvo": "categoria", "id": "99999", "acao": "revisar", "nome": "X"},
        {"alvo": "grupo", "id": "99999", "acao": "confirmar", "nome": "X", "ordem": "1"},
        {"alvo": "outro", "id": "", "acao": "revisar", "nome": "X"},
    ):
        assert csrf_post(client, MANAGE, data).status_code == 404
    assert csrf_post(client, "/ano/2026/categorias/99999/apagar").status_code == 404


def test_delete_unused_removes_and_used_archives_with_message(client, services, csrf_post):
    _, internet = category(services, 2026, "Internet")
    _, market = category(services, 2026, "Supermercado")
    add_movement(services, "2026-02-01", market.category_id)

    html = client.get(f"/ano/2026/categorias/{internet.category_id}/apagar").text
    assert "Internet" in html and "2026" in html
    assert category(services, 2026, "Internet")[1] is not None

    r = csrf_post(client, f"/ano/2026/categorias/{internet.category_id}/apagar")
    assert r.status_code == 302 and r.headers["Location"].endswith(MANAGE)
    assert "Categoria apagada" in client.get(MANAGE).text
    assert category(services, 2026, "Internet") == (None, None)

    r = csrf_post(client, f"/ano/2026/categorias/{market.category_id}/apagar")
    assert r.status_code == 302
    assert "Categoria arquivada: tem movimentos em 2026" in client.get(MANAGE).text
    assert category(services, 2026, "Supermercado")[1].active is False


def test_group_rename_is_year_specific(client, services, csrf_post):
    services.categories.ensure_year(2025)
    casa = group_of(services, 2026, "Casa")

    r = csrf_post(client, MANAGE, group_form(casa, acao="confirmar", nome="Habitação",
                                             ordem="20"))
    assert r.status_code == 302
    renamed = group_of(services, 2026, "Habitação")
    assert (renamed.group_id, renamed.sort_order) == (casa.group_id, 20)
    old = group_of(services, 2025, "Casa")
    assert (old.group_id, old.sort_order) == (casa.group_id, casa.sort_order)
    assert "Grupo guardado" in client.get(MANAGE).text
    html = client.get(MANAGE).text
    assert html.index("Lazer") < html.index("Habitação") < html.index("Receitas")


def test_changes_require_csrf(client):
    services = client.application.extensions["services"]
    group, market = category(services, 2026, "Supermercado")
    before = services.categories.layout(2026)

    r = client.post(MANAGE, data=category_form(market, group, acao="confirmar", nome="Mercado"))
    assert r.status_code == 400
    r = client.post(f"/ano/2026/categorias/{market.category_id}/apagar")
    assert r.status_code == 400
    assert services.categories.layout(2026) == before


def test_category_report_total_column_is_total(client):
    html = client.get("/ano/2026/categorias").text
    assert '<th scope="col">Total</th>' in html
    assert "Total / Fecho" not in html
    assert "Total / Fecho" in client.get("/ano/2026/resumo").text


def category_rows(services) -> tuple[int, int, int]:
    tables = ("years", "group_years", "category_years")
    conn = services.db.conn
    return tuple(conn.execute(f"select count(*) from {t}").fetchone()[0] for t in tables)


@pytest.mark.parametrize("configured", [(), (2025,)])
@pytest.mark.parametrize(
    "url", ["/ano/2100/categorias", "/ano/2100/movimentos", "/ano/2100/categorias/gerir"]
)
def test_get_pages_of_unconfigured_year_write_nothing(client, services, today, url, configured):
    for year in configured:
        services.categories.ensure_year(year)
    before = (category_rows(services), services.years.selectable(today))
    assert client.get(url).status_code == 200
    assert (category_rows(services), services.years.selectable(today)) == before


def test_categories_report_of_unconfigured_year_shows_inherited_categories(client, services):
    group = group_of(services, 2025, "Casa")
    services.categories.add_category(2025, "Só em 2025", group.group_id)
    html = client.get("/ano/2027/categorias").text
    assert "Só em 2025" in html and "Supermercado" in html
    assert services.categories.source_year(2027) == 2025


def test_categories_report_on_empty_database_shows_starter_categories(client, services):
    html = client.get("/ano/2026/categorias").text
    assert "Supermercado" in html and "Salários" in html
    assert category_rows(services) == (0, 0, 0)


def test_manage_unconfigured_year_is_read_only_with_configure_button(client, services):
    group_of(services, 2025, "Casa")
    html = client.get("/ano/2027/categorias/gerir?nova=1").text
    assert "Esta configuração é herdada de 2025." in html
    assert "Supermercado" in html
    assert 'action="/ano/2027/categorias/configurar"' in html
    assert "Configurar 2027" in html and 'name="csrf_token"' in html
    assert "?categoria=" not in html and "?grupo=" not in html and "/apagar" not in html
    assert "?nova=1" not in html and 'name="nome"' not in html


def test_manage_on_empty_database_shows_starter_list(client, services):
    html = client.get(MANAGE).text
    assert "Lista inicial de categorias." in html and "Supermercado" in html
    assert "Configurar 2026" in html
    assert category_rows(services) == (0, 0, 0)


def test_configure_post_persists_the_year_and_redirects(client, services, csrf_post):
    assert client.post("/ano/2026/categorias/configurar").status_code == 400
    assert category_rows(services) == (0, 0, 0)
    r = csrf_post(client, "/ano/2026/categorias/configurar")
    assert r.status_code == 302 and r.headers["Location"].endswith(MANAGE)
    assert services.categories.source_year(2026) == 2026
    html = client.get(MANAGE).text
    assert "Configurar 2026" not in html and "?categoria=" in html


def test_first_category_confirm_persists_the_year(client, services, csrf_post):
    casa = group_of(services, 2025, "Casa")
    url = "/ano/2027/categorias/gerir"
    r = csrf_post(client, url, {"acao": "revisar", "alvo": "categoria", "id": "",
                                "nome": "Nova", "grupo": str(casa.group_id), "ordem": "99",
                                "ativa": "1"})
    assert r.status_code == 200 and "Rever alterações de 2027" in r.text
    assert services.categories.source_year(2027) == 2025
    r = csrf_post(client, url, {"acao": "confirmar", "alvo": "categoria", "id": "",
                                "nome": "Nova", "grupo": str(casa.group_id), "ordem": "99",
                                "ativa": "1"})
    assert r.status_code == 302
    assert services.categories.source_year(2027) == 2027
    assert category(services, 2027, "Nova")[1] is not None
    assert category(services, 2025, "Nova") == (None, None)
