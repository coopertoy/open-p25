from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import audit, serializers
from ..db import utcnow
from ..deps import DB, AdminUser, actor_for, allowed_talkgroup_ids
from ..live import hub
from ..models import AuditLog, ScannerProfile, Talkgroup, User, UserSession
from ..security import hash_password, password_problems

router = APIRouter(prefix="/api/admin", tags=["admin-accounts"])

USERNAME_RE = r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,63}$"


def user_detail(db, u: User) -> dict:
    sessions = db.scalars(select(UserSession).where(UserSession.user_id == u.id).order_by(UserSession.last_seen_at.desc())).all()
    connected = {c.session_id for c in hub.connections() if c.user_id == u.id}
    return {
        **serializers.user(u),
        "can_scanner": u.can_scanner,
        "can_recall": u.can_recall,
        "all_talkgroups": u.all_talkgroups,
        "disabled": u.disabled,
        "notes": u.notes,
        "talkgroup_ids": [t.id for t in u.talkgroups],
        "profile_ids": [p.id for p in u.profiles],
        "created_at": serializers.iso(u.created_at),
        "last_login_at": serializers.iso(u.last_login_at),
        "sessions": [
            {
                "id": s.id,
                "created_at": serializers.iso(s.created_at),
                "last_seen_at": serializers.iso(s.last_seen_at),
                "ip": s.ip,
                "user_agent": s.user_agent,
                "connected": s.id in connected,
            }
            for s in sessions
        ],
    }


class UserIn(BaseModel):
    username: str | None = Field(None, pattern=USERNAME_RE)
    password: str | None = Field(None, max_length=256)
    kind: str | None = Field(None, pattern="^(user|device)$")
    is_admin: bool | None = None
    can_scanner: bool | None = None
    can_recall: bool | None = None
    all_talkgroups: bool | None = None
    disabled: bool | None = None
    must_change_password: bool | None = None
    talkgroup_ids: list[int] | None = Field(None, max_length=5000)
    profile_ids: list[int] | None = Field(None, max_length=500)
    default_profile_id: int | None = None
    notes: str | None = Field(None, max_length=2000)


@router.get("/users")
def list_users(admin: AdminUser, db: DB, kind: str | None = None) -> dict:
    stmt = select(User).order_by(User.username)
    if kind in ("user", "device"):
        stmt = stmt.where(User.kind == kind)
    users = db.scalars(stmt).all()
    return {"items": [user_detail(db, u) for u in users]}


@router.get("/users/{user_id}")
def get_user(user_id: int, admin: AdminUser, db: DB) -> dict:
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "User not found")
    d = user_detail(db, u)
    d["audit"] = [
        {"ts": serializers.iso(a.ts), "action": a.action, "actor": a.actor, "result": a.result, "details": a.details}
        for a in db.scalars(
            select(AuditLog)
            .where((AuditLog.actor == u.username) | ((AuditLog.target_type == "user") & (AuditLog.target_id == str(u.id))))
            .order_by(AuditLog.id.desc())
            .limit(50)
        )
    ]
    return d


def _apply(db, u: User, body: UserIn, changes: dict) -> None:
    for field in ("is_admin", "can_scanner", "can_recall", "all_talkgroups", "disabled", "must_change_password", "notes"):
        v = getattr(body, field)
        if v is not None and getattr(u, field) != v:
            changes[field] = {"before": getattr(u, field), "after": v}
            setattr(u, field, v)
    if u.kind == "device" and u.is_admin:
        raise HTTPException(400, "A dedicated device account cannot be an administrator.")
    if body.talkgroup_ids is not None:
        tgs = db.scalars(select(Talkgroup).where(Talkgroup.id.in_(body.talkgroup_ids))).unique().all()
        before = sorted(t.id for t in u.talkgroups)
        u.talkgroups = list(tgs)
        after = sorted(t.id for t in tgs)
        if before != after:
            changes["talkgroup_ids"] = {"before": before, "after": after}
    if body.profile_ids is not None:
        ps = db.scalars(select(ScannerProfile).where(ScannerProfile.id.in_(body.profile_ids))).all()
        before = sorted(p.id for p in u.profiles)
        u.profiles = list(ps)
        after = sorted(p.id for p in ps)
        if before != after:
            changes["profile_ids"] = {"before": before, "after": after}
    if "default_profile_id" in body.model_fields_set:
        pid = body.default_profile_id
        if pid is not None and pid not in {p.id for p in u.profiles}:
            raise HTTPException(400, "Default profile must be one of the assigned profiles.")
        if u.default_profile_id != pid:
            changes["default_profile_id"] = {"before": u.default_profile_id, "after": pid}
            u.default_profile_id = pid


