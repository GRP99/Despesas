from __future__ import annotations

import html
import io
import json
import re
from datetime import date

import openpyxl

from despesas.importing.mapping import ColumnMapping
from despesas.storage.movements import MovementFilter
from despesas.storage.profiles import ProfileRepository
from despesas.web import imports as imports_module
from tests.conftest import CSRF_META
from tests.factories import insert_movement

MAPPING_PATH = re.compile(r"/ano/(\d{4})/importar/([A-Za-z0-9_-]{16,})/mapeamento$")
STATE = imports_module.STATE_FILE
CSV_HEADER = "Data;Descrição;Montante\n"
SIGNED_FORM = {
    "header_row": "1",
    "encoding": "utf-8-sig",
    "date_column": "Data",
    "description_column": "Descrição",
    "amount_column": "Montante",
    "debit_column": "",
    "credit_column": "",
    "decimal_separator": ",",
    "date_format": "%d/%m/%Y",
    "account": "bank",
    "profile_name": "",
}
ROW_FIELDS = ("date", "description", "amount", "type", "category")
TABLES = (
    "movements",
    "import_batches",
    "import_sources",
    "years",
    "category_years",
    "group_years",
    "import_profiles",
)


def text(response) -> str:
    return html.unescape(response.text)


def post(client, url, data=None, **kwargs):
    token = CSRF_META.search(client.get("/dados").text).group(1)
    return client.post(url, data={**(data or {}), "csrf_token": token}, **kwargs)


def csv_bytes(*lines: str) -> bytes:
    return (CSV_HEADER + "".join(f"{line}\n" for line in lines)).encode("utf-8")


def upload(client, content: bytes, name: str = "Extrato março.csv", year: int = 2026, **fields):
    return post(
        client,
        f"/ano/{year}/importar",
        {"ficheiro": (io.BytesIO(content), name), **fields},
        content_type="multipart/form-data",
    )


def upload_token(client, content: bytes, name: str = "Extrato março.csv", **kwargs) -> str:
    r = upload(client, content, name, **kwargs)
    assert r.status_code == 302, text(r)
    return MAPPING_PATH.search(r.headers["Location"]).group(2)


def map_columns(client, token: str, year: int = 2026, **overrides):
    form = {**SIGNED_FORM, "acao": "continuar", **overrides}
    return post(client, f"/ano/{year}/importar/{token}/mapeamento", form)


def staged(client, content: bytes, year: int = 2026, **overrides) -> str:
    token = upload_token(client, content, year=year)
    r = map_columns(client, token, year, **overrides)
    assert r.status_code == 302, text(r)
    assert r.headers["Location"].endswith(f"/ano/{year}/importar/{token}/previa")
    return token


def state(services, token: str) -> dict:
    return services.staging.load_json(token, STATE)


def preview_form(services, token: str, **overrides) -> dict[str, str]:
    data: dict[str, str] = {}
    for i, item in enumerate(state(services, token)["rows"]):
        if item["selected"]:
            data[f"rows-{i}-selected"] = "1"
        for field in ROW_FIELDS:
            data[f"rows-{i}-{field}"] = item[field]
        if item["duplicate_of"] is not None:
            data[f"rows-{i}-duplicate"] = item["duplicate"]
    data.update(overrides)
    return {key: value for key, value in data.items() if value is not None}


def submit(client, services, token: str, action: str, year: int = 2026, **overrides):
    form = {**preview_form(services, token, **overrides), "acao": action}
    return post(client, f"/ano/{year}/importar/{token}/previa", form)


def counts(services) -> dict[str, int]:
    conn = services.db.conn
    return {t: conn.execute(f"select count(*) from {t}").fetchone()[0] for t in TABLES}


def token_dirs(services) -> list[str]:
    base = services.staging.base_dir
    return [p.name for p in base.iterdir() if p.is_dir()] if base.exists() else []


def stored_movements(services):
    return services.movement_repo.search(MovementFilter(), None).rows


