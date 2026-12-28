from __future__ import annotations

import html
import io
import re

import pytest
from flask import request

EVIL_ORIGIN = "http://evil.example"


def _add_post_rule(app):
    app.add_url_rule("/teste-post", "teste_post", lambda: "feito", methods=["POST"])


def test_root_redirects_to_current_year(client):
    r = client.get("/")
    assert (r.status_code, r.headers["Location"].endswith("/ano/2026")) == (302, True)


def test_year_index_defaults_to_resumo(client):
    assert client.get("/ano/2026").headers["Location"].endswith("/ano/2026/resumo")


@pytest.mark.parametrize("path", ["/ano/1800", "/ano/2101", "/ano/abc"])
def test_invalid_year_is_404(client, path):
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("path", ["/ano/1990", "/ano/2100"])
def test_year_range_limits_are_accepted(client, path):
    assert client.get(path).status_code == 302


def test_year_index_restores_remembered_tab(app, client):
    @app.get("/teste-separador")
    def remember():
        from despesas.web.app import remember_tab

        remember_tab("movimentos")
        return "ok"

    client.get("/teste-separador")
    assert client.get("/ano/2025").headers["Location"].endswith("/ano/2025/movimentos")


def test_health(client):
    r = client.get("/saude")
    assert (r.status_code, r.text) == (200, "ok")


def test_unknown_host_is_rejected(client):
    assert client.get("/saude", headers={"Host": "evil.example"}).status_code == 400


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765"])
def test_local_hosts_are_accepted(client, host):
    assert client.get("/saude", headers={"Host": host}).status_code == 200


def test_local_host_on_other_port_is_rejected(client):
    assert client.get("/saude", headers={"Host": "127.0.0.1:9999"}).status_code == 400


@pytest.mark.parametrize("origin", [EVIL_ORIGIN, "null"])
def test_foreign_origin_post_is_forbidden(app, csrf_post, origin):
    _add_post_rule(app)
    client = app.test_client()
    assert csrf_post(client, "/teste-post", headers={"Origin": origin}).status_code == 403
    local = csrf_post(client, "/teste-post", headers={"Origin": "http://127.0.0.1:8765"})
    assert (local.status_code, local.text) == (200, "feito")


def test_cross_site_requests_are_refused(app, csrf_post):
    _add_post_rule(app)
    client = app.test_client()
    cross = {"Sec-Fetch-Site": "cross-site"}
    r = client.get("/ano/2026/resumo", headers=cross)
    assert r.status_code == 403 and "Pedido recusado" in r.text
    assert "O pedido veio de outro site e foi recusado." in html.unescape(r.text)
    assert csrf_post(client, "/teste-post", headers=cross).status_code == 403


@pytest.mark.parametrize("site", ["same-origin", "same-site", "none", None])
def test_same_site_or_direct_requests_pass(app, csrf_post, site):
    _add_post_rule(app)
    client = app.test_client()
    headers = {} if site is None else {"Sec-Fetch-Site": site}
    assert client.get("/saude", headers=headers).status_code == 200
    r = csrf_post(client, "/teste-post", headers=headers)
    assert (r.status_code, r.text) == (200, "feito")


def test_post_without_csrf_token_is_400_with_portuguese_message(app, csrf_post):
    _add_post_rule(app)
    client = app.test_client()
    r = client.post("/teste-post", data={"x": "1"})
    assert r.status_code == 400
    assert "A sessão expirou ou o pedido não é válido" in r.text
    assert csrf_post(client, "/teste-post", {"x": "1"}).text == "feito"


def test_security_headers(client):
    headers = client.get("/saude").headers
    assert headers["Content-Security-Policy"] == "default-src 'self'; frame-ancestors 'none'"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "same-origin"
    assert headers["Cache-Control"] == "no-store"


def test_app_config(app):
    assert len(app.config["SECRET_KEY"]) >= 32
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Strict"
    assert app.config["MAX_CONTENT_LENGTH"] == 50_000_000
    assert app.config["MAX_FORM_MEMORY_SIZE"] == 20 * 1024 * 1024
    assert app.config["MAX_FORM_PARTS"] == 100000
    assert app.config["WTF_CSRF_TIME_LIMIT"] is None
    assert app.config["TESTING"] is True


def test_base_template_has_no_external_resources(client):
    assert not re.search(r'(src|href)="https?://', client.get("/dados").text)


def test_templates_have_no_inline_style_or_script(client):
    html = client.get("/dados").text
    assert not re.search(r"\sstyle=|\son[a-z]+=|<script>|<style", html)
    assert '<script src="/static/app.js" defer></script>' in html


