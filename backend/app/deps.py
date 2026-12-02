from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import Actor
from .db import get_db, utcnow
from .models import User, UserSession, UserTalkgroup
from .security import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE, constant_eq, sha256_hex

DB = Annotated[Session, Depends(get_db)]
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def load_session(db: Session, token: str | None) -> UserSession | None:
    if not token:
        return None
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == sha256_hex(token)))
    if sess is None or sess.user.disabled:
        return None
    return sess


def current_session(request: Request, db: DB) -> UserSession:
    sess = load_session(db, request.cookies.get(SESSION_COOKIE))
    if sess is None:
        raise HTTPException(401, "Not signed in")
    if request.method in UNSAFE:
        cookie = request.cookies.get(CSRF_COOKIE) or ""
        header = request.headers.get(CSRF_HEADER) or ""
        if not cookie or not constant_eq(cookie, header):
            raise HTTPException(403, "Missing or invalid CSRF token")
    now = utcnow()
    if now - sess.last_seen_at > timedelta(minutes=5):
        sess.last_seen_at = now
        db.commit()
    request.state.user = sess.user
    return sess


def current_user(sess: Annotated[UserSession, Depends(current_session)]) -> User:
    return sess.user


CurrentUser = Annotated[User, Depends(current_user)]


def require_admin(user: CurrentUser) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Administrator access required")
    return user


def require_scanner(user: CurrentUser) -> User:
    if not (user.can_scanner or user.is_admin):
        raise HTTPException(403, "Scanner access is not enabled for this account")
    return user


def require_recall(user: CurrentUser) -> User:
    if not (user.can_recall or user.is_admin) or user.kind == "device":
        raise HTTPException(403, "Recall access is not enabled for this account")
    return user


AdminUser = Annotated[User, Depends(require_admin)]
ScannerUser = Annotated[User, Depends(require_scanner)]
RecallUser = Annotated[User, Depends(require_recall)]


def actor_for(user: User, request: Request | None = None) -> Actor:
    return Actor(
        type="user",
        name=user.username,
        ip=client_ip(request) if request else None,
        user_id=user.id,
        is_admin=user.is_admin,
    )


def allowed_talkgroup_ids(db: Session, user: User) -> set[int] | None:
    """None means unrestricted."""
    if user.is_admin or user.all_talkgroups:
        return None
    return set(db.scalars(select(UserTalkgroup.talkgroup_id).where(UserTalkgroup.user_id == user.id)))
