import asyncio
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from email.utils import format_datetime

import httpx
import pytest

from ecourse import school_limit as limit
from ecourse.adapters.elearn_http import ElearnHttp
from ecourse.adapters.eeclass_http import EeclassHttp


def charge(path):
    return limit._step(path, clock=lambda: 1000.)


def test_four_processes_share_burst_and_recover(tmp_path):
    path = tmp_path / "budget"
    with ProcessPoolExecutor(4) as pool:
        results = list(pool.map(charge, [path] * 24))
    assert results.count(0) == 5
    assert max(results) == pytest.approx(.2)
    assert limit._step(path, clock=lambda: 1000.2) == 0
    # At t=0.2, total capacity is 20 + floor(16 * .2) minus 6 starts.
    for _ in range(17):
        assert limit._step(path, True, clock=lambda: 1000.2) == 0
    assert limit._step(path, True, clock=lambda: 1000.2) > 0


def test_pause_and_retry_after(tmp_path):
    path = tmp_path / "state"
    date = format_datetime(datetime.fromtimestamp(1120, timezone.utc), usegmt=True)
    limit._step(path, pause=date, clock=lambda: 1000)
    limit._step(path, pause="2", clock=lambda: 1001)
    with pytest.raises(httpx.PoolTimeout):
        limit._step(path, True, clock=lambda: 1119)
    assert limit._step(path, clock=lambda: 1120) == 0
    assert limit._retry_seconds("invalid", 0) == 60


def test_http_clients_share_cooldown_across_redirects(tmp_path, monkeypatch):
    monkeypatch.setenv("ECOURSE_SCHOOL_BUDGET", str(tmp_path / "state"))
    seen = []

    def handler(request):
        seen.append(request.url.path)
        if request.url.path == "/one":
            return httpx.Response(302, headers={"Location": "/two"})
        return httpx.Response(429, headers={"Retry-After": "20"})

    async def exercise():
        transport = httpx.MockTransport(handler)
        a = ElearnHttp({}, transport=transport)
        b = EeclassHttp({}, transport=transport)
        try:
            assert (await a._client.get("https://elearn.nthu.edu.tw/one")).status_code == 429
            with pytest.raises(httpx.PoolTimeout):
                await b._client.get("https://eeclass.nthu.edu.tw/three")
        finally:
            await a.aclose()
            await b.aclose()

    asyncio.run(exercise())
    assert seen == ["/one", "/two"]


def test_browser_budget_with_submission_and_preview_routes(tmp_path, monkeypatch):
    from playwright.async_api import async_playwright
    path = tmp_path / "state"
    monkeypatch.setenv("ECOURSE_SCHOOL_BUDGET", str(path))

    async def exercise():
        async with async_playwright() as pw:
            from pathlib import Path
            if not Path(pw.chromium.executable_path).exists():
                pytest.skip("Chromium unavailable")
            browser = await pw.chromium.launch()
            context = await browser.new_context(service_workers="block")
            await context.route("**/*", lambda route: route.fulfill(body="ok", content_type="text/plain"))
            await limit.protect_context(context)
            await context.route("**/*", lambda route: route.fallback())
            page = await context.new_page()
            await page.route("**/*", lambda route: route.fallback())
            assert (await page.goto("https://eeclass.nthu.edu.tw/material")).status == 200
            assert path.exists()
            limit._step(path, pause="10")
            from playwright.async_api import Error
            with pytest.raises(Error, match="BLOCKED_BY_CLIENT"):
                await page.goto("https://elearn.nthu.edu.tw/course")
            await browser.close()

    asyncio.run(exercise())
