import dataclasses

import pytest
from conftest import PASSWORD, FakeProvider
from fastapi.testclient import TestClient

from terminal import auth as auth_module
from terminal.app import COOKIE, create_app
from terminal.auth import AuthError, AuthService, hash_password, verify_password
from terminal.config import load_settings
from terminal.providers import ProviderError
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


FUND = {"as_of": "20260930", "income": 1e11, "revenue": 1e12, "equity": 1e12, "total_equity": 1e12, "liabilities": 4e11,
        "current_assets": 3e11, "current_liabilities": 2e11, "years": []}


@pytest.fixture
def statements(monkeypatch):
    calls = []

    async def fetch(stock):
        calls.append(stock.code)
        if stock.code == "000030":
            raise ProviderError("야후 오류")
        return FUND

    async def monthly(stock):
        calls.append("monthly")
        return [f"2026{m:02d}" for m in range(1, 13)], {stock.name: [100.0] * 12, "코스피": [100.0] * 11 + [200.0]}

    monkeypatch.setattr("terminal.store.fetch_fundamentals", fetch)
    monkeypatch.setattr("terminal.store.fetch_monthly", monthly)
    return calls


def test_valuation_is_fetched_once_and_survives_failures(admin, statements):
    first = admin.get("/api/stock/000010/value").json()
    assert first["value"]["debt"] == 0.4 and first["error"] is None
    admin.get("/api/stock/000010/value")
    assert statements == ["000010"]
    failed = admin.get("/api/stock/000030/value").json()
    assert failed["value"] is None and failed["error"] == "야후 오류"
    assert admin.get("/api/stock/000030/value").json()["error"] == "야후 오류"
    assert statements.count("000030") == 1  # 실패도 잠시 기억해 자동 갱신이 반복 호출하지 않는다
    table = admin.get("/api/value").json()
    assert [r["code"] for r in table["rows"]] == []  # 시세를 아직 받지 않아 PER을 알 수 없다
    assert table["waiting"] == 2


def test_compare_lines_up_days_and_limits_the_count(admin, statements):
    body = admin.get("/api/compare?codes=000010,000020,000010").json()
    assert [r["code"] for r in body["rows"]] == ["000010", "000020"]
    assert all(len(r["closes"]) == len(body["days"]) > 0 for r in body["rows"])
    assert body["rows"][0]["value"]["per"] > 0
    assert [r["code"] for r in admin.get("/api/compare?codes=000010,999999").json()["rows"]] == ["000010"]
    assert admin.get("/api/compare?codes=").json() == {"days": [], "rows": []}


def test_monthly_simulation_is_cached_for_the_day(admin, statements):
    result = admin.get("/api/stock/000010/dca?years=1").json()["result"]
    assert result["lines"]["가나전자"][-1] == pytest.approx(1) and result["lines"]["코스피"][-1] > 1.5
    admin.get("/api/stock/000010/dca?years=3")
    assert statements == ["monthly"]
    assert admin.get("/api/stock/000010/dca?years=99").status_code == 422


@pytest.fixture
def diagnosed(settings, db, stocks, clock, monkeypatch):
    import json

    from terminal import ai
    from terminal.statements import flags, with_ratios

    store = Store(settings, db, FakeProvider(), clock)
    store.stocks = stocks
    AuthService(db).create_admin("boss", PASSWORD)
    calls = {"stmt": 0, "ai": 0}
    row = {k: 10.0 for k in ("revenue", "operating", "income", "interest", "ocf", "capex", "fcf", "dividends", "assets", "liabilities", "equity",
                             "current_assets", "current_liabilities", "cash", "debt", "inventory", "receivables")}
    periods = [with_ratios({**row, "label": "2025년", "end": "20251231", "kind": "year"})]

    async def fetch(stock):
        calls["stmt"] += 1
        return {"periods": periods, "flags": flags(periods)}

    async def think(provider, prompt, client=None):
        calls["ai"] += 1
        assert "가나전자" in prompt
        return ai.parse_answer(json.dumps({"grade": "보통", "headline": "무난합니다."}, ensure_ascii=False))

    monkeypatch.setattr("terminal.diagnosis.fetch_statements", fetch)
    monkeypatch.setattr("terminal.diagnosis.ai.analyze", think)
    c = TestClient(create_app(settings, store, background=False), headers=HEADERS)
    assert c.post("/api/login", json={"username": "boss", "password": PASSWORD}).status_code == 200
    return c, store, calls


def test_ai_needs_a_key_and_says_how_to_add_it(diagnosed):
    c, _, calls = diagnosed
    view = c.get("/api/stock/000010/statements").json()
    assert view["result"]["periods"][0]["label"] == "2025년" and view["ai"] is None and view["ai_label"] is None
    failed = c.post("/api/stock/000010/ai")
    assert failed.status_code == 503 and "ANTHROPIC_API_KEY" in failed.json()["error"] and calls["ai"] == 0


def test_ai_analysis_is_saved_until_new_statements(diagnosed, monkeypatch):
    from terminal import ai

    c, store, calls = diagnosed
    store.diagnosis.ai = ai.Provider("anthropic", "Claude", "https://x.test", "m", "k")
    first = c.post("/api/stock/000010/ai").json()["ai"]
    assert first["result"]["headline"] == "무난합니다." and first["model"] == "Claude m"
    c.post("/api/stock/000010/ai")
    assert c.get("/api/stock/000010/statements").json()["ai"]["result"]["grade"] == "보통"
    assert calls == {"stmt": 1, "ai": 1}
    monkeypatch.setattr("terminal.app.AI_PER_DAY", 1)
    limited = c.post("/api/stock/000020/ai")
    assert limited.status_code == 429 and calls["ai"] == 1
    assert c.post("/api/stock/000010/ai").status_code == 200  # 저장된 분석은 한도와 상관없이 볼 수 있다
