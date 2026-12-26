"""Exercise both interactive submission forms in Chromium without any network traffic."""
from __future__ import annotations

import asyncio

from playwright.async_api import Error, async_playwright
import pytest

from ecourse.submissions import SubmissionError, UNCERTAIN, UNSUPPORTED, _eeclass, _elearn


FILE = {"name": "作業.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-offline-test"}
ELEARN = "https://elearn.nthu.edu.tw/mod/assign/view.php?id=123"
EECLASS = "https://eeclass.nthu.edu.tw/course/homework/123"
REPORT = "https://eeclass.nthu.edu.tw/homework/report/123"


def _elearn_initial(extra):
    return """
    <main id="region-main">
      <div class="submissionstatustable">
        <table><tr><th>繳交狀態</th><td>尚未繳交</td></tr></table>
      </div>
      <div class="singlebutton">
        <button onclick="document.querySelector('form').hidden=false;
                         document.querySelector('.submissionstatustable').remove()">新增繳交</button>
      </div>
      <form method="post" enctype="multipart/form-data" hidden>
        <input type="hidden" name="files_filemanager" value="1">
        <div class="filemanager">
          <button type="button" class="fp-btn-add"
              onclick="document.querySelector('.file-picker').hidden=false">新增檔案</button>
          <span id="name"></span>
        </div>
        <div class="file-picker" hidden>
          <input type="file" name="file">
          <button type="button" class="fp-upload-btn"
            onclick="const name=document.createElement('span');
                     name.textContent=document.querySelector('[type=file]').files[0].name;
                     document.querySelector('#name').append(name);
                     this.parentNode.hidden=true">上傳</button>
        </div>
        <button name="submitbutton">儲存</button>
    """ + extra + "</form></main>"


def _eeclass_initial(extra):
    return """
    <main id="page-main">尚未繳交
      <form method="post" enctype="multipart/form-data">
        <input type="file" name="file">
        <button>繳交作業</button>
    """ + extra + "</form></main>"


async def _exercise_form(platform, scenario):
    elearn = platform == "elearn"
    text = "測試文字" if scenario in {"text", "both", "changed"} else ""
    file = None if scenario == "text" else FILE
    if scenario in ("multi", "missing"):
        file = [FILE, {**FILE, "name": "second.pdf"}]
    url = ELEARN if elearn else EECLASS
    sends, rechecks, unexpected = [], [], []

    async def intercept(route):
        request = route.request
        if request.url == EECLASS and not elearn and request.method == "GET":
            html = '<main id="page-main"><a href="/homework/report/123">繳交</a></main>'
        elif request.url == (ELEARN if elearn else REPORT) and request.method in {"GET", "POST"}:
            if request.method == "POST":
                sends.append(request.post_data_buffer)
            if not sends:
                extra = '<textarea required></textarea>' if scenario == "unsupported" else ""
                if text:
                    field = "onlinetext_editor[text]" if elearn else "content"
                    extra = f'<textarea name="{field}" required></textarea>'
                if scenario == "existing":
                    extra = '<input type="checkbox" required>' if elearn else '<div>此作業已繳交</div>'
                html = (_elearn_initial if elearn else _eeclass_initial)(extra)
                if not file:
                    html = html.replace('type="file"', 'type="hidden"').replace('name="files_filemanager"', 'name="unused"')
            else:
                if request.method == "GET":
                    rechecks.append(request.url)
                # The initial success page looks right even when the persisted file differs.
                name = "other.pdf" if scenario == "mismatch" and rechecks else FILE["name"]
                status = "draft" if scenario == "draft" else "submitted"
                answer = "different" if scenario == "changed" and rechecks else text
                if elearn:
                    html = f"""
                    <div class="submissionstatustable">
                      <table><tr><td class="submissionstatus{status}">{status}</td></tr></table>
                      <div class="onlinetextsubmission">{answer}</div>
                      <div class="fileuploadsubmission"><a>{name}</a></div>
                    </div>"""
                else:
                    html = f"""
                    <main id="page-main">
                      <div class="app-homework_report-xbox_doc"><div class="fs-block-body">{answer}</div></div>
                      <div class="alert">此作業已繳交</div>
                      <div class="app-homework_report-xbox_doc_attachList">
                        <div class="fs-filelist"><a href="/filedownload/101">
                          <span class="text">{name} <span class="fs-hint">4 KB</span></span>
                        </a></div>
                      </div>
                    </main>"""
                if scenario == "multi":
                    html = html.replace("作業.pdf</a>", "second.pdf</a><a>作業.pdf</a>")
                if not file:
                    html = html.replace("fileuploadsubmission", "empty").replace("fs-filelist", "empty")
        else:
            unexpected.append((request.method, request.url))
            return await route.abort()
        await route.fulfill(content_type="text/html; charset=utf-8", body=html)

    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch()
        except Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium is not installed")
            raise
        try:
            context = await browser.new_context(service_workers="block", offline=True)
            await context.route("**/*", intercept)
            page = await context.new_page()
            page.set_default_timeout(3000)
            await page.goto(url)
            submit = _elearn if elearn else _eeclass
            if scenario in {"unsupported", "existing", "mismatch", "changed", "missing"}:
                with pytest.raises(SubmissionError) as error:
                    await submit(page, url, file, text)
                assert str(error.value) == (UNCERTAIN if scenario in {"mismatch", "changed", "missing"} else UNSUPPORTED)
            else:
                assert await submit(page, url, file, text) == ("submitted" if text or scenario == "multi" else scenario)
            assert not unexpected
            if scenario in {"unsupported", "existing"}:
                assert not sends and not rechecks
            else:
                assert len(sends) == 1
                assert (FILE["buffer"] in sends[0]) == bool(file)
                if text:
                    assert text.encode() in sends[0]
                assert rechecks == [ELEARN if elearn else REPORT]
        finally:
            await browser.close()


