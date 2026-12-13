"""Flask application factory, year routing and navigation."""

from __future__ import annotations

import secrets
import weakref
from collections.abc import Callable
from datetime import date
from pathlib import Path

from flask import Flask, g, redirect, render_template, request, session
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.routing import BaseConverter, ValidationError

from despesas.config import AppConfig
from despesas.domain.money import MAX_YEAR, MIN_YEAR, format_eur, format_pt_date
from despesas.services.container import build_services
from despesas.storage.database import Database
from despesas.web.security import init_security

TABS = (
    ("movimentos", "Movimentos"),
    ("resumo", "Resumo anual"),
    ("categorias", "Categorias"),
    ("importar", "Importar"),
)
TAB_NAMES = frozenset(name for name, _ in TABS)
DEFAULT_TAB = "resumo"
UPLOAD_DIR = "tmp"


class YearConverter(BaseConverter):
    regex = r"\d{4}"

    def to_python(self, value: str) -> int:
        year = int(value)
        if not MIN_YEAR <= year <= MAX_YEAR:
            raise ValidationError()
        return year

    def to_url(self, value: int) -> str:
        return str(value)


def remember_tab(name: str) -> None:
    """Store the last tab in the signed session and mark it active for this request."""
    if name not in TAB_NAMES:
        raise ValueError(f"Unknown tab: {name}")
    session["tab"] = name
    g.active_tab = name


def create_app(config: AppConfig, *, clock: Callable[[], date] = date.today) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_hex(32),
        SESSION_COOKIE_SAMESITE="Strict",
        MAX_CONTENT_LENGTH=50_000_000,
        MAX_FORM_MEMORY_SIZE=20 * 1024 * 1024,
        MAX_FORM_PARTS=100_000,
        WTF_CSRF_TIME_LIMIT=None,
        TESTING=config.testing,
    )
    app.url_map.converters["year"] = YearConverter

    data_dir = Path(config.data_dir)
    services = build_services(
        Database.open(config.db_path), clock, staging_dir=data_dir / UPLOAD_DIR
    )
    services.staging.purge_expired()
    app.extensions["services"] = services
    app.extensions["clock"] = clock
    app.extensions["data_dir"] = data_dir
    weakref.finalize(app, services.db.close)

    init_security(app, config.port)

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(error: RequestEntityTooLarge):
        limit = request.max_content_length
        length = request.content_length
        upload = request.mimetype == "multipart/form-data"
        if upload and limit is not None and length is not None and length > limit:
            title = "Ficheiro demasiado grande"
            message = f"O ficheiro é demasiado grande. Limite: {limit // 1_000_000} MB."
        else:
            title = "Formulário demasiado grande"
            message = "O formulário é demasiado grande."
        return render_template("error.html", title=title, message=message), 413

    app.add_template_filter(format_eur, "eur")
    app.add_template_filter(format_pt_date, "pt_date")

    from despesas.web.categories import bp as categories_bp
    from despesas.web.data import bp as data_bp
    from despesas.web.imports import bp as imports_bp
    from despesas.web.movements import bp as movements_bp
    from despesas.web.reports import bp as reports_bp

    app.register_blueprint(movements_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(categories_bp)
    app.register_blueprint(data_bp)
    app.register_blueprint(imports_bp)

    @app.context_processor
    def navigation():
        view_args = request.view_args or {}
        return {
            "years": services.years.selectable(clock()),
            "year": view_args.get("year"),
            "active_tab": g.get("active_tab"),
            "tabs": TABS,
            "db_path": services.db.path,
        }

    @app.get("/")
    def index():
        return redirect(f"/ano/{clock().year}")

    @app.get("/ano/<year:year>")
    def year_index(year: int):
        tab = session.get("tab")
        return redirect(f"/ano/{year}/{tab if tab in TAB_NAMES else DEFAULT_TAB}")

    @app.get("/ir")
    def go():
        value = request.args.get("valor", "")
        if value == "geral":
            return redirect("/geral")
        if value.isascii() and value.isdigit() and MIN_YEAR <= int(value) <= MAX_YEAR:
            return redirect(f"/ano/{int(value)}")
        return redirect("/")

    @app.get("/saude")
    def health():
        return "ok", 200, {"Content-Type": "text/plain; charset=utf-8"}

    return app
