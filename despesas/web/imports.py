"""Importar: statement upload, column mapping, preview with edits, and confirmation."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for

from despesas.domain.money import format_eur, format_pt_date
from despesas.domain.movement_types import LABELS_PT, Account
from despesas.importing.commit import (
    DUPLICATE_DECISION,
    ImportRejected,
    commit_import,
)
from despesas.importing.duplicates import mark_duplicates
from despesas.importing.mapping import ColumnMapping, PreviewRow, build_preview
from despesas.importing.readers import (
    ImportFileError,
    RawTable,
    UploadLimits,
    cell_text,
    detect_kind,
    read_table,
)
from despesas.services.container import Services
from despesas.services.staging import StagingStore, UploadTooLarge
from despesas.storage.movements import MovementFilter
from despesas.storage.profiles import ProfileRepository
from despesas.web.app import remember_tab
from despesas.web.movement_input import parse_cents_text, parse_date_text, parse_movement_input
from despesas.web.reports import ACCOUNT_LABELS

STATE_FILE = "importacao.json"
STAGED_NAMES = {"csv": "extrato.csv", "xlsx": "extrato.xlsx"}
UPLOAD_LIMITS = UploadLimits()
CHUNK_SIZE = 64 * 1024
MAX_HEADER_ROW = 50
MAX_PREVIEW_ROWS = 5_000
MAX_PROFILE_NAME = 80
FIRST_LINES = 10
DEFAULT_SEPARATORS = {"csv": ",", "xlsx": "."}
DEFAULT_ENCODING = "utf-8-sig"
DEFAULT_DATE_FORMAT = "%d/%m/%Y"
DATE_FORMATS = {
    "%d/%m/%Y": "dd/mm/aaaa",
    "%d-%m-%Y": "dd-mm-aaaa",
    "%Y-%m-%d": "aaaa-mm-dd",
    "%d.%m.%Y": "dd.mm.aaaa",
    "%d/%m/%y": "dd/mm/aa",
}
ENCODINGS = {
    "utf-8-sig": "UTF-8",
    "cp1252": "Windows-1252",
    "latin-1": "Latin-1 (ISO-8859-1)",
}
SEPARATORS = {",": "Vírgula (1.234,56)", ".": "Ponto (1,234.56)"}
ACCOUNTS = {"bank": ACCOUNT_LABELS[Account.BANK], "cr": ACCOUNT_LABELS[Account.CR]}
DUPLICATE_CHOICES = {"keep": "Manter", "exclude": "Excluir"}
COLUMN_FIELDS = (
    "date_column",
    "description_column",
    "amount_column",
    "debit_column",
    "credit_column",
)
MAPPING_FIELDS = (*COLUMN_FIELDS, "decimal_separator", "date_format", "account")
ROW_FIELDS = ("date", "description", "amount", "type", "category")
_PATH_SEPARATORS = re.compile(r"[\\/]")

CategoryGroups = list[tuple[str, list[tuple[str, str]]]]

bp = Blueprint("imports", __name__)


@dataclass
class _Import:
    token: str
    state: dict
    path: Path

    @property
    def kind(self) -> str:
        return self.state["kind"]


def _services() -> Services:
    return current_app.extensions["services"]


def _staging() -> StagingStore:
    store = _services().staging
    if store is None:
        raise RuntimeError("Services.staging is not configured: build_services needs staging_dir.")
    return store


def _profiles() -> ProfileRepository:
    return ProfileRepository(_services().db)


def _load(token: str) -> _Import | None:
    """None when the token is invalid, expired or its files are unusable."""
    store = _staging()
    try:
        state = store.load_json(token, STATE_FILE)
        if not isinstance(state, dict) or state.get("kind") not in STAGED_NAMES:
            return None
        path = store.path(token, STAGED_NAMES[state["kind"]])
    except ValueError:
        return None
    return _Import(token, state, path) if path.is_file() else None


def _save(item: _Import) -> None:
    _staging().save_json(item.token, STATE_FILE, item.state)


def _expired():
    return render_template(
        "error.html",
        title="Importação não encontrada",
        message=(
            "A importação expirou ou não existe. Carregue o extrato de novo no separador Importar."
        ),
    ), 404


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


# Upload


def _upload_page(year: int, error: str | None = None, status: int = 200):
    return render_template(
        "imports/upload.html", year=year, profiles=_profiles().list(), error=error
    ), status


def _default_mapping(kind: str) -> dict:
    return {
        "header_row": 1,
        **dict.fromkeys(COLUMN_FIELDS),
        "decimal_separator": DEFAULT_SEPARATORS[kind],
        "date_format": DEFAULT_DATE_FORMAT,
        "account": "bank",
    }


@bp.route("/ano/<year:year>/importar", methods=["GET", "POST"])
def upload(year: int):
    remember_tab("importar")
    if request.method == "GET":
        return _upload_page(year)
    upload = request.files.get("ficheiro")
    if upload is None or not upload.filename:
        return _upload_page(year, "Escolha o ficheiro do extrato (.csv ou .xlsx).", 400)
    name = _PATH_SEPARATORS.split(upload.filename)[-1]
    try:
        kind = detect_kind(name)
    except ImportFileError as error:
        return _upload_page(year, str(error), 400)
    mapping = _default_mapping(kind)
    profile_name = request.form.get("profile", "")
    if profile_name:
        profile = _profiles().get(profile_name)
        if profile is None:
            return _upload_page(year, "O perfil escolhido já não existe. Escolha outro.", 400)
        mapping = asdict(profile)
    store = _staging()
    store.purge_expired()
    token = store.new_token()
    try:
        path = store.save_upload(
            token, upload.stream, max_bytes=UPLOAD_LIMITS.max_bytes, name=STAGED_NAMES[kind]
        )
        state = {
            "file_name": name,
            "kind": kind,
            "digest": _digest(path),
            "sheet": None,
            "encoding": DEFAULT_ENCODING,
            "mapping": mapping,
            "rows": None,
        }
        _save(_Import(token, state, path))
    except UploadTooLarge:
        store.delete(token)
        limit = UPLOAD_LIMITS.max_bytes // 1_000_000
        return _upload_page(year, f"O ficheiro é demasiado grande. Limite: {limit} MB.", 413)
    except BaseException:
        store.delete(token)
        raise
    return redirect(url_for("imports.mapping", year=year, token=token))


# Mapping


@dataclass(frozen=True)
class _Reading:
    header_row: int
    sheet: str | None
    encoding: str


def _stored_reading(item: _Import) -> _Reading:
    return _Reading(item.state["mapping"]["header_row"], item.state["sheet"], item.state["encoding"])


def _read(item: _Import, reading: _Reading) -> RawTable:
    return read_table(
        item.path,
        item.kind,
        sheet=reading.sheet if item.kind == "xlsx" else None,
        encoding=reading.encoding,
        header_row=reading.header_row,
        limits=UPLOAD_LIMITS,
    )


def _reading_form(form: Mapping[str, str], item: _Import) -> tuple[_Reading, dict[str, str]]:
    """Header row, sheet and encoding from the form. Missing fields keep the stored values."""
    stored = _stored_reading(item)
    errors: dict[str, str] = {}
    header_row = stored.header_row
    text = form.get("header_row")
    if text is not None:
        text = text.strip()
        if text.isascii() and text.isdigit() and 1 <= int(text) <= MAX_HEADER_ROW:
            header_row = int(text)
        else:
            errors["header_row"] = f"Indique um número de linha entre 1 e {MAX_HEADER_ROW}."
    encoding = form.get("encoding", stored.encoding)
    if item.kind == "csv" and encoding not in ENCODINGS:
        errors["encoding"] = "Escolha uma codificação da lista."
        encoding = stored.encoding
    sheet = form.get("sheet", stored.sheet or "")
    return _Reading(header_row, sheet.strip() or None, encoding), errors


def _mapping_form(
    form: Mapping[str, str], headers: Sequence[str]
) -> tuple[dict, dict[str, str]]:
    values = {field: form.get(field, "").strip() or None for field in MAPPING_FIELDS}
    errors: dict[str, str] = {}
    for field in COLUMN_FIELDS:
        if values[field] is not None and values[field] not in headers:
            errors[field] = "Escolha uma coluna do ficheiro."
    for field in ("date_column", "description_column"):
        if values[field] is None:
            errors[field] = "Escolha a coluna."
    amount = values["amount_column"]
    split = values["debit_column"] or values["credit_column"]
    if amount is None and not split:
        errors.setdefault(
            "amount_column", "Escolha a coluna do valor ou as colunas de débito e crédito."
        )
    elif amount is not None and split:
        errors.setdefault(
            "amount_column", "Escolha a coluna do valor ou as de débito e crédito, não ambas."
        )
    if values["decimal_separator"] not in SEPARATORS:
        errors["decimal_separator"] = "Escolha o separador decimal."
    if values["date_format"] not in DATE_FORMATS:
        errors["date_format"] = "Escolha um formato de data da lista."
    if values["account"] not in ACCOUNTS:
        errors["account"] = "Escolha a conta do extrato."
    profile_name = form.get("profile_name", "").strip()
    if len(profile_name) > MAX_PROFILE_NAME:
        errors["profile_name"] = f"Use no máximo {MAX_PROFILE_NAME} caracteres."
    return values, errors


def _first_lines(table: RawTable) -> list[tuple[str, int | None, tuple[str, ...]]]:
    """(role, line number, cells) for the lines above the header, the header and some rows."""
    lines: list[tuple[str, int | None, tuple[str, ...]]] = [
        ("preamble", None, cells) for cells in table.preamble
    ]
    lines.append(("header", None, table.headers))
    for index, cells in enumerate(table.rows[:FIRST_LINES]):
        number = table.source_rows[index] if table.source_rows else None
        lines.append(("row", number, tuple(cell_text(cell) for cell in cells)))
    return lines


def _mapping_page(
    year: int,
    item: _Import,
    *,
    reading: _Reading | None = None,
    values: Mapping[str, object] | None = None,
    errors: Mapping[str, str] | None = None,
    error: str | None = None,
    status: int = 200,
):
    reading = reading or _stored_reading(item)
    table, read_error = None, None
    try:
        table = _read(item, reading)
    except ImportFileError as exc:
        read_error = str(exc)
    if table is not None and item.kind == "xlsx" and item.state.get("sheets") != list(table.sheets):
        item.state["sheets"] = list(table.sheets)
        _save(item)
    sheets = list(item.state.get("sheets") or ())
    shown = {key: "" if value is None else str(value) for key, value in item.state["mapping"].items()}
    shown.update({key: "" if value is None else str(value) for key, value in (values or {}).items()})
    shown.update(
        header_row=shown["header_row"] if "header_row" in (errors or {}) else str(reading.header_row),
        encoding=reading.encoding,
        sheet=reading.sheet or (sheets[0] if sheets else ""),
    )
    return render_template(
        "imports/mapping.html",
        year=year,
        token=item.token,
        file_name=item.state["file_name"],
        kind=item.kind,
        table=table,
        lines=[] if table is None else _first_lines(table),
        header_row=reading.header_row,
        sheets=sheets,
        values=shown,
        errors=errors or {},
        error=error,
        read_error=read_error,
        encodings=ENCODINGS,
        separators=SEPARATORS,
        date_formats=DATE_FORMATS,
        accounts=ACCOUNTS,
        max_header_row=MAX_HEADER_ROW,
    ), status


@bp.route("/ano/<year:year>/importar/<token>/mapeamento", methods=["GET", "POST"])
def mapping(year: int, token: str):
    remember_tab("importar")
    item = _load(token)
    if item is None:
        return _expired()
    if request.method == "GET":
        return _mapping_page(year, item)
    form = request.form
    reading, errors = _reading_form(form, item)
    if form.get("acao") == "ler":
        if errors:
            return _mapping_page(year, item, values=form, errors=errors, status=400)
        _keep_reading(item, reading, form)
        return redirect(url_for("imports.mapping", year=year, token=token))
    if errors:
        return _mapping_page(year, item, values=form, errors=errors, status=400)
    try:
        table = _read(item, reading)
    except ImportFileError as exc:
        return _mapping_page(year, item, reading=reading, values=form, error=str(exc), status=400)
    values, errors = _mapping_form(form, table.headers)
    if errors:
        return _mapping_page(year, item, reading=reading, values=form, errors=errors, status=400)
    column_mapping = ColumnMapping(header_row=reading.header_row, **values)
    preview = build_preview(table, column_mapping)
    if not preview:
        error = "O ficheiro não tem linhas de movimentos abaixo do cabeçalho."
    elif len(preview) > MAX_PREVIEW_ROWS:
        error = f"O extrato tem mais de {MAX_PREVIEW_ROWS} linhas. Divida-o em ficheiros menores."
    else:
        error = None
    if error:
        return _mapping_page(year, item, reading=reading, values=form, error=error, status=400)
    rows = [_initial_row(row) for row in preview]
    for row, evaluated in zip(rows, _evaluate(rows), strict=True):
        row["selected"] = row["selected"] and not evaluated.issues
    item.state.update(
        sheet=(reading.sheet or table.sheets[0]) if item.kind == "xlsx" else None,
        encoding=reading.encoding,
        mapping=asdict(column_mapping),
        rows=rows,
    )
    _save(item)
    profile_name = form.get("profile_name", "").strip()
    if profile_name:
        _profiles().save(profile_name, column_mapping)
        flash(f"Perfil «{profile_name}» guardado.")
    return redirect(url_for("imports.preview", year=year, token=token))


def _keep_reading(item: _Import, reading: _Reading, form: Mapping[str, str]) -> None:
    """Store the new reading settings and the column choices made so far. Clears the preview."""
    mapping = item.state["mapping"]
    for field in MAPPING_FIELDS:
        if field in form:
            mapping[field] = form[field].strip() or None
    mapping["header_row"] = reading.header_row
    item.state.update(
        sheet=reading.sheet if item.kind == "xlsx" else None,
        encoding=reading.encoding,
        rows=None,
    )
    _save(item)


# Preview


def amount_text(cents: int) -> str:
    return format_eur(cents).removesuffix(" €")


def _initial_row(row: PreviewRow) -> dict:
    exact = row.cents is not None and not row.rounded
    return {
        "index": row.index,
        "source_row": row.source_row,
        "raw_amount": row.raw_amount,
        "notes": list(row.issues),
        "selected": row.selected,
        "date": "" if row.date is None else format_pt_date(row.date),
        "description": row.description,
        "amount": amount_text(row.cents) if exact else "",
        "type": "" if row.type is None else row.type.value,
        "category": "",
        "errors": {},
        "duplicate_of": None,
        "duplicate": "",
    }


class _Categories:
    """Entry categories each year has or would inherit. Writes nothing."""

    def __init__(self) -> None:
        self._service = _services().categories
        self._groups: dict[int, CategoryGroups] = {}

    def groups(self, year: int) -> CategoryGroups:
        if year not in self._groups:
            source = self._service.source_year(year)
            choices = [] if source is None else self._service.available_for_entry(source)
            groups: dict[str, list[tuple[str, str]]] = {}
            for choice in choices:
                groups.setdefault(choice.group_label, []).append(
                    (str(choice.category_id), choice.name)
                )
            self._groups[year] = list(groups.items())
        return self._groups[year]

    def allows(self, category_id: int | None, year: int) -> bool:
        if category_id is None:
            return True
        return any(value == str(category_id) for _, items in self.groups(year) for value, _ in items)


def _evaluate(rows: list[dict], categories: _Categories | None = None) -> list[PreviewRow]:
    """Re-parse every row's fields, then flag duplicates. Keeps a decision whose match is unchanged."""
    categories = categories or _Categories()
    previews: list[PreviewRow] = []
    for row in rows:
        draft, errors = parse_movement_input(
            {field: row[field] for field in ROW_FIELDS},
            category_ok=lambda category_id, when: categories.allows(category_id, when.year),
        )
        row["errors"] = errors
        previews.append(
            PreviewRow(
                index=row["index"],
                source_row=row["source_row"],
                raw_amount=row["raw_amount"],
                date=None if draft is None else draft.date,
                description="" if draft is None else draft.description,
                cents=None if draft is None else draft.cents,
                type=None if draft is None else draft.type,
                category_id=None if draft is None else draft.category_id,
                issues=list(errors.values()),
                selected=row["selected"],
                rounded=False,
                duplicate_of=None,
                duplicate_decision=None,
            )
        )
    dates = [p.date for p in previews if p.date is not None]
    existing = ()
    if dates:
        flt = MovementFilter(date_from=min(dates), date_to=max(dates))
        existing = _services().movement_repo.search(flt, None).rows
    mark_duplicates(previews, existing)
    for row, preview in zip(rows, previews, strict=True):
        if preview.duplicate_of is None or preview.duplicate_of != row["duplicate_of"]:
            row["duplicate"] = ""
        row["duplicate_of"] = preview.duplicate_of
        preview.duplicate_decision = row["duplicate"] or None
    return previews


