"""Dados e cópias: database path, backup download and restore, workbook migration."""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from flask import (
    Blueprint,
    Response,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

from despesas.domain.money import format_eur, format_pt_date
from despesas.domain.movement_types import LABELS_PT, MovementType
from despesas.migration.commit import AlreadyMigrated, MigrationNotAllowed, commit_migration
from despesas.migration.plan import (
    EXCLUDE,
    NEEDS_REASON,
    TYPE_CODES,
    Issue,
    IssueKind,
    MigrationReview,
    Resolution,
    evaluate_migration,
)
from despesas.migration.workbook_reader import (
    ADVICE,
    WorkbookError,
    WorkbookSnapshot,
    read_workbook,
)
from despesas.services.backup import RestoreError, create_backup, restore_backup
from despesas.services.container import Services
from despesas.services.staging import StagingStore, UploadTooLarge
from despesas.storage.batches import BatchRepository
from despesas.web.app import UPLOAD_DIR
from despesas.web.movement_input import parse_cents_text, parse_date_text
from despesas.web.reports import ACCOUNT_LABELS

RECOVERY_DIR = "copias"
CHUNK_SIZE = 64 * 1024

WORKBOOK_MAX_BYTES = 30_000_000
WORKBOOK_SUFFIXES = (".xlsx", ".xlsm")
STAGED_WORKBOOK = "workbook.xlsx"
STATE_FILE = "estado.json"
ROW_FORM = "linha"
_PATH_SEPARATORS = re.compile(r"[\\/]")
_DIFFERENCE = re.compile(r"Diferença: (-?[0-9.]+,[0-9]{2} €)")

AMOUNT_CHOICES = frozenset({"value", "confirm", "balance_correction"})
DATE_CHOICES = frozenset({"date", "balance_correction"})
ACCOUNT_CHOICE = "balance_correction"  # manual adjustments only
ACCEPT_DIFFERENCE = "accept_difference"  # records the computed difference, takes no amount
ROW_CHOICES = (*(f"type:{code}" for code in TYPE_CODES), EXCLUDE)
CHOICE_LABELS = {
    "confirm": "Confirmar",
    "balance_correction": "Criar correção de saldo",
    "acknowledge": "Registar como verificado",
    "accept_difference": "Aceitar a diferença",
    EXCLUDE: "Excluir a linha",
    "keep_date": "Manter a data",
    "date": "Indicar a data",
    "value": "Indicar o valor",
    "use_rounded": "Usar o valor arredondado",
    "use_cached": "Usar o valor guardado pelo Excel",
    "use_formula": "Usar o resultado da fórmula",
    "new": "Criar nova",
    "uncategorized": "Deixar sem categoria",
}

bp = Blueprint("data", __name__)


def _services() -> Services:
    return current_app.extensions["services"]


def _data_dir() -> Path:
    return current_app.extensions["data_dir"]


def _temp_path(prefix: str) -> Path:
    folder = _data_dir() / UPLOAD_DIR
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{prefix}-{secrets.token_hex(8)}.db"


def _page(error: str | None = None, status: int = 200):
    return render_template(
        "data.html", error=error, recovery_dir=_data_dir() / RECOVERY_DIR
    ), status


@bp.get("/dados")
def index():
    return _page()


def _read_chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            yield chunk


@bp.get("/dados/copia")
def download():
    path = create_backup(_services().db, _temp_path("copia"))
    name = f"despesas-{current_app.extensions['clock']().isoformat()}.db"
    response = Response(
        _read_chunks(path),
        mimetype="application/vnd.sqlite3",
        headers={
            "Content-Disposition": f"attachment; filename={name}",
            "Content-Length": str(path.stat().st_size),
        },
    )
    # Runs after the stream is closed, also when the download is interrupted.
    response.call_on_close(lambda: path.unlink(missing_ok=True))
    return response


@bp.post("/dados/restaurar")
def restore():
    upload = request.files.get("ficheiro")
    if upload is None or not upload.filename:
        return _page("Escolha o ficheiro da cópia de segurança.", 400)
    if request.form.get("confirmar") != "1":
        return _page("Confirme que quer substituir os dados atuais.", 400)
    temp = _temp_path("restaurar")
    try:
        upload.save(temp)
        recovery = restore_backup(_services().db, temp, _data_dir() / RECOVERY_DIR)
    except RestoreError as error:
        return _page(str(error), 400)
    finally:
        temp.unlink(missing_ok=True)
    flash(f"Cópia restaurada. Cópia de segurança dos dados anteriores: {recovery}")
    return redirect(url_for("data.index"))


# Workbook migration: upload, review, resolve, confirm


@dataclass(frozen=True)
class _Migration:
    token: str
    file_name: str
    resolutions: tuple[Resolution, ...]
    snapshot: WorkbookSnapshot


def _staging() -> StagingStore:
    store = _services().staging
    if store is None:
        raise RuntimeError("Services.staging is not configured: build_services needs staging_dir.")
    return store


def _resolution_json(item: Resolution) -> dict:
    return {
        "issue_key": item.issue_key,
        "choice": item.choice,
        "value": item.value,
        "reason": item.reason,
        "effective_date": None if item.effective_date is None else item.effective_date.isoformat(),
        "cents": item.cents,
    }


def _resolution_from_json(data: Mapping) -> Resolution:
    day = data.get("effective_date")
    return Resolution(
        issue_key=data["issue_key"],
        choice=data["choice"],
        value=data.get("value"),
        reason=data.get("reason"),
        effective_date=None if day is None else date.fromisoformat(day),
        cents=data.get("cents"),
    )


def _save_state(token: str, file_name: str, resolutions: Sequence[Resolution]) -> None:
    _staging().save_json(
        token,
        STATE_FILE,
        {"file_name": file_name, "resolutions": [_resolution_json(r) for r in resolutions]},
    )


def _load(token: str) -> _Migration | None:
    """None when the token is invalid, expired or its files are unusable."""
    store = _staging()
    try:
        state = store.load_json(token, STATE_FILE)
        if not isinstance(state, dict):
            return None
        resolutions = tuple(_resolution_from_json(item) for item in state["resolutions"])
        snapshot = read_workbook(store.path(token, STAGED_WORKBOOK))
        return _Migration(token, str(state["file_name"]), resolutions, snapshot)
    except (ValueError, KeyError, TypeError, AttributeError, WorkbookError):
        return None


def _expired():
    return render_template(
        "error.html",
        title="Migração não encontrada",
        message=(
            "A migração expirou ou não existe. "
            "Carregue o livro de novo em Dados e cópias, Migrar Despesas.xlsm."
        ),
    ), 404


def _upload_page(error: str | None = None, status: int = 200):
    return render_template("migration/upload.html", error=error), status


def anchor(key: str) -> str:
    return "q-" + hashlib.sha256(key.encode()).hexdigest()[:12]


def choice_label(choice: str) -> str:
    code = choice.removeprefix("type:")
    if code in TYPE_CODES:
        return f"Tipo {code}: {LABELS_PT[MovementType(code)]}"
    if choice.startswith("map:"):
        return f"Associar a {choice.removeprefix('map:')}"
    if choice.startswith("same:"):
        return f"É a mesma que {choice.removeprefix('same:')}"
    return CHOICE_LABELS.get(choice, choice)


def amount_text(cents: int) -> str:
    return format_eur(cents).removesuffix(" €")


def describe(item: Resolution) -> str:
    parts = [f"{choice_label(item.choice)}."]
    if item.cents is not None:
        parts.append(f"Valor: {format_eur(item.cents)}.")
    if item.effective_date is not None:
        parts.append(f"Data: {format_pt_date(item.effective_date)}.")
    if item.value:
        parts.append(f"Conta: {ACCOUNT_LABELS.get(item.value, item.value)}.")
    if item.reason:
        parts.append(f"Motivo: {item.reason}")
    return " ".join(parts)


def difference_text(issue: Issue) -> str | None:
    """The computed difference that `accept_difference` records, as the issue message states it."""
    if ACCEPT_DIFFERENCE not in issue.options:
        return None
    match = _DIFFERENCE.search(issue.message_pt)
    return match.group(1) if match else None


def issue_fields(issue: Issue) -> dict[str, tuple[str, ...]]:
    """Optional inputs of an issue form and the choices each one applies to."""
    fields = {
        "valor": tuple(o for o in issue.options if o in AMOUNT_CHOICES),
        "data": tuple(o for o in issue.options if o in DATE_CHOICES),
        "conta": (
            (ACCOUNT_CHOICE,)
            if issue.kind == IssueKind.MANUAL_ADJUSTMENT and ACCOUNT_CHOICE in issue.options
            else ()
        ),
        "motivo": tuple(o for o in issue.options if o in NEEDS_REASON),
    }
    return {name: choices for name, choices in fields.items() if choices}


def _review_page(
    migration: _Migration,
    review: MigrationReview,
    *,
    status: int = 200,
    error: str | None = None,
    errors: Mapping[str, str] | None = None,
    error_key: str | None = None,
    submitted: Mapping[str, str] | None = None,
):
    has_records = BatchRepository(_services().db).has_records()
    return render_template(
        "migration/review.html",
        token=migration.token,
        file_name=migration.file_name,
        review=review,
        decisions={item.issue_key: item for item in migration.resolutions},
        row_overrides=[r for r in migration.resolutions if r.issue_key.startswith("row:")],
        open_keys={issue.key for issue in review.unresolved},
        sheets=list(dict.fromkeys(row.sheet for row in migration.snapshot.rows)),
        row_choices=ROW_CHOICES,
        accounts=ACCOUNT_LABELS,
        has_records=has_records,
        can_confirm=review.can_commit and not has_records,
        error=error,
        errors=errors or {},
        error_key=error_key,
        submitted=submitted or {},
        row_form=ROW_FORM,
        anchor=anchor,
        choice_label=choice_label,
        describe=describe,
        amount_text=amount_text,
        issue_fields=issue_fields,
        difference_text=difference_text,
    ), status


@bp.get("/dados/migracao")
def migration_start():
    return _upload_page()


@bp.post("/dados/migracao")
def migration_upload():
    upload = request.files.get("ficheiro")
    if upload is None or not upload.filename:
        return _upload_page("Escolha o livro Excel (.xlsx ou .xlsm).", 400)
    name = _PATH_SEPARATORS.split(upload.filename)[-1]
    if name.startswith("~$"):
        return _upload_page(f"{name} é um ficheiro temporário do Excel. {ADVICE}", 400)
    if not name.lower().endswith(WORKBOOK_SUFFIXES):
        return _upload_page(f"O ficheiro {name} não é um livro .xlsx ou .xlsm. {ADVICE}", 400)
    store = _staging()
    store.purge_expired()
    token = store.new_token()
    try:
        path = store.save_upload(
            token, upload.stream, max_bytes=WORKBOOK_MAX_BYTES, name=STAGED_WORKBOOK
        )
        read_workbook(path)
        _save_state(token, name, ())
    except UploadTooLarge:
        store.delete(token)
        limit = WORKBOOK_MAX_BYTES // 1_000_000
        return _upload_page(f"O ficheiro é demasiado grande. Limite: {limit} MB.", 413)
    except WorkbookError as error:
        store.delete(token)
        return _upload_page(str(error).replace(STAGED_WORKBOOK, name), 400)
    except BaseException:
        store.delete(token)
        raise
    return redirect(url_for("data.migration_review", token=token))


@bp.get("/dados/migracao/<token>")
def migration_review(token: str):
    migration = _load(token)
    if migration is None:
        return _expired()
    return _review_page(migration, evaluate_migration(migration.snapshot, migration.resolutions))


def _issue_resolution(issue: Issue, form: Mapping[str, str]) -> tuple[Resolution, dict[str, str]]:
    choice = form.get("escolha", "")
    if choice not in issue.options:
        return Resolution(issue.key, choice), {"escolha": "Escolha uma das opções."}
    errors: dict[str, str] = {}
    cents = day = account = reason = None
    text = form.get("valor", "")
    if choice in AMOUNT_CHOICES and (text.strip() or choice == "value"):
        cents, error = parse_cents_text(text)
        if error:
            errors["valor"] = error
    text = form.get("data", "")
    if choice in DATE_CHOICES and (text.strip() or choice == "date"):
        day, error = parse_date_text(text)
        if error:
            errors["data"] = error
    if choice == ACCOUNT_CHOICE and "conta" in issue_fields(issue):
        account = form.get("conta", "") or None
        if account is not None and account not in ACCOUNT_LABELS:
            errors["conta"] = "Escolha uma conta da lista."
    if choice in NEEDS_REASON:
        reason = form.get("motivo", "").strip() or None
        if reason is None:
            errors["motivo"] = "Indique o motivo."
    return Resolution(issue.key, choice, account, reason, day, cents), errors


def _row_resolution(
    form: Mapping[str, str], snapshot: WorkbookSnapshot
) -> tuple[Resolution | None, dict[str, str]]:
    """A `row:` override: a type for the row or its exclusion, without an issue."""
    errors: dict[str, str] = {}
    sheet, text = form.get("folha", ""), form.get("linha", "").strip()
    number = int(text) if text.isascii() and text.isdigit() else None
    if number is None or not any(r.sheet == sheet and r.row == number for r in snapshot.rows):
        errors["linha"] = (
            "Esta linha não existe no livro. Indique a folha e o número da linha no Excel."
        )
    choice = form.get("escolha", "")
    if choice not in ROW_CHOICES:
        errors["escolha"] = "Escolha uma das opções."
    reason = form.get("motivo", "").strip() or None
    if choice == EXCLUDE and reason is None:
        errors["motivo"] = "Indique o motivo."
    if errors:
        return None, errors
    return Resolution(f"row:{sheet}!{number}", choice, reason=reason), {}


def _replace(resolutions: Sequence[Resolution], new: Resolution) -> list[Resolution]:
    """The new decision takes the place of the earlier one for the same key."""
    if not any(item.issue_key == new.issue_key for item in resolutions):
        return [*resolutions, new]
    return [new if item.issue_key == new.issue_key else item for item in resolutions]


@bp.post("/dados/migracao/<token>/resolver")
def migration_resolve(token: str):
    migration = _load(token)
    if migration is None:
        return _expired()
    form = request.form
    action = form.get("acao", "resolver")
    if action == "remover":
        key = form.get("questao", "")
        kept = [item for item in migration.resolutions if item.issue_key != key]
        _save_state(token, migration.file_name, kept)
        return redirect(url_for("data.migration_review", token=token))
    review = evaluate_migration(migration.snapshot, migration.resolutions)
    if action == ROW_FORM:
        resolution, errors = _row_resolution(form, migration.snapshot)
        error_key = ROW_FORM
    else:
        key = form.get("questao", "")
        issue = next((i for i in review.issues if i.key == key and i.options), None)
        if issue is None:
            return _review_page(
                migration,
                review,
                status=400,
                error="Esta questão já não existe. Reveja a lista e tente de novo.",
            )
        resolution, errors = _issue_resolution(issue, form)
        error_key = key
    if errors:
        return _review_page(
            migration, review, status=400, errors=errors, error_key=error_key, submitted=form
        )
    _save_state(token, migration.file_name, _replace(migration.resolutions, resolution))
    return redirect(
        url_for("data.migration_review", token=token, _anchor=anchor(resolution.issue_key))
    )


@bp.post("/dados/migracao/<token>/confirmar")
def migration_confirm(token: str):
    migration = _load(token)
    if migration is None:
        return _expired()
    review = evaluate_migration(migration.snapshot, migration.resolutions)
    if not review.can_commit:
        return _review_page(
            migration,
            review,
            status=400,
            error="Resolva todas as questões antes de confirmar a migração.",
        )
    try:
        result = commit_migration(
            _services().db,
            migration.snapshot,
            migration.resolutions,
            file_name=migration.file_name,
        )
    except AlreadyMigrated as error:
        return _review_page(
            migration, review, status=409, error=f"A base de dados já tem dados. {error}"
        )
    except MigrationNotAllowed as error:
        return _review_page(migration, review, status=409, error=str(error))
    _staging().delete(token)
    sheet_years = {sheet.year for sheet in migration.snapshot.category_sheets}
    return render_template(
        "migration/done.html",
        result=result,
        file_name=migration.file_name,
        category_sources=category_sources(sheet_years, result.years),
    )


def category_sources(
    sheet_years: Collection[int], years: Sequence[int]
) -> list[tuple[int, int]]:
    """(year, copied from) for each migrated year without a Categorias sheet.

    Mirrors `commit._configure_categories`: years before the first sheet copy that sheet's
    year, later years copy the previous migrated year. Every migrated year is configured.
    """
    if not sheet_years:
        return []
    first = min(sheet_years)
    sources: list[tuple[int, int]] = []
    previous = first
    for year in sorted(years):
        if year not in sheet_years:
            sources.append((year, first if year < first else previous))
        previous = year
    return sources
