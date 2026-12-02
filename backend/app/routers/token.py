"""Bearer-token downloads for MCP clients (audio originals and exports)."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from .. import audit, settings_store
from ..db import session_scope
from ..deps import client_ip
from ..models import ExportJob, Transmission
from ..services.mcp_server import TokenCtx, authenticate_bearer

router = APIRouter(prefix="/api/token", tags=["token"])


def _token(request: Request, scope: str) -> TokenCtx:
    if not settings_store.get("mcp.enabled"):
        raise HTTPException(404, "The MCP server is disabled")
    ctx = authenticate_bearer(request.headers.get("authorization"), client_ip(request))
    if ctx is None:
        raise HTTPException(401, "Valid bearer token required", headers={"WWW-Authenticate": "Bearer"})
    if scope not in ctx.scopes:
        raise HTTPException(403, f"Token lacks the '{scope}' scope")
    return ctx


@router.get("/audio/{tx_id}")
def token_audio(tx_id: int, request: Request):
    ctx = _token(request, "search")
    with session_scope() as db:
        tx = db.get(Transmission, tx_id)
        orig = tx.original_audio if tx else None
        if orig is None or not Path(orig.path).is_file():
            raise HTTPException(404, "Original audio not available")
        audit.record(db, ctx.actor, "mcp.download_audio", "transmission", tx_id)
        path, ctype = orig.path, orig.content_type
        name = f"{tx.started_at:%Y%m%d-%H%M%S}_TG{tx.source_tgid}_{tx.id}{Path(path).suffix}"
    return FileResponse(path, media_type=ctype,
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/exports/{job_id}/download")
def token_export(job_id: int, request: Request):
    ctx = _token(request, "export")
    with session_scope() as db:
        job = db.get(ExportJob, job_id)
        if job is None or job.requested_by != ctx.actor.name or job.status != "done" or not job.file_path:
            raise HTTPException(404, "Export not available")
        audit.record(db, ctx.actor, "export.download", "export", job_id)
        path, name = job.file_path, job.file_name
    return FileResponse(path, filename=name)
