from __future__ import annotations

import html
import io
import re
from datetime import date

import pytest

from despesas.web import data as data_module
from tests.conftest import CSRF_META
from tests.factories import (
    build_synthetic_workbook,
    insert_movement,
    sample_categories,
    sample_rows_by_year,
)

FILE_NAME = "Meu livro.xlsm"
OLD = "2022_Movimentos"
REVIEW_PATH = re.compile(r"/dados/migracao/([A-Za-z0-9_-]{16,})$")
CONFIRM_DISABLED = re.compile(r'<button[^>]*name="acao" value="confirmar"[^>]*\sdisabled')
CONFIRM_BUTTON = re.compile(r'<button[^>]*name="acao" value="confirmar"[^>]*>')
ALL_RESOLUTIONS = [
    {"questao": "type:tele", "escolha": "dbc"},
    {"questao": "type:carro", "escolha": "dbc"},
    {"questao": "type:if", "escolha": "fe"},
    {"questao": f"year:{OLD}!7", "escolha": "keep_date"},
    {"questao": f"date:{OLD}!8", "escolha": "exclude", "motivo": "Sem data no livro"},
    {"questao": "opening:bank", "escolha": "confirm", "valor": "1.000,00"},
    {"questao": "opening:cr", "escolha": "confirm"},
    {"questao": "opening:fe", "escolha": "confirm"},
    {"questao": "opening:dp", "escolha": "confirm"},
]


MISSING_ROW = "Esta linha não existe no livro"


def summary_row(sheet: str, count: int, total: str, excluded: int) -> re.Pattern[str]:
    cells = (sheet, str(count), total, str(excluded))
    return re.compile(r"\s*".join(rf"<td[^>]*>{re.escape(cell)}</td>" for cell in cells))


def text(response) -> str:
    return html.unescape(response.text)


def token_dirs(services) -> list[str]:
    base = services.staging.base_dir
    if not base.exists():
        return []
    return [p.name for p in base.iterdir() if p.is_dir()]


def record_counts(services) -> tuple[int, int, int]:
    conn = services.db.conn
    return tuple(
        conn.execute(f"select count(*) from {table}").fetchone()[0]
        for table in ("movements", "adjustments", "import_batches")
    )


def post(client, url, data=None, **kwargs):
    token = CSRF_META.search(client.get("/dados").text).group(1)
    return client.post(url, data={**(data or {}), "csrf_token": token}, **kwargs)


def upload(client, content: bytes, name: str):
    return post(
        client,
        "/dados/migracao",
        {"ficheiro": (io.BytesIO(content), name)},
        content_type="multipart/form-data",
    )


def resolve(client, token: str, **fields):
    return post(client, f"/dados/migracao/{token}/resolver", fields)


def resolve_all(client, token: str) -> None:
    for fields in ALL_RESOLUTIONS:
        r = resolve(client, token, **fields)
        assert r.status_code == 302, text(r)


def confirm(client, token: str):
    return post(client, f"/dados/migracao/{token}/confirmar", {"acao": "confirmar"})


@pytest.fixture
def workbook_bytes(tmp_path) -> bytes:
    path = build_synthetic_workbook(
        tmp_path / "sintetico.xlsx", sample_rows_by_year(), categories=sample_categories()
    )
    return path.read_bytes()


@pytest.fixture
def uploaded(client, workbook_bytes) -> str:
    r = upload(client, workbook_bytes, FILE_NAME)
    assert r.status_code == 302, text(r)
    match = REVIEW_PATH.search(r.headers["Location"])
    assert match
    return match.group(1)


def test_upload_page_renders(client):
    r = client.get("/dados/migracao")
    assert r.status_code == 200
    assert 'enctype="multipart/form-data"' in r.text and 'accept=".xlsx,.xlsm"' in r.text


