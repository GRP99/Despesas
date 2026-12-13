from __future__ import annotations

import io
from functools import partial

import pytest

from despesas.services.staging import TOKEN_RE, StagingStore, UploadTooLarge

BAD_TOKENS = [
    "",
    "..",
    "short",
    "a" * 15,
    "../aaaaaaaaaaaaaaaa",
    "aaaaaaaa/aaaaaaaaaa",
    "aaaaaaaaaaaaaaaa/..",
    "aaaaaaaa\\aaaaaaaaa",
    "aaaaaaaaaaaaaaaa\x00",
    "aaaaaaaaaaaaaaa.a",
]
BAD_NAMES = ["", ".", "..", "../x.json", "a/b.json", "a\\b.json", "/etc/passwd", ".oculto", "x\x00"]


def test_staging_rejects_traversal_tokens_and_names(tmp_path):
    base = tmp_path / "staging"
    store = StagingStore(base)
    token = store.new_token()
    assert TOKEN_RE.fullmatch(token) and len(token) >= 16
    assert store.path(token, "estado.json") == base / token / "estado.json"
    for bad in BAD_TOKENS:
        for call in (
            partial(store.path, bad, "estado.json"),
            partial(store.save_json, bad, "estado.json", {}),
            partial(store.load_json, bad, "estado.json"),
            partial(store.save_upload, bad, io.BytesIO(b"x"), max_bytes=10, name="f.xlsx"),
            partial(store.delete, bad),
        ):
            with pytest.raises(ValueError):
                call()
    for bad in BAD_NAMES:
        for call in (
            partial(store.path, token, bad),
            partial(store.save_json, token, bad, {}),
            partial(store.load_json, token, bad),
            partial(store.save_upload, token, io.BytesIO(b"x"), max_bytes=10, name=bad),
        ):
            with pytest.raises(ValueError):
                call()
    assert sorted(p.name for p in tmp_path.rglob("*")) == sorted(["staging", token])


def test_staging_round_trips_json_and_uploads(tmp_path):
    store = StagingStore(tmp_path)
    token = store.new_token()
    assert store.new_token() != token
    assert store.load_json(token, "estado.json") is None
    store.save_json(token, "estado.json", {"file_name": "Água.xlsx", "resolutions": []})
    assert store.load_json(token, "estado.json") == {"file_name": "Água.xlsx", "resolutions": []}
    saved = store.save_upload(token, io.BytesIO(b"abc" * 1000), max_bytes=3000, name="w.xlsx")
    assert saved == tmp_path / token / "w.xlsx" and saved.read_bytes() == b"abc" * 1000
    store.delete(token)
    assert not (tmp_path / token).exists()
    assert store.load_json(token, "estado.json") is None
    store.delete(token)  # deleting twice is harmless


def test_staging_upload_over_limit_leaves_no_file(tmp_path):
    store = StagingStore(tmp_path)
    token = store.new_token()
    with pytest.raises(UploadTooLarge) as caught:
        store.save_upload(token, io.BytesIO(b"x" * 3001), max_bytes=3000, name="w.xlsx")
    assert caught.value.max_bytes == 3000
    assert list((tmp_path / token).iterdir()) == []


def test_staging_purges_expired_directories(tmp_path):
    now = [1_000_000.0]
    store = StagingStore(tmp_path, ttl_seconds=60, clock=lambda: now[0])
    old = store.new_token()
    store.save_json(old, "estado.json", {"n": 1})
    now[0] += 30
    fresh = store.new_token()
    store.save_json(fresh, "estado.json", {"n": 2})
    unrelated_file = tmp_path / "copia-0123456789abcdef.db"
    unrelated_file.write_bytes(b"")
    unrelated_dir = tmp_path / "outra"
    unrelated_dir.mkdir()
    now[0] += 45  # old is 75 s idle, fresh 45 s
    assert store.purge_expired() == 1
    assert not (tmp_path / old).exists()
    assert store.load_json(fresh, "estado.json") == {"n": 2}
    assert unrelated_file.exists() and unrelated_dir.exists()
    now[0] += 59  # reading refreshed fresh, so it stays
    assert store.purge_expired() == 0
    now[0] += 2
    assert store.purge_expired() == 1
    assert StagingStore(tmp_path / "missing").purge_expired() == 0
