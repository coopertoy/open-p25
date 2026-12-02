"""SDRTrunk call ingestion.

SDRTrunk does not expose an inbound REST API. Its supported integration for
third-party call servers is the "Rdio Scanner" streaming output, which POSTs
each completed call (original audio file + metadata) as multipart/form-data
to a configured URL. Open-P25 implements that call-upload contract:

  fields: key, system, dateTime (epoch seconds), talkgroup, source,
          frequency (Hz), talkerAlias, talkgroupLabel, talkgroupGroup,
          systemLabel, patches, audioName, audio (file)
  success body:  "Call imported successfully."
  duplicate:     "duplicate call rejected"   (SDRTrunk will not resend)
  connection test (test=1): "incomplete call data: no talkgroup"

SDRTrunk keeps failed uploads in its own replay queue and resends them, so
duplicates are detected with a content-derived key.
"""
from __future__ import annotations

import hashlib
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import settings_store
from ..db import session_scope, utcnow
from ..models import (
    AudioAsset,
    IngestEvent,
    Radio,
    RadioSystem,
    Talkgroup,
    Transmission,
    TranscriptionJob,
)
from . import storage

log = logging.getLogger("open_p25.ingest")

MSG_OK = "Call imported successfully."
MSG_DUP = "duplicate call rejected"
MSG_TEST = "incomplete call data: no talkgroup"

_dir_lock = threading.Lock()


@dataclass
class IngestStats:
    accepted: int = 0
    duplicates: int = 0
    rejected: int = 0
    errors: int = 0
    tests: int = 0
    rejected_no_talkgroup: int = 0
    last_call_at: datetime | None = None
    last_test_at: datetime | None = None
    last_test_result: str | None = None
    last_rejection: str | None = None
    last_rejection_at: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None
    last_source: str | None = None
    storage_warning: str | None = None


stats = IngestStats()


@dataclass
class IngestResult:
    status_code: int
    body: str
    transmission_id: int | None = None
    duplicate: bool = False


def _int(value: Any) -> int | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def _str(value: Any, limit: int = 200) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s[:limit] if s else None


def record_event(level: str, message: str, source: str | None, details: dict | None = None) -> None:
    try:
        with session_scope() as db:
            db.add(IngestEvent(level=level, message=message, source=source, details=details))
    except Exception:  # noqa: BLE001
        log.exception("could not record ingest event")


def _get_or_create_directory(
    db: Session, system_key: str, system_label: str | None, tgid: int, tg_label: str | None,
    tg_group: str | None, radio_id: int | None, talker_alias: str | None, now: datetime,
) -> tuple[RadioSystem, Talkgroup, Radio | None]:
    with _dir_lock:
        system = db.scalar(select(RadioSystem).where(RadioSystem.source_system_id == system_key))
        if system is None:
            system = RadioSystem(source_system_id=system_key, source_label=system_label)
            db.add(system)
            db.flush()
        system.last_seen_at = now
        if system_label and system.source_label != system_label:
            system.source_label = system_label

        tg = db.scalar(select(Talkgroup).where(Talkgroup.system_id == system.id, Talkgroup.tgid == tgid))
        if tg is None:
            # Placeholder: no display name yet; the numeric ID is shown until an admin names it.
            tg = Talkgroup(system_id=system.id, tgid=tgid,
                           tone_monitor=bool(settings_store.get("tones.monitor_new_talkgroups")))
            db.add(tg)
            db.flush()
        tg.last_seen_at = now
        if tg_label:
            tg.source_label = tg_label
        if tg_group:
            tg.source_group = tg_group

        radio = None
        if radio_id:
            radio = db.scalar(select(Radio).where(Radio.system_id == system.id, Radio.radio_id == radio_id))
            if radio is None:
                radio = Radio(system_id=system.id, radio_id=radio_id)
                db.add(radio)
                db.flush()
            radio.last_seen_at = now
            if talker_alias:
                radio.source_alias = talker_alias
        db.commit()
    return system, tg, radio


