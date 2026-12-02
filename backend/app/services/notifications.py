"""Web/PWA notifications: live in-app over WebSocket plus Web Push for
installed PWAs. Delivery is best-effort; browsers/OSes may block either."""
from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import settings_store
from ..db import session_scope
from ..live import hub
from ..models import NotificationEvent, PushSubscription, User, UserTalkgroup

log = logging.getLogger("open_p25.notify")
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="push")
_last_tg_notify: dict[int, float] = {}


def ensure_vapid(db: Session) -> None:
    if settings_store.get("push.vapid_public_key", db):
        return
    import base64

    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid01

    v = Vapid01()
    v.generate_keys()
    pub = v.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    priv = v.private_key.private_numbers().private_value.to_bytes(32, "big")
    settings_store.set_many(
        db,
        {
            "push.vapid_public_key": base64.urlsafe_b64encode(pub).decode().rstrip("="),
            "push.vapid_private_key": base64.urlsafe_b64encode(priv).decode().rstrip("="),
        },
    )


def _recipients(db: Session, admins_only: bool, talkgroup_id: int | None) -> list[int]:
    users = db.scalars(select(User).where(User.disabled.is_(False))).all()
    out = []
    for u in users:
        if admins_only:
            if u.is_admin:
                out.append(u.id)
            continue
        if not (u.is_admin or u.can_scanner):
            continue
        if u.is_admin or u.all_talkgroups or talkgroup_id is None:
            out.append(u.id)
        elif db.get(UserTalkgroup, (u.id, talkgroup_id)) is not None:
            out.append(u.id)
    return out


def _push(event_id: int, user_ids: list[int], payload: dict) -> None:
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        return
    sent = failed = 0
    with session_scope() as db:
        priv = settings_store.get("push.vapid_private_key", db)
        subject = settings_store.get("push.subject", db)
        if not priv or not user_ids:
            return
        subs = db.scalars(select(PushSubscription).where(PushSubscription.user_id.in_(user_ids))).all()
        dead = []
        for s in subs:
            try:
                webpush(
                    subscription_info={"endpoint": s.endpoint, "keys": {"p256dh": s.p256dh, "auth": s.auth}},
                    data=json.dumps(payload),
                    vapid_private_key=priv,
                    vapid_claims={"sub": subject},
                    timeout=10,
                )
                sent += 1
            except WebPushException as exc:
                failed += 1
                code = getattr(exc.response, "status_code", None)
                if code in (404, 410):
                    dead.append(s)
            except Exception:  # noqa: BLE001
                failed += 1
        for s in dead:
            db.delete(s)
        ev = db.get(NotificationEvent, event_id)
        if ev:
            # "sent" = accepted by the browser vendor's push service, not confirmed delivered to the device
            ev.push_sent, ev.push_failed = sent, failed


def send(
    kind: str,
    title: str,
    body: str,
    *,
    admins_only: bool,
    talkgroup_id: int | None = None,
    transmission_id: int | None = None,
    paging_event_id: int | None = None,
) -> int:
    with session_scope() as db:
        ev = NotificationEvent(
            kind=kind,
            title=title,
            body=body,
            audience="admins" if admins_only else "talkgroup",
            talkgroup_id=talkgroup_id,
            transmission_id=transmission_id,
            paging_event_id=paging_event_id,
        )
        db.add(ev)
        db.flush()
        ev_id = ev.id
        recipients = _recipients(db, admins_only, talkgroup_id)
    payload = {
        "id": ev_id,
        "kind": kind,
        "title": title,
        "body": body,
        "talkgroup_id": talkgroup_id,
        "transmission_id": transmission_id,
        "paging_event_id": paging_event_id,
    }
    hub.submit(hub.notify(payload, admins_only, talkgroup_id))
    _pool.submit(_push, ev_id, recipients, payload)
    return ev_id


def talkgroup_activity(talkgroup_id: int, tg_name: str, radio: str | None, transmission_id: int) -> None:
    cooldown = int(settings_store.get("notifications.talkgroup_cooldown_seconds") or 0)
    now = time.monotonic()
    last = _last_tg_notify.get(talkgroup_id)
    if last is not None and now - last < cooldown:
        return
    _last_tg_notify[talkgroup_id] = now
    send(
        "talkgroup_activity",
        f"Activity on {tg_name}",
        f"Transmission from {radio}" if radio else "New transmission",
        admins_only=False,
        talkgroup_id=talkgroup_id,
        transmission_id=transmission_id,
    )