def _apply_form(rows: list[dict], form: Mapping[str, str]) -> None:
    for i, row in enumerate(rows):
        prefix = f"rows-{i}-"
        row["selected"] = form.get(prefix + "selected") == "1"
        for field in ROW_FIELDS:
            if prefix + field in form:
                row[field] = form[prefix + field]
        decision = form.get(prefix + "duplicate")
        if decision is not None:
            row["duplicate"] = decision if decision in DUPLICATE_CHOICES else ""


def _blocking(rows: Sequence[dict]) -> list[str]:
    problems: list[str] = []
    for row in rows:
        if not row["selected"]:
            continue
        line = f"Linha {row['source_row']}"
        problems += [f"{line}: {message}" for message in row["errors"].values()]
        if row["duplicate_of"] is not None and row["duplicate"] not in DUPLICATE_CHOICES:
            problems.append(f"{line}: {DUPLICATE_DECISION}")
    return problems


def _excluded_problem_rows(rows: Sequence[dict]) -> list[int]:
    """Source rows of the unselected rows that still have problems."""
    return [row["source_row"] for row in rows if not row["selected"] and row["errors"]]


def excluded_notice(source_rows: Sequence[int]) -> str:
    lines = ", ".join(str(number) for number in source_rows)
    if len(source_rows) == 1:
        return f"1 linha com problemas não será importada: linha {lines}"
    return f"{len(source_rows)} linhas com problemas não serão importadas: linhas {lines}"


