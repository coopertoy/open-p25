from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from .. import audit, serializers
from ..deps import DB, AdminUser, actor_for
from ..models import (
    PagingAssociation,
    PagingEvent,
    Radio,
    RadioIdGroup,
    RadioSystem,
    Talkgroup,
    TalkgroupCategory,
    ToneDefinition,
    Transmission,
)
from ..services import operations, pipeline, search

router = APIRouter(prefix="/api/admin", tags=["admin-directory"])


def _op(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except operations.OpError as exc:
        raise HTTPException(exc.status, str(exc)) from None


# ------------------------------------------------------------------ systems
@router.get("/systems")
def list_systems(admin: AdminUser, db: DB) -> dict:
    counts = dict(db.execute(select(Talkgroup.system_id, func.count()).group_by(Talkgroup.system_id)).all())
    rcounts = dict(db.execute(select(Radio.system_id, func.count()).group_by(Radio.system_id)).all())
    return {
        "items": [
            {
                "id": s.id,
                "source_system_id": s.source_system_id,
                "name": s.name,
                "source_label": s.source_label,
                "talkgroups": counts.get(s.id, 0),
                "radios": rcounts.get(s.id, 0),
                "last_seen_at": serializers.iso(s.last_seen_at),
            }
            for s in db.scalars(select(RadioSystem).order_by(RadioSystem.id))
        ]
    }


class SystemIn(BaseModel):
    name: str | None = Field(None, max_length=120)


@router.patch("/systems/{system_id}")
def update_system(system_id: int, body: SystemIn, request: Request, admin: AdminUser, db: DB) -> dict:
    s = db.get(RadioSystem, system_id)
    if s is None:
        raise HTTPException(404, "System not found")
    new = (body.name or "").strip() or None
    audit.record(db, actor_for(admin, request), "system.rename", "system", s.id, {"before": s.name, "after": new})
    s.name = new
    db.commit()
    return {"ok": True}


# --------------------------------------------------------------- categories
class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    sort_order: int = 0


@router.get("/categories")
def list_categories(admin: AdminUser, db: DB) -> dict:
    counts = dict(db.execute(select(Talkgroup.category_id, func.count()).group_by(Talkgroup.category_id)).all())
    return {
        "items": [
            {"id": c.id, "name": c.name, "sort_order": c.sort_order, "talkgroups": counts.get(c.id, 0)}
            for c in db.scalars(select(TalkgroupCategory).order_by(TalkgroupCategory.sort_order, TalkgroupCategory.name))
        ],
        "uncategorized": counts.get(None, 0),
    }


@router.post("/categories")
def create_category(body: CategoryIn, request: Request, admin: AdminUser, db: DB) -> dict:
    if db.scalar(select(TalkgroupCategory).where(TalkgroupCategory.name == body.name.strip())):
        raise HTTPException(409, "Category exists")
    c = TalkgroupCategory(name=body.name.strip(), sort_order=body.sort_order)
    db.add(c)
    db.flush()
    audit.record(db, actor_for(admin, request), "category.create", "category", c.id, {"name": c.name})
    db.commit()
    return {"id": c.id}


@router.patch("/categories/{cat_id}")
def update_category(cat_id: int, body: CategoryIn, request: Request, admin: AdminUser, db: DB) -> dict:
    c = db.get(TalkgroupCategory, cat_id)
    if c is None:
        raise HTTPException(404, "Category not found")
    audit.record(db, actor_for(admin, request), "category.update", "category", c.id,
                 {"before": {"name": c.name, "sort_order": c.sort_order},
                  "after": {"name": body.name.strip(), "sort_order": body.sort_order}})
    c.name, c.sort_order = body.name.strip(), body.sort_order
    db.commit()
    return {"ok": True}


@router.delete("/categories/{cat_id}")
def delete_category(cat_id: int, request: Request, admin: AdminUser, db: DB) -> dict:
    c = db.get(TalkgroupCategory, cat_id)
    if c is None:
        raise HTTPException(404, "Category not found")
    audit.record(db, actor_for(admin, request), "category.delete", "category", c.id, {"name": c.name})
    db.delete(c)  # talkgroups become uncategorized (ON DELETE SET NULL)
    db.commit()
    return {"ok": True}


# --------------------------------------------------------------- talkgroups
@router.get("/talkgroups")
def list_talkgroups(
    admin: AdminUser, db: DB, q: str = "", category_id: int | None = None, placeholder: bool | None = None,
    uncategorized: bool = False, system_id: int | None = None, limit: int = 500, offset: int = 0,
) -> dict:
    stmt = select(Talkgroup)
    q = q.strip()[:100]
    if q:
        like = f"%{search._like_escape(q)}%"
        conds = [Talkgroup.name.ilike(like, escape="\\"), Talkgroup.source_label.ilike(like, escape="\\")]
        if q.isdigit():
            conds.append(Talkgroup.tgid == int(q))
        stmt = stmt.where(or_(*conds))
    if category_id is not None:
        stmt = stmt.where(Talkgroup.category_id == category_id)
    if uncategorized:
        stmt = stmt.where(Talkgroup.category_id.is_(None))
    if placeholder is True:
        stmt = stmt.where(Talkgroup.name.is_(None))
    elif placeholder is False:
        stmt = stmt.where(Talkgroup.name.is_not(None))
    if system_id is not None:
        stmt = stmt.where(Talkgroup.system_id == system_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Talkgroup.tgid).limit(min(limit, 2000)).offset(offset)).unique()
    return {"total": total, "items": [serializers.talkgroup(t) for t in rows]}


