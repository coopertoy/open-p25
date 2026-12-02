from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from starlette.concurrency import run_in_threadpool

from .. import audit, serializers, settings_store
from ..config import APP_VERSION, config
from ..db import utcnow
from ..deps import DB, AdminUser, actor_for
from ..live import hub
from ..models import (
    ApiToken,
    AuditLog,
    AudioAsset,
    BackupRun,
    IngestEvent,
    NotificationEvent,
    PagingEvent,
    Radio,
    Talkgroup,
    TrafficGroup,
    Transmission,
    TranscriptionJob,
    User,
    UserSession,
)
from ..security import new_api_token, sha256_hex
from ..services import ingest, maintenance, operations, storage, transcription
from ..services.mcp_server import ALL_SCOPES, DEFAULT_SCOPES
from .recall import group_dict

router = APIRouter(prefix="/api/admin", tags=["admin-ops"])


def _op(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except operations.OpError as exc:
        raise HTTPException(exc.status, str(exc)) from None


# ----------------------------------------------------------------- settings
@router.get("/settings")
def get_settings(admin: AdminUser, db: DB) -> dict:
    values = settings_store.load_all(db)
    return {
        "values": {k: settings_store.redact(k, v) for k, v in values.items() if not k.startswith("push.vapid_private")},
        "secret_keys": sorted(settings_store.SECRET_KEYS),
    }


def _validate(key: str, value: Any) -> Any:
    default = settings_store.DEFAULTS[key]
    if key in ("push.vapid_public_key", "push.vapid_private_key"):
        raise HTTPException(400, f"{key} is managed automatically")
    if key == "whisper.temperature":
        if value in (None, ""):
            return None
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise HTTPException(400, "whisper.temperature must be a number") from None
        if not 0 <= v <= 1:
            raise HTTPException(400, "whisper.temperature must be between 0 and 1")
        return v
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise HTTPException(400, f"{key} must be true or false")
        return value
    if isinstance(default, int):
        try:
            v = int(value)
        except (TypeError, ValueError):
            raise HTTPException(400, f"{key} must be a whole number") from None
        if v < 0 or v > 10_000_000:
            raise HTTPException(400, f"{key} is out of range")
        if key.endswith("run_hour") and v > 23:
            raise HTTPException(400, f"{key} must be 0-23")
        return v
    if isinstance(default, list):
        if not isinstance(value, list) or len(value) > 1000:
            raise HTTPException(400, f"{key} must be a list")
        return value
    if isinstance(default, dict):
        if not isinstance(value, dict) or len(value) > 50:
            raise HTTPException(400, f"{key} must be an object")
        for k, v in value.items():
            if not isinstance(k, str) or not isinstance(v, (str, int, float, bool)) and v is not None:
                raise HTTPException(400, f"{key} values must be simple strings/numbers/booleans")
        return value
    if not isinstance(value, str) or len(value) > 2000:
        raise HTTPException(400, f"{key} must be text")
    value = value.strip()
    if key == "app.display_name" and not value:
        raise HTTPException(400, "Display name cannot be empty")
    if key == "app.timezone":
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(value)
        except Exception:  # noqa: BLE001
            raise HTTPException(400, "Unknown time zone (use an IANA name such as America/Chicago)") from None
    if key in ("whisper.base_url",) and value and not value.startswith(("http://", "https://", "tcp://", "wyoming://")):
        raise HTTPException(
            400, "Whisper address must start with http:// or https:// (or tcp://host:port for a Wyoming service)")
    if key in ("storage.recordings_dir", "backup.destination") and value:
        p = Path(value)
        if not p.is_absolute():
            raise HTTPException(400, f"{key} must be an absolute path inside the container")
    if key == "storage.recordings_dir" and value:
        p = Path(value)
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HTTPException(400, f"Cannot create recordings directory: {exc}") from None
        if not os.access(p, os.W_OK):
            raise HTTPException(400, "Recordings directory is not writable")
    if key in ("whisper.api_type",) and value not in ("openai", "asr_webservice", "wyoming"):
        raise HTTPException(400, "Unsupported Whisper API type")
    if key == "whisper.task" and value not in ("transcribe", "translate"):
        raise HTTPException(400, "Task must be transcribe or translate")
    if key == "tones.unrestricted_default" and value not in ("none", "all"):
        raise HTTPException(400, "Default must be 'none' or 'all'")
    if key == "app.default_theme" and value not in ("light", "dark", "system"):
        raise HTTPException(400, "Theme must be light, dark or system")
    return value


class SettingsIn(BaseModel):
    values: dict[str, Any]


@router.put("/settings")
def put_settings(body: SettingsIn, request: Request, admin: AdminUser, db: DB) -> dict:
    clean: dict[str, Any] = {}
    for k, v in body.values.items():
        if k not in settings_store.DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        if k in settings_store.SECRET_KEYS and v == "********":
            continue  # unchanged secret placeholder
        clean[k] = _validate(k, v)
    changed = settings_store.set_many(db, clean)
    if changed:
        audit.record(
            db, actor_for(admin, request), "settings.update", "settings", None,
            {k: {"before": settings_store.redact(k, o), "after": settings_store.redact(k, n)} for k, (o, n) in changed.items()},
        )
    db.commit()
    if any(k.startswith("whisper.") for k in changed):
        transcription.status.paused_until = None  # new settings: try again right away
        transcription.status.outage_failures = 0
        transcription.wake()
    return {"changed": sorted(changed)}


# ------------------------------------------------------------- integrations
def sdrtrunk_status() -> dict:
    s = ingest.stats
    stale = int(settings_store.get("sdrtrunk.stale_after_minutes") or 15)
    now = utcnow()
    if not settings_store.get("sdrtrunk.enabled"):
        state, msg = "disabled", "Ingestion is disabled."
    elif s.accepted == 0 and s.rejected_no_talkgroup:
        state, msg = "failing", (
            f"{s.rejected_no_talkgroup} upload(s) arrived without call data and were rejected; no calls stored yet. "
            "Connection tests can still pass. See the event log for details.")
    elif s.last_test_result and s.last_test_result != "ok" and (not s.last_call_at or s.last_test_at > s.last_call_at):
        state, msg = "failing", f"Last SDRTrunk connection test was {s.last_test_result}"
    elif s.last_call_at is None and s.last_test_at is None:
        state, msg = "waiting", "No calls received since Open-P25 started."
    elif s.last_call_at and now - s.last_call_at <= timedelta(minutes=stale):
        state, msg = "receiving", "Receiving calls from SDRTrunk."
    elif s.last_call_at is None:
        state, msg = "tested", "SDRTrunk connection test received; no calls yet."
    else:
        state, msg = "idle", f"No calls in the last {stale} minutes (radio traffic may simply be quiet)."
    return {
        "state": state,
        "message": msg,
        "accepted": s.accepted,
        "duplicates": s.duplicates,
        "rejected": s.rejected,
        "errors": s.errors,
        "last_call_at": serializers.iso(s.last_call_at),
        "last_test_at": serializers.iso(s.last_test_at),
        "tests": s.tests,
        "last_test_result": s.last_test_result,
        "rejected_no_talkgroup": s.rejected_no_talkgroup,
        "last_rejection": s.last_rejection,
        "last_rejection_at": serializers.iso(s.last_rejection_at),
        "last_error": s.last_error,
        "last_error_at": serializers.iso(s.last_error_at),
        "last_source": s.last_source,
        "storage_warning": s.storage_warning,
        "upload_path": "/api/call-upload",
        "api_key_required": bool(settings_store.get("sdrtrunk.api_key")),
    }


@router.get("/integrations/sdrtrunk")
def get_sdrtrunk(admin: AdminUser, db: DB, request: Request) -> dict:
    events = db.scalars(select(IngestEvent).order_by(IngestEvent.id.desc()).limit(50)).all()
    base = str(request.base_url).rstrip("/")
    return {
        **sdrtrunk_status(),
        "upload_url": f"{base}/api/call-upload",
        "events": [
            {"ts": serializers.iso(e.ts), "level": e.level, "message": e.message, "source": e.source,
             "details": e.details}
            for e in events
        ],
    }


def whisper_status() -> dict:
    s = transcription.status
    return {
        "state": s.state,
        "last_success_at": serializers.iso(s.last_success_at),
        "last_error": s.last_error,
        "last_error_at": serializers.iso(s.last_error_at),
        "running": s.running,
        "queue": transcription.queue_counts(),
        "paused_until": serializers.iso(s.paused_until),
        "outage_failures": s.outage_failures,
        "unsupported_options": transcription.unsupported_configured(settings_store.get_many("whisper.")),
        "supported_options": {k: sorted(v) for k, v in transcription.SUPPORTED_OPTIONS.items()},
    }


@router.get("/integrations/whisper")
def get_whisper(admin: AdminUser, db: DB) -> dict:
    failed = db.scalars(
        select(TranscriptionJob).where(TranscriptionJob.status.in_(["failed", "queued"]))
        .where(TranscriptionJob.last_error.is_not(None)).order_by(TranscriptionJob.updated_at.desc()).limit(25)
    ).all()
    return {
        **whisper_status(),
        "recent_errors": [
            {"transmission_id": j.transmission_id, "status": j.status, "attempts": j.attempts, "error": j.last_error,
             "next_attempt_at": serializers.iso(j.next_attempt_at)}
            for j in failed
        ],
    }


class WhisperTestIn(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


@router.post("/integrations/whisper/test")
async def test_whisper(body: WhisperTestIn, request: Request, admin: AdminUser) -> dict:
    cfg = settings_store.get_many("whisper.")
    for k, v in body.values.items():
        if k.startswith("whisper.") and k in settings_store.DEFAULTS:
            if k in settings_store.SECRET_KEYS and v == "********":
                continue
            cfg[k] = v
    return await run_in_threadpool(transcription.test_connection, cfg)


class RequeueIn(BaseModel):
    transmission_ids: list[int] | None = Field(None, max_length=5000)
    failed_only: bool = False
    start: str | None = None
    end: str | None = None


@router.post("/integrations/whisper/requeue")
def requeue(body: RequeueIn, request: Request, admin: AdminUser, db: DB) -> dict:
    ids = body.transmission_ids
    if ids is None and (body.start or body.end):
        from ..services.search import _parse_dt

        stmt = select(Transmission.id)
        if body.start:
            stmt = stmt.where(Transmission.started_at >= _parse_dt(body.start))
        if body.end:
            stmt = stmt.where(Transmission.started_at < _parse_dt(body.end))
        ids = list(db.scalars(stmt.limit(100000)))
    n = transcription.requeue(ids, failed_only=body.failed_only)
    audit.record(db, actor_for(admin, request), "transcription.requeue", "transcription", None,
                 {"count": n, "failed_only": body.failed_only, "range": [body.start, body.end]})
    db.commit()
    return {"queued": n}


# --------------------------------------------------- recordings/transcripts
class IdsIn(BaseModel):
    transmission_ids: list[int] = Field(min_length=1, max_length=5000)


class ProtectIn(IdsIn):
    protected: bool


@router.post("/recordings/protect")
def protect(body: ProtectIn, request: Request, admin: AdminUser, db: DB) -> dict:
    n = operations.set_protected(db, actor_for(admin, request), body.transmission_ids, body.protected)
    db.commit()
    return {"changed": n}


class DeleteIn(IdsIn):
    reason: str = Field(min_length=3, max_length=500)
    confirm: str


@router.post("/recordings/delete")
def delete_recordings(body: DeleteIn, request: Request, admin: AdminUser) -> dict:
    if body.confirm != "DELETE":
        raise HTTPException(400, "Type DELETE to confirm permanent deletion.")
    try:
        n = maintenance.delete_transmissions(body.transmission_ids, actor_for(admin, request), body.reason)
    except maintenance.ProtectedError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"deleted": n}


class TranscriptIn(BaseModel):
    text: str = Field(max_length=20000)


@router.put("/transcripts/{tx_id}")
def correct_transcript(tx_id: int, body: TranscriptIn, request: Request, admin: AdminUser, db: DB) -> dict:
    tr = _op(operations.correct_transcript, db, actor_for(admin, request), tx_id, body.text)
    db.commit()
    return {"text": tr.text, "original_text": tr.original_text, "corrected_at": serializers.iso(tr.corrected_at)}


# ------------------------------------------------------------ traffic groups
class GroupIn(BaseModel):
    title: str | None = Field(None, max_length=200)
    address: str | None = Field(None, max_length=300)
    case_number: str | None = Field(None, max_length=100)
    notes: str | None = Field(None, max_length=5000)
    transmission_ids: list[int] | None = Field(None, max_length=5000)


@router.post("/groups")
def create_group(body: GroupIn, request: Request, admin: AdminUser, db: DB) -> dict:
    g = _op(operations.create_group, db, actor_for(admin, request), body.title or "", body.address,
            body.case_number, body.notes, body.transmission_ids)
    db.commit()
    return group_dict(g)


@router.patch("/groups/{gid}")
def update_group(gid: int, body: GroupIn, request: Request, admin: AdminUser, db: DB) -> dict:
    changes = body.model_dump(exclude_unset=True)
    changes.pop("transmission_ids", None)
    g = _op(operations.update_group, db, actor_for(admin, request), gid, **changes)
    db.commit()
    return group_dict(g)


@router.delete("/groups/{gid}")
def delete_group(gid: int, request: Request, admin: AdminUser, db: DB) -> dict:
    _op(operations.delete_group, db, actor_for(admin, request), gid)
    db.commit()
    return {"ok": True}


@router.post("/groups/{gid}/transmissions")
def add_group_tx(gid: int, body: IdsIn, request: Request, admin: AdminUser, db: DB) -> dict:
    n = _op(operations.add_to_group, db, actor_for(admin, request), gid, body.transmission_ids)
    db.commit()
    return {"added": n}


@router.post("/groups/{gid}/transmissions/remove")
def remove_group_tx(gid: int, body: IdsIn, request: Request, admin: AdminUser, db: DB) -> dict:
    n = _op(operations.remove_from_group, db, actor_for(admin, request), gid, body.transmission_ids)
    db.commit()
    return {"removed": n}


# ------------------------------------------------------------------ storage
def storage_status(db) -> dict:
    root = storage.recordings_dir()
    try:
        free, total = storage.free_space(root)
        available = True
    except OSError:
        free = total = 0
        available = False
    writable = root.is_dir() and os.access(root, os.W_OK)
    used = db.scalar(select(func.coalesce(func.sum(AudioAsset.size_bytes), 0)))
    return {
        "recordings_dir": str(root),
        "available": available,
        "writable": writable,
        "free_bytes": free,
        "total_bytes": total,
        "recordings_bytes": used,
        "recording_count": db.scalar(select(func.count(Transmission.id))),
        "protected_count": db.scalar(select(func.count(Transmission.id)).where(Transmission.protected.is_(True))),
        "oldest": serializers.iso(db.scalar(select(func.min(Transmission.started_at)))),
        "warning": storage.check_capacity(root) if available else "Recording storage is unavailable",
        "retention_days": settings_store.get("retention.recordings_days"),
        "database_bytes": config.db_path.stat().st_size if config.db_path.exists() else 0,
    }


@router.get("/storage")
def get_storage(admin: AdminUser, db: DB) -> dict:
    return storage_status(db)


@router.post("/retention/run")
async def run_retention(request: Request, admin: AdminUser, db: DB) -> dict:
    audit.record(db, actor_for(admin, request), "retention.run_manual", "system", None)
    db.commit()
    return await run_in_threadpool(maintenance.run_retention)


# ------------------------------------------------------------------ backups
def backup_dict(b: BackupRun) -> dict:
    return {
        "id": b.id,
        "trigger": b.trigger,
        "started_at": serializers.iso(b.started_at),
        "finished_at": serializers.iso(b.finished_at),
        "status": b.status,
        "file": Path(b.path).name if b.path else None,
        "size_bytes": b.size_bytes,
        "error": b.error,
    }


@router.get("/backups")
def list_backups(admin: AdminUser, db: DB) -> dict:
    dest = settings_store.get("backup.destination")
    return {
        "destination_problem": maintenance.backup_destination_problem(dest),
        "items": [backup_dict(b) for b in db.scalars(select(BackupRun).order_by(BackupRun.id.desc()).limit(50))],
    }


@router.post("/backups/run")
async def backup_now(request: Request, admin: AdminUser) -> dict:
    run = await run_in_threadpool(maintenance.run_backup, "manual", actor_for(admin, request))
    return backup_dict(run)


# -------------------------------------------------------------------- audit
@router.get("/audit")
def list_audit(admin: AdminUser, db: DB, actor: str = "", action: str = "", target_type: str = "",
               start: str = "", end: str = "", limit: int = 100, offset: int = 0) -> dict:
    from ..services.search import _parse_dt

    stmt = select(AuditLog)
    if actor:
        stmt = stmt.where(AuditLog.actor == actor.strip().lower()[:100])
    if action:
        stmt = stmt.where(AuditLog.action.like(action.strip()[:80].replace("%", "") + "%"))
    if target_type:
        stmt = stmt.where(AuditLog.target_type == target_type[:40])
    try:
        if start:
            stmt = stmt.where(AuditLog.ts >= _parse_dt(start))
        if end:
            stmt = stmt.where(AuditLog.ts < _parse_dt(end))
    except ValueError:
        raise HTTPException(400, "Invalid date") from None
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(AuditLog.id.desc()).limit(min(limit, 500)).offset(offset)).all()
    return {
        "total": total,
        "items": [
            {"id": a.id, "ts": serializers.iso(a.ts), "actor_type": a.actor_type, "actor": a.actor, "action": a.action,
             "target_type": a.target_type, "target_id": a.target_id, "result": a.result, "details": a.details, "ip": a.ip}
            for a in rows
        ],
    }