@router.post("/users")
def create_user(body: UserIn, request: Request, admin: AdminUser, db: DB) -> dict:
    if not body.username or not body.password:
        raise HTTPException(400, "Username and initial password are required.")
    uname = body.username.lower()
    if db.scalar(select(User).where(User.username == uname)):
        raise HTTPException(409, "That username is already in use.")
    problems = password_problems(body.password)
    if problems:
        raise HTTPException(400, "Password " + "; ".join(problems) + ".")
    u = User(username=uname, password_hash=hash_password(body.password), kind=body.kind or "user",
             password_changed_at=utcnow())
    if u.kind == "device":
        u.can_recall = False
        body.can_recall = False
        if body.can_scanner is None:
            body.can_scanner = True
    db.add(u)
    db.flush()
    changes: dict = {}
    _apply(db, u, body, changes)
    audit.record(db, actor_for(admin, request), "user.create", "user", u.id,
                 {"username": uname, "kind": u.kind, **changes})
    db.commit()
    return user_detail(db, u)


@router.patch("/users/{user_id}")
async def update_user(user_id: int, body: UserIn, request: Request, admin: AdminUser, db: DB) -> dict:
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "User not found")
    if u.id == admin.id and (body.is_admin is False or body.disabled):
        raise HTTPException(400, "You cannot remove your own administrator access or disable yourself.")
    changes: dict = {}
    if body.username and body.username.lower() != u.username:
        uname = body.username.lower()
        if db.scalar(select(User).where(User.username == uname)):
            raise HTTPException(409, "That username is already in use.")
        changes["username"] = {"before": u.username, "after": uname}
        u.username = uname
    if body.kind is not None and body.kind != u.kind:
        raise HTTPException(400, "Account type cannot be changed after creation.")
    if u.kind == "device":
        body.can_recall = None if body.can_recall is None else False
    _apply(db, u, body, changes)
    if changes:
        audit.record(db, actor_for(admin, request), "user.update", "user", u.id, changes)
    db.commit()
    if u.disabled:
        ids = set(db.scalars(select(UserSession.id).where(UserSession.user_id == u.id)))
        await hub.revoke(user_id=u.id)
    else:
        await hub.refresh_permissions(u.id, allowed_talkgroup_ids(db, u))
    return user_detail(db, u)


class PasswordReset(BaseModel):
    password: str = Field(max_length=256)
    must_change_password: bool = False
    revoke_sessions: bool = True


@router.post("/users/{user_id}/password")
async def reset_password(user_id: int, body: PasswordReset, request: Request, admin: AdminUser, db: DB) -> dict:
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "User not found")
    problems = password_problems(body.password)
    if problems:
        raise HTTPException(400, "Password " + "; ".join(problems) + ".")
    u.password_hash = hash_password(body.password)
    u.must_change_password = body.must_change_password and u.kind != "device"
    u.password_changed_at = utcnow()
    if body.revoke_sessions and u.id != admin.id:
        db.query(UserSession).filter(UserSession.user_id == u.id).delete()
    audit.record(db, actor_for(admin, request), "user.password_reset", "user", u.id,
                 {"revoked_sessions": body.revoke_sessions})
    db.commit()
    if body.revoke_sessions and u.id != admin.id:
        await hub.revoke(user_id=u.id)
    return {"ok": True}


@router.delete("/users/{user_id}")
async def delete_user(user_id: int, request: Request, admin: AdminUser, db: DB) -> dict:
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "User not found")
    if u.id == admin.id:
        raise HTTPException(400, "You cannot delete your own account.")
    if u.is_admin and db.scalar(select(func.count(User.id)).where(User.is_admin.is_(True), User.disabled.is_(False))) <= 1:
        raise HTTPException(400, "Cannot delete the last administrator.")
    audit.record(db, actor_for(admin, request), "user.delete", "user", u.id, {"username": u.username, "kind": u.kind})
    db.delete(u)
    db.commit()
    await hub.revoke(user_id=user_id)
    return {"ok": True}


@router.post("/users/{user_id}/revoke-sessions")
async def revoke_user_sessions(user_id: int, request: Request, admin: AdminUser, db: DB) -> dict:
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "User not found")
    n = db.query(UserSession).filter(UserSession.user_id == u.id).delete()
    action = "device.release" if u.kind == "device" else "user.revoke_sessions"
    audit.record(db, actor_for(admin, request), action, "user", u.id, {"sessions": n})
    db.commit()
    await hub.revoke(user_id=u.id)
    return {"revoked": n}