class TalkgroupIn(BaseModel):
    name: str | None = Field(None, max_length=120)
    category_id: int | None = None
    notify_activity: bool | None = None
    tone_monitor: bool | None = None


@router.patch("/talkgroups/{tg_id}")
def update_talkgroup(tg_id: int, body: TalkgroupIn, request: Request, admin: AdminUser, db: DB) -> dict:
    changes = body.model_dump(exclude_unset=True)
    tg = _op(operations.update_talkgroup, db, actor_for(admin, request), tg_id, **changes)
    db.commit()
    return serializers.talkgroup(tg)


class BulkTalkgroupIn(BaseModel):
    ids: list[int] = Field(max_length=5000)
    category_id: int | None = None
    notify_activity: bool | None = None
    tone_monitor: bool | None = None


@router.post("/talkgroups/bulk")
def bulk_talkgroups(body: BulkTalkgroupIn, request: Request, admin: AdminUser, db: DB) -> dict:
    changes = body.model_dump(exclude_unset=True)
    changes.pop("ids")
    for tid in body.ids:
        _op(operations.update_talkgroup, db, actor_for(admin, request), tid, **changes)
    db.commit()
    return {"updated": len(body.ids)}


# ------------------------------------------------------------------- radios
@router.get("/radios")
def list_radios(admin: AdminUser, db: DB, q: str = "", placeholder: bool | None = None,
                system_id: int | None = None, limit: int = 500, offset: int = 0) -> dict:
    stmt = select(Radio)
    q = q.strip()[:100]
    if q:
        like = f"%{search._like_escape(q)}%"
        conds = [Radio.alias.ilike(like, escape="\\"), Radio.source_alias.ilike(like, escape="\\")]
        if q.isdigit():
            conds.append(Radio.radio_id == int(q))
        stmt = stmt.where(or_(*conds))
    if placeholder is True:
        stmt = stmt.where(Radio.alias.is_(None))
    elif placeholder is False:
        stmt = stmt.where(Radio.alias.is_not(None))
    if system_id is not None:
        stmt = stmt.where(Radio.system_id == system_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Radio.radio_id).limit(min(limit, 2000)).offset(offset)).unique()
    return {"total": total, "items": [serializers.radio(r) for r in rows]}


class RadioIn(BaseModel):
    alias: str | None = Field(None, max_length=120)


@router.patch("/radios/{radio_pk}")
def update_radio(radio_pk: int, body: RadioIn, request: Request, admin: AdminUser, db: DB) -> dict:
    r = _op(operations.update_radio, db, actor_for(admin, request), radio_pk, body.alias)
    db.commit()
    return serializers.radio(r)