@pytest.mark.parametrize(
    "name,data,message",
    [
        ("~$Despesas.xlsm", b"x", "ficheiro temporário do Excel"),
        ("old.xls", b"x", "não é um livro .xlsx ou .xlsm"),
        ("bad.xlsx", b"nope", "bad.xlsx não é um livro Excel válido ou está danificado"),
    ],
)
def test_bad_uploads_show_portuguese_error_and_write_nothing(
    client, services, name, data, message
):
    r = upload(client, data, name)
    assert r.status_code == 400
    assert message in text(r)
    assert token_dirs(services) == []
    assert record_counts(services) == (0, 0, 0)


def test_upload_without_file_shows_error(client, services):
    r = post(client, "/dados/migracao", {}, content_type="multipart/form-data")
    assert r.status_code == 400 and "Escolha o livro Excel" in text(r)
    assert token_dirs(services) == []


def test_workbook_over_limit_is_refused(client, services, monkeypatch):
    monkeypatch.setattr(data_module, "WORKBOOK_MAX_BYTES", 1_000_000)
    r = upload(client, b"x" * 1_000_001, "grande.xlsx")
    assert r.status_code == 413
    assert "O ficheiro é demasiado grande. Limite: 1 MB." in text(r)
    assert token_dirs(services) == []


def test_request_over_max_content_length_gets_portuguese_413(app, client):
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
    r = upload(client, b"x" * (3 * 1024 * 1024), "grande.xlsx")
    assert r.status_code == 413
    assert "O ficheiro é demasiado grande. Limite: 2 MB." in text(r)


def test_upload_keeps_original_name_for_display_only(client, services, uploaded):
    assert token_dirs(services) == [uploaded]
    files = sorted(p.name for p in (services.staging.base_dir / uploaded).iterdir())
    assert FILE_NAME not in files and "workbook.xlsx" in files
    assert services.staging.load_json(uploaded, "estado.json") == {
        "file_name": FILE_NAME,
        "resolutions": [],
    }
    assert FILE_NAME in text(client.get(f"/dados/migracao/{uploaded}"))


def test_review_lists_issues_and_sheet_totals(client, uploaded):
    r = client.get(f"/dados/migracao/{uploaded}")
    assert r.status_code == 200
    page = text(r)
    assert 'O tipo "tele" não é conhecido.' in page
    assert 'O tipo antigo "if" parece corresponder a "fe".' in page
    assert f"A linha {OLD}!8 (Sem data) não tem uma data válida." in page
    assert "O saldo inicial de Banco (2022!D11) é 1.000,00 €." in page
    assert summary_row(OLD, 6, "1.000,00 €", 0).search(page)
    assert summary_row("2025_Movimentos", 3, "892,50 €", 0).search(page)
    assert 'value="keep_date"' in page and 'value="exclude"' in page
    assert "9 questões por resolver" in page
    assert CONFIRM_DISABLED.search(r.text)


def test_resolving_all_issues_enables_confirm_and_migrates(client, uploaded, services):
    resolve_all(client, uploaded)
    review = client.get(f"/dados/migracao/{uploaded}")
    page = text(review)
    assert CONFIRM_BUTTON.search(review.text) and not CONFIRM_DISABLED.search(review.text)
    assert "Decisão: Excluir a linha. Motivo: Sem data no livro" in page
    assert summary_row(OLD, 5, "825,00 €", 1).search(page)

    r = confirm(client, uploaded)
    assert r.status_code == 200
    done = text(r)
    assert "Migração concluída" in done
    assert "8 movimentos" in done and "4 ajustes" in done and "1 linha excluída" in done
    assert "2022, 2023, 2025, 2027" in done
    assert (
        "Os anos sem folha Categorias receberam a configuração de categorias de 2025." in done
    )
    assert record_counts(services) == (8, 4, 1)
    file_name = services.db.conn.execute("select file_name from import_batches").fetchone()[0]
    assert file_name == FILE_NAME


