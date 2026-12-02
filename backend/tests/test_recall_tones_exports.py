import io
import time
import zipfile

from openpyxl import load_workbook

from conftest import csrf, login, upload
from test_ingest import base_fields


def _wait(fn, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.2)
    raise AssertionError("timeout")


def test_transcript_correction_and_search(client, voice_mp3):
    login(client)
    h = csrf(client)
    upload(client, base_fields(dateTime="1767270000", talkgroup="1300", source="777"), voice_mp3)
    tx = client.post("/api/recall/search", json={"filters": {"radio": "777"}}, headers=h).json()["items"][0]
    r = client.put(f"/api/admin/transcripts/{tx['id']}", json={"text": "Engine 5 responding to structure fire"}, headers=h)
    assert r.status_code == 200
    # combined filters: transcript + radio + date range
    f = {"q": "structure fire", "radio": "777", "start": "2026-01-01", "end": "2026-01-02"}
    res = client.post("/api/recall/search", json={"filters": f}, headers=h).json()
    assert res["total"] == 1 and res["items"][0]["transcript_corrected"]
    assert client.post("/api/recall/search", json={"filters": {**f, "q": "ambulance"}}, headers=h).json()["total"] == 0
    # alias search
    radio = client.get("/api/admin/radios", params={"q": "777"}).json()["items"][0]
    client.patch(f"/api/admin/radios/{radio['id']}", json={"alias": "Engine 5"}, headers=h)
    assert client.post("/api/recall/search", json={"filters": {"radio": "engine"}}, headers=h).json()["total"] == 1
    detail = client.get(f"/api/recall/transmissions/{tx['id']}").json()
    assert detail["transcript_original"] == "" and detail["transcript_revisions"][0]["actor"] == "admin"


def test_groups_protection_exports(client, voice_mp3):
    login(client)
    h = csrf(client)
    items = client.post("/api/recall/search", json={"filters": {}}, headers=h).json()["items"]
    ids = [i["id"] for i in items[:2]]
    g = client.post("/api/admin/groups", json={"title": "Structure fire", "address": "100 Main St", "case_number": "F-2026-001",
                                               "transmission_ids": ids}, headers=h).json()
    res = client.post("/api/recall/search", json={"filters": {"case_number": "F-2026"}}, headers=h).json()
    assert res["total"] == 2 and res["items"][0]["groups"][0]["address"] == "100 Main St"
    assert client.post("/api/admin/recordings/protect", json={"transmission_ids": ids, "protected": True}, headers=h).json()["changed"] == 2
    r = client.post("/api/admin/recordings/delete", json={"transmission_ids": ids, "reason": "test", "confirm": "DELETE"}, headers=h)
    assert r.status_code == 409

    for kind in ("pdf", "xlsx", "audio", "bundle"):
        job = client.post("/api/exports", json={"kind": kind, "filters": {"group_id": g["id"]}, "title": "Incident"}, headers=h).json()
        done = _wait(lambda: (j := client.get(f"/api/exports/{job['id']}").json())["status"] in ("done", "failed") and j)
        assert done["status"] == "done", done
        assert done["row_count"] == 2
        body = client.get(done["download_url"]).content
        if kind == "pdf":
            assert body.startswith(b"%PDF")
        elif kind == "xlsx":
            wb = load_workbook(io.BytesIO(body))
            ws = wb["Transmissions"]
            header = [c.value for c in ws[1]]
            assert "Case Number" in header and ws.max_row == 3
            assert ws.cell(2, header.index("Case Number") + 1).value == "F-2026-001"
        else:
            z = zipfile.ZipFile(io.BytesIO(body))
            audio = [n for n in z.namelist() if n.startswith("audio/")]
            assert len(audio) == 2 and z.read(audio[0]) == voice_mp3
            if kind == "bundle":
                assert {"report.pdf", "report.xlsx", "manifest.csv"} <= set(z.namelist())