# --------------------------------------------------------- radio ID groups
class RangeIn(BaseModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class RadioGroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(None, max_length=1000)
    ranges: list[RangeIn] = Field(default_factory=list, max_length=500)


def _ranges(body: RadioGroupIn) -> list[dict]:
    out = []
    for r in body.ranges:
        if r.end < r.start:
            raise HTTPException(400, f"Range {r.start}-{r.end} is reversed")
        out.append({"start": r.start, "end": r.end})
    return out


@router.get("/radio-groups")
def list_radio_groups(admin: AdminUser, db: DB) -> dict:
    return {
        "items": [
            {"id": g.id, "name": g.name, "description": g.description, "ranges": g.ranges}
            for g in db.scalars(select(RadioIdGroup).order_by(RadioIdGroup.name))
        ]
    }


@router.post("/radio-groups")
def create_radio_group(body: RadioGroupIn, request: Request, admin: AdminUser, db: DB) -> dict:
    g = RadioIdGroup(name=body.name.strip(), description=body.description, ranges=_ranges(body))
    db.add(g)
    db.flush()
    audit.record(db, actor_for(admin, request), "radio_group.create", "radio_group", g.id,
                 {"name": g.name, "ranges": g.ranges})
    db.commit()
    return {"id": g.id}


@router.put("/radio-groups/{gid}")
def update_radio_group(gid: int, body: RadioGroupIn, request: Request, admin: AdminUser, db: DB) -> dict:
    g = db.get(RadioIdGroup, gid)
    if g is None:
        raise HTTPException(404, "Group not found")
    audit.record(db, actor_for(admin, request), "radio_group.update", "radio_group", g.id,
                 {"before": {"name": g.name, "ranges": g.ranges}, "after": {"name": body.name, "ranges": _ranges(body)}})
    g.name, g.description, g.ranges = body.name.strip(), body.description, _ranges(body)
    db.commit()
    return {"ok": True}


@router.delete("/radio-groups/{gid}")
def delete_radio_group(gid: int, request: Request, admin: AdminUser, db: DB) -> dict:
    g = db.get(RadioIdGroup, gid)
    if g is None:
        raise HTTPException(404, "Group not found")
    audit.record(db, actor_for(admin, request), "radio_group.delete", "radio_group", g.id, {"name": g.name})
    db.delete(g)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------- tone definitions
class ToneIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    tone_a_hz: float = Field(gt=100, lt=4000)
    tone_b_hz: float = Field(gt=100, lt=4000)
    tolerance_hz: float = Field(10.0, gt=0, le=100)
    notify_admins: bool = True
    flag: bool = True
    protect_audio: bool = True
    enabled: bool = True
    notes: str | None = Field(None, max_length=2000)


def tone_dict(t: ToneDefinition) -> dict:
    return {k: getattr(t, k) for k in ("id", "name", "tone_a_hz", "tone_b_hz", "tolerance_hz", "notify_admins",
                                        "flag", "protect_audio", "enabled", "notes")}


@router.get("/tones")
def list_tones(admin: AdminUser, db: DB) -> dict:
    return {"items": [tone_dict(t) for t in db.scalars(select(ToneDefinition).order_by(ToneDefinition.name))]}


@router.post("/tones")
def create_tone(body: ToneIn, request: Request, admin: AdminUser, db: DB) -> dict:
    t = ToneDefinition(**body.model_dump())
    db.add(t)
    db.flush()
    audit.record(db, actor_for(admin, request), "tone.create", "tone_definition", t.id, body.model_dump())
    db.commit()
    return tone_dict(t)


@router.put("/tones/{tid}")
def update_tone(tid: int, body: ToneIn, request: Request, admin: AdminUser, db: DB) -> dict:
    t = db.get(ToneDefinition, tid)
    if t is None:
        raise HTTPException(404, "Tone definition not found")
    audit.record(db, actor_for(admin, request), "tone.update", "tone_definition", t.id,
                 {"before": tone_dict(t), "after": body.model_dump()})
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    db.commit()
    return tone_dict(t)


@router.delete("/tones/{tid}")
def delete_tone(tid: int, request: Request, admin: AdminUser, db: DB) -> dict:
    t = db.get(ToneDefinition, tid)
    if t is None:
        raise HTTPException(404, "Tone definition not found")
    audit.record(db, actor_for(admin, request), "tone.delete", "tone_definition", t.id, tone_dict(t))
    db.delete(t)
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------ paging events
@router.get("/paging")
def list_paging(admin: AdminUser, db: DB, status: str = "", reviewed: bool | None = None,
                limit: int = 100, offset: int = 0) -> dict:
    stmt = select(PagingEvent)
    if status in ("recognized", "unknown"):
        stmt = stmt.where(PagingEvent.status == status)
    if reviewed is not None:
        stmt = stmt.where(PagingEvent.reviewed.is_(reviewed))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(PagingEvent.detected_at.desc()).limit(min(limit, 500)).offset(offset)).unique()
    return {"total": total, "items": [serializers.paging_event(e) for e in rows]}


