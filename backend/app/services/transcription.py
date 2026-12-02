"""Background transcription through an external Whisper service.

Supported server APIs:
  * openai        - OpenAI-compatible /v1/audio/transcriptions (faster-whisper-server /
                    speaches, LocalAI, whisper.cpp server with --inference-path, OpenAI)
  * asr_webservice - onerahmet/openai-whisper-asr-webservice  POST /asr

Audio is read from the original file; nothing is written back to it.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select, update

from .. import settings_store
from ..db import session_scope, utcnow
from ..models import Transcript, TranscriptionJob, Transmission
from . import search

log = logging.getLogger("open_p25.whisper")


class TemporaryFailure(Exception):
    """Service unreachable / overloaded: retry without counting against the job."""


class PermanentFailure(Exception):
    """The service rejected this specific request."""


@dataclass
class WhisperStatus:
    state: str = "disabled"  # disabled | unconfigured | ok | error | idle
    last_success_at: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None
    running: int = 0
    unsupported_options: list[str] = field(default_factory=list)


status = WhisperStatus()
_wake = asyncio.Event()


def wake() -> None:
    from ..live import hub

    if hub.loop and not hub.loop.is_closed():
        hub.loop.call_soon_threadsafe(_wake.set)


def _base(url: str) -> str:
    return url.rstrip("/")


def _openai_root(base: str) -> str:
    return base if base.endswith("/v1") else base + "/v1"


def _cfg() -> dict[str, Any]:
    return settings_store.get_many("whisper.")


def _headers(cfg: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {cfg['whisper.api_key']}"} if cfg.get("whisper.api_key") else {}


def transcribe_file(path: Path, content_type: str, cfg: dict[str, Any] | None = None) -> tuple[str, str | None, str | None]:
    """Return (text, model, language)."""
    cfg = cfg or _cfg()
    base = _base(cfg["whisper.base_url"] or "")
    if not base:
        raise TemporaryFailure("Whisper service URL is not configured")
    timeout = float(cfg.get("whisper.timeout_seconds") or 120)
    extra = cfg.get("whisper.extra_options") or {}
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise PermanentFailure(f"original audio unreadable: {exc}") from exc
    try:
        with httpx.Client(timeout=timeout) as client:
            if cfg["whisper.api_type"] == "asr_webservice":
                params: dict[str, Any] = {"task": cfg.get("whisper.task") or "transcribe", "output": "json", "encode": "true"}
                if cfg.get("whisper.language"):
                    params["language"] = cfg["whisper.language"]
                if cfg.get("whisper.prompt"):
                    params["initial_prompt"] = cfg["whisper.prompt"]
                params.update({k: v for k, v in extra.items() if v is not None})
                r = client.post(
                    f"{base}/asr", params=params, headers=_headers(cfg),
                    files={"audio_file": (path.name, data, content_type)},
                )
            else:
                endpoint = "translations" if cfg.get("whisper.task") == "translate" else "transcriptions"
                form: dict[str, Any] = {"model": cfg.get("whisper.model") or "whisper-1", "response_format": "json"}
                if cfg.get("whisper.language") and endpoint == "transcriptions":
                    form["language"] = cfg["whisper.language"]
                if cfg.get("whisper.prompt"):
                    form["prompt"] = cfg["whisper.prompt"]
                if cfg.get("whisper.temperature") is not None:
                    form["temperature"] = str(cfg["whisper.temperature"])
                form.update({k: str(v) for k, v in extra.items() if v is not None})
                r = client.post(
                    f"{_openai_root(base)}/audio/{endpoint}", data=form, headers=_headers(cfg),
                    files={"file": (path.name, data, content_type)},
                )
    except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
        raise TemporaryFailure(f"Whisper service unreachable: {exc.__class__.__name__}: {exc}") from exc
    if r.status_code >= 500 or r.status_code in (408, 429, 503):
        raise TemporaryFailure(f"Whisper service returned HTTP {r.status_code}: {r.text[:200]}")
    if r.status_code >= 400:
        raise PermanentFailure(f"Whisper service rejected request: HTTP {r.status_code}: {r.text[:300]}")
    try:
        body = r.json()
        text = body.get("text", "") if isinstance(body, dict) else str(body)
        lang = body.get("language") if isinstance(body, dict) else None
    except ValueError:
        text, lang = r.text, None
    model = cfg.get("whisper.model") or None
    return (text or "").strip(), model, lang or (cfg.get("whisper.language") or None)


def test_connection(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or _cfg()
    base = _base(cfg.get("whisper.base_url") or "")
    if not base:
        return {"ok": False, "message": "No Whisper service URL configured."}
    notes: list[str] = []
    try:
        with httpx.Client(timeout=10) as client:
            if cfg["whisper.api_type"] == "asr_webservice":
                r = client.get(f"{base}/openapi.json", headers=_headers(cfg))
                if r.status_code != 200:
                    return {"ok": False, "message": f"Service answered HTTP {r.status_code} at /openapi.json"}
                if cfg.get("whisper.model"):
                    notes.append(
                        "This service selects its model at startup (ASR_MODEL); the configured model name is not sent."
                    )
                return {"ok": True, "message": "Whisper ASR webservice reachable.", "models": [], "notes": notes}
            r = client.get(f"{_openai_root(base)}/models", headers=_headers(cfg))
            if r.status_code == 404:
                return {
                    "ok": True,
                    "message": "Service reachable, but it does not list models (/v1/models returned 404).",
                    "models": [],
                    "notes": ["Model names cannot be verified with this service; confirm the configured name manually."],
                }
            if r.status_code != 200:
                return {"ok": False, "message": f"Service answered HTTP {r.status_code} at /v1/models"}
            models = [m.get("id") for m in (r.json().get("data") or []) if isinstance(m, dict)]
            if cfg.get("whisper.model") and models and cfg["whisper.model"] not in models:
                notes.append(f"Configured model '{cfg['whisper.model']}' is not offered by this service.")
            return {"ok": True, "message": "OpenAI-compatible Whisper service reachable.", "models": models, "notes": notes}
    except httpx.HTTPError as exc:
        return {"ok": False, "message": f"Could not reach {base}: {exc.__class__.__name__}: {exc}"}


def _backoff(attempts: int) -> timedelta:
    base = int(settings_store.get("whisper.retry_base_seconds") or 30)
    cap = int(settings_store.get("whisper.retry_max_seconds") or 900)
    return timedelta(seconds=min(cap, base * (2 ** max(0, attempts - 1))))


def _claim(limit: int) -> list[int]:
    with session_scope() as db:
        ids = list(
            db.scalars(
                select(TranscriptionJob.id)
                .where(TranscriptionJob.status == "queued", TranscriptionJob.next_attempt_at <= utcnow())
                .order_by(TranscriptionJob.next_attempt_at, TranscriptionJob.id)
                .limit(limit)
            )
        )
        if ids:
            db.execute(update(TranscriptionJob).where(TranscriptionJob.id.in_(ids)).values(status="running"))
        return ids


def process_job(job_id: int) -> None:
    with session_scope() as db:
        job = db.get(TranscriptionJob, job_id)
        if job is None:
            return
        tx = db.get(Transmission, job.transmission_id)
        orig = tx.original_audio if tx else None
        if tx is None or orig is None:
            job.status, job.last_error = "failed", "transmission or original audio missing"
            return
        path, ctype, tx_id = Path(orig.path), orig.content_type, tx.id
        tx.transcript_status = "running"
    cfg = _cfg()
    try:
        text, model, lang = transcribe_file(path, ctype, cfg)
    except TemporaryFailure as exc:
        status.state, status.last_error, status.last_error_at = "error", str(exc), utcnow()
        with session_scope() as db:
            job = db.get(TranscriptionJob, job_id)
            if job:
                job.status = "queued"
                job.attempts += 1
                job.last_error = str(exc)
                job.next_attempt_at = utcnow() + _backoff(job.attempts)
                db.get(Transmission, tx_id).transcript_status = "queued"
        return
    except PermanentFailure as exc:
        status.last_error, status.last_error_at = str(exc), utcnow()
        max_attempts = int(cfg.get("whisper.max_attempts") or 0)
        with session_scope() as db:
            job = db.get(TranscriptionJob, job_id)
            if job:
                job.attempts += 1
                job.last_error = str(exc)
                if max_attempts and job.attempts >= max_attempts:
                    job.status = "failed"
                    db.get(Transmission, tx_id).transcript_status = "failed"
                else:
                    job.status = "queued"
                    job.next_attempt_at = utcnow() + _backoff(job.attempts)
                    db.get(Transmission, tx_id).transcript_status = "queued"
        return
    status.state, status.last_success_at = "ok", utcnow()
    with session_scope() as db:
        job = db.get(TranscriptionJob, job_id)
        tx = db.get(Transmission, tx_id)
        existing = db.get(Transcript, tx_id)
        if existing is None:
            db.add(Transcript(transmission_id=tx_id, original_text=text, text=text, model=model, language=lang))
        else:  # re-transcription keeps any admin correction as current text
            existing.original_text = text
            if not existing.corrected_at:
                existing.text = text
            existing.model, existing.language = model, lang
        tx.transcript_status = "done"
        job.status = "done"
        job.last_error = None
        db.flush()
        search.index_transcript(db, tx_id, (existing.text if existing else text))
    from . import pipeline

    pipeline.transcript_ready(tx_id)


def queue_counts() -> dict[str, int]:
    with session_scope() as db:
        rows = db.execute(select(TranscriptionJob.status, func.count()).group_by(TranscriptionJob.status)).all()
        counts = {k: v for k, v in rows}
        oldest = db.scalar(
            select(func.min(TranscriptionJob.created_at)).where(TranscriptionJob.status.in_(["queued", "running"]))
        )
    return {
        "queued": counts.get("queued", 0),
        "running": counts.get("running", 0),
        "done": counts.get("done", 0),
        "failed": counts.get("failed", 0),
        "oldest_pending": oldest.isoformat() + "Z" if oldest else None,
    }


def requeue(transmission_ids: list[int] | None = None, failed_only: bool = False) -> int:
    with session_scope() as db:
        n = 0
        if transmission_ids is not None:
            for tx_id in transmission_ids:
                job = db.scalar(select(TranscriptionJob).where(TranscriptionJob.transmission_id == tx_id))
                if job is None:
                    db.add(TranscriptionJob(transmission_id=tx_id))
                else:
                    job.status, job.next_attempt_at, job.attempts = "queued", utcnow(), 0
                tx = db.get(Transmission, tx_id)
                if tx:
                    tx.transcript_status = "queued"
                n += 1
        elif failed_only:
            res = db.execute(
                update(TranscriptionJob)
                .where(TranscriptionJob.status == "failed")
                .values(status="queued", next_attempt_at=utcnow(), attempts=0)
            )
            n = res.rowcount or 0
        else:  # retry now
            res = db.execute(
                update(TranscriptionJob).where(TranscriptionJob.status == "queued").values(next_attempt_at=utcnow())
            )
            n = res.rowcount or 0
    wake()
    return n


def recover_running() -> None:
    """Jobs left 'running' by a crash/restart go back to the queue."""
    with session_scope() as db:
        db.execute(update(TranscriptionJob).where(TranscriptionJob.status == "running").values(status="queued"))


async def worker() -> None:
    recover_running()
    while True:
        try:
            cfg = _cfg()
            if not cfg["whisper.enabled"]:
                status.state = "disabled"
            elif not cfg["whisper.base_url"]:
                status.state = "unconfigured"
            else:
                if status.state in ("disabled", "unconfigured"):
                    status.state = "idle"
                conc = max(1, min(16, int(cfg.get("whisper.concurrency") or 1)))
                ids = await asyncio.to_thread(_claim, conc)
                if ids:
                    status.running = len(ids)
                    await asyncio.gather(*(asyncio.to_thread(process_job, i) for i in ids))
                    status.running = 0
                    continue
        except Exception:  # noqa: BLE001
            log.exception("transcription worker error")
        _wake.clear()
        try:
            await asyncio.wait_for(_wake.wait(), timeout=10)
        except TimeoutError:
            pass
