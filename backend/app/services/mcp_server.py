"""Built-in MCP server (Streamable HTTP at /mcp).

Authentication: administrator-issued bearer tokens (hashed at rest).
Authorization: per-token scopes, checked per tool. "admin" covers the
high-impact operations and is never granted by default.

Deliberately NOT exposed: account management, retention/configuration
changes, data deletion, arbitrary SQL, shell or filesystem access.
"""
from __future__ import annotations

import functools
import json
import logging
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import func, or_, select
from starlette.responses import JSONResponse

from .. import audit, serializers, settings_store
from ..audit import Actor
from ..config import APP_VERSION
from ..db import session_scope, utcnow
from ..models import (
    ApiToken,
    AuditLog,
    ExportJob,
    PagingAssociation,
    PagingEvent,
    Radio,
    Talkgroup,
    TalkgroupCategory,
    TrafficGroup,
    TrafficGroupTransmission,
    Transmission,
)
from ..security import sha256_hex
from . import exports, operations, search, transcription

log = logging.getLogger("open_p25.mcp")

SCOPE_DESCRIPTIONS = {
    "search": "Search and read transmissions, transcripts, directory, paging events, traffic groups and summaries; "
    "download original audio",
    "groups": "Create and edit manual traffic groups (title, address, case number) and their transmissions",
    "export": "Create PDF/Excel/audio exports and download results",
    "directory": "Rename talkgroups, set talkgroup categories and radio aliases",
    "admin": "High-impact: protect/unprotect recordings, correct transcripts, delete traffic groups, requeue "
    "transcription, read system status and the audit log",
}
ALL_SCOPES = list(SCOPE_DESCRIPTIONS)
DEFAULT_SCOPES = ["search", "groups", "export", "directory"]


@dataclass(frozen=True)
class TokenCtx:
    id: int
    name: str
    scopes: frozenset[str]
    ip: str | None

    @property
    def actor(self) -> Actor:
        return Actor(type="token", name=f"mcp:{self.name}#{self.id}", ip=self.ip, scopes=self.scopes)


current_token: ContextVar[TokenCtx | None] = ContextVar("current_token", default=None)

mcp = MCPServer(
    name="open-p25",
    version="1.0",
    instructions=(
        "Open-P25 radio transmission records. Every result carries transmission ids; cite them so people can verify "
        "against the original recording. Summaries you write are not authoritative: the original audio and "
        "transcript are. Transcripts are machine-generated (Whisper) unless marked corrected."
    ),
)


def _limit(n: int | None, default: int = 50) -> int:
    cap = int(settings_store.get("mcp.max_results") or 200)
    return max(1, min(int(n or default), cap))


def _short(v: Any) -> Any:
    s = json.dumps(v, default=str)
    return v if len(s) <= 1500 else s[:1500] + "…"


def tool(scope: str, *, audit_reads: bool = True):
    """Register an MCP tool with scope enforcement and auditing."""

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            ctx = current_token.get()
            if ctx is None:
                raise ToolError("Not authenticated")
            if scope not in ctx.scopes:
                with session_scope() as db:
                    audit.record(db, ctx.actor, f"mcp.{fn.__name__}", "mcp_tool", fn.__name__,
                                 {"args": _short(kwargs), "error": f"missing scope {scope}"}, result="denied")
                raise ToolError(f"This token does not have the '{scope}' scope required by {fn.__name__}.")
            try:
                result = fn(*args, **kwargs)
            except Exception as exc:
                with session_scope() as db:
                    audit.record(db, ctx.actor, f"mcp.{fn.__name__}", "mcp_tool", fn.__name__,
                                 {"args": _short(kwargs), "error": str(exc)[:500]}, result="error")
                if isinstance(exc, (operations.OpError, ValueError, PermissionError, LookupError)):
                    raise ToolError(str(exc)) from None
                raise
            if audit_reads or scope != "search":
                with session_scope() as db:
                    audit.record(db, ctx.actor, f"mcp.{fn.__name__}", "mcp_tool", fn.__name__,
                                 {"args": _short(kwargs)})
            return result

        mcp.tool(description=fn.__doc__)(wrapper)
        return wrapper

    return deco


