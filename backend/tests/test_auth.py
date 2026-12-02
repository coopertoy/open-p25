from conftest import csrf, login


def test_login_and_csrf(client):
    assert login(client, "admin", "wrong").status_code == 401
    r = login(client)
    assert r.status_code == 200 and r.json()["user"]["is_admin"]
    # missing CSRF header is rejected for state-changing requests
    assert client.put("/api/auth/theme", json={"theme": "dark"}).status_code == 403
    assert client.put("/api/auth/theme", json={"theme": "dark"}, headers=csrf(client)).status_code == 200
    assert client.get("/api/auth/me").json()["user"]["theme"] == "dark"


def test_permissions_and_device_single_session(client):
    login(client)
    h = csrf(client)
    r = client.post("/api/admin/users", json={"username": "scanuser", "password": "Password123", "can_scanner": True}, headers=h)
    assert r.status_code == 200, r.text
    r = client.post("/api/admin/users", json={"username": "kiosk1", "password": "Password123", "kind": "device"}, headers=h)
    assert r.status_code == 200
    device_id = r.json()["id"]
    # weak password rejected by policy
    r = client.post("/api/admin/users", json={"username": "weak", "password": "short"}, headers=h)
    assert r.status_code == 400

    login(client, "scanuser", "Password123")
    assert client.get("/api/scanner/config").status_code == 200
    assert client.post("/api/recall/search", json={}, headers=csrf(client)).status_code == 403
    assert client.get("/api/admin/users").status_code == 403

    assert login(client, "kiosk1", "Password123").status_code == 200
    assert client.post("/api/recall/search", json={}, headers=csrf(client)).status_code == 403
    # second device blocked
    client.cookies.clear()
    r = client.post("/api/auth/login", json={"username": "kiosk1", "password": "Password123"})
    assert r.status_code == 409 and "Release" in r.json()["detail"]
    # admin releases, device can sign in again
    login(client)
    assert client.post(f"/api/admin/users/{device_id}/revoke-sessions", headers=csrf(client)).json()["revoked"] == 1
    assert login(client, "kiosk1", "Password123").status_code == 200


def test_revoke_all(client):
    login(client, "scanuser", "Password123")
    user_cookie = client.cookies.get("op25_session")
    login(client)
    assert client.post("/api/admin/sessions/revoke-all", headers=csrf(client)).status_code == 200
    assert client.get("/api/auth/me").status_code == 200  # admin kept
    client.cookies.clear()
    client.cookies.set("op25_session", user_cookie)
    assert client.get("/api/auth/me").status_code == 401
