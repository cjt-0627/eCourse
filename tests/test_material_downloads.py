from __future__ import annotations

import io
from pathlib import Path
import re
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from ecourse.auth.service import initialize_owner
from ecourse.config import Settings
from ecourse.db import Database
from ecourse.db.models import (
    CourseGroup,
    CourseMaterial,
    CourseSelection,
    CourseSource,
    PlatformConnection,
    SessionState,
)
from ecourse.downloads import (
    MaterialDownloadManager,
    deduplicate_filename,
    extract_eeclass_file_urls,
    extract_elearn_file_urls,
    parse_content_disposition_filename,
    resolve_filename,
    sanitize_filename,
)
from ecourse.services import Service
from ecourse.vault import Vault, initialize_key
from ecourse.web import create_app


ORIGIN = "http://localhost:8765"


class _FakeHttp:
    usable = True

    def __init__(self, responses: dict[str, tuple[bytes, str, str, str]]):
        self._responses = responses
        self.closed = False

    async def get_resource(self, url: str, *, max_bytes: int = 100 * 1024 * 1024):
        if url not in self._responses:
            raise ValueError(f"unexpected url: {url}")
        return self._responses[url]

    async def aclose(self) -> None:
        self.closed = True


def _login(client: TestClient, name: str = "owner", password: str = "a-long-local-password") -> dict[str, str]:
    page = client.get("/login")
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN, "X-CSRF-Token": token},
        json={"login_name": name, "password": password, "csrf_token": token},
    )
    assert response.status_code == 200
    csrf = client.get("/api/v1/auth/me").json()["data"]["csrf_token"]
    return {"Origin": ORIGIN, "X-CSRF-Token": csrf}


def _wait_job(client: TestClient, job_id: str) -> dict:
    for _ in range(50):
        data = client.get(f"/api/v1/downloads/{job_id}").json()["data"]
        if data["status"] in {"succeeded", "failed"}:
            return data
        time.sleep(0.05)
    raise AssertionError("download job did not finish in time")


def test_filename_sanitization_and_deduplication():
    assert sanitize_filename("../../etc/passwd") == "_etc_passwd"
    assert sanitize_filename("Week 1: Intro/Slides?.pdf") == "Week 1_ Intro_Slides_.pdf"
    assert parse_content_disposition_filename("attachment; filename*=UTF-8''%E8%AC%9B%E7%BE%A9.pdf") == "講義.pdf"
    assert parse_content_disposition_filename('attachment; filename="slides.pdf"') == "slides.pdf"
    assert resolve_filename("Week 1", "", "https://elearn.nthu.edu.tw/pluginfile.php/1/mod_resource/content/1/week1.pdf", "application/pdf") == "week1.pdf"
    assert resolve_filename("Week 1", "", "https://eeclass.nthu.edu.tw/media/download/99", "application/pdf") == "Week 1.pdf"

    used: set[str] = set()
    assert deduplicate_filename("notes.pdf", used) == "notes.pdf"
    assert deduplicate_filename("notes.pdf", used) == "notes (2).pdf"
    assert deduplicate_filename("NOTES.PDF", used) == "NOTES (3).PDF"


def test_extract_platform_file_urls_enforces_host_allowlist():
    elearn_html = """
    <html><body>
      <a href="https://elearn.nthu.edu.tw/pluginfile.php/123/mod_resource/content/1/ch1.pdf">Ch 1</a>
      <a href="https://evil.example/pluginfile.php/123/evil.pdf">Evil</a>
      <iframe src="/pluginfile.php/123/mod_resource/content/1/ch2.pdf"></iframe>
    </body></html>
    """
    assert extract_elearn_file_urls(elearn_html, "https://elearn.nthu.edu.tw/mod/resource/view.php?id=10") == [
        "https://elearn.nthu.edu.tw/pluginfile.php/123/mod_resource/content/1/ch1.pdf",
        "https://elearn.nthu.edu.tw/pluginfile.php/123/mod_resource/content/1/ch2.pdf",
    ]

    eeclass_html = """
    <html><body>
      <a href="/sys/read_attach.php?id=55" download>Download PDF</a>
      <a href="/document/export/14">下載原始檔</a>
      <a href="https://evil.example/file.pdf" download>Evil</a>
      <iframe src="/sys/pdfjs/viewer.html?file=%2Fsysdata%2Fdoc%2Flecture.pdf"></iframe>
    </body></html>
    """
    assert extract_eeclass_file_urls(eeclass_html, "https://eeclass.nthu.edu.tw/media/doc/55") == [
        "https://eeclass.nthu.edu.tw/sys/read_attach.php?id=55",
        "https://eeclass.nthu.edu.tw/document/export/14",
        "https://eeclass.nthu.edu.tw/sysdata/doc/lecture.pdf",
    ]


