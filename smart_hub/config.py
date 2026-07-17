"""Process-level configuration.

User-facing configuration lives in SQLite and is edited from the dashboard. These
values only control how the process starts.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    data_dir: Path
    host: str
    port: int
    log_level: str
    update_enabled: bool = False

    @property
    def database_path(self) -> Path:
        return self.data_dir / "smart-hub.db"

    @property
    def update_request_path(self) -> Path:
        return self.data_dir / "update-request"

    @property
    def update_status_path(self) -> Path:
        return self.data_dir / "update-status.json"

    @classmethod
    def from_env(cls) -> RuntimeConfig:
        data_dir = Path(os.getenv("SMART_HUB_DATA_DIR", "data")).expanduser().resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        return cls(
            data_dir=data_dir,
            host=os.getenv("SMART_HUB_HOST", "0.0.0.0"),
            port=int(os.getenv("SMART_HUB_PORT", "8080")),
            log_level=os.getenv("SMART_HUB_LOG_LEVEL", "info"),
            update_enabled=os.getenv("SMART_HUB_UPDATE_ENABLED", "0").lower()
            in {"1", "true", "yes", "on"},
        )
