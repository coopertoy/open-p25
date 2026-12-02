"""Administrator-managed application settings stored in the database."""
from __future__ import annotations

import copy
import threading
from typing import Any

from sqlalchemy.orm import Session

from .models import Setting

DEFAULTS: dict[str, Any] = {
    # general
    "app.display_name": "Open-P25",
    "app.default_theme": "system",
    "app.timezone": "UTC",  # used for report/export timestamps
    # passwords
    "password.min_length": 10,
    "password.require_mixed_case": False,
    "password.require_digit": True,
    "password.require_symbol": False,
    # SDRTrunk ingest (SDRTrunk "Rdio Scanner" streaming output posts to us)
    "sdrtrunk.enabled": True,
    "sdrtrunk.api_key": "",  # empty = accept any key
    "sdrtrunk.allowed_ips": [],  # empty = any
    "sdrtrunk.stale_after_minutes": 15,
    # storage / retention
    "storage.recordings_dir": "",  # empty = <data>/recordings
    "storage.warn_free_percent": 10,
    "storage.min_free_mb": 500,
    "retention.recordings_days": 90,  # 0 = keep forever
    "retention.audit_days": 365,  # 0 = keep forever
    "retention.exports_days": 7,
    "retention.run_hour": 3,
    # whisper
    "whisper.enabled": False,
    "whisper.api_type": "openai",  # openai | asr_webservice
    "whisper.base_url": "",
    "whisper.model": "",
    "whisper.language": "",
    "whisper.task": "transcribe",
    "whisper.prompt": "",
    "whisper.temperature": None,
    "whisper.extra_options": {},
    "whisper.concurrency": 1,
    "whisper.timeout_seconds": 120,
    "whisper.max_attempts": 5,  # recording-specific failures only; outages never count. 0 = unlimited
    "whisper.retry_base_seconds": 30,
    "whisper.retry_max_seconds": 900,
    "whisper.min_duration_ms": 0,
    "whisper.api_key": "",
    # two-tone
    "tones.enabled": True,
    "tones.monitor_new_talkgroups": True,  # newly heard talkgroups get tone detection switched on
    "tones.preroll_seconds": 10,
    "tones.postroll_seconds": 120,
    "tones.min_tone_a_ms": 600,
    "tones.min_tone_b_ms": 1500,
    "tones.unrestricted_default": "none",  # none | all  (used when no radio ID groups selected)
    "tones.association_group_ids": [],
    "tones.association_same_talkgroup_only": True,
    # backups
    "backup.enabled": False,
    "backup.destination": "",
    "backup.interval_hours": 24,
    "backup.run_hour": 2,
    "backup.keep": 14,
    # mcp
    "mcp.enabled": False,
    "mcp.max_results": 200,
    # notifications
    "notifications.talkgroup_cooldown_seconds": 60,
    # push notifications (VAPID keys generated on first start)
    "push.vapid_public_key": "",
    "push.vapid_private_key": "",
    "push.subject": "mailto:admin@localhost",
}

SECRET_KEYS = {"sdrtrunk.api_key", "whisper.api_key", "push.vapid_private_key"}

_cache: dict[str, Any] = {}
_lock = threading.Lock()


def load_all(db: Session) -> dict[str, Any]:
    values = copy.deepcopy(DEFAULTS)
    for row in db.query(Setting).all():
        values[row.key] = row.value
    with _lock:
        _cache.clear()
        _cache.update(values)
    return values


def get(key: str, db: Session | None = None) -> Any:
    with _lock:
        if key in _cache:
            return copy.deepcopy(_cache[key])
    if db is not None:
        row = db.get(Setting, key)
        if row is not None:
            return row.value
    return copy.deepcopy(DEFAULTS.get(key))


def get_many(prefix: str) -> dict[str, Any]:
    with _lock:
        src = _cache if _cache else DEFAULTS
        return {k: copy.deepcopy(v) for k, v in src.items() if k.startswith(prefix)}


def set_many(db: Session, values: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
    """Persist values; returns {key: (old, new)} for keys that changed."""
    changed: dict[str, tuple[Any, Any]] = {}
    for key, new in values.items():
        if key not in DEFAULTS:
            raise KeyError(key)
        row = db.get(Setting, key)
        old = row.value if row is not None else DEFAULTS[key]
        if old == new:
            continue
        if row is None:
            db.add(Setting(key=key, value=new))
        else:
            row.value = new
        changed[key] = (old, new)
    db.flush()
    with _lock:
        for k, (_o, n) in changed.items():
            _cache[k] = n
    return changed


def redact(key: str, value: Any) -> Any:
    if key in SECRET_KEYS:
        return "********" if value else ""
    return value