def _filters(**kw: Any) -> search.Filters:
    try:
        return search.Filters.from_dict({k: v for k, v in kw.items() if v not in (None, "", [])})
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid filter: {exc}") from None


def _tx_brief(t: Transmission, groups=None, paging=None) -> dict[str, Any]:
    d = serializers.transmission(t, groups=groups, paging=paging)
    d["audio_download"] = f"/api/token/audio/{t.id}" if d.pop("audio_url") else None
    return d


# --------------------------------------------------------------------- read
@tool("search")
def search_transmissions(
    transcript_query: str | None = None,
    start: str | None = None,
    end: str | None = None,
    talkgroup_ids: list[int] | None = None,
    radio: str | None = None,
    paging_only: bool = False,
    group_id: int | None = None,
    case_number: str | None = None,
    limit: int = 50,
    offset: int = 0,
    order: str = "desc",
) -> dict[str, Any]:
    """Search transmissions. All filters combine (AND). transcript_query is full-text: words must all match, "quoted phrases" match exactly, OR between terms matches either.
    start/end are ISO-8601 datetimes (UTC unless an offset is given); end is exclusive. talkgroup_ids are
    Open-P25 talkgroup ids (see list_talkgroups). radio is a radio ID number or alias text. Returns
    transmission records with ids, timestamps, talkgroup, radio, duration, transcript and links."""
    f = _filters(q=transcript_query, start=start, end=end, talkgroup_ids=talkgroup_ids, radio=radio,
                 paging=paging_only, group_id=group_id, case_number=case_number)
    with session_scope() as db:
        rows, total = search.run(db, f, None, limit=_limit(limit), offset=max(0, offset),
                                 order="asc" if order == "asc" else "desc")
        g, p = search.related(db, [r.id for r in rows])
        return {"total": total, "offset": offset, "items": [_tx_brief(r, g[r.id], p[r.id]) for r in rows]}


@tool("search")
def get_transmission(transmission_id: int) -> dict[str, Any]:
    """Full metadata for one transmission: transcript (current and original Whisper text), source metadata,
    original audio reference (sha256, size, download path), traffic groups and paging associations."""
    with session_scope() as db:
        t = db.get(Transmission, transmission_id)
        if t is None:
            raise ValueError("Transmission not found")
        g, p = search.related(db, [t.id])
        d = _tx_brief(t, g[t.id], p[t.id])
        tr = t.transcript
        d["transcript_original_whisper"] = tr.original_text if tr else None
        d["raw_source_metadata"] = t.raw_metadata
        orig = t.original_audio
        d["original_audio"] = (
            {"sha256": orig.sha256, "size_bytes": orig.size_bytes, "content_type": orig.content_type,
             "original_filename": orig.original_filename, "download_path": f"/api/token/audio/{t.id}"}
            if orig else None
        )
        d["paging_associations"] = [
            {"paging_event_id": a.paging_event_id, "associated": a.associated, "reason": a.reason}
            for a in db.scalars(select(PagingAssociation).where(PagingAssociation.transmission_id == t.id))
        ]
        return d


@tool("search", audit_reads=False)
def list_talkgroups(query: str | None = None, category: str | None = None, limit: int = 200) -> dict[str, Any]:
    """List talkgroups (id, numeric talkgroup ID, display name, category, system). Placeholder entries have
    no admin-assigned name yet and show the numeric ID."""
    with session_scope() as db:
        stmt = select(Talkgroup)
        if query:
            like = f"%{search._like_escape(query.strip())}%"
            conds = [Talkgroup.name.ilike(like, escape="\\"), Talkgroup.source_label.ilike(like, escape="\\")]
            if query.strip().isdigit():
                conds.append(Talkgroup.tgid == int(query.strip()))
            stmt = stmt.where(or_(*conds))
        if category:
            stmt = stmt.join(TalkgroupCategory, isouter=False).where(TalkgroupCategory.name.ilike(category))
        rows = db.scalars(stmt.order_by(Talkgroup.tgid).limit(_limit(limit, 200))).unique()
        return {"items": [serializers.talkgroup(t) for t in rows]}