@pytest.mark.parametrize("asset", ["app.css", "app.js"])
def test_static_assets_are_served(client, asset):
    with client.get(f"/static/{asset}") as r:
        assert r.status_code == 200


def test_data_page_shows_database_path(client, app):
    html = client.get("/dados").text
    assert str(app.extensions["services"].db.path) in html
    assert 'href="/dados"' in html and "Dados e cópias" in html


def test_year_selector_lists_years_and_geral(client):
    html = client.get("/dados").text
    assert '<form action="/ir" method="get"' in html
    assert '<option value="2026">2026</option>' in html
    assert '<option value="geral"' not in html
    assert "<noscript>" in html
    geral = '<a class="button" href="/geral">Geral</a>'
    assert html.index(geral) < html.index('<form action="/ir"')
    assert html.index('<form action="/ir"') < html.index('href="/dados"')
    assert "Ano / Geral" not in html


PLACEHOLDER = '<option value="" selected disabled>Escolher…</option>'


def test_year_selector_shows_placeholder_without_a_year(client):
    html = client.get("/dados").text
    select = html[html.index('<select name="valor"') : html.index("</select>")]
    assert select.count("<option") == select.count("</option>")
    assert PLACEHOLDER in select
    assert select.index(PLACEHOLDER) < select.index('<option value="2026">')
    assert select.count(" selected") == 1


def test_geral_button_is_current_on_geral(app, client):
    @app.get("/geral")
    def general_page():
        from flask import render_template_string

        return render_template_string('{% extends "base.html" %}')

    html = client.get("/geral").text
    assert '<a class="button" href="/geral" aria-current="page">Geral</a>' in html
    select = html[html.index('<select name="valor"') : html.index("</select>")]
    assert PLACEHOLDER in select and select.count(" selected") == 1


def test_tabs_mark_the_active_tab_when_a_year_is_selected(app, client):
    @app.get("/ano/<year:year>/teste")
    def tab_page(year):
        from flask import render_template_string

        from despesas.web.app import remember_tab

        remember_tab("categorias")
        return render_template_string('{% extends "base.html" %}')

    html = client.get("/ano/2026/teste").text
    assert '<option value="2026" selected>2026</option>' in html
    assert "Escolher…" not in html
    assert 'href="/geral">Geral</a>' in html and 'href="/geral" aria-current' not in html
    assert '<a href="/ano/2026/categorias" aria-current="page">Categorias</a>' in html
    assert '<a href="/ano/2026/movimentos">Movimentos</a>' in html
    assert 'href="/ano/2026/resumo"' in html and 'href="/ano/2026/importar"' in html


def test_tabs_are_hidden_without_a_year(client):
    assert 'href="/ano/2026/resumo"' not in client.get("/dados").text


def test_year_selector_redirects(client):
    assert client.get("/ir?valor=geral").headers["Location"].endswith("/geral")


@pytest.mark.parametrize(
    "value, target",
    [("2025", "/ano/2025"), ("1800", "/"), ("abc", "/"), ("", "/")],
)
def test_year_selector_targets(client, value, target):
    r = client.get(f"/ir?valor={value}")
    assert (r.status_code, r.headers["Location"]) == (302, target)


def test_year_selector_without_value_goes_home(client):
    assert client.get("/ir").headers["Location"] == "/"


def _add_form_rule(app):
    app.add_url_rule(
        "/teste-limite", "teste_limite", lambda: str(len(request.form)), methods=["POST"]
    )


def test_oversized_upload_names_the_applied_limit_in_decimal_mb(app, client, csrf_post):
    _add_form_rule(app)
    app.config["MAX_CONTENT_LENGTH"] = 2_000_000
    r = csrf_post(
        client,
        "/teste-limite",
        {"ficheiro": (io.BytesIO(b"x" * 2_100_000), "grande.csv")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 413
    assert "O ficheiro é demasiado grande. Limite: 2 MB." in html.unescape(r.text)


def test_oversized_form_field_says_the_form_is_too_large(app, client, csrf_post):
    _add_form_rule(app)
    app.config["MAX_FORM_MEMORY_SIZE"] = 1_000
    r = csrf_post(client, "/teste-limite", {"texto": "x" * 2_000}, content_type="multipart/form-data")
    assert r.status_code == 413
    page = html.unescape(r.text)
    assert "O formulário é demasiado grande." in page and "ficheiro" not in page
