"""User-confirmed, first-time text and file submissions via the platforms' own forms."""
from __future__ import annotations

from ecourse.school_limit import protect_context
import asyncio
import logging
import mimetypes
from contextvars import ContextVar
import re
from datetime import UTC, datetime
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

from playwright.async_api import async_playwright
from sqlalchemy import select

from ecourse.adapters.base import AdapterStatus
from ecourse.adapters.eeclass import EeclassAdapter
from ecourse.adapters.elearn import ElearnAdapter
from ecourse.db import models as m
from ecourse.platforms import PLATFORM_HOST

MAX_BYTES = 25 * 1024 * 1024
UNSUPPORTED = "無法確認這是首次繳交，請前往原平台檢查作業要求與繳交狀態。"
UNCERTAIN = "尚未確認繳交成功。請先到原平台核對內容、附件與狀態，避免重複送出。"


# Each request runs in its own asyncio context, including timeout cancellation.
_stage = ContextVar("submission_stage", default="準備作業")
_AFTER_CLICK = {"送出作業", "核對校方回執", "更新繳交紀錄"}
_log = logging.getLogger(__name__)


class SubmissionError(Exception):
    def __init__(self, message, *, retryable=None):
        super().__init__(message)
        self.retryable = message != UNCERTAIN if retryable is None else retryable


def assignment_url(platform, url):
    if platform == "elearn":
        return bool(re.fullmatch(r"https://elearn\.nthu\.edu\.tw/mod/assign/view\.php\?id=[0-9]+", url or ""))
    return platform == "eeclass" and bool(re.fullmatch(r"https://eeclass\.nthu\.edu\.tw/course/homework/[0-9]+/?", url or ""))


def valid_name(name):
    return bool(name.strip()) and len(name.encode()) <= 240 and name not in {".", ".."} and not re.search(r"[/\\\x00-\x1f\x7f]", name)


async def _fill_answer(form, selector, text):
    _stage.set("填寫作業內容")
    field = form.locator(selector)
    if await field.count() != 1:
        raise SubmissionError("找不到唯一的作業內容欄位，請到原平台繳交。")
    if (await field.input_value()).strip():
        raise SubmissionError(UNSUPPORTED)
    if await field.is_visible():
        await field.fill(text)
        if await field.input_value() != text:
            raise SubmissionError(UNSUPPORTED)
        return
    # Rich editors hide their source textarea. Insert literal text, never user HTML.
    ok = await field.evaluate(r"""(el, text) => {
        const tiny = window.tinymce?.get(el.id)
        const ck = window.CKEDITOR?.instances?.[el.id]
        const atto = document.getElementById(el.id + 'editable')
        const box = document.createElement('div')
        box.textContent = text
        const html = box.innerHTML.split('\n').join('<br>')
        if (tiny && !tiny.getContent({format:'text'}).trim()) {
            tiny.setContent(html)
            tiny.save()
        } else if (ck && !ck.getData().trim()) {
            return new Promise(resolve => ck.setData(html, {callback() {
                ck.updateElement()
                resolve(!!el.value.trim())
            }}))
        } else if (atto?.isContentEditable && !atto.innerText.trim()) {
            atto.innerHTML = html
            atto.dispatchEvent(new Event('input', {bubbles:true}))
            el.value = html
        } else return false
        return !!el.value.trim()
    }""", text)
    if not ok:
        raise SubmissionError(UNSUPPORTED)


async def _verify_answer(container, selector, text):
    if text:
        answers = await container.locator(selector).all_inner_texts()
        if not any(value.split() == text.split() for value in answers):
            raise SubmissionError(UNCERTAIN)


