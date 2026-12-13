from __future__ import annotations

import pytest

EMPTY_DB_PAGES = ["/dados"]


@pytest.mark.parametrize("url", EMPTY_DB_PAGES)
def test_every_page_renders_on_empty_database(client, url):
    assert client.get(url).status_code == 200
