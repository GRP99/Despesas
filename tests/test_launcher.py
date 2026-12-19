from __future__ import annotations

import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.cookiejar import CookieJar
from pathlib import Path

import pytest

from despesas import launcher
from despesas.config import AppConfig
from despesas.instance_lock import AlreadyRunning, InstanceLock
from despesas.launcher import default_data_dir, main, pick_port, serve

CSRF_META = re.compile(r'<meta name="csrf-token" content="([^"]+)">')
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def get(url: str, opener: urllib.request.OpenerDirector = LOCAL) -> bytes:
    with opener.open(url, timeout=5) as response:
        return response.read()


def wait_for(condition: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.05)


def answers(port: int) -> bool:
    try:
        return get(f"http://127.0.0.1:{port}/saude") == b"ok"
    except OSError:
        return False


def fail_opener(url: str) -> None:
    raise AssertionError(f"browser must not open: {url}")


@contextmanager
def run_server(
    data_dir: Path, *, opener: Callable[[str], object] | None = None, port: int = 0
) -> Iterator[int]:
    port = pick_port(port)
    stop = threading.Event()
    thread = threading.Thread(
        target=serve,
        args=(AppConfig(data_dir=data_dir, port=port),),
        kwargs={"open_browser": opener is not None, "opener": opener or fail_opener, "stop": stop},
    )
    thread.start()
    try:
        wait_for(lambda: answers(port) or not thread.is_alive())
        assert thread.is_alive()
        yield port
    finally:
        stop.set()
        thread.join(10)
    assert not thread.is_alive()


@contextmanager
def busy_port() -> Iterator[int]:
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        yield busy.getsockname()[1]


def test_default_data_dirs(tmp_path):
    assert default_data_dir("darwin", {}, Path("/Users/a")) == Path(
        "/Users/a/Library/Application Support/Despesas"
    )
    assert default_data_dir(
        "win32", {"APPDATA": r"C:\Users\a\AppData\Roaming"}, Path("C:/x")
    ) == Path(r"C:\Users\a\AppData\Roaming") / "Despesas"
    assert default_data_dir("linux", {}, Path("/home/a")) == Path("/home/a/.local/share/despesas")


def test_main_resolves_data_directory(tmp_path, monkeypatch):
    target = tmp_path / "actual"
    target.mkdir()
    data_dir = tmp_path / "alias"
    try:
        data_dir.symlink_to(target, target_is_directory=True)
    except (NotImplementedError, OSError):
        pytest.skip("directory symlinks are unavailable")

    configs = []
    monkeypatch.setattr(launcher, "serve", lambda config, **kwargs: configs.append(config))

    assert main(["--data-dir", str(data_dir), "--no-browser"]) == 0

    (config,) = configs
    assert config.data_dir == target.resolve()


def test_pick_port_falls_back_when_busy():
    with busy_port() as taken:
        picked = pick_port(taken)
        assert picked != taken and picked > 0
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", picked))
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        free_port = free.getsockname()[1]
    assert pick_port(free_port) == free_port


def test_pick_port_falls_back_when_a_server_listens(tmp_path):
    with run_server(tmp_path / "data") as port:
        picked = pick_port(port)
        assert picked != port and picked > 0
        assert answers(port)


def test_pick_port_keeps_preferred_port_on_quick_restart(tmp_path):
    with run_server(tmp_path / "data") as preferred:
        for _ in range(3):
            assert answers(preferred)
    assert pick_port(preferred) == preferred
    with run_server(tmp_path / "data", port=preferred) as port:
        assert port == preferred


def test_fallback_port_passes_host_check(tmp_path, monkeypatch):
    stop = threading.Event()
    configs: list[AppConfig] = []
    result: list[int] = []

    def serve_until_stopped(config, **kwargs):
        configs.append(config)
        launcher_serve(config, stop=stop, **kwargs)

    launcher_serve = launcher.serve
    monkeypatch.setattr(launcher, "serve", serve_until_stopped)
    data_dir = tmp_path / "data"
    with busy_port() as taken:
        thread = threading.Thread(
            target=lambda: result.append(
                main(["--data-dir", str(data_dir), "--port", str(taken), "--no-browser"])
            )
        )
        thread.start()
        try:
            wait_for(lambda: bool(configs) or not thread.is_alive())
            (config,) = configs
            assert config.port != taken and config.data_dir == data_dir
            wait_for(lambda: answers(config.port))
        finally:
            stop.set()
            thread.join(10)
    assert result == [0]
    lock = InstanceLock(data_dir)
    lock.acquire()
    lock.release()


def test_second_lock_on_same_directory_raises(tmp_path):
    data_dir = tmp_path / "new" / "data"
    first = InstanceLock(data_dir)
    first.acquire()
    assert (data_dir / "despesas.lock").is_file()
    second = InstanceLock(data_dir)
    with pytest.raises(AlreadyRunning, match="A aplicação já está aberta"):
        second.acquire()
    first.release()
    second.acquire()
    second.release()


def test_main_returns_one_with_portuguese_message_when_running(tmp_path, capsys):
    data_dir = tmp_path / "data"
    held = InstanceLock(data_dir)
    held.acquire()
    try:
        assert main(["--data-dir", str(data_dir), "--no-browser"]) == 1
    finally:
        held.release()
    captured = capsys.readouterr()
    assert f"A aplicação já está aberta com esta pasta de dados: {data_dir}" in captured.err
    assert not (data_dir / "despesas.db").exists()


def test_server_answers_saude_over_loopback(tmp_path, capsys):
    data_dir = tmp_path / "data"
    with run_server(data_dir) as port:
        assert get(f"http://127.0.0.1:{port}/saude") == b"ok"
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/saude", headers={"Host": "evil.example"}
        )
        with pytest.raises(urllib.error.HTTPError) as refused:
            LOCAL.open(request, timeout=5)
        assert refused.value.code == 400
        refused.value.close()
    out = capsys.readouterr().out
    assert f"http://127.0.0.1:{port}/" in out and str(data_dir) in out


def test_injected_opener_is_called_with_the_local_url(tmp_path):
    calls: list[str] = []
    with run_server(tmp_path / "data", opener=calls.append) as port:
        wait_for(lambda: bool(calls))
    assert calls == [f"http://127.0.0.1:{port}/"]


def test_data_survives_restart(tmp_path):
    data_dir = tmp_path / "data"
    browser = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(CookieJar())
    )
    with run_server(data_dir) as port:
        base = f"http://127.0.0.1:{port}"
        token = CSRF_META.search(get(f"{base}/dados", browser).decode()).group(1)
        form = urllib.parse.urlencode({
            "csrf_token": token,
            "date": "15/06/2026",
            "description": "Compra antes do reinício",
            "amount": "-12,34",
            "type": "dbc",
            "category": "",
        }).encode()
        with browser.open(f"{base}/ano/2026/movimentos/novo", data=form, timeout=5) as response:
            assert response.url.endswith("/ano/2026/movimentos")
    with run_server(data_dir) as port:
        query = urllib.parse.urlencode({"q": "reinício"})
        html = get(f"http://127.0.0.1:{port}/ano/2026/movimentos?{query}").decode()
    assert "Compra antes do reinício" in html