async def _elearn(page, url, file, text=""):
    _stage.set("讀取繳交狀態")
    summary = page.locator(".submissionstatustable")
    status = summary.locator("tr").filter(has=page.locator("th", has_text=re.compile(r"^\s*(繳交狀態|Submission status)\s*$")))
    if not re.fullmatch(r"目前尚無任何作業繳交|尚未繳交|No submissions have been made yet|No attempt", (await status.locator("td").inner_text()).strip(), re.I):
        raise SubmissionError(UNSUPPORTED)
    _stage.set("開啟作業表單")
    await page.locator("#region-main .singlebutton").get_by_role(
        "button", name=re.compile(r"^(繳交作業|新增繳交|Add submission)$", re.I)
    ).click()
    answer = 'textarea[name="onlinetext_editor[text]"]'
    form = page.locator("form").filter(has=page.locator(answer if text else 'input[name="files_filemanager"]'))
    await form.wait_for()
    manager = form.locator(".filemanager")
    edit = urlsplit(page.url)
    expected = parse_qs(urlsplit(url).query)["id"]
    if edit.path != "/mod/assign/view.php" or parse_qs(edit.query).get("id") != expected:
        raise SubmissionError(UNSUPPORTED)
    if await form.locator('input[type=checkbox]:not(:checked), .fp-file:not(.fp-folder):visible, textarea[required]:not([name="onlinetext_editor[text]"])').count():
        raise SubmissionError(UNSUPPORTED)
    if text:
        await _fill_answer(form, answer, text)
    elif await form.locator(answer + '[required]').count():
        raise SubmissionError("請填寫作業內容。")
    if file:
        if not await form.locator('input[name="files_filemanager"]').count():
            raise SubmissionError("此表單無法接收附件，尚未繳交。")
        _stage.set("上傳附件")
        await manager.locator(".fp-btn-add").click()
        picker = page.locator(".file-picker:visible")
        if not await picker.locator('input[type=file]').count():
            await picker.get_by_text(re.compile(r"^(上傳檔案|上傳一個檔案|Upload a file)$", re.I)).click()
        await picker.locator('input[type=file]').set_input_files(file)
        await picker.locator(".fp-upload-btn").click()
        await manager.get_by_text(file["name"], exact=True).first.wait_for()
    _stage.set("送出作業")
    await form.locator('[name="submitbutton"]').click()
    _stage.set("核對校方回執")
    await summary.wait_for()
    await page.goto(url, wait_until="domcontentloaded")
    await summary.wait_for()
    names = await summary.locator(".fileuploadsubmission a").all_text_contents()
    await _verify_answer(summary, ".onlinetextsubmission .no-overflow, .onlinetextsubmission, .onlinetextsubmissionfull", text)
    if page.url != url or [s.strip() for s in names] != ([file["name"]] if file else []):
        raise SubmissionError(UNCERTAIN)
    if await summary.locator("td.submissionstatussubmitted").count():
        return "submitted"
    if await summary.locator("td.submissionstatusdraft").count():
        return "draft"
    raise SubmissionError(UNCERTAIN)


def _is_report_editor(target, url):
    parsed = urlsplit(urljoin(url, target))
    return (parsed.scheme == "https" and parsed.netloc == PLATFORM_HOST["eeclass"]
            and parsed.path.rstrip("/") == "/homework/editReport"
            and parse_qs(parsed.query).get("homeworkId") == [url.rstrip("/").split("/")[-1]])


