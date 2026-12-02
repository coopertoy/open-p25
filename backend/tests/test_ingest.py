import time

from conftest import csrf, login, upload


def base_fields(**over):
    f = {
        "key": "",
        "system": "11",
        "dateTime": "1767268800",
        "talkgroup": "1201",
        "source": "4501",
        "frequency": "851012500",
        "talkerAlias": "",
        "talkgroupLabel": "PD Dispatch",
        "talkgroupGroup": "Police",
        "systemLabel": "County P25",
        "patches": "[]",
    }
    f.update(over)
    return f


def test_connection_test_response(client):
    r = upload(client, {"key": "", "system": "11", "test": "1"}, None)
    assert r.status_code == 200
    assert r.text.lower().startswith("incomplete call data: no talkgroup")


def test_upload_dedup_and_placeholders(client, voice_mp3, data_dir):
    r = upload(client, base_fields(), voice_mp3)
    assert r.status_code == 200 and r.text == "Call imported successfully."
    # SDRTrunk replay of the same call
    r2 = upload(client, base_fields(), voice_mp3)
    assert r2.status_code == 200 and "duplicate call rejected" in r2.text

    assert login(client).status_code == 200
    tgs = client.get("/api/admin/talkgroups", params={"q": "1201"}).json()["items"]
    # No admin name yet: SDRTrunk's alias label is shown, and the entry is still flagged unnamed.
    assert len(tgs) == 1 and tgs[0]["placeholder"] and tgs[0]["name"] == "PD Dispatch"
    assert tgs[0]["source_label"] == "PD Dispatch" and tgs[0]["custom_name"] is None
    assert tgs[0]["tone_monitor"] is True  # new talkgroups are monitored for two-tone pages by default
    radios = client.get("/api/admin/radios", params={"q": "4501"}).json()["items"]
    assert radios[0]["name"] == "4501" and radios[0]["placeholder"]

    res = client.post("/api/recall/search", json={"filters": {"talkgroup_ids": [tgs[0]["id"]]}}, headers=csrf(client)).json()
    assert res["total"] == 1
    tx = res["items"][0]
    assert tx["frequency_hz"] == 851012500 and tx["radio_id"] == 4501
    assert tx["started_at"] == "2026-01-01T12:00:00Z"
    assert 1500 < tx["duration_ms"] < 2600
    # original audio is byte-identical
    audio = client.get(tx["audio_url"])
    assert audio.status_code == 200 and audio.content == voice_mp3
    assert audio.headers["content-type"] == "audio/mpeg"


def test_api_key_enforced(client, voice_mp3):
    login(client)
    assert client.put("/api/admin/settings", json={"values": {"sdrtrunk.api_key": "s3cret"}}, headers=csrf(client)).status_code == 200
    r = upload(client, base_fields(dateTime="1767268900"), voice_mp3)
    assert r.status_code == 401
    r = upload(client, base_fields(dateTime="1767268900", key="s3cret"), voice_mp3)
    assert r.text == "Call imported successfully."
    client.put("/api/admin/settings", json={"values": {"sdrtrunk.api_key": ""}}, headers=csrf(client))
    # secrets are never returned
    vals = client.get("/api/admin/settings").json()["values"]
    assert vals["sdrtrunk.api_key"] == ""


def test_upload_without_audio_rejected(client):
    r = upload(client, base_fields(dateTime="1767269000"), None)
    assert r.status_code == 400


def test_admin_name_survives_new_source_labels(client, voice_mp3):
    assert login(client).status_code == 200
    tg = client.get("/api/admin/talkgroups", params={"q": "1201"}).json()["items"][0]
    r = client.patch(f"/api/admin/talkgroups/{tg['id']}", json={"name": "Police Dispatch Main"}, headers=csrf(client))
    assert r.status_code == 200
    up = upload(client, base_fields(dateTime="1767269900", talkgroupLabel="RENAMED IN SDRTRUNK"), voice_mp3)
    assert up.text == "Call imported successfully."
    assert login(client).status_code == 200
    tg2 = client.get("/api/admin/talkgroups", params={"q": "1201"}).json()["items"][0]
    assert tg2["name"] == "Police Dispatch Main" and tg2["source_label"] == "RENAMED IN SDRTRUNK"
    assert not tg2["placeholder"]


def test_rejected_upload_is_explained(client):
    """A real upload whose body lost its fields (e.g. a broken proxy/upgrade) is logged with details."""
    r = upload(client, {"key": "", "system": "11"}, None)
    assert r.status_code == 400 and r.text == "incomplete call data: no talkgroup"
    assert login(client).status_code == 200
    s = client.get("/api/admin/integrations/sdrtrunk").json()
    ev = next(e for e in s["events"] if e["message"].startswith("Upload rejected: no talkgroup"))
    assert ev["details"]["fields"] == ["system"]  # the API key is never recorded
    assert s["rejected_no_talkgroup"] >= 1 and s["tests"] >= 1


def test_storage_threshold_blocks_test_and_upload(client, voice_mp3, monkeypatch):
    from app.services import storage

    # 400 MB free on a disk where the configured minimum is 500 MB
    monkeypatch.setattr(storage, "free_space", lambda path: (400 * 1024 * 1024, 10 * 1024**4))
    t = upload(client, {"key": "", "system": "11", "test": "1"}, None)
    # SDRTrunk only treats the stream as connected when the reply starts with the test text,
    # so a refused test makes it hold calls in its own queue instead of sending them.
    assert t.status_code == 503 and not t.text.lower().startswith("incomplete call data")
    r = upload(client, base_fields(dateTime="1767270500"), voice_mp3)
    assert r.status_code == 507 and "minimum free space" in r.text
    monkeypatch.undo()
    assert upload(client, {"key": "", "system": "11", "test": "1"}, None).status_code == 200
    assert upload(client, base_fields(dateTime="1767270500"), voice_mp3).text == "Call imported successfully."
