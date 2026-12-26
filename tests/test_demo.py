import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from ecourse.auth.service import begin_school_auth, create_session, initialize_internal_owner
from ecourse.config import Settings
from ecourse.db import models as m, Database
from ecourse.vault import initialize_key
from ecourse.web.app import create_app
from ecourse.web.demo import admin_app
from ecourse.web.admin_passkeys import Passkeys

SITE = "https://demo.example.org"
ADMIN = "https://private.example.org:9443"
IDENTITY = {"Tailscale-User-Login": "operator@example.org"}


@pytest.fixture
def site(tmp_path):
    settings = Settings(tmp_path / "data", tmp_path / "keys", base_url=SITE,
                        environment="production", allowed_hosts=("demo.example.org",), demo=True)
    initialize_key(settings.secret_dir, settings.data_dir)
    Database(settings).initialize()
    initialize_internal_owner(settings)
    return create_app(settings)


def test_first_signins_are_isolated_and_admin_is_private(site, tmp_path):
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda name: begin_school_auth(site.state.settings, name, "test-only"), ["Alice", "Bob"]))
    db = site.state.db
    with db.session() as s:
        ids = s.scalars(select(m.CredentialSecret.owner_id)).all()
        assert len(set(ids)) == 2
        for i, uid in enumerate(ids):
            s.add(m.CourseGroup(owner_id=uid, display_name=f"Demo lesson {i}"))
    users = []
    for i, uid in enumerate(ids):
        client = TestClient(site, base_url=SITE)
        client.cookies.set("ecourse_session", create_session(db, uid)[0])
        users.append(client)
        page = client.get("/courses")
        assert f"Demo lesson {i}" in page.text and f"Demo lesson {1-i}" not in page.text
        assert client.get("/admin", headers=IDENTITY).status_code == 404
    keys = Passkeys(tmp_path / "admin.sqlite")
    admin = TestClient(admin_app(site, ADMIN, keys), base_url=ADMIN)
    assert admin.get("/admin", headers=IDENTITY).url.path == "/admin/login"
    admin.cookies.set("__Secure-ecourse_admin", keys.start_session("operator"))

    html = admin.get("/admin").text
    assert ids[0][:8] in html and "test-only" not in html
    token = re.search(r'name="token" value="([^"]+)"', html)[1]
    url = "/admin/users/" + ids[0]
    assert admin.post(url + "/logout", data={"token": token}).status_code == 403
    admin.headers["Origin"] = ADMIN
    assert admin.post(url + "/logout", data={"token": token}).status_code == 200
    assert users[0].get("/api/v1/auth/me").status_code == 401
    assert admin.post(url + "/delete", data={"token": token}).status_code == 400
    assert admin.post(url + "/delete", data={"token": token, "confirm": ids[0][:8]}).status_code == 200
    with db.session() as s:
        assert not s.get(m.Owner, ids[0])
        assert s.scalars(select(m.CourseGroup.owner_id)).all() == [ids[1]]
    assert users[1].get("/api/v1/auth/me").status_code == 200


def test_demo_login_limits_and_manual_sync(site, monkeypatch):
    monkeypatch.setattr("ecourse.web.app.authenticate_school_credential", lambda *args: None)
    def reject(*args, **kwargs):
        raise ValueError
    monkeypatch.setattr("ecourse.web.app.begin_school_auth", reject)
    client = TestClient(site, base_url=SITE, headers={"Origin": SITE, "X-CSRF-Token": "abc"})
    data = {"login_name": "example", "password": "test-only", "csrf_token": "abc"}
    for _ in range(8):
        assert client.post("/api/v1/auth/login", json=data).status_code == 401
    assert client.post("/api/v1/auth/login", json=data).status_code == 429
    assert client.post("/api/v1/auth/login", json=dict(data,login_name="other")).status_code == 401
    assert client.post("/api/v1/setup").status_code == 403
    assert client.post("/api/v1/credentials").status_code == 403
    with site.state.db.session() as s:
        owner = m.Owner(login_name="demo-test")
        s.add(owner)
        s.flush()
    raw, session = create_session(site.state.db, owner.id)
    client.cookies.set("ecourse_session", raw)
    client.headers["X-CSRF-Token"] = session.csrf_token
    monkeypatch.setattr(site.state.service, "enqueue_sync", lambda uid: [])
    for _ in range(3):
        assert client.post("/api/v1/sync").status_code == 202
    assert client.post("/api/v1/sync").status_code == 429


def test_real_passkey_registration_and_login(site, tmp_path):
    from playwright.sync_api import sync_playwright
    keys = Passkeys(tmp_path / "passkeys.sqlite")
    code = keys.invite("operator")
    with TestClient(admin_app(site, ADMIN, keys), base_url=ADMIN) as client, sync_playwright() as driver:
        def handle(route):
            req = route.request
            response = client.request(req.method, req.url, headers=req.headers, content=req.post_data_buffer,
                                      follow_redirects=True)
            route.fulfill(status=response.status_code, body=response.content,
                          headers={k: v for k, v in response.headers.items() if k in ("content-type", "location", "content-security-policy")})

        browser = driver.chromium.launch()
        page = browser.new_page()
        page.route("**/*", handle)
        page.set_default_timeout(5000)
        cdp = page.context.new_cdp_session(page)
        cdp.send("WebAuthn.enable")
        cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
            "protocol": "ctap2", "transport": "internal", "hasResidentKey": True,
            "hasUserVerification": True, "isUserVerified": True, "automaticPresenceSimulation": True}})
        page.goto(ADMIN + "/admin/login#invite=" + code)
        page.get_by_text("建立 Passkey", exact=True).click()
        page.wait_for_url(ADMIN + "/admin")
        assert keys.accounts() == ["operator"]
        assert client.post("/admin/options", headers={"Origin": ADMIN}, json={"invite": code}).status_code == 403
        page.get_by_text("登出 operator").click()
        page.wait_for_selector("#intro")
        assert client.get("/admin", follow_redirects=False).status_code == 303
        page.goto(ADMIN + "/admin/login")
        page.get_by_text("使用 Passkey 登入").click()
        page.wait_for_url(ADMIN + "/admin")
        assert page.get_by_text("登出 operator").is_visible()
        browser.close()


def test_demo_ip_and_site_budgets_keep_health_available(site, monkeypatch):
    from ecourse.web.app import SlidingLimiter
    # Use small windows to exercise the real middleware without a load test.
    original = SlidingLimiter.allow
    def small(self, key):
        if self.seconds == 60:
            self.limit = 3 if key == "all" else 2
        return original(self, key)
    monkeypatch.setattr(SlidingLimiter, "allow", small)
    client = TestClient(site, base_url=SITE)
    def get(ip):
        return client.get("/login", headers={"X-Demo-IP": ip})
    assert get("192.0.2.1").status_code == 200
    assert get("192.0.2.1").status_code == 200
    assert get("192.0.2.1").status_code == 429
    assert get("192.0.2.2").status_code == 200
    limited = get("192.0.2.3")
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "60"
    assert client.get("/health/live").status_code == 200
