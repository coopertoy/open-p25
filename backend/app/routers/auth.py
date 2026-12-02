from __future__ import annotations

import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import audit, serializers, settings_store
from ..config import APP_VERSION
from ..db import utcnow
from ..deps import DB, CurrentUser, actor_for, client_ip, current_session
from ..models import PushSubscription, User, UserSession
from ..security import (
    COOKIE_MAX_AGE,
    CSRF_COOKIE,
    SESSION_COOKIE,
    dummy_verify,
    hash_password,
    login_throttle,
    new_session_token,
    password_problems,
    sha256_hex,
    verify_password,
)

router = APIRouter(prefix="/api", tags=["auth"])


def _secure(request: Request) -> bool:
    return request.url.scheme == "https"


def set_auth_cookies(response: Response, request: Request, token: str) -> None:
    secure = _secure(request)
    response.set_cookie(
        SESSION_COOKIE, token, max_age=COOKIE_MAX_AGE, httponly=True, secure=secure, samesite="lax", path="/"
    )
    response.set_cookie(
        CSRF_COOKIE, secrets.token_urlsafe(24), max_age=COOKIE_MAX_AGE, httponly=False, secure=secure,
        samesite="strict", path="/",
    )


@router.get("/public/info")
def public_info() -> dict:
    return {
        "app_name": settings_store.get("app.display_name"),
        "default_theme": settings_store.get("app.default_theme"),
        "version": APP_VERSION,
    }


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: DB) -> dict:
    uname = body.username.strip().lower()
    ip = client_ip(request) or "?"
    keys = (f"u:{uname}", f"ip:{ip}")
    if login_throttle.blocked(*keys):
        raise HTTPException(429, "Too many failed sign-in attempts. Wait 15 minutes and try again.")
    user = db.scalar(select(User).where(User.username == uname))
    if user is None:
        dummy_verify()
    if user is None or not verify_password(user.password_hash, body.password) or user.disabled:
        login_throttle.fail(*keys)
        audit.record(db, audit.Actor("anonymous", uname, ip), "auth.login_failed", "user", uname, result="error")
        db.commit()
        raise HTTPException(401, "Incorrect username or password, or the account is disabled.")
    login_throttle.reset(*keys)
    if user.kind == "device":
        active = db.scalar(select(UserSession).where(UserSession.user_id == user.id))
        if active is not None:
            audit.record(db, actor_for(user, request), "device.login_blocked", "user", user.id,
                         {"active_session_ip": active.ip}, result="error")
            db.commit()
            raise HTTPException(
                409,
                "This scanner device account is already active on another device. "
                "An administrator must release it (Administration → Dedicated Devices → Release) "
                "before it can be used here.",
            )
    token = new_session_token()
    db.add(
        UserSession(
            token_hash=sha256_hex(token), user_id=user.id, ip=ip,
            user_agent=(request.headers.get("user-agent") or "")[:400],
        )
    )
    user.last_login_at = utcnow()
    audit.record(db, actor_for(user, request), "auth.login", "user", user.id)
    db.commit()
    set_auth_cookies(response, request, token)
    return {"user": serializers.user(user)}


@router.post("/auth/logout")
def logout(request: Request, response: Response, db: DB) -> dict:
    sess = current_session(request, db)
    if sess.user.kind == "device" and not sess.user.is_admin:
        # devices stay signed in; an administrator releases them
        raise HTTPException(403, "Dedicated scanner devices are signed out by an administrator.")
    audit.record(db, actor_for(sess.user, request), "auth.logout", "user", sess.user_id)
    db.delete(sess)
    db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(user: CurrentUser, request: Request, response: Response) -> dict:
    if not request.cookies.get(CSRF_COOKIE):
        response.set_cookie(
            CSRF_COOKIE, secrets.token_urlsafe(24), max_age=COOKIE_MAX_AGE, httponly=False,
            secure=_secure(request), samesite="strict", path="/",
        )
    return {
        "user": serializers.user(user),
        "app_name": settings_store.get("app.display_name"),
        "version": APP_VERSION,
        "vapid_public_key": settings_store.get("push.vapid_public_key"),
    }


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


@router.post("/auth/password")
def change_password(body: PasswordIn, request: Request, user: CurrentUser, db: DB) -> dict:
    if user.kind == "device":
        raise HTTPException(403, "Device account passwords are managed by an administrator.")
    if not verify_password(user.password_hash, body.current_password):
        raise HTTPException(400, "Current password is incorrect.")
    problems = password_problems(body.new_password)
    if problems:
        raise HTTPException(400, "New password " + "; ".join(problems) + ".")
    u = db.get(User, user.id)
    u.password_hash = hash_password(body.new_password)
    u.must_change_password = False
    u.password_changed_at = utcnow()
    audit.record(db, actor_for(user, request), "user.password_change", "user", user.id)
    db.commit()
    return {"ok": True}


class ThemeIn(BaseModel):
    theme: str = Field(pattern="^(light|dark|system)$")


@router.put("/auth/theme")
def set_theme(body: ThemeIn, user: CurrentUser, db: DB) -> dict:
    u = db.get(User, user.id)
    u.theme = body.theme
    db.commit()
    return {"theme": u.theme}


class PushIn(BaseModel):
    endpoint: str = Field(max_length=1000, pattern="^https://")
    keys: dict[str, str]


@router.post("/push/subscribe")
def push_subscribe(body: PushIn, request: Request, user: CurrentUser, db: DB) -> dict:
    p256dh, auth = body.keys.get("p256dh"), body.keys.get("auth")
    if not p256dh or not auth or len(p256dh) > 200 or len(auth) > 100:
        raise HTTPException(400, "Invalid push subscription")
    sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if sub is None:
        sub = PushSubscription(endpoint=body.endpoint, user_id=user.id, p256dh=p256dh, auth=auth)
        db.add(sub)
    sub.user_id, sub.p256dh, sub.auth = user.id, p256dh, auth
    sub.user_agent = (request.headers.get("user-agent") or "")[:400]
    db.commit()
    return {"ok": True}


class PushOut(BaseModel):
    endpoint: str = Field(max_length=1000)


@router.post("/push/unsubscribe")
def push_unsubscribe(body: PushOut, user: CurrentUser, db: DB) -> dict:
    sub = db.scalar(
        select(PushSubscription).where(PushSubscription.endpoint == body.endpoint, PushSubscription.user_id == user.id)
    )
    if sub:
        db.delete(sub)
        db.commit()
    return {"ok": True}
