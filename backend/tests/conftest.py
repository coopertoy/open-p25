import os
import shutil
import subprocess
import tempfile
from pathlib import Path

_DATA = Path(tempfile.mkdtemp(prefix="op25-test-"))
os.environ["OPEN_P25_DATA_DIR"] = str(_DATA)
os.environ["OPEN_P25_ADMIN_PASSWORD"] = "AdminPass123"
os.environ["OPEN_P25_STATIC_DIR"] = ""

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

BOUNDARY = "--sdrtrunk-sdrtrunk-sdrtrunk"


@pytest.fixture(scope="session")
def data_dir() -> Path:
    return _DATA


@pytest.fixture(scope="session")
def client():
    with TestClient(app, base_url="http://testserver") as c:
        yield c
    shutil.rmtree(_DATA, ignore_errors=True)


def make_mp3(path: Path, spec: str) -> bytes:
    """spec is an ffmpeg lavfi filter graph producing audio."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", spec, "-ac", "1", "-ar", "8000", "-b:a", "16k", str(path)],
        check=True,
    )
    return path.read_bytes()


@pytest.fixture(scope="session")
def voice_mp3(tmp_path_factory) -> bytes:
    return make_mp3(tmp_path_factory.mktemp("a") / "v.mp3", "anoisesrc=d=2:c=pink:a=0.3")


@pytest.fixture(scope="session")
def tone_mp3(tmp_path_factory) -> bytes:
    return make_mp3(
        tmp_path_factory.mktemp("b") / "t.mp3",
        "sine=f=712.3:d=1,apad=pad_dur=0[a];sine=f=1032.5:d=3[b];[a][b]concat=n=2:v=0:a=1",
    )


def sdrtrunk_body(fields: dict, audio: bytes | None, audio_name: str = "20260101_120000_test.mp3") -> bytes:
    """Byte-for-byte imitation of SDRTrunk's RdioScannerBuilder multipart body."""
    parts = []
    for k, v in fields.items():
        parts.append(f"--{BOUNDARY}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    if audio is not None:
        parts.append(
            f"--{BOUNDARY}\r\nContent-Disposition: form-data; filename=\"{audio_name}\"; name=\"audio\"\r\n\r\n".encode()
            + audio
            + b"\r\n"
        )
    parts.append(f"--{BOUNDARY}--\r\n".encode())
    return b"".join(parts)


def upload(client, fields: dict, audio: bytes | None, **kw):
    return client.post(
        "/api/call-upload",
        content=sdrtrunk_body(fields, audio, **kw),
        headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}", "User-Agent": "sdrtrunk"},
    )


def csrf(client) -> dict:
    return {"X-CSRF-Token": client.cookies.get("op25_csrf", "")}


def login(client, username="admin", password="AdminPass123"):
    client.cookies.clear()
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    return r
