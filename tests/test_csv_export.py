from __future__ import annotations

import codecs
import csv
import io
from datetime import date

import pytest

from despesas.domain.movement_types import MovementType
from despesas.services.csv_export import neutralize, rows_to_csv
from despesas.storage.movements import StoredMovement
from despesas.web import movements as movements_web
from tests.factories import draft

HEADER = ["Data", "Descrição", "Valor", "Tipo", "Categoria"]


def parse(body: bytes) -> list[list[str]]:
    assert body.startswith(codecs.BOM_UTF8)
    text = body[len(codecs.BOM_UTF8):].decode("utf-8")
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=";"))


def category_id(services, year: int, name: str) -> int:
    return next(c.category_id for c in services.categories.available_for_entry(year) if c.name == name)


@pytest.mark.parametrize("raw", ["=1+1", "+x", "-x", "@x", "\tx", "\rx"])
def test_csv_neutralizes_formula_cells(raw):
    assert neutralize(raw) == "'" + raw


def test_plain_text_is_unchanged():
    assert neutralize("Mercado") == "Mercado"
    assert neutralize("") == ""


def test_rows_to_csv_yields_bom_header_then_one_chunk_per_row():
    rows = [
        StoredMovement(date=date(2026, 1, 2), description="Café", cents=-123456,
                       type=MovementType.DCR, id=1),
        StoredMovement(date=date(2026, 1, 3), description="Salário", cents=5,
                       type=MovementType.RBC, category_id=7, id=2, category_name="Salários"),
    ]
    chunks = list(rows_to_csv(rows))
    assert chunks[0] == codecs.BOM_UTF8
    assert len(chunks) == 4
    assert parse(b"".join(chunks)) == [
        HEADER,
        ["02/01/2026", "Café", "-1234,56", "Despesa por cartão", "Sem categoria"],
        ["03/01/2026", "Salário", "0,05", "Rendimento bancário", "Salários"],
    ]


def test_export_neutralizes_text_but_not_amount_or_stored_data(client, services):
    services.categories.ensure_year(2026)
    market = category_id(services, 2026, "Supermercado")
    movement_id = services.movements.create(
        draft(date=date(2026, 5, 4), description="=HYPERLINK(\"x\")", cents=-1250,
              category_id=market)
    )
    response = client.get("/ano/2026/movimentos.csv")
    assert response.status_code == 200
    assert parse(response.data) == [
        HEADER,
        ["04/05/2026", "'=HYPERLINK(\"x\")", "-12,50", "Despesa bancária", "Supermercado"],
    ]
    assert services.movement_repo.get(movement_id).description == "=HYPERLINK(\"x\")"


def test_export_contains_all_filtered_rows_not_one_page(client, services, monkeypatch):
    monkeypatch.setattr(movements_web, "PAGE_SIZE", 2)
    for day in range(1, 6):
        services.movements.create(
            draft(date=date(2026, 3, day), description=f"Mercado {day}", cents=-100 * day)
        )
    services.movements.create(draft(date=date(2026, 3, 9), description="Renda", cents=-60000))
    services.movements.create(draft(date=date(2025, 3, 9), description="Mercado antigo"))

    page = client.get("/ano/2026/movimentos?q=mercado&pagina=2")
    assert page.text.count("<tr data-id=") == 2

    response = client.get("/ano/2026/movimentos.csv?q=mercado&pagina=2&ordem=data&dir=asc")
    rows = parse(response.data)
    assert rows[0] == HEADER
    assert [row[1] for row in rows[1:]] == [f"Mercado {day}" for day in range(1, 6)]

    everything = parse(client.get("/ano/2026/movimentos.csv?q=mercado&todos=1").data)
    assert {row[1] for row in everything[1:]} == {f"Mercado {d}" for d in range(1, 6)} | {
        "Mercado antigo"
    }


def test_export_has_bom_header_and_attachment(client):
    response = client.get("/ano/2026/movimentos.csv")
    assert response.status_code == 200
    assert response.is_streamed
    assert response.headers["Content-Type"] == "text/csv; charset=utf-8"
    assert response.headers["Content-Disposition"] == 'attachment; filename="movimentos-2026.csv"'
    assert response.data == codecs.BOM_UTF8 + "Data;Descrição;Valor;Tipo;Categoria\r\n".encode()

    all_years = client.get("/ano/2026/movimentos.csv?todos=1")
    assert all_years.headers["Content-Disposition"] == (
        'attachment; filename="movimentos-todos.csv"'
    )


def test_list_page_links_export_with_current_filters(client):
    html = client.get("/ano/2026/movimentos?q=agua&tipo=dbc&pagina=3").text
    assert 'href="/ano/2026/movimentos.csv?q=agua&amp;tipo=dbc"' in html
    assert "Exportar CSV" in html