# ---------------------------------------------------------------- MCP tokens
def token_dict(t: ApiToken) -> dict:
    return {
        "id": t.id,
        "name": t.name,
        "prefix": t.prefix,
        "scopes": t.scopes,
        "created_at": serializers.iso(t.created_at),
        "created_by": t.created_by,
        "last_used_at": serializers.iso(t.last_used_at),
        "revoked_at": serializers.iso(t.revoked_at),
        "status": "revoked" if t.revoked_at else "active",
    }


@router.get("/mcp/tokens")
def list_tokens(admin: AdminUser, db: DB, request: Request) -> dict:
    base = str(request.base_url).rstrip("/")
    return {
        "enabled": settings_store.get("mcp.enabled"),
        "endpoint": f"{base}/mcp",
        "all_scopes": ALL_SCOPES,
        "default_scopes": DEFAULT_SCOPES,
        "items": [token_dict(t) for t in db.scalars(select(ApiToken).order_by(ApiToken.id.desc()))],
    }


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scopes: list[str] = Field(default_factory=lambda: list(DEFAULT_SCOPES))


def _scopes(scopes: list[str]) -> list[str]:
    bad = [s for s in scopes if s not in ALL_SCOPES]
    if bad:
        raise HTTPException(400, f"Unknown scope(s): {bad}")
    return sorted(set(scopes))


