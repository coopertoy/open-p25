"""Retention, deletion and backups."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, func, select

from .. import audit, settings_store
from ..audit import SYSTEM, Actor
from ..config import APP_VERSION, config
from ..db import session_scope, utcnow
from ..models import (
    AuditLog,
    AudioAsset,
    BackupRun,
    ExportJob,
    IngestEvent,
    NotificationEvent,
    Transmission,
)
from . import search, storage

log = logging.getLogger("open_p25.maintenance")


@dataclass
class TaskState:
    name: str
    last_run_at: datetime | None = None
    last_ok: bool | None = None
    last_message: str | None = None


tasks: dict[str, TaskState] = {
    "retention": TaskState("retention"),
    "backup": TaskState("backup"),
    "transcription": TaskState("transcription"),
}


class ProtectedError(Exception):
    pass


def delete_transmissions(ids: list[int], actor: Actor, reason: str, *, allow_protected: bool = False) -> int:
    """Delete DB records and original audio for the given transmissions."""
    if not ids:
        return 0
    files: list[str] = []
    with session_scope() as db:
        rows = db.scalars(select(Transmission).where(Transmission.id.in_(ids))).unique().all()
        if not allow_protected and any(r.protected for r in rows):
            raise ProtectedError("one or more recordings are protected; unprotect them first")
        found = [r.id for r in rows]
        for r in rows:
            files.extend(a.path for a in r.audio)
        search.remove_from_index(db, found)
        db.execute(
            NotificationEvent.__table__.update()
            .where(NotificationEvent.transmission_id.in_(found))
            .values(transmission_id=None)
        )
        for r in rows:
            db.delete(r)
        audit.record(
            db, actor, "recording.delete", "transmission", None,
            {"count": len(found), "ids": found[:200], "reason": reason},
        )
    for f in files:
        storage.delete_file(f)
    return len(found)


def run_retention() -> dict[str, int]:
    s = settings_store.get_many("retention.")
    result = {"recordings": 0, "audit": 0, "exports": 0, "ingest_events": 0}
    now = utcnow()
    days = int(s["retention.recordings_days"] or 0)
    if days > 0:
        cutoff = now - timedelta(days=days)
        while True:
            with session_scope() as db:
                ids = list(
                    db.scalars(
                        select(Transmission.id)
                        .where(Transmission.started_at < cutoff, Transmission.protected.is_(False))
                        .limit(500)
                    )
                )
            if not ids:
                break
            # allow_protected=False re-checks inside the transaction
            try:
                result["recordings"] += delete_transmissions(
                    ids, SYSTEM, f"retention: older than {days} days"
                )
            except ProtectedError:
                continue
    adays = int(s["retention.audit_days"] or 0)
    with session_scope() as db:
        if adays > 0:
            res = db.execute(delete(AuditLog).where(AuditLog.ts < now - timedelta(days=adays)))
            result["audit"] = res.rowcount or 0
        db.execute(delete(IngestEvent).where(IngestEvent.ts < now - timedelta(days=30)))
        edays = int(s["retention.exports_days"] or 0)
        if edays > 0:
            old = db.scalars(select(ExportJob).where(ExportJob.created_at < now - timedelta(days=edays))).all()
            for job in old:
                if job.file_path:
                    storage.delete_file(job.file_path)
                db.delete(job)
            result["exports"] = len(old)
        audit.record(db, SYSTEM, "retention.run", "system", None, result)
    tasks["retention"].last_run_at, tasks["retention"].last_ok = now, True
    tasks["retention"].last_message = json.dumps(result)
    return result


# ------------------------------------------------------------------ backups
def backup_destination_problem(dest: str) -> str | None:
    if not dest:
        return "No backup destination configured."
    p = Path(dest)
    if not p.is_absolute():
        return "Backup destination must be an absolute path (a directory mapped from the Unraid host)."
    if not p.is_dir():
        return f"Backup destination {dest} does not exist inside the container. Map a host directory to it."
    if not os.access(p, os.W_OK):
        return f"Backup destination {dest} is not writable."
    try:
        if p.resolve() == config.data_dir or config.data_dir in p.resolve().parents:
            return "Backup destination is inside the application data folder; choose a separate host directory."
    except OSError:
        pass
    return None


def run_backup(trigger: str, actor: Actor = SYSTEM) -> BackupRun:
    dest = settings_store.get("backup.destination")
    with session_scope() as db:
        run = BackupRun(trigger=trigger)
        db.add(run)
        db.flush()
        run_id = run.id
    problem = backup_destination_problem(dest)
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    final = Path(dest) / f"open-p25-backup-{stamp}.db" if not problem else None
    error = problem
    size = None
    if final is not None:
        tmp = final.with_suffix(".db.part")
        try:
            src = sqlite3.connect(str(config.db_path))
            dst = sqlite3.connect(str(tmp))
            with dst:
                src.backup(dst)
            dst.close()
            src.close()
            chk = sqlite3.connect(str(tmp))
            ok = chk.execute("PRAGMA integrity_check").fetchone()[0]
            chk.close()
            if ok != "ok":
                raise RuntimeError(f"integrity check failed: {ok}")
            os.replace(tmp, final)
            with session_scope() as db:
                counts = {
                    "transmissions": db.scalar(select(func.count(Transmission.id))),
                    "audio_bytes": db.scalar(select(func.coalesce(func.sum(AudioAsset.size_bytes), 0))),
                }
            manifest = {
                "app": "open-p25",
                "version": APP_VERSION,
                "created_at": utcnow().isoformat() + "Z",
                "database_file": final.name,
                "includes_audio": False,
                "note": "Database and configuration only. Original audio files are NOT included; back up the "
                "recordings directory separately (see docs/BACKUP_RESTORE.md).",
                "recordings_dir": str(storage.recordings_dir()),
                "counts": counts,
            }
            final.with_suffix(".json").write_text(json.dumps(manifest, indent=2))
            size = final.stat().st_size
        except Exception as exc:  # noqa: BLE001
            error = f"Backup failed: {exc}"
            Path(str(tmp)).unlink(missing_ok=True)
            if final.exists():
                final.unlink(missing_ok=True)
    with session_scope() as db:
        run = db.get(BackupRun, run_id)
        run.finished_at = utcnow()
        run.status = "failed" if error else "ok"
        run.error = error
        run.path = str(final) if final and not error else None
        run.size_bytes = size
        audit.record(
            db, actor, "backup.run", "backup", run_id,
            {"trigger": trigger, "status": run.status, "error": error, "file": final.name if final else None},
            result="error" if error else "ok",
        )
    if not error:
        prune_backups(dest, int(settings_store.get("backup.keep") or 0))
    tasks["backup"].last_run_at, tasks["backup"].last_ok = utcnow(), not error
    tasks["backup"].last_message = error or f"Backup written: {final.name if final else ''}"
    with session_scope() as db:
        return db.get(BackupRun, run_id)


def prune_backups(dest: str, keep: int) -> None:
    if keep <= 0:
        return
    files = sorted(Path(dest).glob("open-p25-backup-*.db"))
    for old in files[:-keep]:
        old.unlink(missing_ok=True)
        old.with_suffix(".json").unlink(missing_ok=True)


def backup_due(now: datetime) -> bool:
    s = settings_store.get_many("backup.")
    if not s["backup.enabled"]:
        return False
    with session_scope() as db:
        last = db.scalar(select(BackupRun).where(BackupRun.trigger == "schedule").order_by(BackupRun.id.desc()))
        last_started = last.started_at if last else None
    interval = max(1, int(s["backup.interval_hours"] or 24))
    if last_started is None:
        return interval < 24 or now.hour == int(s["backup.run_hour"])
    if interval >= 24:
        return now - last_started >= timedelta(hours=interval - 1) and now.hour == int(s["backup.run_hour"])
    return now - last_started >= timedelta(hours=interval)


async def scheduler() -> None:
    last_retention_day = None
    while True:
        await asyncio.sleep(60)
        now = utcnow()
        try:
            run_hour = int(settings_store.get("retention.run_hour"))
            if now.hour == run_hour and last_retention_day != now.date():
                last_retention_day = now.date()
                await asyncio.to_thread(run_retention)
        except Exception as exc:  # noqa: BLE001
            tasks["retention"].last_ok, tasks["retention"].last_message = False, str(exc)
            log.exception("retention failed")
        try:
            if await asyncio.to_thread(backup_due, now):
                await asyncio.to_thread(run_backup, "schedule")
        except Exception as exc:  # noqa: BLE001
            tasks["backup"].last_ok, tasks["backup"].last_message = False, str(exc)
            log.exception("backup failed")