def test_two_tone_detection_and_association(client, tone_mp3, voice_mp3):
    login(client)
    h = csrf(client)
    upload(client, base_fields(dateTime="1767280000", talkgroup="2001", source="100"), voice_mp3)  # create TG
    tg = client.get("/api/admin/talkgroups", params={"q": "2001"}).json()["items"][0]
    client.patch(f"/api/admin/talkgroups/{tg['id']}", json={"tone_monitor": True, "name": "Fire Dispatch"}, headers=h)
    client.post("/api/admin/tones", json={"name": "Station 5", "tone_a_hz": 712.3, "tone_b_hz": 1032.5}, headers=h)
    grp = client.post("/api/admin/radio-groups", json={"name": "Fire units", "ranges": [{"start": 5000, "end": 5999}]}, headers=h).json()
    client.put("/api/admin/settings", json={"values": {"tones.association_group_ids": [grp["id"]], "tones.preroll_seconds": 30}}, headers=h)

    upload(client, base_fields(dateTime="1767280020", talkgroup="2001", source="1"), tone_mp3)
    ev = _wait(lambda: client.get("/api/admin/paging", params={"status": "recognized"}).json()["items"])
    ev = ev[0]
    assert ev["definition"] == "Station 5" and abs(ev["tone_a_hz"] - 712.3) < 3
    # post-roll traffic: one matching radio group, one not
    upload(client, base_fields(dateTime="1767280060", talkgroup="2001", source="5005"), voice_mp3 + b"\x00")
    upload(client, base_fields(dateTime="1767280070", talkgroup="2001", source="9000"), voice_mp3 + b"\x00\x00")
    d = client.get(f"/api/admin/paging/{ev['id']}").json()
    by_radio = {a["transmission"]["radio_id"]: a for a in d["associations"]}
    assert by_radio[5005]["associated"] is True
    assert by_radio[9000]["associated"] is False and "not in" in by_radio[9000]["reason"]
    assert by_radio[100]["associated"] is False  # pre-roll, outside group
    assert d["transmission"]["protected"]
    # paging filter in recall
    assert client.post("/api/recall/search", json={"filters": {"paging": True}}, headers=h).json()["total"] == 1


def test_unknown_tone_logged_without_notification(client, tmp_path):
    from conftest import make_mp3

    login(client)
    h = csrf(client)
    mp3 = make_mp3(tmp_path / "u.mp3", "sine=f=500:d=1[a];sine=f=1800:d=3[b];[a][b]concat=n=2:v=0:a=1")
    before = len(client.get("/api/admin/notifications").json()["items"])
    upload(client, base_fields(dateTime="1767290000", talkgroup="2001", source="1"), mp3)
    ev = _wait(lambda: client.get("/api/admin/paging", params={"status": "unknown"}).json()["items"])
    assert ev[0]["definition"] is None and not ev[0]["notified"]
    assert len(client.get("/api/admin/notifications").json()["items"]) == before


def test_new_talkgroups_monitored_for_tones_by_default(client, tone_mp3):
    """No manual per-talkgroup switch needed: a never-seen talkgroup's first page is detected."""
    login(client)
    h = csrf(client)
    upload(client, base_fields(dateTime="1767295000", talkgroup="2777", source="1"), tone_mp3 + b"new")
    tg = client.get("/api/admin/talkgroups", params={"q": "2777"}).json()["items"][0]
    assert tg["tone_monitor"] is True
    ev = _wait(lambda: [e for e in client.get("/api/admin/paging", params={"status": "recognized"}).json()["items"]
                        if e["talkgroup_id"] == tg["id"]])
    assert ev[0]["definition"] == "Station 5"

    # the default can be switched off for talkgroups heard later
    client.put("/api/admin/settings", json={"values": {"tones.monitor_new_talkgroups": False}}, headers=h)
    try:
        upload(client, base_fields(dateTime="1767295100", talkgroup="2778", source="1"), tone_mp3 + b"off")
        assert client.get("/api/admin/talkgroups", params={"q": "2778"}).json()["items"][0]["tone_monitor"] is False
    finally:
        client.put("/api/admin/settings", json={"values": {"tones.monitor_new_talkgroups": True}}, headers=h)