def test_upload_page_lists_profiles_and_remembers_tab(client, services):
    ProfileRepository(services.db).save("Banco Fictício", ColumnMapping(**_signed_mapping()))
    r = client.get("/ano/2026/importar")
    assert r.status_code == 200
    assert 'enctype="multipart/form-data"' in r.text and 'accept=".csv,.xlsx,.xlsm"' in r.text
    assert '<option value="Banco Fictício">Banco Fictício</option>' in r.text
    assert 'href="/ano/2026/importar" aria-current="page"' in r.text


def test_bad_uploads_are_refused_without_staging(client, services, monkeypatch):
    r = upload(client, b"x", "velho.xls")
    assert r.status_code == 400 and "O formato .xls não é suportado" in text(r)
    monkeypatch.setattr(imports_module, "UPLOAD_LIMITS", imports_module.UploadLimits(max_bytes=10))
    r = upload(client, csv_bytes("02/01/2026;Café;-1,00"))
    assert r.status_code == 413 and "O ficheiro é demasiado grande" in text(r)
    assert token_dirs(services) == []


def test_unreadable_file_is_reported_in_the_mapping_step(client, services):
    token = upload_token(client, b"\x00\x01", "estragado.xlsx")
    r = client.get(f"/ano/2026/importar/{token}/mapeamento")
    assert r.status_code == 200
    assert "não é um livro Excel válido" in text(r) and "Carregar outro ficheiro" in text(r)
    r = map_columns(client, token)
    assert r.status_code == 400 and "não é um livro Excel válido" in text(r)
    assert state(services, token)["rows"] is None
    token = upload_token(client, "Data;Descrição\n".encode("cp1252"))
    assert "não está na codificação utf-8-sig" in text(
        client.get(f"/ano/2026/importar/{token}/mapeamento")
    )
    r = post(
        client,
        f"/ano/2026/importar/{token}/mapeamento",
        {"encoding": "cp1252", "header_row": "1", "acao": "ler"},
    )
    assert r.status_code == 302
    page = text(client.get(f"/ano/2026/importar/{token}/mapeamento"))
    assert '<option value="Descrição">Descrição</option>' in page


def test_mapping_page_shows_first_lines_and_validates(client, services):
    content = b"Banco Ficticio\nConta 123\nData;Descricao;Valor\n02/01/2026;Cafe;-1,00\n"
    token = upload_token(client, content)
    r = client.get(f"/ano/2026/importar/{token}/mapeamento")
    assert r.status_code == 200
    assert "Banco Ficticio" in text(r) and "Conta 123" in text(r)
    r = post(
        client, f"/ano/2026/importar/{token}/mapeamento", {"header_row": "3", "acao": "ler"}
    )
    assert r.status_code == 302
    page = text(client.get(f"/ano/2026/importar/{token}/mapeamento"))
    assert '<option value="Descricao">Descricao</option>' in page
    r = map_columns(
        client,
        token,
        header_row="3",
        description_column="Descricao",
        amount_column="Inexistente",
        decimal_separator=";",
        date_format="%s",
    )
    assert r.status_code == 400
    page = text(r)
    assert "Escolha uma coluna do ficheiro." in page
    assert "Escolha o separador decimal." in page
    assert "Escolha um formato de data da lista." in page
    assert state(services, token)["rows"] is None


def test_row_dated_next_year_lands_in_next_year_with_its_categories(client, services):
    categories = services.categories
    categories.ensure_year(2025)
    categories.ensure_year(2026)
    group = categories.layout(2026).groups[0].group_id
    only_2026 = categories.add_category(2026, "Só em 2026", group)
    token = staged(
        client, csv_bytes("31/12/2025;Jantar;-20,00", "02/01/2026;Mercado;-12,50"), year=2025
    )
    page = client.get(f"/ano/2025/importar/{token}/previa")
    assert page.status_code == 200
    row_2025, row_2026 = re.split(r'name="rows-1-', page.text, maxsplit=1)
    assert "Só em 2026" not in html.unescape(row_2025)
    assert "Só em 2026" in html.unescape(row_2026)

    r = submit(client, services, token, "confirmar", 2025, **{"rows-0-category": str(only_2026)})
    assert r.status_code == 400
    assert "Linha 2: Escolha uma categoria de 2025 ou Sem categoria" in text(r)
    assert stored_movements(services) == ()

    r = submit(
        client,
        services,
        token,
        "confirmar",
        2025,
        **{"rows-0-category": "", "rows-1-category": str(only_2026)},
    )
    assert r.status_code == 302
    assert r.headers["Location"] == "/ano/2025/movimentos"
    by_date = {m.date: m for m in stored_movements(services)}
    assert set(by_date) == {date(2025, 12, 31), date(2026, 1, 2)}
    assert by_date[date(2026, 1, 2)].category_id == only_2026
    assert by_date[date(2026, 1, 2)].category_name == "Só em 2026"
    assert "Importados 2 movimentos." in text(client.get("/ano/2025/movimentos"))


