"""Minimal Wyoming protocol client (speech-to-text).

Wyoming is the TCP protocol used by wyoming-faster-whisper (the Home Assistant
Whisper add-on/container, usually on port 10300). Each event is one JSON line
``{"type": ..., "data": {...}, "data_length": n, "payload_length": m}`` optionally
followed by ``data_length`` bytes of JSON data and ``payload_length`` bytes of
binary payload.

Transcription flow: ``transcribe`` -> ``audio-start`` -> ``audio-chunk``* ->
``audio-stop``; the server answers with a ``transcript`` event (or ``error``).
Audio is decoded from the original recording with ffmpeg into 16 kHz mono
16-bit PCM in memory; the original file is never modified.
"""
from __future__ import annotations

import json
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

RATE, WIDTH, CHANNELS = 16000, 2, 1
CHUNK_BYTES = RATE * WIDTH * CHANNELS  # one second per chunk
MAX_LINE = 1024 * 1024


class WyomingUnavailable(Exception):
    """Could not connect / the connection broke (service outage)."""


class WyomingError(Exception):
    """The service answered with an error, or the audio could not be prepared."""


@dataclass
class Event:
    type: str
    data: dict[str, Any]
    payload: bytes | None = None


def parse_address(url: str) -> tuple[str, int]:
    """Accept tcp://host:port, wyoming://host:port or host:port."""
    raw = url.strip()
    if "://" not in raw:
        raw = "tcp://" + raw
    u = urlparse(raw)
    if u.scheme not in ("tcp", "wyoming") or not u.hostname:
        raise ValueError("Wyoming address must look like tcp://host:10300")
    return u.hostname, u.port or 10300


def _write(sock: socket.socket, etype: str, data: dict[str, Any] | None = None, payload: bytes | None = None) -> None:
    header: dict[str, Any] = {"type": etype, "version": "1.0.0"}
    data_bytes = json.dumps(data, ensure_ascii=False).encode() if data else b""
    if data_bytes:
        header["data_length"] = len(data_bytes)
    if payload:
        header["payload_length"] = len(payload)
    sock.sendall(json.dumps(header, ensure_ascii=False).encode() + b"\n" + data_bytes + (payload or b""))


class _Reader:
    def __init__(self, sock: socket.socket) -> None:
        self.sock, self.buf = sock, b""

    def _fill(self) -> None:
        chunk = self.sock.recv(65536)
        if not chunk:
            raise WyomingUnavailable("connection closed by Wyoming service")
        self.buf += chunk

    def _exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            self._fill()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def event(self) -> Event:
        while b"\n" not in self.buf:
            if len(self.buf) > MAX_LINE:
                raise WyomingError("invalid response from Wyoming service")
            self._fill()
        line, self.buf = self.buf.split(b"\n", 1)
        try:
            header = json.loads(line)
        except ValueError as exc:
            raise WyomingError(f"invalid response from Wyoming service: {line[:80]!r}") from exc
        data = dict(header.get("data") or {})
        if header.get("data_length"):
            data.update(json.loads(self._exact(int(header["data_length"]))))
        payload = self._exact(int(header["payload_length"])) if header.get("payload_length") else None
        return Event(str(header.get("type")), data, payload)


def _connect(url: str, timeout: float) -> socket.socket:
    host, port = parse_address(url)
    try:
        sock = socket.create_connection((host, port), timeout=min(timeout, 10))
    except OSError as exc:
        raise WyomingUnavailable(f"cannot connect to {host}:{port}: {exc}") from exc
    sock.settimeout(timeout)
    return sock


def decode_pcm(path: Path, timeout: float = 120) -> bytes:
    try:
        proc = subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path),
             "-f", "s16le", "-acodec", "pcm_s16le", "-ac", str(CHANNELS), "-ar", str(RATE), "-"],
            capture_output=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WyomingError(f"could not decode audio: {exc}") from exc
    if proc.returncode != 0 or not proc.stdout:
        raise WyomingError(f"could not decode audio: {proc.stderr.decode(errors='replace')[:200]}")
    return proc.stdout


def transcribe(url: str, pcm: bytes, *, language: str | None = None, model: str | None = None,
               timeout: float = 120) -> tuple[str, str | None]:
    """Send PCM (16 kHz mono s16le) and return (text, language)."""
    sock = _connect(url, timeout)
    try:
        req: dict[str, Any] = {}
        if language:
            req["language"] = language
        if model:
            req["name"] = model
        fmt = {"rate": RATE, "width": WIDTH, "channels": CHANNELS}
        _write(sock, "transcribe", req)
        _write(sock, "audio-start", {**fmt, "timestamp": 0})
        ms = 0
        for i in range(0, len(pcm), CHUNK_BYTES):
            chunk = pcm[i:i + CHUNK_BYTES]
            _write(sock, "audio-chunk", {**fmt, "timestamp": ms}, chunk)
            ms += len(chunk) * 1000 // (RATE * WIDTH * CHANNELS)
        _write(sock, "audio-stop", {"timestamp": ms})
        reader = _Reader(sock)
        while True:
            ev = reader.event()
            if ev.type == "transcript":
                return str(ev.data.get("text") or "").strip(), ev.data.get("language") or language
            if ev.type == "error":
                raise WyomingError(f"Wyoming service error: {ev.data.get('text') or ev.data}")
            # ignore anything else (e.g. transcript-chunk / transcript-start streaming events)
    except socket.timeout as exc:
        raise WyomingUnavailable("Wyoming service timed out") from exc
    except OSError as exc:
        raise WyomingUnavailable(f"connection to Wyoming service failed: {exc}") from exc
    finally:
        sock.close()


def describe(url: str, timeout: float = 10) -> dict[str, Any]:
    """Return the service's ``info`` data (programs, models, languages)."""
    sock = _connect(url, timeout)
    try:
        _write(sock, "describe")
        reader = _Reader(sock)
        for _ in range(20):
            ev = reader.event()
            if ev.type == "info":
                return ev.data
        raise WyomingError("Wyoming service did not answer the describe request")
    except socket.timeout as exc:
        raise WyomingUnavailable("Wyoming service timed out") from exc
    finally:
        sock.close()


def asr_summary(info: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(model names, languages) offered by an info event's ASR programs."""
    models: list[str] = []
    langs: set[str] = set()
    for prog in info.get("asr") or []:
        for m in prog.get("models") or []:
            if m.get("installed", True) is not False and m.get("name"):
                models.append(str(m["name"]))
            langs.update(str(x) for x in (m.get("languages") or []))
    return models, sorted(langs)