@router.post("/mcp/tokens")
def create_token(body: TokenIn, request: Request, admin: AdminUser, db: DB) -> dict:
    secret, prefix = new_api_token()
    t = ApiToken(name=body.name.strip(), prefix=prefix, token_hash=sha256_hex(secret), scopes=_scopes(body.scopes),
                 created_by=admin.username)
    db.add(t)
    db.flush()
    audit.record(db, actor_for(admin, request), "mcp.token_create", "api_token", t.id,
                 {"name": t.name, "scopes": t.scopes})
    db.commit()
    return {**token_dict(t), "token": secret}


class TokenScopesIn(BaseModel):
    scopes: list[str]


@router.patch("/mcp/tokens/{tid}")
def update_token(tid: int, body: TokenScopesIn, request: Request, admin: AdminUser, db: DB) -> dict:
    t = db.get(ApiToken, tid)
    if t is None:
        raise HTTPException(404, "Token not found")
    new = _scopes(body.scopes)
    audit.record(db, actor_for(admin, request), "mcp.token_scopes", "api_token", t.id, {"before": t.scopes, "after": new})
    t.scopes = new
    db.commit()
    return token_dict(t)


@router.post("/mcp/tokens/{tid}/revoke")
def revoke_token(tid: int, request: Request, admin: AdminUser, db: DB) -> dict:
    t = db.get(ApiToken, tid)
    if t is None:
        raise HTTPException(404, "Token not found")
    if not t.revoked_at:
        t.revoked_at = utcnow()
        audit.record(db, actor_for(admin, request), "mcp.token_revoke", "api_token", t.id, {"name": t.name})
    db.commit()
    return token_dict(t)


