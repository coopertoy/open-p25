"""0.3.0: chronological continuous playback (keyset cursor) and the combined-MP3 export."""
import csv
import io
import json
import subprocess
import zipfile

import pytest

from conftest import csrf, login, make_mp3, upload
from test_ingest import base_fields
from test_recall_tones_exports import _wait

RADIO = "88001"
# (epoch, seconds of audio); uploaded out of order on purpose
CALLS = [(1704000300, 3), (1704000100, 1), (1704000200, 2)]


@pytest.fixture(scope="module")
def calls(client, tmp_path_factory):
    login(client)
    d = tmp_path_factory.mktemp("comb")
    for epoch, secs in CALLS:
        audio = make_mp3(d / f"{secs}.mp3", f"sine=f={300 + secs * 100}:d={secs}")
        r = upload(client, base_fields(dateTime=str(epoch), talkgroup="4400", source=RADIO,
                                       talkgroupLabel="Fireground 4"), audio)
        assert r.status_code == 200, r.text
    return {"radio": RADIO}


def _search(client, h, **body):
    r = client.post("/api/recall/search", json={"filters": {"radio": RADIO}, **body}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_order_and_forward_cursor(client, calls):
    login(client)
    h = csrf(client)
    desc = _search(client, h)["items"]
    asc = _search(client, h, order="asc")["items"]
    assert [t["duration_ms"] // 1000 for t in desc] == [3, 2, 1]
    assert [t["id"] for t in asc] == [t["id"] for t in reversed(desc)]

    # walk forward in time one call at a time, as continuous playback does
    seen, cursor = [], None
    while True:
        page = _search(client, h, order="asc", limit=1, count=False, after_id=cursor)
        assert page["total"] is None
        if not page["items"]:
            break
        cursor = page["items"][0]["id"]
        seen.append(cursor)
    assert seen == [t["id"] for t in asc]

    # "play from here" on the middle call continues with the newest only
    nxt = _search(client, h, order="asc", after_id=asc[1]["id"])["items"]
    assert [t["id"] for t in nxt] == [asc[2]["id"]]
    assert client.post("/api/recall/search", json={"after_id": 99999999}, headers=h).status_code == 404


def _ffprobe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-show_format", "-of", "json", str(path)],
                         capture_output=True, check=True)
    return json.loads(out.stdout)


def _export(client, h, kind, filters):
    job = client.post("/api/exports", json={"kind": kind, "filters": filters, "title": "Fireground"}, headers=h).json()
    return _wait(lambda: (j := client.get(f"/api/exports/{job['id']}").json())["status"] in ("done", "failed") and j,
                 timeout=60)


def test_combined_mp3_export(client, calls, tmp_path):
    login(client)
    h = csrf(client)
    done = _export(client, h, "combined_mp3", {"radio": RADIO})
    assert done["status"] == "done", done
    z = zipfile.ZipFile(io.BytesIO(client.get(done["download_url"]).content))
    assert {"radio-traffic.mp3", "call-index.csv", "call-index.txt", "README.txt"} <= set(z.namelist())
    mp3 = tmp_path / "c.mp3"
    mp3.write_bytes(z.read("radio-traffic.mp3"))
    info = _ffprobe(mp3)
    # 1 s + 2 s + 3 s of calls, each followed by a 1 s pause
    assert abs(float(info["format"]["duration"]) - 9.0) < 0.35, info["format"]["duration"]
    chapters = info["chapters"]
    assert [round(float(c["start_time"])) for c in chapters] == [0, 2, 5]
    assert all("Fireground 4" in c["tags"]["title"] for c in chapters)

    rows = list(csv.DictReader(io.StringIO(z.read("call-index.csv").decode())))
    assert [r["Offset in MP3"] for r in rows] == ["00:00:00", "00:00:02", "00:00:05"]
    assert [r["Timestamp (UTC)"][:19] for r in rows] == sorted(r["Timestamp (UTC)"][:19] for r in rows)
    assert all(r["Radio ID"] == RADIO and r["Talkgroup ID"] == "4400" for r in rows)
    txt = z.read("call-index.txt").decode()
    assert "3 calls" in txt and "00:00:05" in txt


def test_bundle_contains_combined_mp3(client, calls):
    login(client)
    h = csrf(client)
    done = _export(client, h, "bundle", {"radio": RADIO})
    assert done["status"] == "done", done
    z = zipfile.ZipFile(io.BytesIO(client.get(done["download_url"]).content))
    names = set(z.namelist())
    assert {"report.pdf", "report.xlsx", "manifest.csv", "combined/radio-traffic.mp3", "combined/call-index.csv",
            "combined/call-index.txt"} <= names
    assert len([n for n in names if n.startswith("audio/")]) == 3
    assert "combined/" in z.read("README.txt").decode()


def test_combined_mp3_with_nothing_to_combine(client, calls):
    login(client)
    h = csrf(client)
    done = _export(client, h, "combined_mp3", {"radio": "no-such-radio-xyz"})
    assert done["status"] == "failed" and "playable audio" in done["error"]
    # a bundle still works without audio, it just has no combined MP3
    done = _export(client, h, "bundle", {"radio": "no-such-radio-xyz"})
    assert done["status"] == "done", done
    z = zipfile.ZipFile(io.BytesIO(client.get(done["download_url"]).content))
    assert "combined/NO_AUDIO.txt" in z.namelist()