@tool("search", audit_reads=False)
def list_radios(query: str | None = None, limit: int = 200) -> dict[str, Any]:
    """List radio IDs and their assigned aliases. query matches alias text or exact radio ID."""
    with session_scope() as db:
        stmt = select(Radio)
        if query:
            like = f"%{search._like_escape(query.strip())}%"
            conds = [Radio.alias.ilike(like, escape="\\"), Radio.source_alias.ilike(like, escape="\\")]
            if query.strip().isdigit():
                conds.append(Radio.radio_id == int(query.strip()))
            stmt = stmt.where(or_(*conds))
        rows = db.scalars(stmt.order_by(Radio.radio_id).limit(_limit(limit, 200))).unique()
        return {"items": [serializers.radio(r) for r in rows]}


@tool("search", audit_reads=False)
def list_categories() -> dict[str, Any]:
    """List talkgroup categories."""
    with session_scope() as db:
        return {"items": [{"id": c.id, "name": c.name} for c in db.scalars(select(TalkgroupCategory))]}


@tool("search")
def search_paging_events(
    start: str | None = None, end: str | None = None, status: str | None = "recognized",
    talkgroup_ids: list[int] | None = None, limit: int = 50, offset: int = 0,
) -> dict[str, Any]:
    """Search two-tone paging detections. status: recognized | unknown | all."""
    with session_scope() as db:
        stmt = select(PagingEvent)
        if status in ("recognized", "unknown"):
            stmt = stmt.where(PagingEvent.status == status)
        if start:
            stmt = stmt.where(PagingEvent.detected_at >= search._parse_dt(start))
        if end:
            stmt = stmt.where(PagingEvent.detected_at < search._parse_dt(end))
        if talkgroup_ids:
            stmt = stmt.where(PagingEvent.talkgroup_id.in_(talkgroup_ids))
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(stmt.order_by(PagingEvent.detected_at.desc()).limit(_limit(limit)).offset(offset)).unique()
        return {"total": total, "items": [serializers.paging_event(e) for e in rows]}


@tool("search")
def get_paging_event(paging_event_id: int) -> dict[str, Any]:
    """One paging event with its tone audio transmission and every nearby transmission, including whether it
    was attached and why (radio ID group rule)."""
    with session_scope() as db:
        ev = db.get(PagingEvent, paging_event_id)
        if ev is None:
            raise ValueError("Paging event not found")
        d = serializers.paging_event(ev)
        d["tone_transmission"] = _tx_brief(ev.transmission)
        rows = db.execute(
            select(PagingAssociation, Transmission)
            .join(Transmission, Transmission.id == PagingAssociation.transmission_id)
            .where(PagingAssociation.paging_event_id == ev.id)
            .order_by(Transmission.started_at)
        ).unique().all()
        d["associations"] = [{"associated": a.associated, "reason": a.reason, "transmission": _tx_brief(t)} for a, t in rows]
        return d


@tool("search")
def get_transmissions_for_summary(
    start: str | None = None,
    end: str | None = None,
    talkgroup_ids: list[int] | None = None,
    radio: str | None = None,
    transcript_query: str | None = None,
    group_id: int | None = None,
    paging_only: bool = False,
    max_items: int = 200,
) -> dict[str, Any]:
    """Source-grounded material for summarising a set of transmissions: chronological entries (id, time,
    talkgroup, radio, duration, transcript) plus coverage statistics (how many lack transcripts). Cite the
    transmission ids in any summary; the recordings and transcripts remain authoritative."""
    f = _filters(q=transcript_query, start=start, end=end, talkgroup_ids=talkgroup_ids, radio=radio,
                 group_id=group_id, paging=paging_only)
    with session_scope() as db:
        rows, total = search.run(db, f, None, limit=_limit(max_items, 200), order="asc")
        _g, p = search.related(db, [r.id for r in rows])
        entries = []
        for r in rows:
            entries.append({
                "id": r.id,
                "time_utc": serializers.iso(r.started_at),
                "talkgroup": f"{r.talkgroup.display_name} ({r.source_tgid})",
                "radio": (r.radio.display_name if r.radio else None),
                "duration_s": round(r.duration_ms / 1000, 1) if r.duration_ms else None,
                "transcript": r.transcript.text if r.transcript else None,
                "transcript_status": r.transcript_status,
                "paging": p[r.id] or None,
            })
        return {
            "total_matching": total,
            "returned": len(entries),
            "truncated": (total or 0) > len(entries),
            "without_transcript": sum(1 for e in entries if not e["transcript"]),
            "time_span_utc": [entries[0]["time_utc"], entries[-1]["time_utc"]] if entries else None,
            "talkgroups": sorted({e["talkgroup"] for e in entries}),
            "radios": sorted({e["radio"] for e in entries if e["radio"]}),
            "entries": entries,
            "note": "Machine transcripts may contain errors. Verify against the original audio before relying on a summary.",
        }


