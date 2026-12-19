"""`python -m despesas`: one local instance per data directory, served on loopback."""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from waitress import create_server, wasyncore

from despesas.config import AppConfig
from despesas.instance_lock import AlreadyRunning, InstanceLock
from despesas.web.app import create_app

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
READY_TIMEOUT_SECONDS = 10.0
READY_POLL_SECONDS = 0.1


def default_data_dir(platform: str, env: Mapping[str, str], home: Path) -> Path:
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Despesas"
    if platform == "win32":
        appdata = env.get("APPDATA")
        return (Path(appdata) if appdata else home / "AppData" / "Roaming") / "Despesas"
    return home / ".local" / "share" / "despesas"


def _match_waitress_bind_options(probe: socket.socket) -> None:
    # Waitress sets SO_REUSEADDR on POSIX, so TIME_WAIT leftovers from a previous run do not
    # block it. On Windows SO_REUSEADDR would allow binding over a live listener.
    if os.name == "posix":
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    elif hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)


def pick_port(preferred: int) -> int:
    """`preferred` when it is free on loopback, else a port the OS assigns."""
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            _match_waitress_bind_options(probe)
            try:
                probe.bind((HOST, port))
            except OSError:
                continue
            return probe.getsockname()[1]
    raise OSError("No free port on 127.0.0.1")


def _wait_until_ready(url: str) -> bool:
    # Loopback only: never route the health check through a proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        try:
            with opener.open(f"{url}saude", timeout=1) as response:
                if response.read() == b"ok":
                    return True
        except OSError:
            pass
        time.sleep(READY_POLL_SECONDS)
    return False


def _open_when_ready(url: str, opener: Callable[[str], object]) -> None:
    if _wait_until_ready(url):
        opener(url)
    else:
        print(f"Abra {url} no navegador.", flush=True)


class _Stopper:
    """Closes every server socket from the Waitress loop thread when asked from another thread.

    Uses Waitress internals `server._map` and `server.trigger`, verified with Waitress 3.0.2.
    """

    def __init__(self, server) -> None:
        self._server = server
        self._lock = threading.Lock()
        self._running = True

    def request(self) -> None:
        with self._lock:
            if self._running:
                self._server.trigger.pull_trigger(self._close_all)

    def finish(self) -> None:
        with self._lock:
            self._running = False

    def _close_all(self) -> None:
        wasyncore.close_all(self._server._map)


def serve(
    config: AppConfig,
    *,
    open_browser: bool,
    opener: Callable[[str], object] = webbrowser.open,
    stop: threading.Event | None = None,
) -> None:
    """Serve until Ctrl+C, or until `stop` is set. Closes the database before returning."""
    app = create_app(config)
    try:
        server = create_server(app, host=HOST, port=config.port, threads=1)
    except BaseException:
        app.extensions["services"].db.close()
        raise
    url = f"http://{HOST}:{config.port}/"
    print(f"Despesas em {url}", flush=True)
    print(f"Pasta de dados: {config.data_dir}", flush=True)
    print("Para terminar, prima Ctrl+C.", flush=True)
    if open_browser:
        threading.Thread(target=_open_when_ready, args=(url, opener), daemon=True).start()
    stopper = _Stopper(server)
    if stop is not None:
        threading.Thread(target=lambda: (stop.wait(), stopper.request()), daemon=True).start()
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        stopper.finish()
        server.task_dispatcher.shutdown()
        wasyncore.close_all(server._map)
        app.extensions["services"].db.close()


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m despesas", description="Abre a aplicação Despesas no navegador."
    )
    parser.add_argument("--data-dir", type=Path, help="Pasta da base de dados e das cópias.")
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help=f"Porta local (predefinida: {DEFAULT_PORT})."
    )
    parser.add_argument("--no-browser", action="store_true", help="Não abrir o navegador.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    data_dir = args.data_dir or default_data_dir(sys.platform, os.environ, Path.home())
    data_dir = data_dir.expanduser().absolute()
    lock = InstanceLock(data_dir)
    try:
        lock.acquire()
    except AlreadyRunning as error:
        print(error, file=sys.stderr)
        return 1
    try:
        # Resolve after creation so Windows package redirection is reflected in the printed path.
        data_dir = lock.data_dir.resolve()
        config = AppConfig(data_dir=data_dir, port=pick_port(args.port))
        serve(config, open_browser=not args.no_browser)
    finally:
        lock.release()
    return 0
