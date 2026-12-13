"""Short-lived files and wizard state for uploads, one directory per random token."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO

TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{16,}")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
CHUNK_SIZE = 64 * 1024


class UploadTooLarge(Exception):
    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        super().__init__(f"Upload larger than {max_bytes} bytes")


class StagingStore:
    """Token directories expire `ttl_seconds` after their last write or read."""

    def __init__(
        self,
        base_dir: Path,
        *,
        ttl_seconds: int = 3600,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.base_dir = Path(base_dir)
        self._ttl = ttl_seconds
        self._clock = clock

    def new_token(self) -> str:
        token = secrets.token_urlsafe(16)
        folder = self._folder(token)
        folder.mkdir(parents=True)
        self._touch(folder)
        return token

    def save_upload(self, token: str, stream: IO[bytes], *, max_bytes: int, name: str) -> Path:
        """Copies the stream in chunks. Over `max_bytes` the partial file is removed."""
        target = self.path(token, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        try:
            with target.open("wb") as handle:
                while chunk := stream.read(CHUNK_SIZE):
                    written += len(chunk)
                    if written > max_bytes:
                        raise UploadTooLarge(max_bytes)
                    handle.write(chunk)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        self._touch(target.parent)
        return target

    def path(self, token: str, name: str) -> Path:
        if not NAME_RE.fullmatch(name):
            raise ValueError(f"Invalid staging file name: {name!r}")
        return self._folder(token) / name

    def save_json(self, token: str, name: str, data: object) -> None:
        target = self.path(token, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f"{target.name}.partial")
        partial.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(partial, target)
        self._touch(target.parent)

    def load_json(self, token: str, name: str) -> object | None:
        target = self.path(token, name)
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return None
        self._touch(target.parent)
        return data

    def delete(self, token: str) -> None:
        shutil.rmtree(self._folder(token), ignore_errors=True)

    def purge_expired(self) -> int:
        """Removes idle token directories. Other entries in `base_dir` are left alone."""
        if not self.base_dir.is_dir():
            return 0
        now = self._clock()
        removed = 0
        for entry in self.base_dir.iterdir():
            if not (TOKEN_RE.fullmatch(entry.name) and entry.is_dir()):
                continue
            if now - entry.stat().st_mtime > self._ttl:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        return removed

    def _folder(self, token: str) -> Path:
        if not TOKEN_RE.fullmatch(token):
            raise ValueError("Invalid staging token")
        return self.base_dir / token

    def _touch(self, folder: Path) -> None:
        now = self._clock()
        os.utime(folder, (now, now))