@router.post("/mcp/tokens/{tid}/rotate")
def rotate_token(tid: int, request: Request, admin: AdminUser, db: DB) -> dict:
    old = db.get(ApiToken, tid)
    if old is None:
        raise HTTPException(404, "Token not found")
    secret, prefix = new_api_token()
    new = ApiToken(name=old.name, prefix=prefix, token_hash=sha256_hex(secret), scopes=old.scopes,
                   created_by=admin.username, rotated_from_id=old.id)
    old.revoked_at = old.revoked_at or utcnow()
    db.add(new)
    db.flush()
    audit.record(db, actor_for(admin, request), "mcp.token_rotate", "api_token", new.id, {"replaced": old.id})
    db.commit()
    return {**token_dict(new), "token": secret}


# ------------------------------------------------------------ notifications
@router.get("/notifications")
def list_notifications(admin: AdminUser, db: DB, limit: int = 100) -> dict:
    rows = db.scalars(select(NotificationEvent).order_by(NotificationEvent.id.desc()).limit(min(limit, 500))).all()
    return {
        "items": [
            {"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "audience": n.audience,
             "created_at": serializers.iso(n.created_at), "push_sent": n.push_sent, "push_failed": n.push_failed,
             "transmission_id": n.transmission_id, "paging_event_id": n.paging_event_id}
            for n in rows
        ]
    }


