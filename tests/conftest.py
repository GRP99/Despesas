from datetime import date

import pytest

from despesas.services.container import build_services
from despesas.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = Database.open(tmp_path / "t.db")
    yield database
    database.close()


@pytest.fixture
def today():
    return date(2026, 6, 15)


@pytest.fixture
def services(db, today):
    return build_services(db, clock=lambda: today)
