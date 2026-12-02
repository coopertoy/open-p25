"""SDRTrunk uploads against a real uvicorn server (not the in-process TestClient).

SDRTrunk's Rdio Scanner broadcaster sends recordings with Java's HttpClient set to
HTTP/2. On a plain http:// URL Java then adds an h2c upgrade offer to every upload
(Connection: Upgrade, HTTP2-Settings / Upgrade: h2c). The production launcher
(python -m app) must still read the whole multipart body.
"""
import shutil
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import uvicorn

from conftest import BOUNDARY, sdrtrunk_body
from test_ingest import base_fields

JAVA_H2C_HEADERS = (
    "Connection: Upgrade, HTTP2-Settings\r\n"
    "HTTP2-Settings: AAEAAEAAAAIAAAABAAMAAABkAAQBAAAAAAUAAEAA\r\n"
    "Upgrade: h2c\r\n"
)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _serve(http: str):
    from app.__main__ import config

    port = _free_port()
    # lifespan off: the session-wide TestClient already initialised the database and workers
    server = uvicorn.Server(config(host="127.0.0.1", port=port, http=http, lifespan="off", log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    end = time.time() + 10
    while not server.started and time.time() < end:
        time.sleep(0.05)
    assert server.started
    return server, port


def _raw_upload(port: int, body: bytes, upgrade: bool = True) -> tuple[int, str]:
    head = (
        "POST /api/call-upload HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        + (JAVA_H2C_HEADERS if upgrade else "")
        + f"Content-Length: {len(body)}\r\n"
        f"Content-Type: multipart/form-data; boundary={BOUNDARY}\r\n"
        "User-Agent: sdrtrunk\r\n\r\n"
    ).encode()
    with socket.create_connection(("127.0.0.1", port), timeout=15) as s:
        s.sendall(head + body)
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        header, _, rest = data.partition(b"\r\n\r\n")
        status = int(header.split(b" ")[1])
        length = next((int(line.split(b":")[1]) for line in header.split(b"\r\n")
                       if line.lower().startswith(b"content-length:")), 0)
        while len(rest) < length:
            chunk = s.recv(65536)
            if not chunk:
                break
            rest += chunk
    return status, rest.decode(errors="replace")


def test_production_server_accepts_h2c_upgrade_uploads(client, voice_mp3):
    server, port = _serve("h11")
    try:
        # connection test (SDRTrunk sends this over HTTP/1.1 without the upgrade offer)
        assert _raw_upload(port, sdrtrunk_body({"key": "", "system": "11", "test": "1"}, None), upgrade=False) == (
            200, "incomplete call data: no talkgroup")
        body = sdrtrunk_body(base_fields(system="77", source="7701", dateTime="1735000000", talkgroup="5101"), voice_mp3 + b"h2c")
        assert _raw_upload(port, body) == (200, "Call imported successfully.")
        assert _raw_upload(port, body) == (200, "duplicate call rejected")

        # several uploads at once, as SDRTrunk's sendAsync does
        bodies = [sdrtrunk_body(base_fields(system="77", source="7701", dateTime=str(1735000100 + i), talkgroup="5101"), voice_mp3 + bytes([i]))
                  for i in range(6)]
        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(lambda b: _raw_upload(port, b), bodies))
        assert results == [(200, "Call imported successfully.")] * 6
    finally:
        server.should_exit = True


def test_httptools_parser_loses_h2c_upload_body(client, voice_mp3):
    """Negative control documenting the root cause; the launcher must not use httptools."""
    pytest.importorskip("httptools")
    server, port = _serve("httptools")
    try:
        body = sdrtrunk_body(base_fields(system="77", source="7701", dateTime="1735000900", talkgroup="5101"), voice_mp3 + b"ctl")
        status, text = _raw_upload(port, body)
        assert status == 400 and text in ("incomplete call data: no talkgroup", "Invalid HTTP request received.")
    finally:
        server.should_exit = True


def test_launcher_settings():
    from app.__main__ import config

    cfg = config()
    assert cfg.http == "h11" and cfg.workers == 1 and cfg.proxy_headers
    assert "*" not in cfg.forwarded_allow_ips  # X-Forwarded-For is only trusted from proxies


def test_real_java_httpclient(client, voice_mp3, tmp_path):
    """Uses the same Java HttpClient configuration as SDRTrunk, when a JDK is installed."""
    if not (shutil.which("javac") and shutil.which("java")):
        pytest.skip("JDK not installed")
    src = Path(__file__).parent / "java" / "SdrtrunkUpload.java"
    subprocess.run(["javac", "-d", str(tmp_path), str(src)], check=True, capture_output=True)
    audio = tmp_path / "call.mp3"
    audio.write_bytes(voice_mp3 + b"java")
    server, port = _serve("h11")
    try:
        out = subprocess.run(
            ["java", "-cp", str(tmp_path), "SdrtrunkUpload", f"http://127.0.0.1:{port}/api/call-upload", "", "77",
             str(audio), "4", "5102"],
            capture_output=True, text=True, timeout=120,
        ).stdout.splitlines()
    finally:
        server.should_exit = True
    assert out[0] == "TEST 200 incomplete call data: no talkgroup"
    calls = [line for line in out if line.startswith("CALL")]
    assert len(calls) == 4 and all(line.endswith("200 Call imported successfully.") for line in calls), out