async def _eeclass_modal(page, url, entry, file, text):
    # The first submission opens the school's editor. A report link is only
    # available on the assignment page after the submission has been saved.
    if file:
        raise SubmissionError("此作業使用 eeclass 專用附件上傳器，請到原平台繳交。尚未送出。")
    if not text or not _is_report_editor(await entry.get_attribute("data-url") or "", url):
        raise SubmissionError(UNSUPPORTED)
    _stage.set("開啟 eeclass 編輯視窗")
    await entry.click()
    modal = page.locator("#lgIframeModalId")
    frame = modal.locator("iframe.fs-modal-iframe")
    form = frame.content_frame.locator("form.form-horizontal")
    await form.wait_for()
    if not _is_report_editor(await form.evaluate("el => el.ownerDocument.URL"), url):
        raise SubmissionError(UNSUPPORTED)
    title = form.locator('input[name="title"]')
    field = form.locator('textarea[name="content"]')
    editor = form.locator("iframe.rte-editable").content_frame.locator("body")
    await editor.wait_for(state="attached")
    if (not (await title.input_value()).strip() or (await field.input_value()).strip()
            or (await editor.inner_text()).strip() or await editor.locator("img,video,audio,iframe").count()
            or await form.locator('input[type=checkbox]:not(:checked), input[type=file][required], .fs-filelist a, [data-role="file"]:visible').count()):
        raise SubmissionError(UNSUPPORTED)
    _stage.set("填寫 eeclass 作業內容")
    await editor.fill(text)
    await editor.blur()
    if (await editor.inner_text()).split() != text.split():
        raise SubmissionError("文字編輯器未完整接收內容，尚未送出。")
    # Synchronize the editor's own escaped markup, never interpolate raw user HTML.
    await field.evaluate("""(el, html) => {
        el.value = html
        el.dispatchEvent(new Event('input', {bubbles:true}))
        el.dispatchEvent(new Event('change', {bubbles:true}))
    }""", await editor.inner_html())
    submit = form.get_by_role("button", name="繳交", exact=True)
    if (await submit.count() != 1 or await submit.get_attribute("type") != "submit"
            or not await submit.is_enabled() or not (await field.input_value()).strip()
            or not await form.evaluate("el => el.checkValidity()")
            or not _is_report_editor(await form.evaluate("el => el.ownerDocument.URL"), url)):
        raise SubmissionError("校方表單尚未通過檢查，尚未送出。請到原平台確認。")
    _stage.set("送出作業")
    await submit.click()
    _stage.set("核對校方回執")
    await modal.wait_for(state="hidden")
    await page.goto(url, wait_until="domcontentloaded")
    if page.url.rstrip("/") != url.rstrip("/"):
        raise SubmissionError(UNCERTAIN)
    report_link = page.locator('#page-main a[href*="/homework/report/"].btn-primary')
    await report_link.wait_for()
    # eeclass gives the personal report its own ID and may append a query.
    # Follow the school's link, then verify its explicit assignment breadcrumb.
    report = urljoin(url, await report_link.get_attribute("href") or "")
    if not _report_path(report):
        raise SubmissionError(UNCERTAIN)
    await page.goto(report, wait_until="domcontentloaded")
    main = page.locator("#page-main")
    assignment = urlsplit(url).path.rstrip("/")
    if not await main.locator(f'a[href="{assignment}"], a[href="{assignment}/"]').count():
        raise SubmissionError(UNCERTAIN)
    await main.locator(".alert", has_text=re.compile(r"此作業已繳交|Assignment has been submitted", re.I)).wait_for()
    return await _verify_eeclass(page, main, report, file, text)


async def _eeclass(page, url, file, text=""):
    _stage.set("尋找作業入口")
    link = page.locator('#page-main a[href*="/homework/report/"]').first
    entry = page.locator('#page-main a[data-toggle="modal"][data-target="#lgIframeModalId"][data-url*="/homework/editReport/"]').filter(
        has_text=re.compile(r"^\s*交作業\s*$"))
    await entry.or_(link).first.wait_for(state="attached")
    if await entry.count():
        if await entry.count() != 1 or await link.count() or page.url.rstrip("/") != url.rstrip("/"):
            raise SubmissionError(UNSUPPORTED)
        return await _eeclass_modal(page, url, entry, file, text)
    report = urljoin(url, await link.get_attribute("href") or "")
    if report.rstrip("/") != url.rstrip("/").replace("/course/homework/", "/homework/report/"):
        raise SubmissionError(UNSUPPORTED)
    _stage.set("開啟作業表單")
    await page.goto(report, wait_until="domcontentloaded")
    main = page.locator("#page-main")
    answer = 'textarea:is([name="content"],[name="report"],[name="description"],[name="doc"],[name="text"],[name="answer"])'
    form = main.locator("form").filter(has=page.locator(answer if text else 'input[type=file]'))
    status = await main.inner_text()
    if (page.url.rstrip("/") != report.rstrip("/") or await form.count() != 1
            or not re.search(r"^(?:繳交狀態[：:]?\s*)?(?:尚未繳交|未繳交|Not submitted)\s*$", status, re.I | re.M)
            or re.search(r"此作業已繳交|收回作業|草稿|Withdraw submission|Draft", status, re.I)
            or await main.locator('.app-homework_report-xbox_doc_attachList .fs-filelist a, .attachment a, [data-role="file"]:visible, input[type=checkbox]:not(:checked)').count()):
        raise SubmissionError(UNSUPPORTED)
    submit = form.get_by_role("button", name=re.compile(r"^(繳交作業|提交作業|Submit assignment)$", re.I))
    if await submit.count() != 1:
        raise SubmissionError(UNSUPPORTED)
    if await form.locator("textarea[required]").count() > await form.locator(answer + "[required]").count():
        raise SubmissionError(UNSUPPORTED)
    if not text and await form.locator(answer + "[required]").count():
        raise SubmissionError("請填寫作業內容。")
    if text:
        await _fill_answer(form, answer, text)
    attachment = form.locator("input[type=file]")
    if file:
        if await attachment.count() != 1:
            raise SubmissionError("此表單無法接收附件，尚未繳交。")
        _stage.set("上傳附件")
        await attachment.set_input_files(file)
    elif await form.locator("input[type=file][required]").count():
        raise SubmissionError("請附上作業檔案。")
    _stage.set("送出作業")
    await submit.click()
    _stage.set("核對校方回執")
    receipt = main.locator(".alert", has_text=re.compile(r"此作業已繳交|Assignment has been submitted", re.I))
    await receipt.wait_for()
    await page.goto(report, wait_until="domcontentloaded")
    await receipt.wait_for()
    return await _verify_eeclass(page, main, report, file, text)


