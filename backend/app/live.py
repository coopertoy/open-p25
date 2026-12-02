"""WebSocket hub for live scanner activity, notifications and revocation."""
from __future__ import annotations

import asyncio
import itertools
import logging
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket

log = logging.getLogger("open_p25.live")


@dataclass(eq=False)
class Conn:
    ws: WebSocket
    user_id: int
    username: str
    is_admin: bool
    kind: str
    session_id: int
    allowed: set[int] | None  # None = unrestricted
    subscribed: set[int] = field(default_factory=set)
    admin_feed: bool = False
    client_kind: str = "app"


class Hub:
    def __init__(self) -> None:
        self._conns: dict[int, Conn] = {}
        self._ids = itertools.count(1)
        self.loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    def add(self, conn: Conn) -> int:
        cid = next(self._ids)
        self._conns[cid] = conn
        return cid

    def remove(self, cid: int) -> None:
        self._conns.pop(cid, None)

    def connections(self) -> list[Conn]:
        return list(self._conns.values())

    async def _send(self, conn: Conn, msg: dict[str, Any]) -> None:
        try:
            await asyncio.wait_for(conn.ws.send_json(msg), timeout=5)
        except Exception:  # noqa: BLE001 - a dead socket must not break fan-out
            pass

    async def _fan(self, conns: list[Conn], msg: dict[str, Any]) -> None:
        if conns:
            await asyncio.gather(*(self._send(c, msg) for c in conns))

    async def transmission(self, talkgroup_id: int, payload: dict[str, Any]) -> None:
        targets = []
        for c in self.connections():
            if c.allowed is not None and talkgroup_id not in c.allowed:
                continue
            if talkgroup_id in c.subscribed or (c.admin_feed and c.is_admin):
                targets.append(c)
        await self._fan(targets, {"type": "transmission", "data": payload})

    async def transcript(self, talkgroup_id: int, payload: dict[str, Any]) -> None:
        targets = [
            c
            for c in self.connections()
            if (c.allowed is None or talkgroup_id in c.allowed)
            and (talkgroup_id in c.subscribed or (c.admin_feed and c.is_admin))
        ]
        await self._fan(targets, {"type": "transcript", "data": payload})

    async def notify(self, payload: dict[str, Any], admins_only: bool, talkgroup_id: int | None) -> None:
        targets = []
        for c in self.connections():
            if admins_only:
                if c.is_admin:
                    targets.append(c)
                continue
            if c.allowed is not None and talkgroup_id is not None and talkgroup_id not in c.allowed:
                continue
            targets.append(c)
        await self._fan(targets, {"type": "notification", "data": payload})

    async def admin_event(self, event: str, payload: dict[str, Any]) -> None:
        await self._fan([c for c in self.connections() if c.is_admin], {"type": event, "data": payload})

    async def revoke(self, *, user_id: int | None = None, session_ids: set[int] | None = None) -> None:
        for cid, c in list(self._conns.items()):
            hit = (user_id is None and session_ids is None) or (user_id is not None and c.user_id == user_id) or (
                session_ids is not None and c.session_id in session_ids
            )
            if hit:
                await self._send(c, {"type": "revoked"})
                try:
                    await c.ws.close(code=4401)
                except Exception:  # noqa: BLE001
                    pass
                self.remove(cid)

    async def refresh_permissions(self, user_id: int, allowed: set[int] | None) -> None:
        for c in self.connections():
            if c.user_id == user_id:
                c.allowed = allowed
                if allowed is not None:
                    c.subscribed &= allowed
                await self._send(c, {"type": "permissions_changed"})

    def submit(self, coro) -> None:
        """Schedule a coroutine on the server loop from any thread."""
        loop = self.loop
        if loop is None or loop.is_closed():
            coro.close()
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            loop.create_task(coro)
        else:
            asyncio.run_coroutine_threadsafe(coro, loop)


hub = Hub()