def test_course_materials_selection_ui_and_download_flow(tmp_path):
    data_dir, secret_dir, runtime_dir = tmp_path / "data", tmp_path / "secrets", tmp_path / "runtime"
    initialize_key(secret_dir, data_dir)
    settings = Settings(data_dir, secret_dir, runtime_dir=runtime_dir, base_url=ORIGIN)
    db = Database(settings)
    db.initialize()
    owner = initialize_owner(settings, "owner", "a-long-local-password")
    Service(settings).save_credentials(owner.id, "owner", "a-long-local-password")

    vault = Vault(secret_dir)
    with db.session() as session:
        conn_elearn = PlatformConnection(owner_id=owner.id, platform="elearn", auth_state="connected")
        conn_eeclass = PlatformConnection(owner_id=owner.id, platform="eeclass", auth_state="connected")
        session.add_all([conn_elearn, conn_eeclass])
        session.flush()
        session.add_all([
            SessionState(
                connection_id=conn_elearn.id,
                encrypted_state=vault.seal({"cookies": [{"name": "MoodleSession", "value": "x", "domain": "elearn.nthu.edu.tw"}]}, platform="elearn", account_id=owner.id, purpose="session"),
            ),
            SessionState(
                connection_id=conn_eeclass.id,
                encrypted_state=vault.seal({"cookies": [{"name": "PHPSESSID", "value": "y", "domain": "eeclass.nthu.edu.tw"}]}, platform="eeclass", account_id=owner.id, purpose="session"),
            ),
        ])
        group = CourseGroup(owner_id=owner.id, display_name="演算法", course_code="CS431100", term="11510")
        session.add(group)
        session.flush()
        src_elearn = CourseSource(owner_id=owner.id, connection_id=conn_elearn.id, remote_course_id="1001", title="演算法")
        src_eeclass = CourseSource(owner_id=owner.id, connection_id=conn_eeclass.id, remote_course_id="2002", title="演算法")
        session.add_all([src_elearn, src_eeclass])
        session.flush()
        session.add_all([
            CourseSelection(owner_id=owner.id, group_id=group.id, source_id=src_elearn.id, selection_state="selected"),
            CourseSelection(owner_id=owner.id, group_id=group.id, source_id=src_eeclass.id, selection_state="selected"),
        ])
        m_pdf = CourseMaterial(
            owner_id=owner.id,
            source_course_id=src_elearn.id,
            remote_id="res-1",
            title="Week 1 講義",
            kind="material",
            source_url="https://elearn.nthu.edu.tw/mod/resource/view.php?id=10",
        )
        m_eeclass = CourseMaterial(
            owner_id=owner.id,
            source_course_id=src_eeclass.id,
            remote_id="doc-2",
            title="Week 2 投影片",
            kind="material",
            source_url="https://eeclass.nthu.edu.tw/media/doc/55",
        )
        m_url = CourseMaterial(
            owner_id=owner.id,
            source_course_id=src_elearn.id,
            remote_id="url-3",
            title="參考網站",
            kind="material",
            source_url="https://elearn.nthu.edu.tw/mod/url/view.php?id=99",
        )
        session.add_all([m_pdf, m_eeclass, m_url])
        session.flush()
        group_id, id_pdf, id_eeclass, id_url = group.id, m_pdf.id, m_eeclass.id, m_url.id

    elearn_responses = {
        "https://elearn.nthu.edu.tw/mod/resource/view.php?id=10&redirect=1": (
            b"%PDF-1.4 week1",
            "application/pdf",
            'attachment; filename="week1.pdf"',
            "https://elearn.nthu.edu.tw/pluginfile.php/10/mod_resource/content/1/week1.pdf",
        ),
    }
    eeclass_responses = {
        "https://eeclass.nthu.edu.tw/media/doc/55": (
            b'<html><body><a href="/sys/read_attach.php?id=55" download>Download</a></body></html>',
            "text/html; charset=utf-8",
            "",
            "https://eeclass.nthu.edu.tw/media/doc/55",
        ),
        "https://eeclass.nthu.edu.tw/sys/read_attach.php?id=55": (
            b"%PDF-1.4 week2",
            "application/pdf",
            "attachment; filename*=UTF-8''%E6%8A%95%E5%BD%B1%E7%89%872.pdf",
            "https://eeclass.nthu.edu.tw/sys/read_attach.php?id=55",
        ),
    }

    app = create_app(settings)
    app.state.downloads = MaterialDownloadManager(
        db,
        secret_dir,
        runtime_dir / "downloads",
        elearn_http_factory=lambda _state: _FakeHttp(elearn_responses),
        eeclass_http_factory=lambda _state: _FakeHttp(eeclass_responses),
    )

    with TestClient(app, base_url=ORIGIN) as client:
        headers = _login(client)

        # 1. Verify course materials page renders selection button & hidden toolbar (no checkboxes visible initially)
        page = client.get(f"/courses/{group_id}/materials")
        assert page.status_code == 200
        assert 'data-material-action="enter-select"' in page.text
        assert 'data-material-toolbar hidden' in page.text
        assert f'data-material-id="{id_pdf}"' in page.text
        assert f'data-material-id="{id_url}"' not in page.text
        assert 'class="material-checkbox"' in page.text

        # 2. Single file selected -> returned directly without ZIP wrapper
        start_single = client.post(
            f"/api/v1/courses/{group_id}/materials/download",
            headers=headers,
            json={"material_ids": [id_pdf]},
        )
        assert start_single.status_code == 202
        single_job = _wait_job(client, start_single.json()["data"]["id"])
        assert single_job["status"] == "succeeded"
        assert single_job["downloaded_count"] == 1
        assert single_job["filename"] == "week1.pdf"

        single_file = client.get(single_job["download_url"])
        assert single_file.status_code == 200
        assert single_file.content == b"%PDF-1.4 week1"
        assert "week1.pdf" in single_file.headers["content-disposition"]

        # 3. Multiple materials (including one non-file URL) -> packaged into ZIP with explanation note
        start_multi = client.post(
            f"/api/v1/courses/{group_id}/materials/download",
            headers=headers,
            json={"material_ids": [id_pdf, id_eeclass, id_url]},
        )
        assert start_multi.status_code == 202
        multi_job = _wait_job(client, start_multi.json()["data"]["id"])
        assert multi_job["status"] == "succeeded"
        assert multi_job["downloaded_count"] == 2
        assert len(multi_job["skipped"]) == 1
        assert multi_job["skipped"][0]["id"] == id_url

        zip_resp = client.get(multi_job["download_url"])
        assert zip_resp.status_code == 200
        assert zip_resp.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as archive:
            names = set(archive.namelist())
            assert names == {"week1.pdf", "投影片2.pdf", "下載說明.txt"}
            assert archive.read("week1.pdf") == b"%PDF-1.4 week1"
            assert archive.read("投影片2.pdf") == b"%PDF-1.4 week2"
            assert "參考網站" in archive.read("下載說明.txt").decode("utf-8")


def test_eeclass_pdf_link_added_after_page_load():
    import asyncio
    from playwright.async_api import async_playwright
    from ecourse.downloads import rendered_eeclass_links

    async def check():
        async with async_playwright() as driver:
            if not Path(driver.chromium.executable_path).exists():
                pytest.skip("Install Chromium to exercise the PDF viewer")
            browser = await driver.chromium.launch()
            context = await browser.new_context()
            html = """<body><script>
              setTimeout(() => document.body.innerHTML = '
                <button data-download-url="/files/123">下載</button>
                <iframe data-src="/viewer.html?file=%2Fdocs%2Fguide.pdf"></iframe>
                <a href="https://example.org/file.pdf" download>Download</a>
              ', 80)
            </script></body>""".replace("\n", "")
            await context.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
            links = await rendered_eeclass_links(context, "https://eeclass.nthu.edu.tw/media/doc/12")
            assert links == ["https://eeclass.nthu.edu.tw/files/123", "https://eeclass.nthu.edu.tw/docs/guide.pdf"]
            await browser.close()

    asyncio.run(check())
