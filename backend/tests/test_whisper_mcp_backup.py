import json
import socket
import sqlite3
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Form, UploadFile

from conftest import csrf, login, upload
from test_ingest import base_fields
from test_recall_tones_exports import _wait


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _fake_whisper(port):
    app = FastAPI()
    seen = {}

    @app.get("/v1/models")
    def models():
        return {"data": [{"id": "Systran/faster-whisper-small"}]}

    @app.post("/v1/audio/transcriptions")
    async def tr(file: UploadFile, model: str = Form(...), language: str = Form(None)):
        seen["model"], seen["language"] = model, language
        await file.read()
        return {"text": " Medic 12 en route ", "language": "en"}

    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    _wait(lambda: server.started, 10)
    return server, seen


def test_whisper_outage_then_recovery(client, voice_mp3):
    login(client)
    h = csrf(client)
    dead = _free_port()
    client.put("/api/admin/settings", json={"values": {
        "whisper.enabled": True, "whisper.base_url": f"http://127.0.0.1:{dead}", "whisper.model": "Systran/faster-whisper-small",
        "whisper.language": "en", "whisper.retry_base_seconds": 1}}, headers=h)
    r = upload(client, base_fields(dateTime="1767300000", talkgroup="3000", source="12"), voice_mp3 + b"\x01")
    assert r.text == "Call imported successfully."  # recording continues during outage
    wh = _wait(lambda: (w := client.get("/api/admin/integrations/whisper").json())["recent_errors"] and w)
    assert wh["state"] == "error" and wh["recent_errors"][0]["status"] == "queued"

    port = _free_port()
    server, seen = _fake_whisper(port)
    try:
        client.put("/api/admin/settings", json={"values": {"whisper.base_url": f"http://127.0.0.1:{port}"}}, headers=h)
        t = client.post("/api/admin/integrations/whisper/test", json={}, headers=h).json()
        assert t["ok"] and "Systran/faster-whisper-small" in t["models"]
        client.post("/api/admin/integrations/whisper/requeue", json={}, headers=h)
        res = _wait(lambda: (x := client.post("/api/recall/search", json={"filters": {"q": "medic"}}, headers=h).json())["total"] and x)
        assert res["items"][0]["transcript"] == "Medic 12 en route"
        assert seen == {"model": "Systran/faster-whisper-small", "language": "en"}
    finally:
        server.should_exit = True
        client.put("/api/admin/settings", json={"values": {"whisper.enabled": False}}, headers=h)


def _mcp(client, token, method, params=None, id_=1):
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}},
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
                 "MCP-Protocol-Version": "2025-06-18"},
    )
    return r


def _call(client, token, name, args):
    r = _mcp(client, token, "tools/call", {"name": name, "arguments": args})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_mcp(client):
    login(client)
    h = csrf(client)
    assert client.post("/mcp", json={}).status_code == 404  # disabled by default
    client.put("/api/admin/settings", json={"values": {"mcp.enabled": True}}, headers=h)
    assert client.post("/mcp", json={}).status_code == 401
    tok = client.post("/api/admin/mcp/tokens", json={"name": "claude-desktop"}, headers=h).json()
    secret = tok["token"]
    assert "admin" not in tok["scopes"]

    init = _mcp(client, secret, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                               "clientInfo": {"name": "t", "version": "1"}})
    assert init.status_code == 200, init.text
    tools = {t["name"] for t in _mcp(client, secret, "tools/list").json()["result"]["tools"]}
    assert {"search_transmissions", "create_traffic_group", "create_export", "get_transmissions_for_summary"} <= tools

    res = _call(client, secret, "search_transmissions", {"transcript_query": "structure"})
    data = res.get("structuredContent") or json.loads(res["content"][0]["text"])
    assert data["total"] == 1
    tx_id = data["items"][0]["id"]

    g = _call(client, secret, "create_traffic_group", {"title": "MCP incident", "case_number": "C-9", "transmission_ids": [tx_id]})
    assert not g.get("isError"), g
    denied = _call(client, secret, "set_recording_protection", {"transmission_ids": [tx_id], "protected": False})
    assert denied.get("isError")

    # token-authenticated audio download
    a = client.get(f"/api/token/audio/{tx_id}", headers={"Authorization": f"Bearer {secret}"})
    assert a.status_code == 200 and a.content[:3] in (b"ID3",) or a.content[:1] == b"\xff"

    audit = client.get("/api/admin/audit", params={"action": "mcp."}).json()["items"]
    actions = {(x["action"], x["result"]) for x in audit}
    assert ("mcp.create_traffic_group", "ok") in actions and ("mcp.set_recording_protection", "denied") in actions
    assert all(x["actor"].startswith("mcp:claude-desktop") for x in audit if x["target_type"] == "mcp_tool")
    assert "scope" in denied["content"][0]["text"]

    client.post(f"/api/admin/mcp/tokens/{tok['id']}/revoke", headers=h)
    assert _mcp(client, secret, "tools/list").status_code == 401


def test_backup_and_restore(client, tmp_path, data_dir):
    login(client)
    h = csrf(client)
    dest = tmp_path / "backups"
    dest.mkdir()
    client.put("/api/admin/settings", json={"values": {"backup.destination": str(dest)}}, headers=h)
    run = client.post("/api/admin/backups/run", headers=h).json()
    assert run["status"] == "ok", run
    dbfile = dest / run["file"]
    manifest = json.loads(dbfile.with_suffix(".json").read_text())
    assert manifest["includes_audio"] is False
    con = sqlite3.connect(dbfile)
    assert con.execute("select count(*) from users where username='admin'").fetchone()[0] == 1
    assert con.execute("select count(*) from transmissions").fetchone()[0] > 0
    assert con.execute("select count(*) from transcript_fts").fetchone()[0] > 0
    con.close()
    # backups inside the data folder are refused
    client.put("/api/admin/settings", json={"values": {"backup.destination": str(data_dir)}}, headers=h)
    assert client.post("/api/admin/backups/run", headers=h).json()["status"] == "failed"


def test_retention_skips_protected(client):
    from app.services import maintenance

    login(client)
    h = csrf(client)
    before = client.post("/api/recall/search", json={"filters": {}}, headers=h).json()["total"]
    protected = client.post("/api/recall/search", json={"filters": {"protected": True}}, headers=h).json()["total"]
    assert protected > 0
    client.put("/api/admin/settings", json={"values": {"retention.recordings_days": 1}}, headers=h)
    res = maintenance.run_retention()
    assert res["recordings"] == before - protected
    after = client.post("/api/recall/search", json={"filters": {}}, headers=h).json()
    assert after["total"] == protected and all(i["protected"] for i in after["items"])
