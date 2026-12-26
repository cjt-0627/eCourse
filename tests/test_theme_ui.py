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
             "/items/demo": "detail", "/status": "status", "/courses/demo/materials": "course_detail"}

    todos = [{"id": str(i), "title": f"Homework {i}", "submission_state": "unsubmitted"} for i in range(3)]
    downloads = []
    pdf_requests = []
    materials = [{"id": str(i), "title": f"Notes {i}", "external_url": f"https://eeclass.nthu.edu.tw/media/doc/{i}"} for i in range(5)]
    other = {"id": "other", "display_name": "Physics", "selection_required": False, "display_platform": "eeclass", "sources": []}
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
        if path.endswith("/preview"):
            if path.endswith("/1/preview"):
                pdf_requests.append(path)
                return route.fulfill(content_type="application/pdf", body=pdf)
            import base64
            return route.fulfill(content_type="image/gif", body=base64.b64decode("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="))
        if path.endswith("/materials/download"):
            downloads.append(route.request.post_data_json)
            return route.fulfill(json={"data": {"status": "succeeded", "download_url": "data:application/zip;base64,UEsFBgAAAAAAAAAAAAAAAAAAAAAAAA==", "filename": "demo.zip", "downloaded_count": 4}})
        if path not in paths:
            return route.fulfill(json={"data": {}})
        name = paths[path]
        detail = {"title": "Homework", "course_name": "Calculus", "platform": "elearn", "can_submit": True, "external_url": "https://elearn.nthu.edu.tw/mod/assign/view.php?id=42"} if name == "detail" else {}
        html = templates.get_template(name + ".html").render(
            user={"id": 1, "login_name": "Student"}, data={**detail, "id": "demo", "items": todos if path == "/todos" else [], "courses": [course, other], "materials": materials, "waiting": [course]}, locale="zh-Hant",
            partial=route.request.headers.get('x-ecourse-view') == 'main', title=name, active=name, first_run={"tutorial_completed": True, "done": True},
            course_name=lambda title, *args: title, t=lambda label: label,
        )
        route.fulfill(content_type="text/html", body=html)

    with sync_playwright() as driver:
        if not Path(driver.chromium.executable_path).exists():
            pytest.skip("Install Playwright Chromium for browser tests")
        browser = driver.chromium.launch(channel='chromium')
        page = browser.new_page(accept_downloads=True, color_scheme="dark")
        page.set_content('<p style="break-after:page">one</p><p>two</p>')
        pdf = page.pdf()

        page.set_default_timeout(4000)
        page.route("**/*", serve)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://localhost/")
        assert page.locator('html[data-primary="cyan"][data-mode="light"][data-theme="light"]').count()
        page.locator('#navigation [aria-haspopup="dialog"]').click()
        brand = page.locator('#navigation[data-v-app] .brand')
        assert brand.inner_text() == "Course"
        assert brand.locator("svg.mark path").get_attribute("d") in (WEB / "static/logo.svg").read_text()
        drawer = page.locator("dialog.theme-drawer")
        drawer.locator('[data-swatch="red"]').click()
        zero = drawer.locator('[data-option="radius-none"]')
        for mode, expected in [("light", "rgb(255, 255, 255)"), ("dark", "rgb(0, 0, 0)")]:
            drawer.locator(f'[data-option="mode-{mode}"]').click()
            page.mouse.move(0, 0)
            page.wait_for_function("""expected => {
                const button = document.querySelector('.theme-drawer [data-option=radius-none]')
                return getComputedStyle(button).color === expected
            }""", arg=expected)
            assert zero.get_attribute("aria-pressed") == "false"
            close = drawer.locator(".theme-close")
            page.wait_for_function("""expected => {
                const icon = document.querySelector('.theme-close [data-slot="leadingIcon"]')
                return icon && getComputedStyle(icon).color === expected
            }""", arg=expected)
            if mode == "dark":
                for selector in ("[data-reset-theme]", "legend", ".sample span", "[data-option=mode-dark]", "[data-swatch=slate]"):
                    assert drawer.locator(selector).first.evaluate("el => getComputedStyle(el).color") == "rgb(255, 255, 255)", selector
            close.hover()
            page.wait_for_function("""expected => {
                const icon = document.querySelector('.theme-close [data-slot="leadingIcon"]')
                return getComputedStyle(icon).color !== expected
            }""", arg=expected)
            zero.hover()
            page.wait_for_function("""expected => {
                const button = document.querySelector('.theme-drawer [data-option=radius-none]')
                return getComputedStyle(button).color !== expected
            }""", arg=expected)
        drawer.locator('[data-swatch="violet"]').click()
        for mode in ["dark", "light"]:
            drawer.locator(f'[data-option="mode-{mode}"]').click()
            page.mouse.move(0, 0)
            page.wait_for_timeout(250)
            pairs = drawer.evaluate("""async drawer => {
                const pairs = []
                const active = document.querySelector('#navigation .destination[aria-current=page]')
                for (const chip of drawer.querySelectorAll('.swatches:not(.backgrounds) button')) {
                    const preview = getComputedStyle(chip).backgroundColor
                    chip.click()
                    await new Promise(requestAnimationFrame)
                    await Promise.all(active.getAnimations().map(animation => animation.finished))
                    const activeStyle = getComputedStyle(active)
                    const marker = document.documentElement.classList.contains('dark')
                        ? activeStyle.boxShadow : activeStyle.color
                    pairs.push([chip.dataset.swatch, preview, marker, activeStyle.color])
                }
                return pairs
            }""")
            assert len(pairs) == 17
            for name, preview, marker, label in pairs:
                assert preview in marker, (mode, name, preview, marker)
                if mode == "dark":
                    assert label == "rgb(255, 255, 255)"
            drawer.locator('[data-swatch="violet"]').click()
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
                for query in ("", "Homework 2"):
                    page.locator("#todo-search").fill(query)
                    assert page.locator("#todo-list .first-visible").evaluate("""row => {
                        const top = row.closest('#todo-list').getBoundingClientRect().top
                        return row.getBoundingClientRect().top - top <= 2
                    }""")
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
                page.wait_for_selector('[data-overview] [data-course-id="demo"][aria-busy=false]')
                assert pending_lane.is_hidden()
                edit = page.locator('[data-edit-platforms]')
                assert edit.is_visible()
                assert page.locator('.course-platform-lane > header:visible, .source-choices:visible').count() == 0
                assert page.locator('[data-course-id="demo"] a').is_visible()
                overview = page.locator('[data-course-grid][data-overview]')
                assert overview.count() == 1
                card = overview.locator(".course-tile").first.bounding_box()
                assert card["width"] >= 320 and card["height"] >= 130
                overview.locator('[data-course-id="demo"] .course-grip').drag_to(overview.locator('[data-course-id="other"]'))
                assert overview.locator('[data-course-id]').first.get_attribute('data-course-id') == "demo"
                edit.click()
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
                edit.click()
                assert overview.count() == 1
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
        page.locator('[data-material-action="preview"]').first.click()
        page.wait_for_selector('#material-preview[open] img')
        page.keyboard.press("ArrowRight")
        assert page.locator('#preview-title').inner_text() == "Notes 1"
        embedded = page.frame_locator('.preview-stage iframe[src$="pdf-viewer.html"]')
        rendered = embedded.locator('embedpdf-container img[src^="blob:"]').first
        rendered.wait_for(timeout=20000)
        assert "一般 PDF" in page.locator("[data-preview-alternate]").inner_text()
        assert rendered.evaluate("el => el.decode().then(() => el.naturalWidth > 0)")
        assert len(pdf_requests) == 1
        page.locator("[data-preview-close]").click()
        page.locator('[data-material-action="preview"]').nth(1).click()
        rendered.wait_for(timeout=20000)
        assert len(pdf_requests) == 1
        page.locator("[data-preview-close]").click()
        page.locator('[data-material-action="preview"]').first.click()
        page.wait_for_selector('#material-preview[open] img')
        page.locator("[data-preview-next]").click()
        rendered.wait_for(timeout=20000)
        assert len(pdf_requests) == 1
        page.locator("[data-preview-alternate]").click()
        frame = page.locator('.preview-stage iframe[src^="blob:"]')
        frame.wait_for()
        assert "EmbedPDF" in page.locator("[data-preview-alternate]").inner_text()
        first_url = frame.get_attribute("src")
        assert first_url.startswith("blob:http://localhost/")
        page.locator("[data-preview-close]").click()
        page.locator('[data-material-action="preview"]').nth(1).click()
        assert frame.get_attribute("src") == first_url
        page.locator("[data-preview-alternate]").click()
        rendered.wait_for(timeout=20000)
        assert len(pdf_requests) == 1
        page.locator("[data-preview-close]").click()
        page.locator('[data-material-action="enter-select"]').click()
        rows = page.locator('.resource-row')
        assert rows.nth(0).locator(".resource-open-btn").is_hidden()
        rows.nth(0).click()
        rows.nth(2).locator('input').click()
        rows.nth(4).click(modifiers=["Shift"])
        assert page.locator('.material-checkbox:checked').count() == 4
        assert rows.nth(3).bounding_box()["y"] > rows.nth(2).evaluate("el => el.getBoundingClientRect().bottom")
        with page.expect_download() as saved:
            page.locator('[data-material-action="download-selected"]').click()
        assert saved.value.failure() is None
        assert downloads == [{"material_ids": ["0", "2", "3", "4"]}]
        page.set_viewport_size({"width": 390, "height": 820})
        assert brand.locator("svg.mark").is_visible()
        page.locator('#navigation .destination[href="/"]').click()
        page.wait_for_url("http://localhost/")
        page.locator('#navigation [aria-haspopup="dialog"]').click()
        assert drawer.evaluate("el => el.scrollWidth <= el.clientWidth")
        drawer.locator('[data-reset-theme]').click()
        assert page.locator('html[data-primary="cyan"][data-mode="light"][data-theme="light"][data-neutral="slate"][data-font="system"]').count()
        page.goto("http://localhost/items/demo")
        school_url = "https://elearn.nthu.edu.tw/mod/assign/view.php?id=42"
        page.context.route(school_url, lambda route: route.fulfill(content_type="text/html", body="School login"))
        with page.context.expect_page() as school:
            page.locator('main a[target="_blank"]').click()
        school.value.wait_for_url(school_url)
        assert school.value.evaluate("window.opener === null && document.referrer === ''")
        school.value.close()
        assert page.url == "http://localhost/items/demo"
        button = page.locator("#assignment-upload button[type=submit]")
        assert button.is_disabled()
        answer = page.locator("#assignment-text")
        answer.fill("   ")
        assert button.is_disabled()
        answer.fill("我的答案")
        assert button.is_enabled()
        page.locator("#assignment-file").set_input_files({"name": "hw.pdf", "mimeType": "application/pdf", "buffer": b"sample"})
        assert button.is_enabled()
        prompts = []
        page.once("dialog", lambda dialog: (prompts.append(dialog.message), dialog.dismiss()))
        button.click()
        assert "我的答案" in prompts[0] and "hw.pdf" in prompts[0] and "Homework" in prompts[0]
        page.add_init_script("Object.defineProperty(navigator,'pdfViewerEnabled',{value:false})")
        page.goto("http://localhost/courses/demo/materials")
        page.locator('[data-material-action="preview"]').nth(1).click()
        rendered.wait_for(timeout=20000)
        page.locator("[data-preview-alternate]").click()
        viewer = page.locator(".pdf-viewer")
        viewer.locator('canvas[aria-label="1 / 2"]').wait_for()
        assert viewer.evaluate("el => el.scrollHeight > el.clientHeight")
        viewer.evaluate("el => el.scrollTop = el.scrollHeight")
        viewer.locator('canvas[aria-label="2 / 2"]').wait_for()
        assert viewer.evaluate("el => el.scrollTop > 0")
        assert frame.count() == 0
        assert len(pdf_requests) == 2
        assert not errors
        browser.close()