def _row_year(row: Mapping[str, str], default: int) -> int:
    when, _ = parse_date_text(row["date"])
    return default if when is None else when.year


def duplicate_note(row: Mapping, rows: Sequence[Mapping]) -> str:
    duplicate_of = row["duplicate_of"]
    if duplicate_of > 0:
        return "Já existe um movimento igual guardado."
    earlier = rows[-duplicate_of - 1]
    return f"Repete a linha {earlier['source_row']} do ficheiro."


def _preview_page(
    year: int,
    item: _Import,
    *,
    problems: Sequence[str] = (),
    error: str | None = None,
    status: int = 200,
):
    rows = item.state["rows"]
    categories = _Categories()
    row_years = [_row_year(row, year) for row in rows]
    for row_year in set(row_years):
        categories.groups(row_year)
    selected = [row for row in rows if row["selected"]]
    excluded = _excluded_problem_rows(rows)
    return render_template(
        "imports/preview.html",
        year=year,
        token=item.token,
        file_name=item.state["file_name"],
        rows=rows,
        row_years=row_years,
        category_groups={row_year: categories.groups(row_year) for row_year in set(row_years)},
        selected_count=len(selected),
        selected_cents=sum(
            _cents_or_zero(row) for row in selected if row["duplicate"] != "exclude"
        ),
        problems=problems,
        excluded_notice=excluded_notice(excluded) if excluded else None,
        error=error,
        types=LABELS_PT,
        duplicate_choices=DUPLICATE_CHOICES,
        duplicate_note=duplicate_note,
    ), status