@router.post("/sessions/revoke-all")
async def revoke_all(request: Request, admin: AdminUser, db: DB, include_self: bool = False) -> dict:
    """Sign out every session (optionally keeping the calling administrator's)."""
    q = db.query(UserSession)
    if not include_self:
        q = q.filter(UserSession.user_id != admin.id)
    n = q.delete()
    audit.record(db, actor_for(admin, request), "sessions.revoke_all", "session", None,
                 {"count": n, "include_self": include_self})
    db.commit()
    if include_self:
        await hub.revoke()
    else:
        for c in hub.connections():
            if c.user_id != admin.id:
                await hub.revoke(user_id=c.user_id)
    return {"revoked": n}


@router.delete("/sessions/{session_id}")
async def revoke_session(session_id: int, request: Request, admin: AdminUser, db: DB) -> dict:
    s = db.get(UserSession, session_id)
    if s is None:
        raise HTTPException(404, "Session not found")
    audit.record(db, actor_for(admin, request), "session.revoke", "user", s.user_id, {"session_id": s.id})
    db.delete(s)
    db.commit()
    await hub.revoke(session_ids={session_id})
    return {"ok": True}


# ------------------------------------------------------------------ profiles
class ProfileIn(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=1000)
    talkgroup_ids: list[int] | None = Field(None, max_length=5000)


def profile_dict(db, p: ScannerProfile) -> dict:
    assigned = db.scalars(select(User).where(User.profiles.any(ScannerProfile.id == p.id))).all()
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "talkgroup_ids": [t.id for t in p.talkgroups],
        "assigned": [{"id": u.id, "username": u.username, "kind": u.kind} for u in assigned],
        "updated_at": serializers.iso(p.updated_at),
    }


@router.get("/profiles")
def list_profiles(admin: AdminUser, db: DB) -> dict:
    return {"items": [profile_dict(db, p) for p in db.scalars(select(ScannerProfile).order_by(ScannerProfile.name))]}


@router.post("/profiles")
def create_profile(body: ProfileIn, request: Request, admin: AdminUser, db: DB) -> dict:
    if not body.name:
        raise HTTPException(400, "Name is required")
    if db.scalar(select(ScannerProfile).where(ScannerProfile.name == body.name.strip())):
        raise HTTPException(409, "A profile with that name exists")
    p = ScannerProfile(name=body.name.strip(), description=body.description)
    p.talkgroups = list(db.scalars(select(Talkgroup).where(Talkgroup.id.in_(body.talkgroup_ids or []))).unique())
    db.add(p)
    db.flush()
    audit.record(db, actor_for(admin, request), "profile.create", "profile", p.id,
                 {"name": p.name, "talkgroup_ids": [t.id for t in p.talkgroups]})
    db.commit()
    return profile_dict(db, p)


@router.patch("/profiles/{profile_id}")
def update_profile(profile_id: int, body: ProfileIn, request: Request, admin: AdminUser, db: DB) -> dict:
    p = db.get(ScannerProfile, profile_id)
    if p is None:
        raise HTTPException(404, "Profile not found")
    changes = {}
    if body.name and body.name.strip() != p.name:
        changes["name"] = {"before": p.name, "after": body.name.strip()}
        p.name = body.name.strip()
    if body.description is not None and body.description != p.description:
        changes["description"] = True
        p.description = body.description
    if body.talkgroup_ids is not None:
        before = sorted(t.id for t in p.talkgroups)
        p.talkgroups = list(db.scalars(select(Talkgroup).where(Talkgroup.id.in_(body.talkgroup_ids))).unique())
        after = sorted(t.id for t in p.talkgroups)
        if before != after:
            changes["talkgroup_ids"] = {"before": before, "after": after}
    if changes:
        audit.record(db, actor_for(admin, request), "profile.update", "profile", p.id, changes)
    db.commit()
    return profile_dict(db, p)


@router.delete("/profiles/{profile_id}")
def delete_profile(profile_id: int, request: Request, admin: AdminUser, db: DB) -> dict:
    p = db.get(ScannerProfile, profile_id)
    if p is None:
        raise HTTPException(404, "Profile not found")
    audit.record(db, actor_for(admin, request), "profile.delete", "profile", p.id, {"name": p.name})
    db.delete(p)
    db.commit()
    return {"ok": True}
