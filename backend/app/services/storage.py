"""Original audio storage. Files are written once and never modified."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .. import settings_store
from ..config import config

AUDIO_TYPES = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".flac": "audio/flac",
}


class StorageError(RuntimeError):
    pass


def recordings_dir() -> Path:
    configured = settings_store.get("storage.recordings_dir")
    return Path(configured).resolve() if configured else config.default_recordings_dir


def sniff_extension(data: bytes, filename: str | None) -> str:
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return ".mp3"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ".wav"
    if data[:4] == b"OggS":
        return ".ogg"
    if data[:4] == b"fLaC":
        return ".flac"
    if data[4:8] == b"ftyp":
        return ".m4a"
    if filename:
        ext = Path(filename).suffix.lower()
        if ext in AUDIO_TYPES:
            return ext
    return ".bin"


@dataclass
class StoredFile:
    path: Path
    size: int
    sha256: str
    content_type: str


def free_space(path: Path) -> tuple[int, int]:
    p = path
    while not p.exists() and p != p.parent:
        p = p.parent
    usage = shutil.disk_usage(p)
    return usage.free, usage.total


def check_capacity(root: Path) -> str | None:
    """Return a warning string when space is low, else None."""
    try:
        free, total = free_space(root)
    except OSError as exc:
        return f"Recording storage is unavailable: {exc}"
    min_free = int(settings_store.get("storage.min_free_mb")) * 1024 * 1024
    pct = int(settings_store.get("storage.warn_free_percent"))
    if free < min_free:
        return f"Recording storage nearly full: {free // (1024 * 1024)} MB free"
    if total and free * 100 / total < pct:
        return f"Recording storage below {pct}% free ({free * 100 // total}% free)"
    return None


def min_free_bytes() -> int:
    return max(0, int(settings_store.get("storage.min_free_mb") or 0)) * 1024 * 1024


def write_problem(root: Path | None = None) -> str | None:
    """Why a new recording could not be stored right now (None = OK).

    Used both before each write and for SDRTrunk's connection test, so that SDRTrunk
    stops sending (and holds calls in its own queue) while storage is unusable.
    """
    root = root or recordings_dir()
    probe = root
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if not os.access(probe, os.W_OK):
        return f"recording directory {root} is not writable"
    try:
        free, _ = free_space(root)
    except OSError as exc:
        return f"recording storage unavailable: {exc}"
    if free < min_free_bytes():
        return (f"recording storage below the configured minimum free space "
                f"({free // (1024 * 1024)} MB free, minimum {min_free_bytes() // (1024 * 1024)} MB)")
    return None


def save_original(data: bytes, started_at: datetime, filename: str | None) -> StoredFile:
    root = recordings_dir()
    try:
        free, _ = free_space(root)
    except OSError as exc:
        raise StorageError(f"recording storage unavailable: {exc}") from exc
    # Refuse a write that would leave less than the configured minimum free space.
    if free - len(data) < min_free_bytes():
        raise StorageError(
            f"recording storage below the configured minimum free space "
            f"({free // (1024 * 1024)} MB free, minimum {min_free_bytes() // (1024 * 1024)} MB)")
    ext = sniff_extension(data, filename)
    day_dir = root / f"{started_at:%Y}" / f"{started_at:%m}" / f"{started_at:%d}"
    try:
        day_dir.mkdir(parents=True, exist_ok=True)
        final = day_dir / f"{started_at:%Y%m%dT%H%M%S}_{uuid.uuid4().hex[:12]}{ext}"
        tmp = final.with_suffix(final.suffix + ".part")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, final)
        try:
            dir_fd = os.open(day_dir, os.O_RDONLY)
            os.fsync(dir_fd)
            os.close(dir_fd)
        except OSError:
            pass
        # verify the persisted copy before reporting success
        digest = sha256_file(final)
    except OSError as exc:
        raise StorageError(f"could not write recording: {exc}") from exc
    expected = hashlib.sha256(data).hexdigest()
    if digest != expected or final.stat().st_size != len(data):
        final.unlink(missing_ok=True)
        raise StorageError("recording verification failed after write")
    return StoredFile(final, len(data), digest, AUDIO_TYPES.get(ext, "application/octet-stream"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_duration_ms(path: Path) -> int | None:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            capture_output=True,
            timeout=20,
            check=False,
        )
        dur = json.loads(out.stdout or b"{}").get("format", {}).get("duration")
        if dur:
            return int(float(dur) * 1000)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    # Fallback without ffprobe: decode with ffmpeg and read the final timestamp.
    try:
        out = subprocess.run(["ffmpeg", "-nostdin", "-i", str(path), "-f", "null", "-"],
                             capture_output=True, timeout=30, check=False)
        times = re.findall(rb"time=(\d+):(\d+):(\d+(?:\.\d+)?)", out.stderr)
        if times:
            h, m, sec = times[-1]
            return int((int(h) * 3600 + int(m) * 60 + float(sec)) * 1000)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def decode_pcm(path: Path, rate: int = 8000):
    """Decode to mono float32 PCM using ffmpeg (read-only on the original)."""
    import numpy as np

    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"],
        capture_output=True,
        timeout=120,
        check=False,
    )
    if out.returncode != 0:
        raise StorageError(out.stderr.decode(errors="replace")[:300] or "ffmpeg failed")
    return np.frombuffer(out.stdout, dtype=np.float32)


def delete_file(path: str) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def directory_usage(root: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total
