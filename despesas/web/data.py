"""Dados e cópias: database path, backup download and restore."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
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

from despesas.services.backup import RestoreError, create_backup, restore_backup
from despesas.services.container import Services

RECOVERY_DIR = "copias"
UPLOAD_DIR = "tmp"
CHUNK_SIZE = 64 * 1024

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
