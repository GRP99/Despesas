"""Runtime configuration for the local web app."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    data_dir: Path
    port: int = 8765
    testing: bool = False

    @property
    def db_path(self) -> Path:
        return Path(self.data_dir) / "despesas.db"