@router.get("/paging/{eid}")
def paging_detail(eid: int, admin: AdminUser, db: DB) -> dict:
    ev = db.get(PagingEvent, eid)
    if ev is None:
        raise HTTPException(404, "Paging event not found")
    d = serializers.paging_event(ev)
    assoc = db.execute(
        select(PagingAssociation, Transmission)
        .join(Transmission, Transmission.id == PagingAssociation.transmission_id)
        .where(PagingAssociation.paging_event_id == eid)
        .order_by(Transmission.started_at)
    ).unique().all()
    d["associations"] = [
        {"associated": a.associated, "reason": a.reason, "transmission": serializers.transmission(t)} for a, t in assoc
    ]
    d["transmission"] = serializers.transmission(ev.transmission)
    return d


class PagingUpdate(BaseModel):
    reviewed: bool | None = None
    flagged: bool | None = None
    notes: str | None = Field(None, max_length=2000)


@router.patch("/paging/{eid}")
def update_paging(eid: int, body: PagingUpdate, request: Request, admin: AdminUser, db: DB) -> dict:
    ev = db.get(PagingEvent, eid)
    if ev is None:
        raise HTTPException(404, "Paging event not found")
    changes = body.model_dump(exclude_unset=True)
    audit.record(db, actor_for(admin, request), "paging.update", "paging_event", ev.id, changes)
    for k, v in changes.items():
        setattr(ev, k, v)
    db.commit()
    return serializers.paging_event(ev)


@router.post("/paging/{eid}/create-definition")
def definition_from_unknown(eid: int, body: ToneIn, request: Request, admin: AdminUser, db: DB) -> dict:
    """Admin explicitly turns a reviewed unknown detection into a known tone pair."""
    ev = db.get(PagingEvent, eid)
    if ev is None:
        raise HTTPException(404, "Paging event not found")
    t = ToneDefinition(**body.model_dump())
    db.add(t)
    ev.reviewed = True
    db.flush()
    audit.record(db, actor_for(admin, request), "tone.create", "tone_definition", t.id,
                 {**body.model_dump(), "from_paging_event": eid})
    db.commit()
    return tone_dict(t)


@router.post("/transmissions/{tx_id}/detect-tones")
def rerun_tones(tx_id: int, request: Request, admin: AdminUser, db: DB) -> dict:
    tx = db.get(Transmission, tx_id)
    if tx is None:
        raise HTTPException(404, "Transmission not found")
    tx.tone_status = "queued"
    old = db.scalars(select(PagingEvent).where(PagingEvent.transmission_id == tx_id)).unique().all()
    for ev in old:
        db.delete(ev)
    audit.record(db, actor_for(admin, request), "paging.detect", "transmission", tx_id,
                 {"replaced_events": [e.id for e in old]})
    db.commit()
    pipeline.run_tones(tx_id)
    events = db.scalars(select(PagingEvent).where(PagingEvent.transmission_id == tx_id)).unique().all()
    return {"events": [serializers.paging_event(e) for e in events]}
