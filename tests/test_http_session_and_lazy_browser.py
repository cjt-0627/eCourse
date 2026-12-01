import asyncio

import httpx

from ecourse.adapters.base import AdapterStatus
from ecourse.adapters.eeclass import EeclassAdapter
from ecourse.adapters.elearn import ElearnAdapter
from ecourse.worker import LazyBrowser


class _ForbiddenBrowser:
    async def new_context(self, **_kwargs):
        raise AssertionError("Chromium browser should not be used for httpx session verification")


def _storage_state(domain: str) -> dict:
    return {
        "cookies": [
            {"name": "SESSION", "value": "tok", "domain": domain, "path": "/"},
        ]
    }


def test_elearn_verify_session_uses_httpx_without_browser():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/my/index.php":
            html = (
                "<html><body data-userid='4242'>"
                "<div data-region='user-menu'><a href='/user/profile.php?id=4242'>Me</a></div>"
                "<a href='/login/logout.php'>Logout</a>"
                "</body></html>"
            )
            return httpx.Response(200, text=html, headers={"content-type": "text/html"})
        return httpx.Response(404)

    adapter = ElearnAdapter(_ForbiddenBrowser(), use_http=True, http_transport=httpx.MockTransport(handler))
    result = asyncio.run(adapter.verify_session(_storage_state("elearn.nthu.edu.tw")))
    assert result.status == AdapterStatus.CONNECTED
    assert result.remote_account_id == "4242"


def test_elearn_verify_session_detects_expired_via_httpx():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="<html><body class='notloggedin'><a href='/auth/oauth2/login.php'>Login</a></body></html>",
            headers={"content-type": "text/html"},
        )

    adapter = ElearnAdapter(_ForbiddenBrowser(), use_http=True, http_transport=httpx.MockTransport(handler))
    result = asyncio.run(adapter.verify_session(_storage_state("elearn.nthu.edu.tw")))
    assert result.status == AdapterStatus.SESSION_EXPIRED


def test_eeclass_verify_session_uses_httpx_without_browser():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/dashboard":
            html = (
                "<html><body>"
                "<a href='/logout'>Logout</a>"
                "<a href='/user/9988'>Profile</a>"
                "</body></html>"
            )
            return httpx.Response(200, text=html, headers={"content-type": "text/html"})
        return httpx.Response(404)

    adapter = EeclassAdapter(_ForbiddenBrowser(), use_http=True, http_transport=httpx.MockTransport(handler))
    result = asyncio.run(adapter.verify_session(_storage_state("eeclass.nthu.edu.tw")))
    assert result.status == AdapterStatus.CONNECTED
    assert result.remote_account_id == "9988"


def test_eeclass_verify_session_detects_expired_via_httpx():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/dashboard":
            return httpx.Response(
                302,
                headers={"location": "https://eeclass.nthu.edu.tw/service/oauthRedir"},
            )
        return httpx.Response(200, text="<html>SSO</html>", headers={"content-type": "text/html"})

    adapter = EeclassAdapter(_ForbiddenBrowser(), use_http=True, http_transport=httpx.MockTransport(handler))
    result = asyncio.run(adapter.verify_session(_storage_state("eeclass.nthu.edu.tw")))
    assert result.status == AdapterStatus.SESSION_EXPIRED


def test_lazy_browser_launches_on_demand_and_closes_when_idle():
    events: list[str] = []

    class _FakeContext:
        async def close(self):
            events.append("context_closed")

    class _FakeBrowser:
        async def new_context(self, **_kwargs):
            events.append("new_context")
            return _FakeContext()

        async def close(self):
            events.append("browser_closed")

    class _FakePlaywright:
        async def stop(self):
            events.append("playwright_stopped")

    async def launcher():
        events.append("launched")
        return _FakePlaywright(), _FakeBrowser()

    async def on_before_close():
        events.append("solver_closed")

    async def scenario():
        lazy = LazyBrowser(idle_timeout=0.05, launcher=launcher, on_before_close=on_before_close)
        assert not lazy.is_running
        assert events == []

        ctx = await lazy.new_context()
        assert lazy.is_running
        # Internal solver context must not prevent idle teardown.
        await lazy.new_internal_context()
        await ctx.close()
        await asyncio.sleep(0.12)
        assert not lazy.is_running
        assert events == [
            "launched",
            "new_context",
            "new_context",
            "context_closed",
            "solver_closed",
            "browser_closed",
            "playwright_stopped",
        ]

    asyncio.run(scenario())