@pytest.mark.skipif(not (WEB / "static/ui/app.js").exists(), reason="Build frontend before browser tests")
def test_demo_brand_and_login_copy():
    templates = Environment(loader=FileSystemLoader(WEB / "templates"), autoescape=True)
    templates.filters.update(taipei=str, exp_progress=lambda percent, done: 0)
    login = templates.get_template("login.html")
    assert "demo-brand.css" not in login.render(initialized=True, demo=False)
    pages = {
        "/login": login.render(initialized=True, demo=True),
        "/": templates.get_template("dashboard.html").render(
            demo=True, user={"login_name": "Student"}, data={}, locale="zh-Hant", active="dashboard",
            first_run={"tutorial_completed": True, "done": True}, t=lambda label: label,
        ),
    }

    def serve(route):
        path = urlsplit(route.request.url).path
        if path.startswith("/static/"):
            return route.fulfill(path=WEB / path[1:])
        return route.fulfill(content_type="text/html", body=pages[path])

    with sync_playwright() as driver:
        if not Path(driver.chromium.executable_path).exists():
            pytest.skip("Install Playwright Chromium for browser tests")
        browser = driver.chromium.launch()
        page = browser.new_page()
        page.route("**/*", serve)
        for path in pages:
            page.goto("http://localhost" + path)
            page.wait_for_selector("html.workspace-ready")
            if path == "/login":
                assert "Demo" not in page.locator("body").inner_text()
                assert page.locator(".login-privacy p").is_hidden()
                page.locator(".login-privacy summary").click()
                assert page.locator(".login-privacy p").is_visible()
            for dark in (False, True):
                page.evaluate("dark => document.documentElement.classList.toggle('dark', dark)", dark)
                assert page.locator(".brand b").evaluate("el => getComputedStyle(el).color") == "rgb(0, 0, 0)"
                # Render the actual vector and check for ink touching any edge.
                margin = page.locator(".brand img.mark").evaluate("""async img => {
                    await img.decode()
                    const ctx = document.createElement('canvas').getContext('2d')
                    ctx.canvas.width = ctx.canvas.height = 160
                    ctx.drawImage(img, 0, 0, 160, 160)
                    const {data} = ctx.getImageData(0, 0, 160, 160)
                    let edge = 80
                    for (let i = 0; i < data.length; i += 4) {
                        if (!data[i+3] || data[i] || data[i+1] || data[i+2]) continue
                        const x = i / 4 % 160, y = Math.floor(i / 640)
                        edge = Math.min(edge, x, y, 159 - x, 159 - y)
                    }
                    return edge
                }""")
                assert 8 <= margin <= 12
        browser.close()