def test_unconfirmed_preview_leaves_database_unchanged(client, services):
    before = counts(services)
    token = staged(client, csv_bytes("02/01/2026;Mercado;-12,50", "03/01/2026;Farmácia;-7,10"))
    assert client.get(f"/ano/2026/importar/{token}/previa").status_code == 200
    r = submit(
        client,
        services,
        token,
        "recalcular",
        **{
            "rows-0-description": "Mercado do bairro",
            "rows-0-date": "05/02/2027",
            "rows-1-selected": None,
            "rows-1-amount": "-7,105",
        },
    )
    assert r.status_code == 302
    assert counts(services) == before
    rows = state(services, token)["rows"]
    assert (rows[0]["description"], rows[0]["date"]) == ("Mercado do bairro", "05/02/2027")
    assert rows[1]["selected"] is False
    assert rows[1]["errors"] == {"amount": "Use no máximo 2 casas decimais"}
    page = text(client.get(f"/ano/2026/importar/{token}/previa"))
    assert "Mercado do bairro" in page and "Use no máximo 2 casas decimais" in page
    assert counts(services) == before


def test_flagged_duplicate_without_decision_blocks_commit(client, services):
    existing = insert_movement(services.db, "2026-01-02", cents=-1250, description="MERCADO")
    token = staged(client, csv_bytes("02/01/2026;Mercado;-12,50", "03/01/2026;Café;-1,00"))
    rows = state(services, token)["rows"]
    assert rows[0]["duplicate_of"] == existing and rows[0]["duplicate"] == ""
    assert "Já existe um movimento igual" in text(client.get(f"/ano/2026/importar/{token}/previa"))

    r = submit(client, services, token, "confirmar")
    assert r.status_code == 400
    assert "Linha 2: Escolha se quer manter ou excluir o duplicado." in text(r)
    assert len(stored_movements(services)) == 1

    r = submit(client, services, token, "confirmar", **{"rows-0-duplicate": "exclude"})
    assert r.status_code == 302
    assert sorted(m.description for m in stored_movements(services)) == ["Café", "MERCADO"]
    result = json.loads(
        services.db.conn.execute("select result_json from import_batches").fetchone()[0]
    )
    assert result["duplicates"] == [
        {"source_row": 2, "duplicate_of": existing, "decision": "exclude"}
    ]


def test_confirm_with_problem_rows_needs_explicit_exclusion(client, services):
    token = staged(
        client,
        csv_bytes(
            "02/01/2026;Mercado;-12,50",
            "03/01/2026;Sem valor;abc",
            "04/01/2026;Farmácia;-7,10",
            "32/01/2026;Data errada;-1,00",
        ),
    )
    notice = "2 linhas com problemas não serão importadas: linhas 3, 5"
    page = text(client.get(f"/ano/2026/importar/{token}/previa"))
    assert notice in page
    assert 'name="excluir_problemas"' in page
    assert "Confirmo que estas linhas não serão importadas" in page
    before = counts(services)

    r = submit(client, services, token, "confirmar")
    assert r.status_code == 400
    assert notice in text(r)
    assert counts(services) == before

    r = submit(client, services, token, "confirmar", excluir_problemas="1")
    assert r.status_code == 302, text(r)
    assert sorted(m.description for m in stored_movements(services)) == ["Farmácia", "Mercado"]
    result = json.loads(
        services.db.conn.execute("select result_json from import_batches").fetchone()[0]
    )
    excluded = result["excluded_problems"]
    assert [item["source_row"] for item in excluded] == [3, 5]
    assert all(item["issues"] for item in excluded)


