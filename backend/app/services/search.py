"""Server-side Recall search shared by the UI, exports and MCP."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Select, and_, exists, or_, select, text
from sqlalchemy.orm import Session

from ..models import (
    PagingEvent,
    Radio,
    Talkgroup,
    TrafficGroup,
    TrafficGroupTransmission,
    Transmission,
)

FTS_DDL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS transcript_fts USING fts5("
    "text, transmission_id UNINDEXED, tokenize='unicode61 remove_diacritics 2')"
)


def ensure_fts(db: Session) -> None:
    db.execute(text(FTS_DDL))


def index_transcript(db: Session, transmission_id: int, body: str) -> None:
    db.execute(text("DELETE FROM transcript_fts WHERE transmission_id = :id"), {"id": transmission_id})
    if body:
        db.execute(
            text("INSERT INTO transcript_fts(text, transmission_id) VALUES (:t, :id)"),
            {"t": body, "id": transmission_id},
        )


def remove_from_index(db: Session, transmission_ids: list[int]) -> None:
    for i in range(0, len(transmission_ids), 500):
        chunk = transmission_ids[i : i + 500]
        params = {f"p{n}": v for n, v in enumerate(chunk)}
        db.execute(
            text(f"DELETE FROM transcript_fts WHERE transmission_id IN ({','.join(':' + k for k in params)})"),
            params,
        )


_TOKEN = re.compile(r"\w+", re.UNICODE)


_TERM = re.compile(r'"([^"]*)"|(\S+)')


def fts_query(user_text: str) -> str | None:
    """Turn free text into a safe FTS5 query.

    * words match as prefixes (``engine`` finds "engines"), all words must match;
    * ``"exact phrase"`` matches the phrase;
    * ``OR`` (upper case) between terms matches either: ``fire OR smoke``.
    Every token is quoted, so user input can never inject FTS5 syntax.
    """
    groups: list[list[str]] = []
    join_next = False
    for m in _TERM.finditer(user_text[:500]):
        phrase, word = m.group(1), m.group(2)
        if word == "OR":
            join_next = bool(groups)
            continue
        toks = _TOKEN.findall(phrase if phrase is not None else word)
        if not toks:
            continue
        if phrase is None and len(toks) == 1:
            term = f'"{toks[0]}"*'
        else:
            term = '"' + " ".join(toks) + '"'
        if join_next and groups:
            groups[-1].append(term)
        else:
            groups.append([term])
        join_next = False
        if sum(len(g) for g in groups) >= 20:
            break
    if not groups:
        return None
    return " AND ".join(g[0] if len(g) == 1 else "(" + " OR ".join(g) + ")" for g in groups)


def _parse_dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip().replace("Z", "+00:00")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            s += "T00:00:00+00:00"
        dt = datetime.fromisoformat(s)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


@dataclass
class Filters:
    q: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    talkgroup_ids: list[int] = field(default_factory=list)
    system_ids: list[int] = field(default_factory=list)
    category_ids: list[int] = field(default_factory=list)
    radio: str | None = None  # radio id number or alias text
    radio_ids: list[int] = field(default_factory=list)  # raw radio ID numbers
    paging: bool = False
    paging_event_id: int | None = None
    group_id: int | None = None
    case_number: str | None = None
    protected: bool | None = None
    transmission_ids: list[int] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> Filters:
        d = d or {}

        def ints(key: str) -> list[int]:
            v = d.get(key) or []
            if isinstance(v, (int, str)):
                v = [v]
            out = []
            for x in v:
                try:
                    out.append(int(x))
                except (TypeError, ValueError):
                    raise ValueError(f"invalid value in {key}") from None
            return out[:500]

        def opt_int(key: str) -> int | None:
            v = d.get(key)
            return int(v) if v not in (None, "") else None

        prot = d.get("protected")
        return cls(
            q=(str(d["q"]).strip()[:300] or None) if d.get("q") else None,
            start=_parse_dt(d.get("start")),
            end=_parse_dt(d.get("end")),
            talkgroup_ids=ints("talkgroup_ids"),
            system_ids=ints("system_ids"),
            category_ids=ints("category_ids"),
            radio=(str(d["radio"]).strip()[:100] or None) if d.get("radio") else None,
            radio_ids=ints("radio_ids"),
            paging=bool(d.get("paging")),
            paging_event_id=opt_int("paging_event_id"),
            group_id=opt_int("group_id"),
            case_number=(str(d["case_number"]).strip()[:100] or None) if d.get("case_number") else None,
            protected=None if prot in (None, "") else bool(prot),
            transmission_ids=ints("transmission_ids"),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in self.__dict__.items():
            if v in (None, [], False):
                continue
            out[k] = v.isoformat() + "Z" if isinstance(v, datetime) else v
        return out


def build_query(f: Filters, allowed_talkgroups: set[int] | None) -> Select:
    stmt = select(Transmission)
    conds = []
    if allowed_talkgroups is not None:
        conds.append(Transmission.talkgroup_id.in_(allowed_talkgroups or {-1}))
    if f.start:
        conds.append(Transmission.started_at >= f.start)
    if f.end:
        conds.append(Transmission.started_at < f.end)
    if f.talkgroup_ids:
        conds.append(Transmission.talkgroup_id.in_(f.talkgroup_ids))
    if f.system_ids:
        conds.append(Transmission.system_id.in_(f.system_ids))
    if f.category_ids:
        conds.append(
            Transmission.talkgroup_id.in_(select(Talkgroup.id).where(Talkgroup.category_id.in_(f.category_ids)))
        )
    if f.radio_ids:
        conds.append(Transmission.source_radio_id.in_(f.radio_ids))
    if f.radio:
        like = f"%{_like_escape(f.radio)}%"
        alias_match = select(Radio.id).where(or_(Radio.alias.ilike(like, escape="\\"),
                                                 Radio.source_alias.ilike(like, escape="\\")))
        if f.radio.isdigit():
            conds.append(or_(Transmission.source_radio_id == int(f.radio), Transmission.radio_pk.in_(alias_match)))
        else:
            conds.append(Transmission.radio_pk.in_(alias_match))
    if f.paging:
        conds.append(exists().where(PagingEvent.transmission_id == Transmission.id))
    if f.paging_event_id:
        conds.append(exists().where(and_(PagingEvent.id == f.paging_event_id, PagingEvent.transmission_id == Transmission.id)))
    if f.group_id:
        conds.append(
            exists().where(
                and_(
                    TrafficGroupTransmission.group_id == f.group_id,
                    TrafficGroupTransmission.transmission_id == Transmission.id,
                )
            )
        )
    if f.case_number:
        conds.append(
            exists().where(
                and_(
                    TrafficGroupTransmission.transmission_id == Transmission.id,
                    TrafficGroupTransmission.group_id == TrafficGroup.id,
                    TrafficGroup.case_number.ilike(f"%{_like_escape(f.case_number)}%", escape="\\"),
                )
            )
        )
    if f.protected is not None:
        conds.append(Transmission.protected.is_(f.protected))
    if f.transmission_ids:
        conds.append(Transmission.id.in_(f.transmission_ids))
    if f.q:
        q = fts_query(f.q)
        if q:
            conds.append(
                Transmission.id.in_(
                    select(text("transmission_id")).select_from(text("transcript_fts")).where(
                        text("transcript_fts MATCH :fts").bindparams(fts=q)
                    )
                )
            )
    if conds:
        stmt = stmt.where(and_(*conds))
    return stmt


def _like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def run(
    db: Session,
    f: Filters,
    allowed: set[int] | None,
    *,
    limit: int = 50,
    offset: int = 0,
    order: str = "desc",
    count: bool = True,
    after: tuple[datetime, int] | None = None,
) -> tuple[list[Transmission], int | None]:
    """Page through matching transmissions.

    ``after`` is a keyset cursor (started_at, id): only rows strictly after it in the requested order are
    returned. Continuous playback uses it to walk forward in time without depending on page offsets, so calls
    that arrive while it plays are picked up too.
    """
    from sqlalchemy import and_, func, or_

    base = build_query(f, allowed)
    if after is not None:
        ts, tid = after
        if order == "asc":
            base = base.where(or_(Transmission.started_at > ts, and_(Transmission.started_at == ts, Transmission.id > tid)))
        else:
            base = base.where(or_(Transmission.started_at < ts, and_(Transmission.started_at == ts, Transmission.id < tid)))
    total = None
    if count:
        total = db.scalar(select(func.count()).select_from(base.with_only_columns(Transmission.id).subquery()))
    ordering = (
        (Transmission.started_at.asc(), Transmission.id.asc())
        if order == "asc"
        else (Transmission.started_at.desc(), Transmission.id.desc())
    )
    rows = list(db.scalars(base.order_by(*ordering).limit(limit).offset(offset)).unique())
    return rows, total


def iter_all(db: Session, f: Filters, allowed: set[int] | None, max_rows: int, batch: int = 500):
    """Chronological iteration for exports without loading everything at once."""
    base = build_query(f, allowed).order_by(Transmission.started_at.asc(), Transmission.id.asc())
    offset = 0
    while offset < max_rows:
        rows = list(db.scalars(base.limit(min(batch, max_rows - offset)).offset(offset)).unique())
        if not rows:
            return
        yield from rows
        offset += len(rows)
        db.expunge_all()


def related(db: Session, tx_ids: list[int]) -> tuple[dict[int, list[dict]], dict[int, list[dict]]]:
    """Traffic groups and paging events for a page of transmissions."""
    groups: dict[int, list[dict]] = {i: [] for i in tx_ids}
    paging: dict[int, list[dict]] = {i: [] for i in tx_ids}
    if not tx_ids:
        return groups, paging
    for link, g in db.execute(
        select(TrafficGroupTransmission, TrafficGroup)
        .join(TrafficGroup, TrafficGroup.id == TrafficGroupTransmission.group_id)
        .where(TrafficGroupTransmission.transmission_id.in_(tx_ids))
    ):
        groups[link.transmission_id].append(
            {"id": g.id, "title": g.title, "address": g.address, "case_number": g.case_number}
        )
    for ev in db.scalars(select(PagingEvent).where(PagingEvent.transmission_id.in_(tx_ids))):
        paging[ev.transmission_id].append(
            {
                "id": ev.id,
                "status": ev.status,
                "definition": ev.definition.name if ev.definition else None,
                "tone_a_hz": round(ev.tone_a_hz, 1),
                "tone_b_hz": round(ev.tone_b_hz, 1),
                "flagged": ev.flagged,
            }
        )
    return groups, paging
