from __future__ import annotations

import re
from datetime import date

import pytest
from flask.testing import FlaskClient

from despesas.config import AppConfig
from despesas.storage.database import Database
from despesas.web.app import create_app

LOCAL_BASE_URL = "http://127.0.0.1:8765"
CSRF_META = re.compile(r'<meta name="csrf-token" content="([^"]+)">')


class LocalClient(FlaskClient):
    """Sends requests to the local host and port the Host check accepts."""

    def open(self, *args, **kwargs):
        if args and isinstance(args[0], str):
            kwargs.setdefault("base_url", LOCAL_BASE_URL)
        return super().open(*args, **kwargs)


@pytest.fixture
def db(tmp_path):
    database = Database.open(tmp_path / "t.db")
    yield database
    database.close()


@pytest.fixture
def today():
    return date(2026, 6, 15)


@pytest.fixture
def app(tmp_path, today):
    application = create_app(
        AppConfig(data_dir=tmp_path / "data", testing=True), clock=lambda: today
    )
    application.test_client_class = LocalClient
    yield application
    application.extensions["services"].db.close()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def services(app):
    return app.extensions["services"]


@pytest.fixture
def csrf_post():
    def post(client, url, data=None, **kwargs):
        match = CSRF_META.search(client.get("/dados").text)
        assert match, "csrf-token meta tag not found"
        return client.post(url, data={**(data or {}), "csrf_token": match.group(1)}, **kwargs)

    return post