def test_single_problem_row_notice_is_singular(client, services):
    token = staged(client, csv_bytes("02/01/2026;Mercado;-12,50", "03/01/2026;Sem valor;abc"))
    page = text(client.get(f"/ano/2026/importar/{token}/previa"))
    assert "1 linha com problemas não será importada: linha 3" in page


def test_preview_without_problem_rows_needs_no_checkbox(client, services):
    token = staged(client, csv_bytes("02/01/2026;Mercado;-12,50", "03/01/2026;Café;-1,00"))
    page = text(client.get(f"/ano/2026/importar/{token}/previa"))
    assert "linhas com problemas" not in page and 'name="excluir_problemas"' not in page
    r = submit(client, services, token, "confirmar", **{"rows-1-selected": None})
    assert r.status_code == 302, text(r)
    assert [m.description for m in stored_movements(services)] == ["Mercado"]


def test_duplicate_decision_survives_recalculation(client, services):
    token = staged(client, csv_bytes("02/01/2026;Mercado;-12,50", "02/01/2026;Mercado;-12,50"))
    assert state(services, token)["rows"][1]["duplicate_of"] == -1
    r = submit(client, services, token, "recalcular", **{"rows-1-duplicate": "keep"})
    assert r.status_code == 302
    assert state(services, token)["rows"][1]["duplicate"] == "keep"
    r = submit(client, services, token, "recalcular", **{"rows-1-amount": "-12,51"})
    assert r.status_code == 302
    second = state(services, token)["rows"][1]
    assert (second["duplicate_of"], second["duplicate"]) == (None, "")


def test_four_hundred_row_preview_post_is_accepted(client, services):
    lines = [f"{day % 28 + 1:02d}/03/2026;Compra {day};-{day},00" for day in range(1, 401)]
    token = staged(client, csv_bytes(*lines))
    form = preview_form(services, token)
    assert len(form) >= 400 * 6
    r = submit(client, services, token, "confirmar")
    assert r.status_code == 302, text(r)
    assert len(stored_movements(services)) == 400


def test_three_thousand_row_preview_with_long_descriptions_is_accepted(client, services):
    lines = [
        f"{n % 28 + 1:02d}/03/2026;{f'Compra {n:04d} ' + 'x' * 120};-{n},00" for n in range(1, 3001)
    ]
    token = staged(client, csv_bytes(*lines))
    long_text = "D" * 120
    overrides = {f"rows-{i}-description": f"{long_text}{i}" for i in range(3000)}
    form = {**preview_form(services, token, **overrides), "acao": "recalcular"}
    assert len(form) >= 3000 * 6
    r = post(client, f"/ano/2026/importar/{token}/previa", form)
    assert r.status_code == 302, text(r)
    assert state(services, token)["rows"][2999]["description"] == f"{long_text}2999"


def test_script_in_description_is_escaped_in_preview(client, services):
    token = staged(client, csv_bytes("02/01/2026;<script>alert(1)</script>;-1,00"))
    r = client.get(f"/ano/2026/importar/{token}/previa")
    assert r.status_code == 200
    assert "<script>alert(1)</script>" not in r.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text


def test_staging_file_deleted_after_commit(client, services):
    token = staged(client, csv_bytes("02/01/2026;Mercado;-12,50"))
    assert token in token_dirs(services)
    r = submit(client, services, token, "confirmar")
    assert r.status_code == 302
    assert token_dirs(services) == []
    r = client.get(f"/ano/2026/importar/{token}/previa")
    assert r.status_code == 404 and "A importação expirou ou não existe" in text(r)
    source = services.db.conn.execute("select file_name, file_digest from import_batches")
    file_name, digest = source.fetchone()
    assert file_name == "Extrato março.csv" and len(digest) == 64


