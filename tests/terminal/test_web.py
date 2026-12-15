import dataclasses

import pytest
from conftest import PASSWORD, FakeProvider
from fastapi.testclient import TestClient

from terminal import auth as auth_module
from terminal.app import COOKIE, create_app
from terminal.auth import AuthError, AuthService, hash_password, verify_password
from terminal.config import load_settings
from terminal.store import Store

HEADERS = {"X-Taraga": "1", "Origin": "http://testserver"}


@pytest.fixture
def app(settings, db, stocks, clock):
    store = Store(settings, db, FakeProvider(), clock)
    store.stocks = stocks
    AuthService(db).create_admin("boss", PASSWORD)
    return create_app(settings, store, background=False)


@pytest.fixture
def client(app):
    return TestClient(app, headers=HEADERS)


@pytest.fixture
def admin(app):
    c = TestClient(app, headers=HEADERS)
    assert c.post("/api/login", json={"username": "boss", "password": PASSWORD}).status_code == 200
    return c


def join(app, admin, name):
    token = admin.post("/api/admin/invites").json()["token"]
    c = TestClient(app, headers=HEADERS)
    assert c.post("/api/invite/accept", json={"token": token, "username": name, "password": PASSWORD}).status_code == 200
    return c, token


def test_every_data_route_requires_login(app, client):
    public = {"/", "/api/session", "/api/login", "/api/logout", "/api/invite/accept"}
    for route in app.routes:
        if not hasattr(route, "methods") or route.path in public:
            continue
        method = next(iter(route.methods - {"HEAD"}))
        path = route.path.replace("{code}", "000010").replace("{user_id}", "1")
        body = {"current": "x", "new": "y", "disabled": True} if method == "POST" else None
        assert client.request(method, path, json=body).status_code == 401, route.path


def test_session_cookie_is_hardened(admin, client):
    res = client.post("/api/login", json={"username": "boss", "password": PASSWORD})
    cookie = res.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_cookie_is_secure_behind_a_trusted_https_proxy(settings, db, stocks, clock):
    trusted = dataclasses.replace(settings, trust_proxy=True)
    AuthService(db).create_admin("boss", PASSWORD)
    c = TestClient(create_app(trusted, Store(trusted, db, FakeProvider(), clock), background=False), headers=HEADERS)
    res = c.post("/api/login", json={"username": "boss", "password": PASSWORD}, headers={"X-Forwarded-Proto": "https"})
    assert "secure" in res.headers["set-cookie"].lower()


@pytest.mark.parametrize("headers", [{"Origin": "http://evil.example"}, {"X-Taraga": ""}, {"Origin": ""}])
def test_cross_site_writes_are_rejected(admin, headers):
    assert admin.put("/api/watchlist/000010", headers=headers).status_code == 403


def test_unknown_host_is_rejected(client):
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400


def test_large_bodies_are_rejected(client):
    assert client.post("/api/login", json={"username": "a" * 9000, "password": "b"}).status_code == 413


def test_login_is_throttled_even_with_the_right_password(client):
    for _ in range(5):
        assert client.post("/api/login", json={"username": "boss", "password": "wrong"}).status_code == 401
    assert client.post("/api/login", json={"username": "boss", "password": PASSWORD}).status_code == 429


def test_invite_works_once_and_gives_no_admin_rights(app, admin, client):
    friend, token = join(app, admin, "friend")
    assert friend.get("/api/admin/users").status_code == 403
    again = client.post("/api/invite/accept", json={"token": token, "username": "other", "password": PASSWORD})
    assert again.status_code == 403


def test_taken_name_does_not_burn_the_invite(admin, client):
    token = admin.post("/api/admin/invites").json()["token"]
    body = {"token": token, "username": "boss", "password": PASSWORD}
    assert client.post("/api/invite/accept", json=body).status_code == 409
    assert client.post("/api/invite/accept", json={**body, "username": "friend"}).status_code == 200


def test_expired_invite_is_rejected(admin, client, db):
    token = admin.post("/api/admin/invites").json()["token"]
    db.run("UPDATE invites SET expires_at=1")
    body = {"token": token, "username": "late", "password": PASSWORD}
    assert client.post("/api/invite/accept", json=body).status_code == 403


