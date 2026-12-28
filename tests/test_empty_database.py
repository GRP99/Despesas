from __future__ import annotations

import pytest

EMPTY_DB_PAGES = [
    "/dados",
    "/dados/migracao",
    "/ano/2026/movimentos",
    "/ano/2026/resumo",
    "/geral",
    "/ano/2026/categorias",
    "/ano/2026/categorias?vista=grafico",
    "/ano/2026/categorias/gerir",
    "/ano/2026/importar",
]


@pytest.mark.parametrize("url", EMPTY_DB_PAGES)
def test_every_page_renders_on_empty_database(client, url):
    assert client.get(url).status_code == 200