def test_profile_saved_and_reused(client, services):
    content = (
        "Banco Fictício\n\nData,Descrição,Débito,Crédito\n"
        "2026-01-02,Mercado,12.50,\n2026-01-03,Salário,,1000.00\n"
    ).encode()
    profile_form = {
        "header_row": "3",
        "amount_column": "",
        "debit_column": "Débito",
        "credit_column": "Crédito",
        "decimal_separator": ".",
        "date_format": "%Y-%m-%d",
        "account": "cr",
    }
    staged(client, content, **profile_form, profile_name="Banco Fictício")
    saved = ProfileRepository(services.db).get("Banco Fictício")
    assert saved == ColumnMapping(
        header_row=3,
        date_column="Data",
        description_column="Descrição",
        amount_column=None,
        debit_column="Débito",
        credit_column="Crédito",
        decimal_separator=".",
        date_format="%Y-%m-%d",
        account="cr",
    )

    token = upload_token(client, content, profile="Banco Fictício")
    page = text(client.get(f"/ano/2026/importar/{token}/mapeamento"))
    assert '<option value="Débito" selected>Débito</option>' in page
    assert '<option value="%Y-%m-%d" selected>' in page
    assert '<input type="number" id="header_row" name="header_row" value="3"' in page
    assert state(services, token)["mapping"]["debit_column"] == "Débito"
    r = map_columns(client, token, **profile_form)
    assert r.status_code == 302
    rows = state(services, token)["rows"]
    assert [(row["amount"], row["type"]) for row in rows] == [("-12,50", "dcr"), ("1.000,00", "rcr")]


def test_excel_sheet_choice_and_point_decimal_default(client, services, tmp_path):
    workbook = openpyxl.Workbook()
    workbook.active.title = "Resumo"
    workbook.active.append(["Nada aqui"])
    sheet = workbook.create_sheet("Movimentos")
    sheet.append(["Data", "Descrição", "Montante"])
    sheet.append([date(2026, 2, 3), "Livraria", -15.5])
    path = tmp_path / "extrato.xlsx"
    workbook.save(path)
    token = upload_token(client, path.read_bytes(), "Extrato.xlsx")
    page = text(client.get(f"/ano/2026/importar/{token}/mapeamento"))
    assert '<option value="Movimentos">Movimentos</option>' in page
    assert '<option value="." selected>' in page
    r = post(
        client,
        f"/ano/2026/importar/{token}/mapeamento",
        {"sheet": "Movimentos", "header_row": "1", "acao": "ler"},
    )
    assert r.status_code == 302
    r = map_columns(client, token, sheet="Movimentos", decimal_separator=".")
    assert r.status_code == 302
    assert submit(client, services, token, "confirmar").status_code == 302
    source = services.db.conn.execute("select sheet, row, raw_value from import_sources")
    assert tuple(source.fetchone()) == ("Movimentos", 2, "-15.5")
    assert stored_movements(services)[0].cents == -1550


def test_import_posts_require_csrf(client):
    services = client.application.extensions["services"]
    token = upload_token(client, csv_bytes("02/01/2026;Mercado;-12,50"))
    posts = [
        ("/ano/2026/importar", {"ficheiro": (io.BytesIO(b"x"), "a.csv")}),
        (f"/ano/2026/importar/{token}/mapeamento", {**SIGNED_FORM, "acao": "continuar"}),
        (f"/ano/2026/importar/{token}/previa", {"acao": "confirmar"}),
    ]
    for url, data in posts:
        r = client.post(url, data=data, content_type="multipart/form-data")
        assert r.status_code == 400
        assert "A sessão expirou ou o pedido não é válido" in text(r)
    assert token_dirs(services) == [token]
    assert state(services, token)["rows"] is None
    assert counts(services)["movements"] == 0


def _signed_mapping() -> dict:
    return {
        "header_row": 1,
        "date_column": "Data",
        "description_column": "Descrição",
        "amount_column": "Montante",
        "debit_column": None,
        "credit_column": None,
        "decimal_separator": ",",
        "date_format": "%d/%m/%Y",
        "account": "bank",
    }
