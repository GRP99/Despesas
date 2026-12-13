from datetime import date

import pytest

from despesas.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = Database.open(tmp_path / "t.db")
    yield database
    database.close()


@pytest.fixture
def today():
    return date(2026, 6, 15)
