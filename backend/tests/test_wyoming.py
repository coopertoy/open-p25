"""Wyoming (wyoming-faster-whisper) transcription and outage accounting.

The fake service is built with the official `wyoming` library, the same one
wyoming-faster-whisper uses, so this checks protocol compatibility.
"""
import asyncio
import socket
import threading
import time

import pytest

from conftest import csrf, login, upload
from test_ingest import base_fields
from test_recall_tones_exports import _wait

wyoming = pytest.importorskip("wyoming")
from wyoming.asr import Transcribe, Transcript  # noqa: E402
from wyoming.audio import AudioChunk, AudioStart, AudioStop  # noqa: E402
from wyoming.event import Event  # noqa: E402
from wyoming.info import AsrModel, AsrProgram, Attribution, Describe, Info  # noqa: E402
from wyoming.server import AsyncEventHandler, AsyncServer  # noqa: E402


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class FakeWhisper(AsyncEventHandler):
    seen: dict = {}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.audio = b""
        self.language = None

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            attr = Attribution(name="test", url="http://example.invalid")
            await self.write_event(Info(asr=[AsrProgram(
                name="faster-whisper", attribution=attr, installed=True, description=None, version="1",
                models=[AsrModel(name="small-int8", attribution=attr, installed=True, description=None,
                                 version="1", languages=["en", "de"])])]).event())
            return True
        if Transcribe.is_type(event.type):
            self.language = Transcribe.from_event(event).language
            return True
        if AudioStart.is_type(event.type):
            start = AudioStart.from_event(event)
            FakeWhisper.seen["format"] = (start.rate, start.width, start.channels)
            return True
        if AudioChunk.is_type(event.type):
            self.audio += AudioChunk.from_event(event).audio
            return True
        if AudioStop.is_type(event.type):
            FakeWhisper.seen.update(language=self.language, pcm_bytes=len(self.audio))
            await self.write_event(Transcript(text=" Engine 5 responding to Pine Avenue ", language="en").event())
            return False
        return True


def _start(port: int):
    loop = asyncio.new_event_loop()
    server = AsyncServer.from_uri(f"tcp://127.0.0.1:{port}")
    task = {}

    def run():
        asyncio.set_event_loop(loop)
        task["t"] = loop.create_task(server.run(FakeWhisper))
        try:
            loop.run_until_complete(task["t"])
        except asyncio.CancelledError:
            pass

    threading.Thread(target=run, daemon=True).start()
    end = time.time() + 5
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)

    def stop():
        loop.call_soon_threadsafe(task["t"].cancel)
        time.sleep(0.3)

    return stop


def _job(tx_id):
    from app.db import session_scope
    from app.models import TranscriptionJob
    from sqlalchemy import select

    with session_scope() as db:
        j = db.scalar(select(TranscriptionJob).where(TranscriptionJob.transmission_id == tx_id))
        return {"status": j.status, "attempts": j.attempts, "last_error": j.last_error} if j else None


def test_wyoming_transcription_outage_and_recovery(client, voice_mp3):
    login(client)
    h = csrf(client)
    port = _free_port()
    addr = f"tcp://127.0.0.1:{port}"
    client.put("/api/admin/settings", json={"values": {
        "whisper.enabled": True, "whisper.api_type": "wyoming", "whisper.base_url": addr, "whisper.language": "en",
        "whisper.model": "", "whisper.prompt": "Pine Avenue", "whisper.retry_base_seconds": 1,
        "whisper.retry_max_seconds": 2}}, headers=h)
    try:
        # 1. service down: the call is still recorded, the job waits without using attempts
        r = upload(client, base_fields(dateTime="1767500000", talkgroup="6101"), voice_mp3 + b"wy1")
        assert r.text == "Call imported successfully."
        tx = client.post("/api/recall/search", json={"filters": {"talkgroup_ids": []}, "limit": 1}, headers=h).json()["items"][0]
        _wait(lambda: (j := _job(tx["id"])) and j["last_error"])
        st = client.get("/api/admin/integrations/whisper").json()
        assert _job(tx["id"])["status"] == "queued" and _job(tx["id"])["attempts"] == 0
        assert st["outage_failures"] >= 1 and st["paused_until"]
        assert "Initial prompt / vocabulary" in st["unsupported_options"]  # Wyoming cannot take a prompt
        t = client.post("/api/admin/integrations/whisper/test", json={}, headers=h).json()
        assert not t["ok"]

        # 2. service comes back: the paused queue resumes on its own
        stop = _start(port)
        try:
            t = client.post("/api/admin/integrations/whisper/test", json={}, headers=h).json()
            assert t["ok"] and t["models"] == ["small-int8"]
            assert any("Initial prompt" in n for n in t["notes"])
            res = _wait(lambda: (x := client.post("/api/recall/search", json={"filters": {"q": "pine OR elm"}},
                                                  headers=h).json())["total"] and x, timeout=20)
            assert res["items"][0]["transcript"] == "Engine 5 responding to Pine Avenue"
            assert FakeWhisper.seen["format"] == (16000, 2, 1) and FakeWhisper.seen["language"] == "en"
            assert FakeWhisper.seen["pcm_bytes"] > 16000  # ~2 s of 16 kHz 16-bit audio
            assert _job(tx["id"]) == {"status": "done", "attempts": 0, "last_error": None}
            assert client.get("/api/admin/integrations/whisper").json()["paused_until"] is None
        finally:
            stop()
    finally:
        client.put("/api/admin/settings", json={"values": {"whisper.enabled": False, "whisper.api_type": "openai",
                                                           "whisper.prompt": ""}}, headers=h)


def test_recording_specific_failures_count_and_outages_do_not(client, voice_mp3, monkeypatch):
    from app.services import transcription

    login(client)
    h = csrf(client)
    calls = {"n": 0}

    def flaky(path, ctype, cfg=None):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise transcription.TemporaryFailure("service unreachable (test)")
        raise transcription.PermanentFailure("service rejected this file (test)")

    monkeypatch.setattr(transcription, "transcribe_file", flaky)
    client.put("/api/admin/settings", json={"values": {
        "whisper.enabled": True, "whisper.api_type": "openai", "whisper.base_url": "http://127.0.0.1:9",
        "whisper.max_attempts": 2, "whisper.retry_base_seconds": 1, "whisper.retry_max_seconds": 1}}, headers=h)
    try:
        upload(client, base_fields(dateTime="1767500500", talkgroup="6102"), voice_mp3 + b"wy2")
        tx = client.post("/api/recall/search", json={"filters": {}, "limit": 1}, headers=h).json()["items"][0]
        # three outages, then two recording-specific failures -> failed with exactly 2 attempts
        job = _wait(lambda: (j := _job(tx["id"])) and j["status"] == "failed" and j, timeout=30)
        assert calls["n"] == 5 and job["attempts"] == 2 and "rejected this file" in job["last_error"]
        detail = client.get(f"/api/recall/transmissions/{tx['id']}").json()
        assert detail["transcript_status"] == "failed"
    finally:
        client.put("/api/admin/settings", json={"values": {"whisper.enabled": False, "whisper.max_attempts": 5,
                                                           "whisper.retry_base_seconds": 30,
                                                           "whisper.retry_max_seconds": 900}}, headers=h)