def test_watchlists_are_private(app, admin):
    friend, _ = join(app, admin, "friend")
    assert admin.put("/api/watchlist/000010").status_code == 200
    assert friend.get("/api/watchlist").json()["rows"] == []
    friend.delete("/api/watchlist/000010")
    assert [r["code"] for r in admin.get("/api/watchlist").json()["rows"]] == ["000010"]
    assert admin.put("/api/watchlist/nope").status_code == 404


def test_disabling_a_user_ends_the_session_at_once(app, admin):
    friend, _ = join(app, admin, "friend")
    uid = next(u["id"] for u in admin.get("/api/admin/users").json()["rows"] if u["username"] == "friend")
    assert admin.post(f"/api/admin/users/{uid}/disabled", json={"disabled": True}).status_code == 200
    assert friend.get("/api/meta").status_code == 401
    assert admin.post("/api/admin/users/1/disabled", json={"disabled": True}).status_code == 400


def test_password_change_signs_out_other_devices(app, admin):
    other = TestClient(app, headers=HEADERS)
    other.post("/api/login", json={"username": "boss", "password": PASSWORD})
    assert admin.post("/api/password", json={"current": "wrong", "new": "brand-new-pass"}).status_code == 403
    assert admin.post("/api/password", json={"current": PASSWORD, "new": "brand-new-pass"}).status_code == 200
    assert other.get("/api/meta").status_code == 401
    assert admin.get("/api/meta").status_code == 200


def test_logout_and_expiry_invalidate_the_token(admin, db, monkeypatch):
    token = admin.cookies[COOKIE]
    service = AuthService(db)
    assert service.resolve(token)
    assert token not in str(db.rows("SELECT * FROM sessions"))
    monkeypatch.setattr(auth_module, "SESSION_IDLE", -1)
    assert service.resolve(token) is None
    monkeypatch.undo()
    admin.post("/api/logout")
    assert service.resolve(token) is None


@pytest.mark.parametrize("password", ["short", "aaaaaaaaaaaa", "boss-password"])
def test_weak_passwords_are_refused(password):
    with pytest.raises(AuthError):
        auth_module.check_credentials_format("boss", password)


def test_password_hash_is_salted():
    assert hash_password(PASSWORD) != hash_password(PASSWORD)
    assert verify_password(PASSWORD, hash_password(PASSWORD))


def test_data_routes_answer(admin):
    for path in ("overview", "flows", "heatmap", "scores", "backtest", "global", "stock/000010", "search?q=전자", "meta"):
        res = admin.get(f"/api/{path}")
        assert res.status_code == 200, path
        assert "default-src 'none'" in res.headers["content-security-policy"]
    assert admin.get("/api/flows?days=7").status_code == 422
    assert admin.get("/api/stock/999999").status_code == 404
    assert admin.get("/").status_code == 200


def test_settings_ignore_placeholders_and_refuse_wildcard_hosts(monkeypatch):
    monkeypatch.setenv("KIS_APP_KEY", "your_kis_app_key_here")
    monkeypatch.setenv("KIS_APP_SECRET", "x")
    assert not load_settings().has_kis
    monkeypatch.setenv("TARAGA_ALLOWED_HOSTS", "*")
    with pytest.raises(ValueError, match="TARAGA_ALLOWED_HOSTS"):
        load_settings()


def test_parallel_guesses_cannot_slip_past_the_limit(app):
    from concurrent.futures import ThreadPoolExecutor

    def guess(_):
        return TestClient(app, headers=HEADERS).post("/api/login", json={"username": "boss", "password": "wrong"}).status_code

    with ThreadPoolExecutor(12) as pool:
        codes = list(pool.map(guess, range(12)))
    assert codes.count(401) == 5
    assert codes.count(429) == 7


def test_opening_many_new_stocks_is_limited(admin, monkeypatch):
    monkeypatch.setattr("terminal.app.FETCHES_PER_MINUTE", 1)
    assert admin.get("/api/stock/000010").status_code == 200
    assert admin.get("/api/stock/000020").status_code == 429
    assert admin.get("/api/stock/000010").status_code == 200