@pytest.mark.parametrize(("platform", "scenario"), [
    ("elearn", "multi"), ("elearn", "missing"), ("elearn", "text"), ("elearn", "both"), ("elearn", "changed"),
    ("eeclass", "text"), ("eeclass", "both"), ("eeclass", "changed"),
    ("elearn", "existing"), ("eeclass", "existing"),
    ("elearn", "submitted"), ("elearn", "draft"), ("elearn", "unsupported"), ("elearn", "mismatch"),
    ("eeclass", "submitted"), ("eeclass", "unsupported"), ("eeclass", "mismatch"),
])
def test_submission_form(platform, scenario):
    asyncio.run(_exercise_form(platform, scenario))


@pytest.mark.parametrize("scenario", ["submitted", "draft", "existing", "wrong_id", "wrong_receipt", "wrong_assignment", "multi", "missing_file", "too_large", "only_files", "delayed_receipt", "slow_upload_area", "collapsed_editor"])
def test_eeclass_modal(scenario, tmp_path):
    asyncio.run(_modal_scenario(scenario, tmp_path))


async def _modal_scenario(scenario, tmp_path):
    answer = '第一行 <b>測試</b>\n第二行 & 內容'
    files = []
    if scenario in ("multi", "missing_file", "too_large", "only_files", "delayed_receipt", "slow_upload_area", "collapsed_editor"):
        files = [tmp_path / "one.pdf", tmp_path / "two.txt"]
        for path in files:
            path.write_bytes(b"test")
        if scenario == "too_large":
            files[1].write_bytes(bytes(1025))
        if scenario in ("only_files", "delayed_receipt"):
            answer = ""
    # 打開上傳視窗後，學校的上傳區要過幾毫秒才會啟用
    enable_ms = 800 if scenario == "slow_upload_area" else 0
    # eeclass 的編輯視窗一開始高度是 0，過一陣子才撐開，這時用座標點會點到外層頁面
    frame_style = "border:0;height:0" if scenario == "collapsed_editor" else ""
    sends = []
    reads = []
    report_url = "https://eeclass.nthu.edu.tw/homework/report/987/?view=personal"
    editor_url = "https://eeclass.nthu.edu.tw/homework/editReport/?homeworkId=" + ("999" if scenario == "wrong_id" else "123")

    async def route_handler(route):
        request = route.request
        if request.url == EECLASS:
            html = f"""<main id="page-main">
                <a class="btn-primary" href="####" data-url="{editor_url}" data-toggle="modal"
                   data-target="#lgIframeModalId" onclick="event.preventDefault();document.querySelector('iframe').src=this.dataset.url">交作業</a>
                <div id="lgIframeModalId"><iframe class="fs-modal-iframe" style="{frame_style}"></iframe></div></main>"""
            if sends:
                assert request.method == "GET"
                reads.append(request.url)
            if sends and (scenario != "delayed_receipt" or len(reads) > 1):
                html = f'<main id="page-main"><a class="btn-primary" href="{report_url}">查看作業</a></main>'
        elif request.url == editor_url:
            initial = "已有文字" if scenario == "existing" else ""
            html = f"""<form class="form-horizontal" method="post" action="/save">
              <input name="title" value="Homework" required>
              <iframe class="rte-editable" srcdoc="<body contenteditable=true>{initial}</body>"></iframe>
              <textarea hidden name="content">{initial}</textarea>
              <button type="button" onclick="document.querySelector('section').hidden=false
                setTimeout(() => document.querySelector('.fs-uploadArea').classList.remove('blueimp-fileupload-disabled'), {enable_ms})">上傳檔案</button>
              <section id="media-edit-form_content_uploadModal" hidden>單檔限制: 1 KB
                <div id="media-edit-form_content_uploadModal-area" class="fs-uploadArea blueimp-fileupload-disabled">
                <input type="file" name="files[]" multiple onchange="
                  // eeclass silently ignores files chosen before its upload area is enabled.
                  if (this.parentElement.classList.contains('blueimp-fileupload-disabled')) return
                  for(const file of this.files) {{
                  const row = document.createElement('li')
                  row.innerHTML = '&lt;div class=text&gt;&lt;a&gt;&lt;/a&gt;&lt;/div&gt;'
                  row.querySelector('a').textContent = file.name
                  document.querySelector('ul').append(row)
                }}"></div>
                <button class="close-btn" type="button" onclick="this.parentElement.hidden=true">關閉</button>
              </section>
              <ul id="media-edit-form_collapse_filelist"></ul>
              <button type="submit">繳交</button><button type="button">暫存</button></form>"""
        elif request.url.endswith("/save") and request.method == "POST":
            from urllib.parse import parse_qs
            sends.append(parse_qs(request.post_data, keep_blank_values=True)["content"][0])
            html = "<script>parent.document.querySelector('#lgIframeModalId').hidden=true</script>"
            if scenario == "delayed_receipt":
                html = "<p>Saved</p>"
        elif request.url == report_url:
            assert request.method == "GET"
            receipt = "其他答案" if scenario == "wrong_receipt" else sends[0]
            returned = files[:1] if scenario == "missing_file" else files
            links = "".join(f'<a>{path.name}</a>' for path in reversed(returned))
            assignment = "444" if scenario == "wrong_assignment" else "123"
            html = f"""<main id="page-main"><a href="/course/homework/{assignment}">作業</a>
              <div class="alert">此作業已繳交</div><div class="fs-media-content">
                <div class="app-homework_report-xbox_doc"><div class="fs-block-body">{receipt}</div></div>
              </div><div class="attachment">{links}</div></main>"""
            if scenario == "draft":
                html = html.replace('<div class="alert">此作業已繳交</div>',
                                    '<div class="app-homework_report-xbox_alert"><div class="alert">作業編輯中，尚未繳交</div></div>')
        else:
            return await route.abort()
        await route.fulfill(content_type="text/html; charset=utf-8", body=html)

    async with async_playwright() as driver:
        browser = await driver.chromium.launch()
        try:
            context = await browser.new_context(offline=True)
            page = await context.new_page()
            await page.context.route("**/*", route_handler)
            page.set_default_timeout(3500)
            await page.goto(EECLASS)
            if scenario == "draft":
                assert await _eeclass(page, EECLASS, files, answer) == "draft"
            elif scenario in ("submitted", "multi", "only_files", "delayed_receipt", "slow_upload_area", "collapsed_editor"):
                assert await _eeclass(page, EECLASS, files, answer) == "submitted"
            else:
                with pytest.raises(SubmissionError):
                    await _eeclass(page, EECLASS, files, answer)
            if scenario in ("existing", "wrong_id", "too_large"):
                assert not sends
            elif not answer:
                assert sends == [""]
                assert len(reads) == (2 if scenario == "delayed_receipt" else 1)
            else:
                assert len(sends) == 1 and "&lt;b&gt;" in sends[0] and "第二行" in sends[0]
        finally:
            await browser.close()