def _cents_or_zero(row: Mapping) -> int:
    cents, _ = parse_cents_text(row["amount"])
    return cents or 0


@bp.route("/ano/<year:year>/importar/<token>/previa", methods=["GET", "POST"])
def preview(year: int, token: str):
    remember_tab("importar")
    item = _load(token)
    if item is None:
        return _expired()
    rows = item.state["rows"]
    if rows is None:
        return redirect(url_for("imports.mapping", year=year, token=token))
    if request.method == "GET":
        return _preview_page(year, item)
    action = request.form.get("acao")
    if action not in ("recalcular", "confirmar"):
        return _preview_page(year, item, error="Escolha Recalcular ou Confirmar.", status=400)
    _apply_form(rows, request.form)
    previews = _evaluate(rows)
    _save(item)
    if action == "recalcular":
        return redirect(url_for("imports.preview", year=year, token=token))
    problems = _blocking(rows)
    if problems:
        return _preview_page(year, item, problems=problems, status=400)
    if _excluded_problem_rows(rows) and request.form.get("excluir_problemas") != "1":
        error = "Confirme que as linhas com problemas não serão importadas, ou corrija-as."
        return _preview_page(year, item, error=error, status=400)
    try:
        result = commit_import(
            _services().db,
            previews,
            file_name=item.state["file_name"],
            file_digest=item.state["digest"],
            source_kind=item.kind,
            sheet=item.state["sheet"],
        )
    except ImportRejected as rejected:
        by_index = {row["index"]: row for row in rows}
        problems = [
            f"Linha {by_index[index]['source_row']}: {message}"
            for index, message in rejected.problems.items()
        ]
        return _preview_page(year, item, problems=problems, error=str(rejected), status=400)
    _staging().delete(token)
    flash(f"Importados {result.inserted} movimentos.")
    return redirect(url_for("movements.list_movements", year=year))