def _report_path(url):
    parsed = urlsplit(url)
    if (parsed.scheme == "https" and parsed.netloc == PLATFORM_HOST["eeclass"]
            and re.fullmatch(r"/homework/report/[0-9]+/?", parsed.path)):
        return parsed.path.rstrip("/")
    return None


async def _verify_eeclass(page, main, report, file, text):
    names = await main.locator(
        '.app-homework_report-xbox_doc_attachList .fs-filelist a[href^="/filedownload/"] > span.text'
    ).evaluate_all("""els => els.map(el => Array.from(el.childNodes)
        .filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.textContent).join('').trim())""")
    if not names:
        names = await main.locator('[data-role="file"]:visible .filename[title], .attachment a:visible').evaluate_all(
            "els => els.map(e => e.title || e.textContent.trim())")
    await _verify_answer(main, ".app-homework_report-xbox_doc .fs-block-body, .fs-media-content", text)
    if not _report_path(report) or _report_path(page.url) != _report_path(report) or names != ([file["name"]] if file else []):
        raise SubmissionError(UNCERTAIN)
    return "submitted"


async def submit_file(platform, url, state, remote_id, name, content, sandbox, text=""):
    origin = "https://" + PLATFORM_HOST[platform]

    async def official_only(route):
        if route.request.url.startswith(origin + "/"):
            await route.fallback()
        else:
            await route.abort()

    _stage.set("啟動瀏覽器")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(chromium_sandbox=sandbox)
        try:
            context = await browser.new_context(storage_state=state, service_workers="block", accept_downloads=False)
            await protect_context(context)
            await context.route("**/*", official_only)
            page = await context.new_page()
            page.set_default_timeout(12000)
            adapter = (ElearnAdapter if platform == "elearn" else EeclassAdapter)(browser)
            _stage.set("確認平台登入")
            verified = await adapter._verify_page(page)
            if verified.status != AdapterStatus.CONNECTED or (remote_id and verified.remote_account_id != remote_id):
                raise SubmissionError("請重新連接校方平台並更新課程。")
            _stage.set("讀取作業頁面")
            await page.goto(url, wait_until="domcontentloaded")
            if page.url.rstrip("/") != url.rstrip("/"):
                raise SubmissionError(UNSUPPORTED)
            file = {"name": name, "mimeType": mimetypes.guess_type(name)[0] or "application/octet-stream", "buffer": content} if name else None
            return await (_elearn if platform == "elearn" else _eeclass)(page, url, file, text)
        finally:
            await browser.close()


