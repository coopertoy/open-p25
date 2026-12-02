from __future__ import annotations

from datetime import datetime
from typing import Any

from .models import PagingEvent, Radio, Talkgroup, Transmission, User


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def talkgroup(tg: Talkgroup) -> dict[str, Any]:
    return {
        "id": tg.id,
        "tgid": tg.tgid,
        "name": tg.display_name,
        "custom_name": tg.name,
        "placeholder": tg.name is None,
        "source_label": tg.source_label,
        "source_group": tg.source_group,
        "category_id": tg.category_id,
        "category": tg.category.name if tg.category else None,
        "system_id": tg.system_id,
        "system": tg.system.name or tg.system.source_label or tg.system.source_system_id,
        "notify_activity": tg.notify_activity,
        "tone_monitor": tg.tone_monitor,
        "last_seen_at": iso(tg.last_seen_at),
    }


def radio(r: Radio) -> dict[str, Any]:
    return {
        "id": r.id,
        "radio_id": r.radio_id,
        "alias": r.alias,
        "name": r.display_name,
        "placeholder": r.alias is None,
        "source_alias": r.source_alias,
        "system_id": r.system_id,
        "system": r.system.name or r.system.source_label or r.system.source_system_id,
        "last_seen_at": iso(r.last_seen_at),
    }


def transmission(tx: Transmission, *, groups: list[dict] | None = None, paging: list[dict] | None = None) -> dict[str, Any]:
    tr = tx.transcript
    orig = tx.original_audio
    d = {
        "id": tx.id,
        "started_at": iso(tx.started_at),
        "duration_ms": tx.duration_ms,
        "system": tx.system.name or tx.system.source_label or tx.system.source_system_id,
        "system_id": tx.system_id,
        "talkgroup_id": tx.talkgroup_id,
        "tgid": tx.source_tgid,
        "talkgroup": tx.talkgroup.display_name,
        "category": tx.talkgroup.category.name if tx.talkgroup.category else None,
        "radio_id": tx.source_radio_id,
        "radio_alias": tx.radio.alias if tx.radio else None,
        "radio_name": tx.radio.display_name if tx.radio else (str(tx.source_radio_id) if tx.source_radio_id else None),
        "talker_alias": tx.talker_alias or None,
        "frequency_hz": tx.frequency_hz or None,
        "transcript": tr.text if tr else None,
        "transcript_corrected": bool(tr and tr.corrected_at),
        "transcript_status": tx.transcript_status,
        "protected": tx.protected,
        "audio_url": f"/api/audio/{tx.id}" if orig else None,
        "audio_type": orig.content_type if orig else None,
    }
    if groups is not None:
        d["groups"] = groups
    if paging is not None:
        d["paging"] = paging
    return d


def paging_event(ev: PagingEvent) -> dict[str, Any]:
    return {
        "id": ev.id,
        "transmission_id": ev.transmission_id,
        "detected_at": iso(ev.detected_at),
        "talkgroup_id": ev.talkgroup_id,
        "talkgroup": ev.talkgroup.display_name,
        "tone_a_hz": round(ev.tone_a_hz, 1),
        "tone_b_hz": round(ev.tone_b_hz, 1),
        "tone_a_ms": ev.tone_a_ms,
        "tone_b_ms": ev.tone_b_ms,
        "status": ev.status,
        "definition_id": ev.definition_id,
        "definition": ev.definition.name if ev.definition else None,
        "flagged": ev.flagged,
        "reviewed": ev.reviewed,
        "preroll_s": ev.preroll_s,
        "postroll_s": ev.postroll_s,
        "association_rule": ev.association_rule,
        "notified": ev.notified,
        "notes": ev.notes,
    }


def user(u: User) -> dict[str, Any]:
    return {
        "id": u.id,
        "username": u.username,
        "kind": u.kind,
        "is_admin": u.is_admin,
        "can_scanner": u.can_scanner or u.is_admin,
        "can_recall": (u.can_recall or u.is_admin) and u.kind != "device",
        "all_talkgroups": u.all_talkgroups or u.is_admin,
        "theme": u.theme,
        "must_change_password": u.must_change_password,
        "default_profile_id": u.default_profile_id,
    }