def test_eeclass_attachment_list():
    templates = Environment(loader=FileSystemLoader(WEB / "templates"), autoescape=True)
    templates.filters.update(taipei=str, exp_progress=lambda percent, done: 0)
    html = templates.get_template("detail.html").render(
        user={"id": 1, "login_name": "Student"}, partial=True, t=lambda label: label,
        data={"id": "demo", "platform": "eeclass", "title": "HW", "can_submit": True},
    )
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        page = browser.new_page(offline=True)
        page.set_content(html)
        page.add_script_tag(path=WEB / "static/submission.js")
        page.evaluate("""() => {
            window.confirm = () => true
            window.fetch = async (url, options) => {
                window.sent = options.body.getAll("file").map(file => file.name)
                return {ok:false, status:409, json:async () => ({retryable:true})}
            }
        }""")
        picker = page.locator("#assignment-file")
        submit = page.locator("#assignment-upload button[type=submit]")
        files = [{"name": name, "mimeType": "text/plain", "buffer": b"test"} for name in ("a.txt", "b.txt")]
        picker.set_input_files(files)
        picker.set_input_files(files[0])
        assert submit.is_disabled()
        page.locator("#assignment-files button").first.click()
        assert submit.is_enabled()
        submit.click()
        assert page.evaluate("window.sent") == ["b.txt", "a.txt"]
        browser.close()