# ------------------------------------------------------------ traffic groups
def _group(db, g: TrafficGroup, with_tx: bool = False) -> dict[str, Any]:
    d = {
        "id": g.id, "title": g.title, "address": g.address, "case_number": g.case_number, "notes": g.notes,
        "created_by": g.created_by, "created_at": serializers.iso(g.created_at),
        "updated_by": g.updated_by, "updated_at": serializers.iso(g.updated_at),
    }
    if with_tx:
        rows = db.scalars(
            select(Transmission)
            .join(TrafficGroupTransmission, TrafficGroupTransmission.transmission_id == Transmission.id)
            .where(TrafficGroupTransmission.group_id == g.id)
            .order_by(Transmission.started_at)
            .limit(1000)
        ).unique()
        d["transmissions"] = [_tx_brief(t) for t in rows]
    return d


@tool("search")
def list_traffic_groups(query: str | None = None, limit: int = 50) -> dict[str, Any]:
    """List manual traffic groups/incidents; query matches title, address or case number."""
    with session_scope() as db:
        stmt = select(TrafficGroup)
        if query:
            like = f"%{search._like_escape(query.strip())}%"
            stmt = stmt.where(or_(TrafficGroup.title.ilike(like, escape="\\"), TrafficGroup.address.ilike(like, escape="\\"),
                                  TrafficGroup.case_number.ilike(like, escape="\\")))
        rows = db.scalars(stmt.order_by(TrafficGroup.updated_at.desc()).limit(_limit(limit))).all()
        return {"items": [_group(db, g) for g in rows]}


@tool("search")
def get_traffic_group(group_id: int) -> dict[str, Any]:
    """A traffic group with its transmissions in chronological order."""
    with session_scope() as db:
        g = db.get(TrafficGroup, group_id)
        if g is None:
            raise ValueError("Traffic group not found")
        return _group(db, g, with_tx=True)


@tool("groups")
def create_traffic_group(title: str, address: str | None = None, case_number: str | None = None,
                         notes: str | None = None, transmission_ids: list[int] | None = None) -> dict[str, Any]:
    """Create a manual traffic group/incident, optionally with transmissions."""
    ctx = current_token.get()
    with session_scope() as db:
        g = operations.create_group(db, ctx.actor, title, address, case_number, notes, transmission_ids)
        return _group(db, g)


@tool("groups")
def update_traffic_group(group_id: int, title: str | None = None, address: str | None = None,
                         case_number: str | None = None, notes: str | None = None) -> dict[str, Any]:
    """Update a traffic group's title, address, case number or notes. Omitted fields are unchanged; pass an
    empty string to clear address/case number/notes."""
    ctx = current_token.get()
    changes = {k: v for k, v in {"title": title, "address": address, "case_number": case_number, "notes": notes}.items()
               if v is not None}
    with session_scope() as db:
        g = operations.update_group(db, ctx.actor, group_id, **changes)
        return _group(db, g)


@tool("groups")
def add_transmissions_to_group(group_id: int, transmission_ids: list[int]) -> dict[str, Any]:
    """Associate transmissions with a traffic group."""
    ctx = current_token.get()
    with session_scope() as db:
        return {"added": operations.add_to_group(db, ctx.actor, group_id, transmission_ids)}


@tool("groups")
def remove_transmissions_from_group(group_id: int, transmission_ids: list[int]) -> dict[str, Any]:
    """Remove transmissions from a traffic group (the recordings themselves are not affected)."""
    ctx = current_token.get()
    with session_scope() as db:
        return {"removed": operations.remove_from_group(db, ctx.actor, group_id, transmission_ids)}