# ---------------------------------------------------------------- dashboard
@router.get("/dashboard")
def dashboard(admin: AdminUser, db: DB) -> dict:
    now = utcnow()
    day = now - timedelta(hours=24)
    conns = hub.connections()
    online_users = sorted({c.username for c in conns})
    recent = db.scalars(select(Transmission).order_by(Transmission.started_at.desc()).limit(15)).unique()
    return {
        "version": APP_VERSION,
        "sdrtrunk": sdrtrunk_status(),
        "whisper": whisper_status(),
        "storage": storage_status(db),
        "counts": {
            "transmissions_24h": db.scalar(select(func.count(Transmission.id)).where(Transmission.started_at >= day)),
            "talkgroups": db.scalar(select(func.count(Talkgroup.id))),
            "unnamed_talkgroups": db.scalar(select(func.count(Talkgroup.id)).where(Talkgroup.name.is_(None))),
            "radios": db.scalar(select(func.count(Radio.id))),
            "unnamed_radios": db.scalar(select(func.count(Radio.id)).where(Radio.alias.is_(None))),
            "users": db.scalar(select(func.count(User.id)).where(User.kind == "user")),
            "devices": db.scalar(select(func.count(User.id)).where(User.kind == "device")),
            "sessions": db.scalar(select(func.count(UserSession.id))),
            "groups": db.scalar(select(func.count(TrafficGroup.id))),
            "paging_24h": db.scalar(
                select(func.count(PagingEvent.id)).where(PagingEvent.detected_at >= day, PagingEvent.status == "recognized")
            ),
            "unknown_tones_unreviewed": db.scalar(
                select(func.count(PagingEvent.id)).where(PagingEvent.status == "unknown", PagingEvent.reviewed.is_(False))
            ),
        },
        "active_users": online_users,
        "live_connections": len(conns),
        "recent_transmissions": [serializers.transmission(t) for t in recent],
        "recent_paging": [
            serializers.paging_event(e)
            for e in db.scalars(select(PagingEvent).order_by(PagingEvent.detected_at.desc()).limit(8)).unique()
        ],
        "tasks": {
            k: {"last_run_at": serializers.iso(v.last_run_at), "ok": v.last_ok, "message": v.last_message}
            for k, v in maintenance.tasks.items()
        },
        "last_backup": (lambda b: backup_dict(b) if b else None)(
            db.scalar(select(BackupRun).order_by(BackupRun.id.desc()))
        ),
    }


