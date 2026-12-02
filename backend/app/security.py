from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from . import settings_store

_ph = PasswordHasher()

SESSION_COOKIE = "op25_session"
CSRF_COOKIE = "op25_csrf"
CSRF_HEADER = "x-csrf-token"
# Sessions never expire automatically (product requirement). The cookie is
# given a long lifetime so browsers keep it; revocation is server-side.
COOKIE_MAX_AGE = 10 * 365 * 24 * 3600


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(stored: str, password: str) -> bool:
    try:
        return _ph.verify(stored, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


_DUMMY_HASH = _ph.hash("timing-equaliser")


def dummy_verify() -> None:
    verify_password(_DUMMY_HASH, "x")


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def new_api_token() -> tuple[str, str]:
    """Return (full_token, prefix). Only the hash of full_token is stored."""
    prefix = "op25_" + secrets.token_hex(4)
    return f"{prefix}_{secrets.token_urlsafe(32)}", prefix


def constant_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def password_problems(password: str) -> list[str]:
    s = settings_store.get_many("password.")
    problems = []
    if len(password) < int(s["password.min_length"]):
        problems.append(f"must be at least {s['password.min_length']} characters")
    if len(password) > 256:
        problems.append("must be at most 256 characters")
    if s["password.require_mixed_case"] and not (
        any(c.islower() for c in password) and any(c.isupper() for c in password)
    ):
        problems.append("must contain upper- and lower-case letters")
    if s["password.require_digit"] and not any(c.isdigit() for c in password):
        problems.append("must contain a digit")
    if s["password.require_symbol"] and all(c.isalnum() for c in password):
        problems.append("must contain a symbol")
    return problems


class LoginThrottle:
    """Simple in-memory brute-force protection per username and per IP."""

    def __init__(self, max_failures: int = 8, window: float = 900.0):
        self.max_failures = max_failures
        self.window = window
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> list[float]:
        items = [t for t in self._fails.get(key, []) if now - t < self.window]
        self._fails[key] = items
        return items

    def blocked(self, *keys: str) -> bool:
        now = time.monotonic()
        with self._lock:
            return any(len(self._prune(k, now)) >= self.max_failures for k in keys)

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            for k in keys:
                self._prune(k, now).append(now)

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)


login_throttle = LoginThrottle()
