"""Sequential two-tone (e.g. Quick Call II style) paging detection.

Detection reads a decoded copy of the original audio in memory; the original
file is never modified.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import numpy as np
from sqlalchemy import and_, select

from .. import settings_store
from ..db import session_scope
from ..models import (
    PagingAssociation,
    PagingEvent,
    RadioIdGroup,
    ToneDefinition,
    Transmission,
)
from . import storage

log = logging.getLogger("open_p25.tones")

RATE = 8000
WIN = 800  # 100 ms
HOP = 400  # 50 ms
NFFT = 8192
FMIN, FMAX = 250.0, 3200.0


@dataclass
class Segment:
    start: int  # frame index
    end: int  # exclusive
    freqs: list[float]

    @property
    def hz(self) -> float:
        return float(np.median(self.freqs))

    @property
    def ms(self) -> int:
        # duration covered by frames: (n-1)*hop + win
        n = self.end - self.start
        return int(((n - 1) * HOP + WIN) * 1000 / RATE)


@dataclass
class Detection:
    tone_a_hz: float
    tone_a_ms: int
    tone_b_hz: float
    tone_b_ms: int
    offset_ms: int


def _frame_peaks(pcm: np.ndarray) -> list[float | None]:
    if len(pcm) < WIN:
        return []
    window = np.hanning(WIN).astype(np.float32)
    freqs = np.fft.rfftfreq(NFFT, 1 / RATE)
    band = (freqs >= 200) & (freqs <= 3400)
    out: list[float | None] = []
    for start in range(0, len(pcm) - WIN + 1, HOP):
        frame = pcm[start : start + WIN]
        rms = float(np.sqrt(np.mean(frame**2)))
        if rms < 0.01:
            out.append(None)
            continue
        spec = np.abs(np.fft.rfft(frame * window, NFFT)) ** 2
        bspec = np.where(band, spec, 0.0)
        k = int(np.argmax(bspec))
        f = float(freqs[k])
        if not (FMIN <= f <= FMAX):
            out.append(None)
            continue
        # spectral purity: energy within +-25 Hz of peak vs whole voice band
        near = (freqs >= f - 25) & (freqs <= f + 25)
        total = float(bspec.sum()) or 1.0
        if float(spec[near].sum()) / total < 0.55:
            out.append(None)
            continue
        if 0 < k < len(spec) - 1:  # parabolic interpolation
            a, b, c = np.log(spec[k - 1] + 1e-12), np.log(spec[k] + 1e-12), np.log(spec[k + 1] + 1e-12)
            denom = a - 2 * b + c
            if denom:
                f += 0.5 * (a - c) / denom * (freqs[1] - freqs[0])
        out.append(f)
    return out


def _segments(peaks: list[float | None]) -> list[Segment]:
    segs: list[Segment] = []
    cur: Segment | None = None
    for i, f in enumerate(peaks):
        if f is None:
            if cur:
                segs.append(cur)
                cur = None
            continue
        if cur and abs(f - cur.hz) <= max(6.0, cur.hz * 0.012):
            cur.freqs.append(f)
            cur.end = i + 1
        else:
            if cur:
                segs.append(cur)
            cur = Segment(i, i + 1, [f])
    if cur:
        segs.append(cur)
    return [s for s in segs if s.end - s.start >= 3]


def detect(pcm: np.ndarray, min_a_ms: int, min_b_ms: int) -> list[Detection]:
    segs = _segments(_frame_peaks(pcm))
    found: list[Detection] = []
    i = 0
    while i < len(segs) - 1:
        a, b = segs[i], segs[i + 1]
        gap_frames = b.start - a.end
        if (
            a.ms >= min_a_ms
            and b.ms >= min_b_ms
            and gap_frames <= 4
            and abs(a.hz - b.hz) > 15
        ):
            found.append(Detection(a.hz, a.ms, b.hz, b.ms, int(a.start * HOP * 1000 / RATE)))
            i += 2
            continue
        i += 1
    return found


def detect_file(path: Path) -> list[Detection]:
    pcm = storage.decode_pcm(path, RATE)
    return detect(
        pcm,
        int(settings_store.get("tones.min_tone_a_ms")),
        int(settings_store.get("tones.min_tone_b_ms")),
    )


def match_definition(defs: list[ToneDefinition], a: float, b: float) -> ToneDefinition | None:
    best, best_err = None, None
    for d in defs:
        if not d.enabled:
            continue
        ea, eb = abs(a - d.tone_a_hz), abs(b - d.tone_b_hz)
        if ea <= d.tolerance_hz and eb <= d.tolerance_hz:
            err = ea + eb
            if best_err is None or err < best_err:
                best, best_err = d, err
    return best


def association_rule() -> dict:
    s = settings_store.get_many("tones.")
    return {
        "group_ids": list(s["tones.association_group_ids"] or []),
        "unrestricted_default": s["tones.unrestricted_default"],
        "same_talkgroup_only": bool(s["tones.association_same_talkgroup_only"]),
    }


def evaluate(rule: dict, groups: list[RadioIdGroup], radio_id: int | None) -> tuple[bool, str]:
    if not rule["group_ids"]:
        if rule["unrestricted_default"] == "all":
            return True, "No radio ID group restriction configured; default rule attaches all traffic"
        return False, "No radio ID group restriction configured; default rule attaches no traffic"
    if radio_id is None:
        return False, "Transmission has no radio ID"
    for g in groups:
        if g.id in rule["group_ids"] and g.contains(radio_id):
            return True, f"Radio {radio_id} is in radio ID group '{g.name}'"
    return False, f"Radio {radio_id} is not in the configured radio ID group(s)"


def associate(db, ev: PagingEvent, candidates: list[Transmission], protect: bool) -> int:
    rule = ev.association_rule or association_rule()
    groups = list(db.scalars(select(RadioIdGroup)))
    n = 0
    for tx in candidates:
        if tx.id == ev.transmission_id:
            continue
        exists = db.scalar(
            select(PagingAssociation.id).where(
                PagingAssociation.paging_event_id == ev.id, PagingAssociation.transmission_id == tx.id
            )
        )
        if exists:
            continue
        ok, reason = evaluate(rule, groups, tx.source_radio_id)
        db.add(PagingAssociation(paging_event_id=ev.id, transmission_id=tx.id, associated=ok, reason=reason))
        if ok:
            n += 1
            if protect and not tx.protected:
                tx.protected = True
    return n


def window_candidates(db, ev: PagingEvent, rule: dict) -> list[Transmission]:
    start = ev.detected_at - timedelta(seconds=ev.preroll_s)
    end = ev.detected_at + timedelta(seconds=ev.postroll_s)
    cond = [Transmission.started_at >= start, Transmission.started_at <= end]
    if rule.get("same_talkgroup_only", True):
        cond.append(Transmission.talkgroup_id == ev.talkgroup_id)
    else:
        cond.append(Transmission.system_id == ev.system_id)
    return list(db.scalars(select(Transmission).where(and_(*cond))).unique())


def process_transmission(tx_id: int) -> list[int]:
    """Run detection on one transmission. Returns ids of recognized paging events."""
    with session_scope() as db:
        tx = db.get(Transmission, tx_id)
        if tx is None or tx.original_audio is None:
            return []
        path = Path(tx.original_audio.path)
        tx.tone_status = "running"
    try:
        detections = detect_file(path)
    except Exception as exc:  # noqa: BLE001
        log.warning("tone detection failed for %s: %s", tx_id, exc)
        with session_scope() as db:
            tx = db.get(Transmission, tx_id)
            if tx:
                tx.tone_status = "failed"
        return []

    recognized: list[int] = []
    with session_scope() as db:
        tx = db.get(Transmission, tx_id)
        tx.tone_status = "done"
        defs = list(db.scalars(select(ToneDefinition)))
        s = settings_store.get_many("tones.")
        for d in detections:
            definition = match_definition(defs, d.tone_a_hz, d.tone_b_hz)
            rule = association_rule()
            ev = PagingEvent(
                transmission_id=tx.id,
                system_id=tx.system_id,
                talkgroup_id=tx.talkgroup_id,
                detected_at=tx.started_at + timedelta(milliseconds=d.offset_ms),
                tone_a_hz=d.tone_a_hz,
                tone_b_hz=d.tone_b_hz,
                tone_a_ms=d.tone_a_ms,
                tone_b_ms=d.tone_b_ms,
                offset_ms=d.offset_ms,
                definition_id=definition.id if definition else None,
                status="recognized" if definition else "unknown",
                flagged=bool(definition and definition.flag),
                preroll_s=int(s["tones.preroll_seconds"]),
                postroll_s=int(s["tones.postroll_seconds"]),
                association_rule=rule if definition else None,
            )
            db.add(ev)
            db.flush()
            if definition:
                if definition.protect_audio:
                    tx.protected = True
                associate(db, ev, window_candidates(db, ev, rule), definition.protect_audio)
                recognized.append(ev.id)
    return recognized


def associate_new_transmission(tx_id: int) -> None:
    """Attach a newly received transmission to any open post-roll window."""
    with session_scope() as db:
        tx = db.get(Transmission, tx_id)
        if tx is None:
            return
        horizon = tx.started_at - timedelta(hours=1)
        events = db.scalars(
            select(PagingEvent).where(
                PagingEvent.status == "recognized",
                PagingEvent.detected_at >= horizon,
                PagingEvent.system_id == tx.system_id,
            )
        ).unique()
        for ev in events:
            if not (
                ev.detected_at - timedelta(seconds=ev.preroll_s)
                <= tx.started_at
                <= ev.detected_at + timedelta(seconds=ev.postroll_s)
            ):
                continue
            rule = ev.association_rule or association_rule()
            if rule.get("same_talkgroup_only", True) and ev.talkgroup_id != tx.talkgroup_id:
                continue
            protect = bool(ev.definition and ev.definition.protect_audio)
            associate(db, ev, [tx], protect)
