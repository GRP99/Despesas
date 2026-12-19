"""Local-only protections: Host and Origin checks, CSRF and response headers."""

from __future__ import annotations

from flask import Flask, abort, render_template, request
from flask_wtf.csrf import CSRFError, CSRFProtect

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}

csrf = CSRFProtect()


def allowed_hosts(port: int) -> frozenset[str]:
    return frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})


def init_security(app: Flask, port: int) -> None:
    hosts = allowed_hosts(port)
    origins = frozenset(f"http://{host}" for host in hosts)

    @app.before_request
    def check_host_and_origin():
        if request.host.lower() not in hosts:
            abort(400)
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            abort(403)
        origin = request.headers.get("Origin")
        if request.method not in SAFE_METHODS and origin is not None and origin not in origins:
            abort(403)

    @app.errorhandler(403)
    def forbidden(error):
        return render_template(
            "error.html",
            title="Pedido recusado",
            message="O pedido veio de outro site e foi recusado.",
        ), 403

    # Registered after the Host/Origin check so a foreign origin gets 403, not a CSRF error.
    csrf.init_app(app)

    @app.errorhandler(CSRFError)
    def csrf_error(error: CSRFError):
        return render_template(
            "error.html",
            title="Pedido recusado",
            message=(
                "A sessão expirou ou o pedido não é válido. "
                "Volte à página anterior, recarregue-a e tente de novo."
            ),
        ), 400

    @app.after_request
    def add_security_headers(response):
        response.headers.update(SECURITY_HEADERS)
        return response