# -------------------------------------------------------------- diagnostics
@router.post("/diagnostics")
async def diagnostics(request: Request, admin: AdminUser, db: DB) -> dict:
    checks: list[dict] = []

    def add(name: str, ok: bool | None, detail: str, suggestion: str | None = None) -> None:
        checks.append({"name": name, "status": "ok" if ok else ("warning" if ok is None else "error"),
                       "detail": detail, "suggestion": suggestion if not ok else None})

    # database
    try:
        res = db.execute(text("PRAGMA quick_check")).scalar()
        add("Database", res == "ok", f"SQLite quick_check: {res}; file {config.db_path.name}",
            "Restore the database from the most recent backup (see docs/BACKUP_RESTORE.md).")
    except Exception as exc:  # noqa: BLE001
        add("Database", False, f"Database error: {exc}", "Check that the /data volume is mounted and not full.")

    # storage
    st = storage_status(db)
    add("Recording storage", st["available"] and st["writable"] and not st["warning"],
        f"{st['recordings_dir']}: {'writable' if st['writable'] else 'NOT writable'}, "
        f"{st['free_bytes'] // (1024**3)} GB free of {st['total_bytes'] // (1024**3)} GB"
        + (f". {st['warning']}" if st["warning"] else ""),
        "Check the Unraid volume mapping for the recordings path, its permissions and free space.")
    data_ok = os.access(config.data_dir, os.W_OK)
    add("Application data folder", data_ok, f"{config.data_dir} {'is' if data_ok else 'is NOT'} writable",
        "The /data volume must be mapped and writable by the container user.")

    # sdrtrunk
    sd = sdrtrunk_status()
    add("SDRTrunk ingestion", {"receiving": True, "idle": None, "waiting": None, "tested": None}.get(sd["state"], False),
        f"{sd['message']} Since start-up: {sd['accepted']} calls stored, {sd['duplicates']} duplicates, "
        f"{sd['rejected']} rejected, {sd['errors']} storage errors; {sd['tests']} connection tests"
        + (f" (last: {sd['last_test_result']})" if sd["last_test_result"] else "") + "."
        + (f" Last rejection: {sd['last_rejection']}." if sd["last_rejection"] else "")
        + (f" Last error: {sd['last_error']}" if sd["last_error"] else ""),
        "A passing connection test alone does not prove calls arrive: check that 'calls stored' increases. "
        "In SDRTrunk, open Streaming, add an 'Rdio Scanner' stream whose URL is this server's /api/call-upload, "
        "set the API key to match Open-P25 (if one is configured), and assign the stream to your aliases. "
        "Use SDRTrunk's test button: Open-P25 records a successful test.")

    # whisper
    cfg = settings_store.get_many("whisper.")
    if not cfg["whisper.enabled"]:
        add("Whisper transcription", None, "Transcription is disabled.", "Enable it under Integrations → Whisper.")
    else:
        result = await run_in_threadpool(transcription.test_connection, cfg)
        q = transcription.queue_counts()
        add("Whisper transcription", result["ok"],
            f"{result['message']} Queue: {q['queued']} queued, {q['running']} running, {q['failed']} failed.",
            "Check the Whisper service URL and that the service container is running and reachable from Open-P25.")

    # background tasks
    for name, t in maintenance.tasks.items():
        if name == "transcription":
            continue
        if t.last_run_at is None:
            add(f"Background task: {name}", None, "Has not run since start-up.", None)
        else:
            add(f"Background task: {name}", bool(t.last_ok), f"Last run {serializers.iso(t.last_run_at)}: {t.last_message}",
                "Review the message above; for backups confirm the destination folder is mapped and writable.")
    bp = maintenance.backup_destination_problem(settings_store.get("backup.destination"))
    if settings_store.get("backup.enabled"):
        add("Backup destination", bp is None, bp or "Backup destination is writable.",
            "Map a directory on the Unraid array (not appdata) into the container and set it as the destination.")
    else:
        add("Backups", None, "Scheduled backups are disabled.", "Enable scheduled backups under Storage & Backups.")

    # live connections
    add("Live connections", True, f"{len(hub.connections())} WebSocket client(s) connected.", None)
    mcp_on = settings_store.get("mcp.enabled")
    active_tokens = db.scalar(select(func.count(ApiToken.id)).where(ApiToken.revoked_at.is_(None)))
    add("MCP server", None if not mcp_on else bool(active_tokens),
        f"MCP is {'enabled' if mcp_on else 'disabled'}; {active_tokens} active token(s).",
        "Create a token under MCP Server to allow an external client to connect." if mcp_on else None)
    audit.record(db, actor_for(admin, request), "diagnostics.run", "system", None)
    db.commit()
    return {"ran_at": serializers.iso(utcnow()), "checks": checks}
