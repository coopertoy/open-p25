"""Bootstrap configuration.

Only values that must exist before the database is reachable live here
(paths and the listen address). Everything else is an application setting
managed from the admin panel (see app.settings_store).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_VERSION = "0.2.0"


@dataclass(frozen=True)
class BootConfig:
    data_dir: Path
    static_dir: Path | None
    initial_admin_username: str
    initial_admin_password: str | None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "open-p25.db"

    @property
    def default_recordings_dir(self) -> Path:
        return self.data_dir / "recordings"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"


def load_config() -> BootConfig:
    data_dir = Path(os.environ.get("OPEN_P25_DATA_DIR", "/data")).resolve()
    static = os.environ.get("OPEN_P25_STATIC_DIR")
    if static is None:
        candidate = Path(__file__).resolve().parent.parent / "static"
        static = str(candidate) if candidate.is_dir() else ""
    return BootConfig(
        data_dir=data_dir,
        static_dir=Path(static) if static else None,
        initial_admin_username=os.environ.get("OPEN_P25_ADMIN_USERNAME", "admin"),
        initial_admin_password=os.environ.get("OPEN_P25_ADMIN_PASSWORD") or None,
    )


config = load_config()