def test_done_page_omits_categories_sentence_when_every_year_has_a_sheet(
    client, services, tmp_path
):
    rows = {2025: sample_rows_by_year()[2025]}
    path = build_synthetic_workbook(tmp_path / "um.xlsx", rows, categories=sample_categories())
    r = upload(client, path.read_bytes(), "um.xlsx")
    token = REVIEW_PATH.search(r.headers["Location"]).group(1)
    for account in ("bank", "cr", "fe", "dp"):
        r = resolve(client, token, questao=f"opening:{account}", escolha="confirm")
        assert r.status_code == 302
    done = text(confirm(client, token))
    assert "Migração concluída" in done and "2025" in done
    assert "Os anos sem folha Categorias" not in done


def test_invalid_inputs_rerender_with_field_error_and_save_nothing(client, uploaded, services):
    cases = [
        ({"questao": "opening:bank", "escolha": "confirm", "valor": "12,345"}, "2 casas decimais"),
        ({"questao": "opening:bank", "escolha": "confirm", "valor": "abc"}, "Valor inválido"),
        ({"questao": f"date:{OLD}!8", "escolha": "date", "data": "31/02/2022"}, "Data inválida"),
        ({"questao": f"date:{OLD}!8", "escolha": "date", "data": ""}, "Indique a data"),
        ({"questao": f"date:{OLD}!8", "escolha": "exclude", "motivo": "  "}, "Indique o motivo"),
        ({"questao": f"date:{OLD}!8", "escolha": "dbc"}, "Escolha uma das opções"),
    ]
    for fields, message in cases:
        r = resolve(client, uploaded, **fields)
        assert r.status_code == 400, fields
        assert message in text(r), fields
        assert 'aria-invalid="true"' in r.text
    r = resolve(client, uploaded, questao="type:desconhecido", escolha="dbc")
    assert r.status_code == 400 and "Esta questão já não existe" in text(r)
    assert services.staging.load_json(uploaded, "estado.json")["resolutions"] == []


def test_resolution_with_date_and_amount_is_stored_with_iso_date(client, uploaded, services):
    assert resolve(
        client, uploaded, questao=f"date:{OLD}!8", escolha="date", data="15/03/2022"
    ).status_code == 302
    assert resolve(
        client, uploaded, questao="opening:bank", escolha="confirm", valor="-1.234,50"
    ).status_code == 302
    assert resolve(
        client, uploaded, questao="opening:bank", escolha="confirm", valor="1.000,00"
    ).status_code == 302
    assert services.staging.load_json(uploaded, "estado.json")["resolutions"] == [
        {
            "issue_key": f"date:{OLD}!8",
            "choice": "date",
            "value": None,
            "reason": None,
            "effective_date": "2022-03-15",
            "cents": None,
        },
        {
            "issue_key": "opening:bank",
            "choice": "confirm",
            "value": None,
            "reason": None,
            "effective_date": None,
            "cents": 100000,
        },
    ]
    page = text(client.get(f"/dados/migracao/{uploaded}"))
    assert "Decisão: Indicar a data. Data: 15/03/2022" in page
    assert "Decisão: Confirmar. Valor: 1.000,00 €" in page


def test_row_override_excludes_a_row_and_can_be_removed(client, uploaded, services):
    r = resolve(
        client, uploaded, acao="linha", folha=OLD, linha="8", escolha="exclude", motivo="Duplicado"
    )
    assert r.status_code == 302
    page = text(client.get(f"/dados/migracao/{uploaded}"))
    assert f"A linha {OLD}!8 (Sem data)" not in page
    assert f"{OLD}!8: Excluir a linha. Motivo: Duplicado" in page
    assert "8 questões por resolver" in page
    r = resolve(client, uploaded, acao="remover", questao=f"row:{OLD}!8")
    assert r.status_code == 302
    assert services.staging.load_json(uploaded, "estado.json")["resolutions"] == []


