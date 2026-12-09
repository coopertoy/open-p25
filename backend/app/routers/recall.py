from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from .. import audit, serializers
from ..deps import DB, RecallUser, actor_for, allowed_talkgroup_ids
from ..models import (
    ExportJob,
    PagingAssociation,
    PagingEvent,
    Radio,
    TrafficGroup,
    TrafficGroupTransmission,
    Transmission,
    TranscriptRevision,
)
from ..services import exports, search
from .scanner import _sort_tg, permitted_talkgroups

router = APIRouter(prefix="/api", tags=["recall"])


class SearchIn(BaseModel):
    filters: dict[str, Any] = Field(default_factory=dict)
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0, le=10_000_000)
    order: str = Field("desc", pattern="^(asc|desc)$")
    # keyset cursor: only return transmissions after this one in the requested order (continuous playback)
    after_id: int | None = Field(None, ge=1)
    count: bool = True


def _filters(d: dict[str, Any]) -> search.Filters:
    try:
        return search.Filters.from_dict(d)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, f"Invalid filter: {exc}") from None


@router.post("/recall/search")
def recall_search(body: SearchIn, user: RecallUser, db: DB) -> dict:
    f = _filters(body.filters)
    allowed = allowed_talkgroup_ids(db, user)
    after = None
    if body.after_id is not None:
        anchor = db.get(Transmission, body.after_id)
        if anchor is None:
            raise HTTPException(404, "Transmission not found")
        after = (anchor.started_at, anchor.id)
    rows, total = search.run(db, f, allowed, limit=body.limit, offset=body.offset, order=body.order,
                             count=body.count, after=after)
    groups, paging = search.related(db, [r.id for r in rows])
    return {
        "total": total,
        "items": [serializers.transmission(r, groups=groups[r.id], paging=paging[r.id]) for r in rows],
    }


@router.get("/recall/options")
def recall_options(user: RecallUser, db: DB) -> dict:
    tgs = sorted(permitted_talkgroups(db, user), key=_sort_tg)
    groups = db.scalars(select(TrafficGroup).order_by(TrafficGroup.created_at.desc()).limit(500)).all()
    return {
        "talkgroups": [serializers.talkgroup(t) for t in tgs],
        "groups": [{"id": g.id, "title": g.title, "case_number": g.case_number} for g in groups],
    }


@router.get("/recall/radios")
def radio_lookup(user: RecallUser, db: DB, q: str = "") -> dict:
    q = q.strip()[:60]
    stmt = select(Radio).order_by(Radio.last_seen_at.desc()).limit(25)
    if q:
        conds = [Radio.alias.ilike(f"%{search._like_escape(q)}%", escape="\\")]
        if q.isdigit():
            conds.append(Radio.radio_id == int(q))
        stmt = stmt.where(or_(*conds))
    return {"items": [serializers.radio(r) for r in db.scalars(stmt).unique()]}


@router.get("/recall/transmissions/{tx_id}")
def transmission_detail(tx_id: int, user: RecallUser, db: DB) -> dict:
    tx = db.get(Transmission, tx_id)
    allowed = allowed_talkgroup_ids(db, user)
    if tx is None or (allowed is not None and tx.talkgroup_id not in allowed):
        raise HTTPException(404, "Transmission not found")
    groups, paging = search.related(db, [tx.id])
    d = serializers.transmission(tx, groups=groups[tx.id], paging=paging[tx.id])
    d["paging_associations"] = [
        {
            "paging_event_id": a.paging_event_id,
            "associated": a.associated,
            "reason": a.reason,
        }
        for a in db.scalars(select(PagingAssociation).where(PagingAssociation.transmission_id == tx.id))
    ]
    if user.is_admin:
        tr = tx.transcript
        d["transcript_original"] = tr.original_text if tr else None
        d["transcript_model"] = tr.model if tr else None
        d["transcript_revisions"] = [
            {"text_before": r.text_before, "text_after": r.text_after, "actor": r.actor, "at": serializers.iso(r.created_at)}
            for r in db.scalars(
                select(TranscriptRevision).where(TranscriptRevision.transmission_id == tx.id).order_by(TranscriptRevision.id)
            )
        ]
        d["raw_metadata"] = tx.raw_metadata
        d["received_at"] = serializers.iso(tx.received_at)
        orig = tx.original_audio
        d["original_audio"] = (
            {"sha256": orig.sha256, "size_bytes": orig.size_bytes, "content_type": orig.content_type,
             "original_filename": orig.original_filename}
            if orig else None
        )
    return d