@tool("admin")
def delete_traffic_group(group_id: int, confirm: bool = False) -> dict[str, Any]:
    """HIGH IMPACT. Delete a traffic group (recordings are kept). Requires confirm=true."""
    if not confirm:
        raise ValueError("Set confirm=true to delete the traffic group.")
    ctx = current_token.get()
    with session_scope() as db:
        operations.delete_group(db, ctx.actor, group_id)
    return {"deleted": group_id}


# ------------------------------------------------------------------- exports
@tool("export")
def create_export(kind: str, title: str | None = None, transcript_query: str | None = None, start: str | None = None,
                  end: str | None = None, talkgroup_ids: list[int] | None = None, radio: str | None = None,
                  paging_only: bool = False, group_id: int | None = None, case_number: str | None = None,
                  transmission_ids: list[int] | None = None) -> dict[str, Any]:
    """Start an export. kind: pdf (incident log), xlsx (full dataset), audio (ZIP of original recordings +
    manifest), combined_mp3 (ZIP with every call joined into one MP3, oldest first, with chapter markers and a
    call index giving each call's offset) or bundle (PDF + Excel + original audio + combined MP3). Poll
    get_export_status for the result."""
    ctx = current_token.get()
    f = _filters(q=transcript_query, start=start, end=end, talkgroup_ids=talkgroup_ids, radio=radio,
                 paging=paging_only, group_id=group_id, case_number=case_number, transmission_ids=transmission_ids)
    filters = f.to_dict()
    if title:
        filters["title"] = title[:150]
    job_id = exports.submit(kind, filters, ctx.actor.name, None, None)
    with session_scope() as db:
        return _export(db.get(ExportJob, job_id))


def _export(job: ExportJob) -> dict[str, Any]:
    d = exports.job_dict(job)
    d["download_url"] = f"/api/token/exports/{job.id}/download" if job.status == "done" else None
    return d


@tool("export", audit_reads=False)
def get_export_status(export_id: int) -> dict[str, Any]:
    """Status of an export job and its download path when complete (bearer token required to download)."""
    ctx = current_token.get()
    with session_scope() as db:
        job = db.get(ExportJob, export_id)
        if job is None or job.requested_by != ctx.actor.name:
            raise ValueError("Export not found for this token")
        return _export(job)


# ----------------------------------------------------------------- directory
@tool("directory")
def update_talkgroup(talkgroup_id: int, name: str | None = None, category: str | None = None) -> dict[str, Any]:
    """Set a talkgroup's display name and/or category (by category name; empty string = uncategorized)."""
    ctx = current_token.get()
    changes: dict[str, Any] = {}
    with session_scope() as db:
        if name is not None:
            changes["name"] = name
        if category is not None:
            if category.strip() == "":
                changes["category_id"] = None
            else:
                cat = db.scalar(select(TalkgroupCategory).where(TalkgroupCategory.name.ilike(category.strip())))
                if cat is None:
                    raise ValueError(f"Unknown category '{category}'")
                changes["category_id"] = cat.id
        tg = operations.update_talkgroup(db, ctx.actor, talkgroup_id, **changes)
        return serializers.talkgroup(tg)


@tool("directory")
def set_radio_alias(radio_id: int, alias: str, system_id: int | None = None) -> dict[str, Any]:
    """Assign an alias to a radio ID (numeric radio ID as heard on air). Empty alias reverts to placeholder."""
    ctx = current_token.get()
    with session_scope() as db:
        stmt = select(Radio).where(Radio.radio_id == radio_id)
        if system_id:
            stmt = stmt.where(Radio.system_id == system_id)
        radios = db.scalars(stmt).unique().all()
        if not radios:
            raise ValueError("Radio ID not found in the directory")
        if len(radios) > 1:
            raise ValueError("Radio ID exists on several systems; pass system_id")
        r = operations.update_radio(db, ctx.actor, radios[0].id, alias)
        return serializers.radio(r)


# --------------------------------------------------------------------- admin
@tool("admin")
def set_recording_protection(transmission_ids: list[int], protected: bool) -> dict[str, Any]:
    """HIGH IMPACT. Protect (exclude from automatic retention deletion) or unprotect recordings."""
    ctx = current_token.get()
    with session_scope() as db:
        return {"changed": operations.set_protected(db, ctx.actor, transmission_ids, protected)}


