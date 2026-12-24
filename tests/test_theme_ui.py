"""Exercise the production Vue bundle using synthetic courses and no network."""
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from jinja2 import Environment, FileSystemLoader
from playwright.sync_api import sync_playwright

WEB = Path(__file__).parents[1] / "src/ecourse/web"


@pytest.mark.skipif(not (WEB / "static/ui/app.js").exists(), reason="Build frontend before browser tests")
def test_theme_persistence_and_same_tab_navigation():
    templates = Environment(loader=FileSystemLoader(WEB / "templates"), autoescape=True)
    templates.filters.update(taipei=str, exp_progress=lambda percent, done: 0)
    paths = {"/": "dashboard", "/todos": "todos", "/courses": "courses", "/grades": "grades",
             "/settings/connections": "connections", "/settings/appearance": "appearance",
             "/status": "status", "/courses/demo/materials": "course_detail"}

    writes = []
    pending = []
    course = {"id": "demo", "display_name": "Calculus", "selection_required": True, "rows": [],
              "sources": [{"platform": "elearn", "id": "source", "selection_state": "pending", "preference_version": 1}]}

    def serve(route):
        path = urlsplit(route.request.url).path
        if path.startswith("/static/"):
            return route.fulfill(path=WEB / path[1:])
        if path == "/api/v1/courses/demo/selection":
            writes.append(route.request.post_data_json)
            pending.append(route)
            return
        if path not in paths:
            return route.fulfill(json={"data": {}})
        name = paths[path]
        html = templates.get_template(name + ".html").render(
            user={"id": 1, "login_name": "Student"}, data={"id": "demo", "courses": [course], "waiting": [course]}, locale="zh-Hant",
            partial=route.request.headers.get('x-ecourse-view') == 'main', title=name, active=name, first_run={"tutorial_completed": True, "done": True},
            course_name=lambda title, *args: title, t=lambda label: label,
        )
        route.fulfill(content_type="text/html", body=html)

    with sync_playwright() as driver:
        if not Path(driver.chromium.executable_path).exists():
            pytest.skip("Install Playwright Chromium for browser tests")
        browser = driver.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(4000)
        page.route("**/*", serve)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://localhost/")
        page.locator('#navigation [aria-haspopup="dialog"]').click()
        drawer = page.locator("dialog.theme-drawer")
        drawer.locator('[data-swatch="violet"]').click()
        for mode in ["dark", "light"]:
            drawer.locator(f'[data-option="mode-{mode}"]').click()
            backgrounds = {}
            for name in ["slate", "stone", "zinc", "neutral", "olive", "taupe", "mist", "mauve", "gray"]:
                drawer.locator(f'[data-swatch="{name}"]').click()
                canvas, preview, chip, sidebar, card = page.evaluate("""() => {
                    const ctx = document.createElement('canvas').getContext('2d')
                    return ['body', '.theme-drawer .sample', '.theme-drawer [aria-pressed=true] .tone',
                            '#navigation', 'main .panel'].map(selector => {
                        ctx.clearRect(0, 0, 1, 1)
                        ctx.fillStyle = getComputedStyle(document.querySelector(selector)).backgroundColor
                        ctx.fillRect(0, 0, 1, 1)
                        return Array.from(ctx.getImageData(0, 0, 1, 1).data)
                    })
                }""")
                assert canvas == preview == chip
                backgrounds[name] = (tuple(canvas), tuple(sidebar), tuple(card))
            assert len({colors[0] for colors in backgrounds.values()}) == len(backgrounds)
            cool, warm = backgrounds["slate"], backgrounds["stone"]
            assert all(a != b for a, b in zip(cool, warm))
            assert max(abs(a - b) for a, b in zip(cool[0], warm[0])) >= 18
        drawer.locator('[data-swatch="stone"]').click()
        drawer.locator("select").select_option("noto-serif-tc")
        assert page.evaluate("""async () => (await document.fonts.load('16px "Noto Serif TC"', '課程')).length > 0""")
        drawer.locator("select").select_option("lora")
        drawer.locator('[data-option="radius-large"]').click()
        page.keyboard.press("Escape")
        page.evaluate("window.originalSidebar = document.querySelector('#navigation')")
        for path in ["/todos", "/courses", "/grades", "/", "/settings/connections", "/settings/appearance", "/status"]:
            page.locator(f'#navigation .destination[href="{path}"], .settings-tabs a[href="{path}"]').first.click()
            page.wait_for_url("http://localhost" + path)
            assert len(page.context.pages) == 1
            assert page.evaluate("window.originalSidebar === document.querySelector('#navigation')")
            if path == "/todos":
                page.locator("[data-dialog]").click()
                assert page.locator("#event-dialog").is_visible()
                page.keyboard.press("Escape")
            if path == "/courses":
                surfaces = set()
                for mode in ("dark", "light"):
                    page.evaluate("mode => ecourseTheme.save(JSON.parse(localStorage.getItem('ecourse.style')),mode)", mode)
                    colors = page.locator(".course-platform-lane").evaluate_all("""lanes => lanes.map(lane => [
                        getComputedStyle(lane).backgroundColor,
                        getComputedStyle(lane.querySelector('header h2'), '::before').backgroundColor
                    ])""")
                    assert len({surface for surface, _ in colors}) == 1
                    assert len({dot for _, dot in colors}) == 4
                    surfaces.add(colors[0][0])
                assert len(surfaces) == 2
                page.locator('[data-course-id="demo"] h2').drag_to(page.locator('[data-column="elearn"] .lane-empty'))
                pending_lane = page.locator('[data-column="pending"]')
                page.wait_for_selector('[data-column="elearn"] [data-course-id="demo"][aria-busy=true]')
                assert pending_lane.is_hidden()
                pending.pop().fulfill(status=409, json={"message": "Version changed"})
                pending_lane.locator(".assignment-error").wait_for()
                assert pending_lane.is_visible()
                page.locator('[data-course-id="demo"] h2').drag_to(page.locator('[data-column="elearn"] .lane-empty'))
                # Hold the response to verify that the drop stays put during the write.
                page.wait_for_selector('[data-column="elearn"] [data-course-id="demo"][aria-busy=true]')
                pending.pop().fulfill(json={"data": {"source_versions": {"source": 2}}})
                page.wait_for_selector('[data-column="elearn"] [data-course-id="demo"][aria-busy=false]')
                assert pending_lane.is_hidden()
                left, right, offline = [
                    page.locator(f'[data-column="{name}"]').bounding_box()
                    for name in ("eeclass", "elearn", "disabled")
                ]
                assert left["y"] == right["y"] and left["x"] == offline["x"]
                assert right["x"] + right["width"] == offline["x"] + offline["width"]
                assert writes == 2 * [{"source_id": "source", "selection_state": "selected", "expected_version": 1}]
                page.locator('[data-course-id="demo"] .course-grip').drag_to(page.locator('[data-column="disabled"] header'))
                page.wait_for_selector('[data-column="disabled"] [data-course-id="demo"][aria-busy=true]')
                assert writes[-1]["expected_version"] == 2
                pending.pop().fulfill(status=409, json={"message": "Version changed"})
                page.wait_for_selector('[data-column="elearn"] .assignment-error')
                assert page.locator('[data-choice="elearn"][aria-pressed=true]').count() == 1
                assert page.locator('[data-column="disabled"] [data-count]').inner_text() == "0"
            if path == "/grades":
                page.locator("[data-edit]").click()
                assert page.locator("dialog.grade-edits").is_visible()
                page.keyboard.press("Escape")
            if path == "/settings/appearance":
                assert page.locator("#theme-editor .customizer").is_visible()
            assert page.locator('html[data-primary="violet"][data-neutral="stone"][data-font="lora"]').count()
            assert page.evaluate("getComputedStyle(document.body).fontFamily.includes('Lora')")
        page.go_back()
        page.wait_for_selector("#theme-editor .customizer")
        page.go_forward()
        page.wait_for_selector('main[data-view="status"]')
        assert page.evaluate("window.originalSidebar === document.querySelector('#navigation')")
        page.goto("http://localhost/courses/demo/materials")
        assert page.locator('.course-tabs a[target="_blank"]').count() == 0
        page.set_viewport_size({"width": 390, "height": 820})
        page.locator('#navigation .destination[href="/"]').click()
        page.wait_for_url("http://localhost/")
        page.locator('#navigation [aria-haspopup="dialog"]').click()
        assert drawer.evaluate("el => el.scrollWidth <= el.clientWidth")
        drawer.locator('[data-reset-theme]').click()
        assert page.locator('html[data-primary="emerald"][data-neutral="slate"][data-font="system"]').count()
        assert not errors
        browser.close()
