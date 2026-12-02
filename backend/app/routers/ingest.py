"""SDRTrunk call-upload endpoint (Rdio Scanner compatible)."""
from __future__ import annotations

import ipaddress

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import PlainTextResponse
from starlette.datastructures import UploadFile

from .. import settings_store
from ..deps import client_ip
from ..security import constant_eq
from ..services import ingest, pipeline

router = APIRouter(tags=["ingest"])

MAX_AUDIO = 50 * 1024 * 1024


def _ip_allowed(ip: str | None) -> bool:
    allowed = settings_store.get("sdrtrunk.allowed_ips") or []
    if not allowed:
        return True
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for entry in allowed:
        try:
            if addr in ipaddress.ip_network(str(entry), strict=False):
                return True
        except ValueError:
            continue
    return False


def _request_details(request: Request, fields: dict[str, str], audio: bytes | None) -> dict:
    return {
        "fields": sorted(k for k in fields if k != "key"),
        "audio_bytes": len(audio) if audio is not None else None,
        "http_version": request.scope.get("http_version"),
        "content_type": (request.headers.get("content-type") or "")[:80],
        "content_length": request.headers.get("content-length"),
        "upgrade_header": request.headers.get("upgrade"),
    }


@router.post("/api/call-upload")
@router.post("/api/sdrtrunk/call-upload")
async def call_upload(request: Request, background: BackgroundTasks) -> PlainTextResponse:
    ip = client_ip(request)
    source = f"{request.headers.get('user-agent', '?')[:60]}@{ip}"
    if not _ip_allowed(ip):
        ingest.record_event("warning", "Upload rejected: source address not allowed", source)
        return PlainTextResponse("API-Key-Access-Denied", status_code=403)
    try:
        form = await request.form(max_files=2, max_fields=50, max_part_size=MAX_AUDIO)
    except Exception as exc:  # noqa: BLE001
        ingest.stats.rejected += 1
        ingest.record_event("warning", f"Malformed upload: {exc}", source, _request_details(request, {}, None))
        return PlainTextResponse("malformed upload", status_code=400)
    fields: dict[str, str] = {}
    audio: bytes | None = None
    audio_name: str | None = None
    for key, value in form.multi_items():
        if isinstance(value, UploadFile):
            if key == "audio" and audio is None:
                audio = await value.read(MAX_AUDIO + 1)
                audio_name = value.filename
        else:
            fields[key] = str(value)[:2000]
    await form.close()
    if audio is not None and len(audio) > MAX_AUDIO:
        return PlainTextResponse("audio file too large", status_code=413)
    if audio_name is None and fields.get("audioName"):
        audio_name = fields["audioName"]

    expected = settings_store.get("sdrtrunk.api_key") or ""
    if expected and not constant_eq(expected, fields.get("key", "")):
        ingest.stats.rejected += 1
        ingest.record_event("warning", "Upload rejected: invalid API key", source)
        return PlainTextResponse("Invalid-API-Key", status_code=401)

    from starlette.concurrency import run_in_threadpool

    result = await run_in_threadpool(ingest.ingest_call, fields, audio, audio_name, source)
    if result.status_code == 400 and result.body == ingest.MSG_TEST:
        # A real upload without a talkgroup. Record enough to diagnose it (never the key or audio).
        ingest.record_event("warning", "Upload rejected: no talkgroup in request", source, _request_details(
            request, fields, audio))
    if result.transmission_id:
        background.add_task(run_in_threadpool, pipeline.after_ingest, result.transmission_id)
    return PlainTextResponse(result.body, status_code=result.status_code, background=background)