@tool("admin")
def correct_transcript(transmission_id: int, text: str) -> dict[str, Any]:
    """HIGH IMPACT. Replace the current transcript text. The original Whisper output is preserved and the
    correction is recorded with this token's identity."""
    ctx = current_token.get()
    with session_scope() as db:
        tr = operations.correct_transcript(db, ctx.actor, transmission_id, text)
        return {"transmission_id": transmission_id, "text": tr.text, "original_whisper_text": tr.original_text}


@tool("admin")
def requeue_transcription(transmission_ids: list[int]) -> dict[str, Any]:
    """Queue transmissions for (re-)transcription by the external Whisper service."""
    return {"queued": transcription.requeue(transmission_ids)}


@tool("admin")
def get_system_status() -> dict[str, Any]:
    """Operational status: ingestion, Whisper queue, storage and counts."""
    from ..routers.admin_ops import sdrtrunk_status, storage_status, whisper_status

    with session_scope() as db:
        st = storage_status(db)
        st.pop("recordings_dir", None)  # no host paths through MCP
        return {"version": APP_VERSION, "sdrtrunk": sdrtrunk_status(), "whisper": whisper_status(), "storage": st}


@tool("admin")
def get_audit_log(start: str | None = None, end: str | None = None, action_prefix: str | None = None,
                  actor: str | None = None, limit: int = 100) -> dict[str, Any]:
    """Read audit log entries (newest first)."""
    with session_scope() as db:
        stmt = select(AuditLog)
        if start:
            stmt = stmt.where(AuditLog.ts >= search._parse_dt(start))
        if end:
            stmt = stmt.where(AuditLog.ts < search._parse_dt(end))
        if action_prefix:
            stmt = stmt.where(AuditLog.action.like(action_prefix.replace("%", "") + "%"))
        if actor:
            stmt = stmt.where(AuditLog.actor == actor)
        rows = db.scalars(stmt.order_by(AuditLog.id.desc()).limit(_limit(limit, 100))).all()
        return {"items": [
            {"ts": serializers.iso(a.ts), "actor": a.actor, "action": a.action, "target_type": a.target_type,
             "target_id": a.target_id, "result": a.result, "details": a.details} for a in rows
        ]}


# ----------------------------------------------------------------- transport
mcp_http_app = mcp.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


def authenticate_bearer(header: str | None, ip: str | None) -> TokenCtx | None:
    if not header or not header.lower().startswith("bearer "):
        return None
    token = header[7:].strip()
    if not token or len(token) > 200:
        return None
    with session_scope() as db:
        t = db.scalar(select(ApiToken).where(ApiToken.token_hash == sha256_hex(token)))
        if t is None or t.revoked_at is not None:
            return None
        now = utcnow()
        if t.last_used_at is None or now - t.last_used_at > timedelta(seconds=60):
            t.last_used_at = now
        return TokenCtx(id=t.id, name=t.name, scopes=frozenset(t.scopes or []), ip=ip)


class MCPGate:
    """ASGI wrapper: routes /mcp to the MCP app after token authentication."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not (scope["path"] == "/mcp" or scope["path"] == "/mcp/"):
            return await self.app(scope, receive, send)
        if not settings_store.get("mcp.enabled"):
            return await JSONResponse({"error": "The MCP server is disabled by the administrator."}, 404)(scope, receive, send)
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        client = scope.get("client")
        from starlette.concurrency import run_in_threadpool

        ctx = await run_in_threadpool(authenticate_bearer, headers.get("authorization"), client[0] if client else None)
        if ctx is None:
            return await JSONResponse(
                {"error": "A valid Open-P25 MCP token is required (Authorization: Bearer <token>)."},
                401,
                headers={"WWW-Authenticate": 'Bearer realm="open-p25"'},
            )(scope, receive, send)
        if scope["path"] == "/mcp/":
            scope = dict(scope, path="/mcp", raw_path=b"/mcp")
        token = current_token.set(ctx)
        try:
            await mcp_http_app(scope, receive, send)
        finally:
            current_token.reset(token)