@pytest.mark.parametrize(
    "fields,message",
    [
        ({"folha": OLD, "linha": "99", "escolha": "exclude", "motivo": "x"}, MISSING_ROW),
        ({"folha": "Outra", "linha": "8", "escolha": "exclude", "motivo": "x"}, MISSING_ROW),
        ({"folha": OLD, "linha": "oito", "escolha": "exclude", "motivo": "x"}, MISSING_ROW),
        ({"folha": OLD, "linha": "8", "escolha": "type:xyz"}, "Escolha uma das opções"),
        ({"folha": OLD, "linha": "8", "escolha": "exclude"}, "Indique o motivo"),
    ],
)
def test_invalid_row_override_is_refused(client, uploaded, services, fields, message):
    r = resolve(client, uploaded, acao="linha", **fields)
    assert r.status_code == 400 and message in text(r)
    assert services.staging.load_json(uploaded, "estado.json")["resolutions"] == []


def test_confirm_is_refused_while_issues_are_open(client, uploaded, services):
    r = confirm(client, uploaded)
    assert r.status_code == 400
    assert "Resolva todas as questões antes de confirmar a migração." in text(r)
    assert record_counts(services) == (0, 0, 0)
    assert token_dirs(services) == [uploaded]


def test_second_migration_is_blocked_with_message(client, uploaded, services, workbook_bytes):
    resolve_all(client, uploaded)
    assert confirm(client, uploaded).status_code == 200
    before = record_counts(services)
    again = REVIEW_PATH.search(upload(client, workbook_bytes, FILE_NAME).headers["Location"])
    token = again.group(1)
    resolve_all(client, token)
    review = client.get(f"/dados/migracao/{token}")
    assert "A base de dados já tem dados" in text(review)
    assert CONFIRM_DISABLED.search(review.text)
    r = confirm(client, token)
    assert r.status_code == 409
    assert "A base de dados já tem dados" in text(r)
    assert "Este livro já foi migrado: 8 movimentos" in text(r)
    assert record_counts(services) == before


def test_migration_into_database_with_records_is_blocked(client, uploaded, services):
    insert_movement(services.db, date(2026, 1, 5).isoformat())
    resolve_all(client, uploaded)
    r = confirm(client, uploaded)
    assert r.status_code == 409
    assert "A base de dados já tem dados" in text(r)
    assert record_counts(services) == (1, 0, 0)


def test_migration_posts_require_csrf(client, uploaded, services, workbook_bytes):
    posts = [
        ("/dados/migracao", {"ficheiro": (io.BytesIO(workbook_bytes), FILE_NAME)}),
        (f"/dados/migracao/{uploaded}/resolver", {"questao": "type:tele", "escolha": "dbc"}),
        (f"/dados/migracao/{uploaded}/confirmar", {"acao": "confirmar"}),
    ]
    for url, data in posts:
        r = client.post(url, data=data, content_type="multipart/form-data")
        assert r.status_code == 400
        assert "A sessão expirou ou o pedido não é válido" in text(r)
    assert token_dirs(services) == [uploaded]
    assert services.staging.load_json(uploaded, "estado.json")["resolutions"] == []
    assert record_counts(services) == (0, 0, 0)


def test_staged_file_is_deleted_after_success(client, uploaded, services):
    resolve_all(client, uploaded)
    assert confirm(client, uploaded).status_code == 200
    assert token_dirs(services) == []
    r = client.get(f"/dados/migracao/{uploaded}")
    assert r.status_code == 404
    assert "A migração expirou ou não existe" in text(r)


@pytest.mark.parametrize("token", ["curto", "aaaaaaaaaaaaaaaaaaaa"])
def test_unknown_or_invalid_token_is_404(client, token):
    r = client.get(f"/dados/migracao/{token}")
    assert r.status_code == 404 and "A migração expirou ou não existe" in text(r)


def test_app_startup_purges_expired_staging(tmp_path, today):
    import os

    from despesas.config import AppConfig
    from despesas.web.app import create_app

    stale = tmp_path / "data" / "tmp" / ("a" * 22)
    stale.mkdir(parents=True)
    os.utime(stale, (0, 0))
    app = create_app(AppConfig(data_dir=tmp_path / "data", testing=True), clock=lambda: today)
    try:
        assert not stale.exists()
        assert app.extensions["services"].staging.base_dir == tmp_path / "data" / "tmp"
    finally:
        app.extensions["services"].db.close()
