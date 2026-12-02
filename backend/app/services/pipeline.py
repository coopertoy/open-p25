"""Work that follows a successfully stored transmission."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from ..db import session_scope
from ..live import hub
from ..models import PagingEvent, Transmission
from .. import serializers
from . import notifications, tones, transcription

log = logging.getLogger("open_p25.pipeline")
_tone_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tones")


def after_ingest(tx_id: int) -> None:
    try:
        with session_scope() as db:
            tx = db.get(Transmission, tx_id)
            if tx is None:
                return
            payload = serializers.transmission(tx)
            tg_id, tg_name = tx.talkgroup_id, tx.talkgroup.display_name
            notify = tx.talkgroup.notify_activity
            radio = payload["radio_name"]
            tone_queued = tx.tone_status == "queued"
            transcript_queued = tx.transcript_status == "queued"
        hub.submit(hub.transmission(tg_id, payload))
        if notify:
            notifications.talkgroup_activity(tg_id, tg_name, radio, tx_id)
        tones.associate_new_transmission(tx_id)
        if tone_queued:
            _tone_pool.submit(run_tones, tx_id)
        if transcript_queued:
            transcription.wake()
    except Exception:  # noqa: BLE001
        log.exception("post-ingest processing failed for %s", tx_id)


def run_tones(tx_id: int) -> None:
    try:
        for ev_id in tones.process_transmission(tx_id):
            with session_scope() as db:
                ev = db.get(PagingEvent, ev_id)
                if ev is None or ev.definition is None:
                    continue
                data = serializers.paging_event(ev)
                should_notify = ev.definition.notify_admins
                title = f"Page: {ev.definition.name}"
                body = f"{ev.talkgroup.display_name} — {ev.tone_a_hz:.1f} Hz / {ev.tone_b_hz:.1f} Hz"
                if should_notify:
                    ev.notified = True
            hub.submit(hub.admin_event("paging", data))
            if should_notify:
                notifications.send(
                    "paging", title, body, admins_only=True,
                    talkgroup_id=data["talkgroup_id"], transmission_id=tx_id, paging_event_id=ev_id,
                )
    except Exception:  # noqa: BLE001
        log.exception("tone processing failed for %s", tx_id)


def transcript_ready(tx_id: int) -> None:
    with session_scope() as db:
        tx = db.get(Transmission, tx_id)
        if tx is None or tx.transcript is None:
            return
        msg = {"id": tx_id, "transcript": tx.transcript.text}
        tg = tx.talkgroup_id
    hub.submit(hub.transcript(tg, msg))
