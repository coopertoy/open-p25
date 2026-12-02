"""Startup tasks: migrations, defaults, first administrator."""
from __future__ import annotations

import logging
import secrets
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select, update

from . import audit, settings_store
from .config import config
from .db import get_engine, session_scope, utcnow
from .models import ExportJob, User
from .security import hash_password
from .services import notifications

log = logging.getLogger("open_p25.bootstrap")


def run_migrations() -> None:
    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.attributes["engine"] = get_engine()
    command.upgrade(cfg, "head")


def seed() -> None:
    for d in (config.data_dir, config.default_recordings_dir, config.exports_dir, config.tmp_dir):
        d.mkdir(parents=True, exist_ok=True)
    with session_scope() as db:
        if db.scalar(select(User.id).where(User.is_admin.is_(True)).limit(1)) is None:
            password = config.initial_admin_password or secrets.token_urlsafe(12)
            u = User(
                username=config.initial_admin_username.lower(),
                password_hash=hash_password(password),
                is_admin=True,
                can_scanner=True,
                can_recall=True,
                all_talkgroups=True,
                must_change_password=config.initial_admin_password is None,
                password_changed_at=utcnow(),
            )
            db.add(u)
            db.flush()
            audit.record(db, audit.SYSTEM, "user.create", "user", u.id, {"username": u.username, "initial_admin": True})
            if config.initial_admin_password is None:
                banner = "=" * 70
                log.warning(
                    "\n%s\n Open-P25 initial administrator created\n   username: %s\n   password: %s\n"
                    " Sign in and change this password. It will not be shown again.\n%s",
                    banner, u.username, password, banner,
                )
                (config.data_dir / "INITIAL_ADMIN_PASSWORD.txt").write_text(
                    f"username: {u.username}\npassword: {password}\n"
                    "Delete this file after signing in and changing the password.\n"
                )
        settings_store.load_all(db)
        notifications.ensure_vapid(db)
        # exports interrupted by a restart cannot resume
        db.execute(
            update(ExportJob)
            .where(ExportJob.status.in_(["queued", "running"]))
            .values(status="failed", error="Interrupted by application restart; please run it again.")
        )