def test_elearn_attachment_requirements():
    templates = Environment(loader=FileSystemLoader(WEB / "templates"), autoescape=True)
    templates.filters.update(taipei=str, exp_progress=lambda percent, done: 0)
    html = templates.get_template("detail.html").render(
        user={"id": 1, "login_name": "Student"}, partial=True, t=lambda label: label,
        data={"id": "demo", "platform": "elearn", "title": "HW", "can_submit": True},
    )
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        page = browser.new_page(offline=True)
        page.set_content(html)
        page.add_script_tag(path=WEB / "static/submission.js")
        page.evaluate("""() => {
            window.fetch = async url => ({ok:true, json:async () => ({data:{
                files:true, text:false, maxfiles:2, maxbytes:20971520, extensions:[".pdf"]
            }})})
        }""")
        page.locator("#assignment-rules").click()
        assert page.locator("#assignment-text").is_hidden()
        assert "20 MB" in page.locator("#assignment-requirements").inner_text()
        picker = page.locator("#assignment-file")
        submit = page.locator("#assignment-upload button[type=submit]")
        files = [{"name": name, "mimeType": "application/pdf", "buffer": b"test"}
                 for name in ("a.pdf", "b.pdf", "c.pdf")]
        picker.set_input_files(files)
        assert submit.is_disabled()
        page.locator("#assignment-files button").first.click()
        assert submit.is_enabled()
        browser.close()


def test_submission_errors_show_cause_in_english():
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        page = browser.new_page(offline=True)
        page.set_content("""<body data-locale="en"><form id="assignment-upload" data-item="test">
            <input type="file"><textarea>Answer</textarea><span id="answer-length"></span>
            <button type="submit">Send</button><small></small></form></body>""")
        page.add_script_tag(path=WEB / "static/submission.js")
        page.evaluate("""() => {
            window.confirm = () => true
            window.fetch = async () => new Response(JSON.stringify({
                message: "請重新連接校方平台並更新課程。", retryable:true
            }), {status:409, headers:{"X-Submission-Ref":"abc123"}})
        }""")
        page.locator("button").click()
        page.wait_for_function("document.querySelector('small').textContent.includes('abc123')", timeout=3000)
        assert "請重新連接" in page.locator("small").inner_text()
        assert page.locator("button").is_enabled()
        page.evaluate("window.fetch = async () => new Response('gateway timeout', {status:504})")
        page.locator("button").click()
        page.wait_for_function("document.querySelector('small').textContent.includes('504')", timeout=3000)
        assert page.locator("button").is_disabled()
        browser.close()