@router.get("/recall/paging")
def paging_list(user: RecallUser, db: DB, status: str = "recognized", limit: int = 100, offset: int = 0) -> dict:
    allowed = allowed_talkgroup_ids(db, user)
    stmt = select(PagingEvent)
    if status in ("recognized", "unknown"):
        stmt = stmt.where(PagingEvent.status == status)
    if allowed is not None:
        stmt = stmt.where(PagingEvent.talkgroup_id.in_(allowed or {-1}))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(PagingEvent.detected_at.desc()).limit(min(limit, 500)).offset(offset)).unique()
    return {"total": total, "items": [serializers.paging_event(e) for e in rows]}


@router.get("/recall/groups")
def groups_list(user: RecallUser, db: DB, q: str = "", limit: int = 100, offset: int = 0) -> dict:
    stmt = select(TrafficGroup)
    q = q.strip()[:100]
    if q:
        like = f"%{search._like_escape(q)}%"
        stmt = stmt.where(
            or_(
                TrafficGroup.title.ilike(like, escape="\\"),
                TrafficGroup.address.ilike(like, escape="\\"),
                TrafficGroup.case_number.ilike(like, escape="\\"),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(TrafficGroup.updated_at.desc()).limit(min(limit, 500)).offset(offset)).all()
    counts = dict(
        db.execute(
            select(TrafficGroupTransmission.group_id, func.count())
            .where(TrafficGroupTransmission.group_id.in_([g.id for g in rows] or [-1]))
            .group_by(TrafficGroupTransmission.group_id)
        ).all()
    )
    return {"total": total, "items": [group_dict(g, counts.get(g.id, 0)) for g in rows]}


def group_dict(g: TrafficGroup, count: int | None = None) -> dict:
    return {
        "id": g.id,
        "title": g.title,
        "address": g.address,
        "case_number": g.case_number,
        "notes": g.notes,
        "created_by": g.created_by,
        "created_at": serializers.iso(g.created_at),
        "updated_by": g.updated_by,
        "updated_at": serializers.iso(g.updated_at),
        "transmission_count": count,
    }


# ------------------------------------------------------------------ exports
class ExportIn(BaseModel):
    kind: str = Field(pattern="^(pdf|xlsx|audio|combined_mp3|bundle)$")
    filters: dict[str, Any] = Field(default_factory=dict)
    title: str | None = Field(None, max_length=150)


@router.post("/exports")
def create_export(body: ExportIn, request: Request, user: RecallUser, db: DB) -> dict:
    f = _filters(body.filters)
    filters = f.to_dict()
    if body.title:
        filters["title"] = body.title
    allowed = allowed_talkgroup_ids(db, user)
    job_id = exports.submit(body.kind, filters, user.username, user.id, allowed)
    audit.record(db, actor_for(user, request), "export.create", "export", job_id, {"kind": body.kind, "filters": filters})
    db.commit()
    return exports.job_dict(db.get(ExportJob, job_id))


@router.get("/exports")
def list_exports(user: RecallUser, db: DB) -> dict:
    stmt = select(ExportJob).order_by(ExportJob.id.desc()).limit(100)
    if not user.is_admin:
        stmt = stmt.where(ExportJob.owner_user_id == user.id)
    return {"items": [exports.job_dict(j) for j in db.scalars(stmt)]}


@router.get("/exports/{job_id}")
def get_export(job_id: int, user: RecallUser, db: DB) -> dict:
    job = db.get(ExportJob, job_id)
    if job is None or (not user.is_admin and job.owner_user_id != user.id):
        raise HTTPException(404, "Export not found")
    return exports.job_dict(job)


@router.get("/exports/{job_id}/download")
def download_export(job_id: int, request: Request, user: RecallUser, db: DB):
    job = db.get(ExportJob, job_id)
    if job is None or (not user.is_admin and job.owner_user_id != user.id):
        raise HTTPException(404, "Export not found")
    if job.status != "done" or not job.file_path:
        raise HTTPException(409, "Export is not ready")
    audit.record(db, actor_for(user, request), "export.download", "export", job_id)
    db.commit()
    media = {
        ".pdf": "application/pdf",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".zip": "application/zip",
    }
    ext = "." + job.file_name.rsplit(".", 1)[-1]
    return FileResponse(job.file_path, media_type=media.get(ext, "application/octet-stream"), filename=job.file_name)
