from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from .models import AuditLog

_SENSITIVE = ("password", "secret", "token", "api_key", "private_key")


@dataclass
class Actor:
    type: str  # user | token | system | anonymous
    name: str
    ip: str | None = None
    user_id: int | None = None
    is_admin: bool = False
    scopes: frozenset[str] = frozenset()


SYSTEM = Actor(type="system", name="system")


def _scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: ("[redacted]" if any(s in str(k).lower() for s in _SENSITIVE) else _scrub(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    return value


def record(
    db: Session,
    actor: Actor,
    action: str,
    target_type: str | None = None,
    target_id: Any = None,
    details: dict[str, Any] | None = None,
    result: str = "ok",
) -> None:
    db.add(
        AuditLog(
            actor_type=actor.type,
            actor=actor.name,
            action=action,
            target_type=target_type,
            target_id=None if target_id is None else str(target_id),
            details=_scrub(details) if details else None,
            result=result,
            ip=actor.ip,
        )
    )
