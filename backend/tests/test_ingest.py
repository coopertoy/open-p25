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
    assert len(tgs) == 1 and tgs[0]["placeholder"] and tgs[0]["name"] == "1201"
    assert tgs[0]["source_label"] == "PD Dispatch"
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
