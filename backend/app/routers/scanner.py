from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import serializers
from ..db import SessionLocal, get_engine
from ..deps import DB, CurrentUser, ScannerUser, allowed_talkgroup_ids, load_session
from ..live import Conn, hub
from ..models import ScannerProfile, Talkgroup, TalkgroupCategory, Transmission, User
from ..security import SESSION_COOKIE
from ..services import ingest as ingest_svc

router = APIRouter(prefix="/api", tags=["scanner"])


def permitted_talkgroups(db, user: User) -> list[Talkgroup]:
    allowed = allowed_talkgroup_ids(db, user)
    stmt = select(Talkgroup)
    if allowed is not None:
        stmt = stmt.where(Talkgroup.id.in_(allowed or {-1}))
    return list(db.scalars(stmt).unique())


def _sort_tg(tg: Talkgroup) -> tuple:
    return (tg.category.sort_order if tg.category else 999, tg.category.name if tg.category else "~", tg.display_name.lower())


@router.get("/scanner/config")
def scanner_config(user: ScannerUser, db: DB) -> dict[str, Any]:
    tgs = sorted(permitted_talkgroups(db, user), key=_sort_tg)
    allowed_ids = {t.id for t in tgs}
    profiles = user.profiles if not user.is_admin else list(db.scalars(select(ScannerProfile)))
    return {
        "talkgroups": [serializers.talkgroup(t) for t in tgs],
        "categories": [
            {"id": c.id, "name": c.name}
            for c in db.scalars(select(TalkgroupCategory).order_by(TalkgroupCategory.sort_order, TalkgroupCategory.name))
        ],
        "profiles": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "talkgroup_ids": [t.id for t in p.talkgroups if t.id in allowed_ids],
            }
            for p in sorted(profiles, key=lambda p: p.name.lower())
        ],
        "default_profile_id": user.default_profile_id,
        "state": user.device_state or {},
        "device": user.kind == "device",
    }


class ScannerState(BaseModel):
    profile_id: int | None = None
    talkgroup_ids: list[int] = Field(default_factory=list, max_length=2000)
    volume: float | None = Field(default=None, ge=0, le=1)
    listening: bool | None = None


@router.put("/scanner/state")
def save_state(body: ScannerState, user: ScannerUser, db: DB) -> dict:
    allowed = allowed_talkgroup_ids(db, user)
    tg_ids = [t for t in body.talkgroup_ids if allowed is None or t in allowed]
    u = db.get(User, user.id)
    if body.profile_id is not None and not user.is_admin and body.profile_id not in {p.id for p in u.profiles}:
        raise HTTPException(403, "Profile not assigned to this account")
    u.device_state = {**(u.device_state or {}), **body.model_dump(exclude_none=True), "talkgroup_ids": tg_ids}
    db.commit()
    return {"state": u.device_state}


@router.get("/scanner/recent")
def recent(user: ScannerUser, db: DB, talkgroup_ids: str = Query("", max_length=20000), limit: int = Query(25, ge=1, le=100)) -> dict:
    allowed = allowed_talkgroup_ids(db, user)
    try:
        ids = {int(x) for x in talkgroup_ids.split(",") if x.strip()}
    except ValueError:
        raise HTTPException(400, "Invalid talkgroup list") from None
    if allowed is not None:
        ids &= allowed
    if not ids:
        return {"items": []}
    rows = db.scalars(
        select(Transmission)
        .where(Transmission.talkgroup_id.in_(ids))
        .order_by(Transmission.started_at.desc(), Transmission.id.desc())
        .limit(limit)
    ).unique()
    return {"items": [serializers.transmission(t) for t in rows]}


@router.get("/scanner/status")
def scanner_status(user: ScannerUser) -> dict:
    s = ingest_svc.stats
    return {"last_call_at": serializers.iso(s.last_call_at)}


@router.get("/audio/{tx_id}")
def audio(tx_id: int, user: CurrentUser, db: DB, download: bool = False):
    if not (user.is_admin or user.can_scanner or user.can_recall):
        raise HTTPException(403, "Not permitted")
    tx = db.get(Transmission, tx_id)
    allowed = allowed_talkgroup_ids(db, user)
    if tx is None or (allowed is not None and tx.talkgroup_id not in allowed):
        raise HTTPException(404, "Recording not found")
    orig = tx.original_audio
    if orig is None or not Path(orig.path).is_file():
        raise HTTPException(410, "The original audio file is not available")
    ext = Path(orig.path).suffix
    name = f"{tx.started_at:%Y%m%d-%H%M%S}_TG{tx.source_tgid}_{tx.id}{ext}"
    headers = {"Cache-Control": "private, max-age=86400"}
    if download:
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(name)}"
    return FileResponse(orig.path, media_type=orig.content_type, headers=headers)


def _origin_ok(ws: WebSocket) -> bool:
    origin = ws.headers.get("origin")
    if not origin:
        return True  # non-browser clients
    host = ws.headers.get("x-forwarded-host") or ws.headers.get("host") or ""
    return urlparse(origin).netloc.lower() == host.split(",")[0].strip().lower()


@router.websocket("/live")
async def live(ws: WebSocket) -> None:
    if not _origin_ok(ws):
        await ws.close(code=4403)
        return
    token = ws.cookies.get(SESSION_COOKIE)

    def _auth():
        get_engine()
        with SessionLocal() as db:
            sess = load_session(db, token)
            if sess is None:
                return None
            u = sess.user
            return (sess.id, u.id, u.username, u.is_admin, u.kind, u.can_scanner, allowed_talkgroup_ids(db, u))

    info = await asyncio.to_thread(_auth)
    if info is None:
        await ws.close(code=4401)
        return
    sess_id, uid, uname, is_admin, kind, can_scanner, allowed = info
    await ws.accept()
    conn = Conn(ws=ws, user_id=uid, username=uname, is_admin=is_admin, kind=kind, session_id=sess_id, allowed=allowed)
    cid = hub.add(conn)
    try:
        await ws.send_json({"type": "hello", "data": {"last_call_at": serializers.iso(ingest_svc.stats.last_call_at)}})
        while True:
            raw = await ws.receive_text()
            if len(raw) > 100_000:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            t = msg.get("type")
            if t == "subscribe" and (can_scanner or is_admin):
                ids = {int(x) for x in msg.get("talkgroup_ids", []) if isinstance(x, int)}
                conn.subscribed = ids if conn.allowed is None else ids & conn.allowed
                conn.client_kind = str(msg.get("client", "scanner"))[:20]
            elif t == "admin_feed" and is_admin:
                conn.admin_feed = bool(msg.get("on"))
            elif t == "ping":
                await ws.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        pass
    finally:
        hub.remove(cid)