class Submissions:
    def __init__(self, db, load_state, sandbox):
        self.db, self.load_state, self.sandbox = db, load_state, sandbox
        self.active = set()

    async def send(self, owner_id, item_id, request):
        name = unquote(request.headers.get("x-file-name", ""))
        multipart = request.headers.get("content-type", "").split(";")[0].lower() == "multipart/form-data"
        if request.headers.get("x-confirm-submission") != "yes" or (not multipart and not valid_name(name)):
            raise SubmissionError("請確認作業與檔名。")
        if owner_id in self.active:
            raise SubmissionError("已有作業正在繳交，請稍候。")
        self.active.add(owner_id)
        token = _stage.set("讀取作業資料")
        platform = "unknown"
        try:
            with self.db.session() as session:
                row = session.execute(
                    select(m.LearningItem, m.PlatformConnection)
                    .join(m.CourseSource, m.CourseSource.id == m.LearningItem.source_course_id)
                    .join(m.PlatformConnection, m.PlatformConnection.id == m.CourseSource.connection_id)
                    .join(m.CourseSelection, m.CourseSelection.source_id == m.CourseSource.id)
                    .where(m.LearningItem.id == item_id, m.LearningItem.owner_id == owner_id,
                           m.CourseSource.owner_id == owner_id, m.PlatformConnection.owner_id == owner_id,
                           m.CourseSelection.owner_id == owner_id, m.CourseSelection.selection_state == "selected",
                           m.LearningItem.kind == "assignment", m.LearningItem.archived_at.is_(None),
                           m.LearningItem.remote_status.in_(["not_submitted", "unknown"]))
                ).first()
                if not row:
                    raise SubmissionError(UNSUPPORTED)
                item, connection = row
                platform, url = connection.platform, item.source_url
                if not assignment_url(platform, url):
                    raise SubmissionError(UNSUPPORTED)
                cid, generation, remote_id = connection.id, connection.generation, connection.remote_account_id
                if connection.auth_state != "connected":
                    raise SubmissionError("請重新連接校方平台並更新課程。")
            text = ""
            if multipart:
                async with request.form(max_files=1, max_fields=1, max_part_size=100000) as fields:
                    text = fields.get("text", "")
                    upload = fields.get("file")
                    if set(fields) - {"file", "text"} or not isinstance(text, str) or isinstance(upload, str):
                        raise SubmissionError(UNSUPPORTED)
                    text = text.replace("\r\n", "\n").replace("\r", "\n")
                    if not text.strip():
                        text = ""
                    if len(text) > 20000 or "\x00" in text:
                        raise SubmissionError("請檢查作業文字，最多 20,000 字。")
                    name = upload.filename if upload else ""
                    content = await upload.read(MAX_BYTES + 1) if upload else b""
                    if upload and (not valid_name(name or "") or not content or len(content) > MAX_BYTES):
                        raise SubmissionError("請選擇有效的非空白檔案，最大 25 MB。")
            else:
                content = bytearray()
                async for chunk in request.stream():
                    if len(content) + len(chunk) > MAX_BYTES:
                        raise SubmissionError("檔案大小上限為 25 MB。")
                    content.extend(chunk)
            if not content and not text:
                raise SubmissionError("請填寫作業內容或選擇附件。")
            _stage.set("讀取平台連線")
            state = self.load_state(cid, platform, owner_id)
            if not state:
                raise SubmissionError("請重新連接校方平台並更新課程。")
            async with asyncio.timeout(100):
                result = await submit_file(platform, url, state, remote_id, name, bytes(content), self.sandbox, text)
            _stage.set("更新繳交紀錄")
            if result not in {"submitted", "draft"}:
                raise SubmissionError(UNCERTAIN)
            with self.db.session() as session:
                current = session.get(m.PlatformConnection, cid)
                item = session.get(m.LearningItem, item_id)
                if not current or current.generation != generation or not item or item.source_url != url or item.owner_id != owner_id:
                    raise SubmissionError(UNCERTAIN)
                if item.remote_status not in {"graded", "submitted"}:
                    item.remote_status = result
                    item.remote_status_text = "已繳交" if result == "submitted" else "草稿，尚未正式繳交"
                    item.status_checked_at = datetime.now(UTC)
            return {"status": result, "filename": name}
        except Exception as exc:
            stage = _stage.get()
            # Never log browser errors, URLs, identifiers, filenames or assignment text.
            _log.warning("submission platform=%s stage=%s error=%s", platform, stage, type(exc).__name__)
            if isinstance(exc, SubmissionError):
                if stage in _AFTER_CLICK:
                    exc.retryable = False
                raise
            if stage in _AFTER_CLICK:
                raise SubmissionError(f"「{stage}」時中斷。{UNCERTAIN}", retryable=False) from None
            raise SubmissionError(f"「{stage}」失敗，尚未按下校方送出鍵。請到原平台查看。") from None
        finally:
            _stage.reset(token)
            self.active.discard(owner_id)
