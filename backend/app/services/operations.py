"""Audited application operations shared by the admin UI and the MCP server."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..audit import Actor
from ..db import utcnow
from ..models import (
    Radio,
    Talkgroup,
    TalkgroupCategory,
    TrafficGroup,
    TrafficGroupTransmission,
    Transcript,
    TranscriptRevision,
    Transmission,
)
from . import search


class OpError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _clean(v: Any, limit: int) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s[:limit] or None


def create_group(db: Session, actor: Actor, title: str, address: str | None = None,
                 case_number: str | None = None, notes: str | None = None,
                 transmission_ids: list[int] | None = None) -> TrafficGroup:
    title_c = _clean(title, 200)
    if not title_c:
        raise OpError("A title is required")
    g = TrafficGroup(
        title=title_c, address=_clean(address, 300), case_number=_clean(case_number, 100),
        notes=_clean(notes, 5000), created_by=actor.name, updated_by=actor.name,
    )
    db.add(g)
    db.flush()
    audit.record(db, actor, "group.create", "traffic_group", g.id,
                 {"title": g.title, "address": g.address, "case_number": g.case_number})
    if transmission_ids:
        add_to_group(db, actor, g.id, transmission_ids)
    return g


def update_group(db: Session, actor: Actor, group_id: int, **changes: Any) -> TrafficGroup:
    g = db.get(TrafficGroup, group_id)
    if g is None:
        raise OpError("Traffic group not found", 404)
    limits = {"title": 200, "address": 300, "case_number": 100, "notes": 5000}
    before, after = {}, {}
    for k, v in changes.items():
        if k not in limits:
            continue
        new = _clean(v, limits[k])
        if k == "title" and not new:
            raise OpError("A title is required")
        if getattr(g, k) != new:
            before[k], after[k] = getattr(g, k), new
            setattr(g, k, new)
    if after:
        g.updated_by = actor.name
        g.updated_at = utcnow()
        audit.record(db, actor, "group.update", "traffic_group", g.id, {"before": before, "after": after})
    return g


def delete_group(db: Session, actor: Actor, group_id: int) -> None:
    g = db.get(TrafficGroup, group_id)
    if g is None:
        raise OpError("Traffic group not found", 404)
    audit.record(db, actor, "group.delete", "traffic_group", g.id,
                 {"title": g.title, "case_number": g.case_number})
    db.delete(g)


def add_to_group(db: Session, actor: Actor, group_id: int, tx_ids: list[int]) -> int:
    g = db.get(TrafficGroup, group_id)
    if g is None:
        raise OpError("Traffic group not found", 404)
    existing_tx = set(db.scalars(select(Transmission.id).where(Transmission.id.in_(tx_ids))))
    missing = set(tx_ids) - existing_tx
    if missing:
        raise OpError(f"Unknown transmission id(s): {sorted(missing)[:10]}", 404)
    present = set(
        db.scalars(
            select(TrafficGroupTransmission.transmission_id).where(
                TrafficGroupTransmission.group_id == group_id,
                TrafficGroupTransmission.transmission_id.in_(tx_ids),
            )
        )
    )
    added = [t for t in dict.fromkeys(tx_ids) if t not in present]
    for t in added:
        db.add(TrafficGroupTransmission(group_id=group_id, transmission_id=t, added_by=actor.name))
    if added:
        g.updated_by, g.updated_at = actor.name, utcnow()
        audit.record(db, actor, "group.add_transmissions", "traffic_group", group_id, {"transmission_ids": added})
    return len(added)


def remove_from_group(db: Session, actor: Actor, group_id: int, tx_ids: list[int]) -> int:
    g = db.get(TrafficGroup, group_id)
    if g is None:
        raise OpError("Traffic group not found", 404)
    rows = db.scalars(
        select(TrafficGroupTransmission).where(
            TrafficGroupTransmission.group_id == group_id, TrafficGroupTransmission.transmission_id.in_(tx_ids)
        )
    ).all()
    for r in rows:
        db.delete(r)
    if rows:
        g.updated_by, g.updated_at = actor.name, utcnow()
        audit.record(db, actor, "group.remove_transmissions", "traffic_group", group_id,
                     {"transmission_ids": [r.transmission_id for r in rows]})
    return len(rows)


def set_protected(db: Session, actor: Actor, tx_ids: list[int], protected: bool) -> int:
    rows = db.scalars(select(Transmission).where(Transmission.id.in_(tx_ids))).unique().all()
    changed = [r.id for r in rows if r.protected != protected]
    for r in rows:
        r.protected = protected
    if changed:
        audit.record(db, actor, "recording.protect" if protected else "recording.unprotect",
                     "transmission", None, {"transmission_ids": changed})
    return len(changed)


def correct_transcript(db: Session, actor: Actor, tx_id: int, text_value: str) -> Transcript:
    tx = db.get(Transmission, tx_id)
    if tx is None:
        raise OpError("Transmission not found", 404)
    new = (text_value or "").strip()[:20000]
    tr = db.get(Transcript, tx_id)
    if tr is None:
        # a manual transcript where Whisper produced none; original stays empty
        tr = Transcript(transmission_id=tx_id, original_text="", text="", model=None)
        db.add(tr)
        db.flush()
    if tr.text == new:
        return tr
    db.add(TranscriptRevision(transmission_id=tx_id, text_before=tr.text, text_after=new, actor=actor.name))
    audit.record(db, actor, "transcript.correct", "transmission", tx_id,
                 {"before": tr.text[:2000], "after": new[:2000], "whisper_original_preserved": True})
    tr.text = new
    tr.corrected_at = utcnow()
    tr.corrected_by = actor.name
    if tx.transcript_status != "done":
        tx.transcript_status = "done"
    search.index_transcript(db, tx_id, new)
    return tr


def update_talkgroup(db: Session, actor: Actor, tg_id: int, **changes: Any) -> Talkgroup:
    tg = db.get(Talkgroup, tg_id)
    if tg is None:
        raise OpError("Talkgroup not found", 404)
    before, after = {}, {}
    if "name" in changes:
        new = _clean(changes["name"], 120)
        if tg.name != new:
            before["name"], after["name"] = tg.name, new
            tg.name = new
    if "category_id" in changes:
        cid = changes["category_id"]
        if cid is not None and db.get(TalkgroupCategory, cid) is None:
            raise OpError("Category not found", 404)
        if tg.category_id != cid:
            before["category_id"], after["category_id"] = tg.category_id, cid
            tg.category_id = cid
    for flag in ("notify_activity", "tone_monitor"):
        if flag in changes and changes[flag] is not None and getattr(tg, flag) != bool(changes[flag]):
            before[flag], after[flag] = getattr(tg, flag), bool(changes[flag])
            setattr(tg, flag, bool(changes[flag]))
    if after:
        audit.record(db, actor, "talkgroup.update", "talkgroup", tg.id,
                     {"tgid": tg.tgid, "before": before, "after": after})
    return tg


def update_radio(db: Session, actor: Actor, radio_pk: int, alias: str | None) -> Radio:
    r = db.get(Radio, radio_pk)
    if r is None:
        raise OpError("Radio not found", 404)
    new = _clean(alias, 120)
    if r.alias != new:
        audit.record(db, actor, "radio.alias", "radio", r.id,
                     {"radio_id": r.radio_id, "before": r.alias, "after": new})
        r.alias = new
    return r