def ingest_call(
    fields: dict[str, str],
    audio: bytes | None,
    audio_filename: str | None,
    source: str,
) -> IngestResult:
    now = utcnow()
    if not settings_store.get("sdrtrunk.enabled"):
        stats.rejected += 1
        return IngestResult(503, "Ingestion is disabled in Open-P25 settings")

    tgid = _int(fields.get("talkgroup"))
    if str(fields.get("test", "")).strip() in {"1", "true"}:
        stats.tests += 1
        stats.last_test_at = now
        problem = storage.write_problem()
        if problem:
            # A failed test keeps SDRTrunk from sending calls we cannot store; it holds them
            # in its own queue (up to its maximum recording age) and re-tests periodically.
            stats.last_test_result = f"refused: {problem}"
            return IngestResult(503, f"Open-P25 cannot store calls: {problem}")
        stats.last_test_result = "ok"
        return IngestResult(200, MSG_TEST)
    if not tgid:
        stats.rejected += 1
        stats.rejected_no_talkgroup += 1
        stats.last_rejection, stats.last_rejection_at = "no talkgroup in upload", now
        return IngestResult(400, MSG_TEST)
    if not audio:
        stats.rejected += 1
        record_event("warning", "Upload without audio rejected", source, {"talkgroup": tgid})
        return IngestResult(400, "incomplete call data: no audio")

    system_key = _str(fields.get("system"), 64) or "default"
    epoch = _int(fields.get("dateTime"))
    if epoch and epoch > 10**11:  # tolerate milliseconds
        epoch //= 1000
    started_at = (
        datetime.fromtimestamp(epoch, tz=timezone.utc).replace(tzinfo=None) if epoch else now
    )
    radio_id = _int(fields.get("source")) or None
    talker_alias = _str(fields.get("talkerAlias"))
    raw = {k: v for k, v in fields.items() if k not in {"key", "audio"}}
    raw["audioName"] = audio_filename

    audio_sha = hashlib.sha256(audio).hexdigest()
    dedup_key = hashlib.sha256(
        f"{system_key}|{tgid}|{radio_id or 0}|{epoch or ''}|{audio_sha}".encode()
    ).hexdigest()

    with session_scope() as db:
        if db.scalar(select(Transmission.id).where(Transmission.dedup_key == dedup_key)):
            stats.duplicates += 1
            return IngestResult(200, MSG_DUP, duplicate=True)

    try:
        stored = storage.save_original(audio, started_at, audio_filename)
    except storage.StorageError as exc:
        stats.errors += 1
        stats.last_error, stats.last_error_at = str(exc), now
        stats.storage_warning = str(exc)
        stats.last_rejection, stats.last_rejection_at = f"storage: {exc}", now
        record_event("error", f"Recording not stored: {exc}", source, {"talkgroup": tgid})
        # SDRTrunk logs this call as failed and does not resend it; its next connection
        # test then fails too (see write_problem), so later calls wait in SDRTrunk's queue.
        return IngestResult(507, f"storage error: {exc}")

    duration_ms = storage.probe_duration_ms(stored.path)
    try:
        with session_scope() as db:
            system, tg, radio = _get_or_create_directory(
                db, system_key, _str(fields.get("systemLabel")), tgid, _str(fields.get("talkgroupLabel")),
                _str(fields.get("talkgroupGroup")), radio_id, talker_alias, now,
            )
            whisper_on = bool(settings_store.get("whisper.enabled"))
            min_ms = int(settings_store.get("whisper.min_duration_ms") or 0)
            want_transcript = whisper_on and (duration_ms is None or duration_ms >= min_ms)
            want_tones = bool(settings_store.get("tones.enabled")) and tg.tone_monitor
            tx = Transmission(
                dedup_key=dedup_key,
                system_id=system.id,
                talkgroup_id=tg.id,
                radio_pk=radio.id if radio else None,
                source_tgid=tgid,
                source_radio_id=radio_id,
                started_at=started_at,
                received_at=now,
                duration_ms=duration_ms,
                frequency_hz=_int(fields.get("frequency")) or None,
                talker_alias=talker_alias,
                patches=_str(fields.get("patches"), 400),
                source_instance=source[:200],
                raw_metadata=raw,
                transcript_status="queued" if want_transcript else "not_requested",
                tone_status="queued" if want_tones else "skipped",
            )
            db.add(tx)
            db.flush()
            db.add(
                AudioAsset(
                    transmission_id=tx.id,
                    kind="original",
                    path=str(stored.path),
                    original_filename=_str(audio_filename, 300),
                    content_type=stored.content_type,
                    size_bytes=stored.size,
                    sha256=stored.sha256,
                )
            )
            if want_transcript:
                db.add(TranscriptionJob(transmission_id=tx.id))
            db.flush()
            tx_id = tx.id
    except IntegrityError:
        storage.delete_file(str(stored.path))
        stats.duplicates += 1
        return IngestResult(200, MSG_DUP, duplicate=True)
    except Exception as exc:  # noqa: BLE001
        storage.delete_file(str(stored.path))
        stats.errors += 1
        stats.last_error, stats.last_error_at = f"database error: {exc}", now
        record_event("error", f"Database error while ingesting: {exc}", source)
        log.exception("ingest failed")
        return IngestResult(500, "internal error")

    stats.accepted += 1
    stats.last_call_at = now
    stats.last_source = source
    stats.storage_warning = storage.check_capacity(storage.recordings_dir())
    return IngestResult(200, MSG_OK, transmission_id=tx_id)
