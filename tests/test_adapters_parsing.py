import asyncio
from datetime import datetime
from pathlib import Path

import pytest

from ecourse.adapters.base import DatePrecision
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from ecourse.adapters.elearn import ElearnAdapter, _clean_elearn_meta_course_title, _grade_text, _is_explicit_empty_catalog, _labeled_value, _quiz_status, _submission_status
from ecourse.adapters.eeclass import _labeled_value as _eeclass_labeled_value, _personal_status
from ecourse.parsing import parse_course_content, parse_courses, parse_eeclass_activity_page, parse_moodle_forum_pages, parse_nthu_date
from ecourse.parsing.html import normalize_course_code


ELEARN_COURSES = """
<main data-region="courses-view">
  <a class="aalink coursename" href="/course/view.php?id=101"><span>資料結構</span></a>
  <a href="/course/view.php?id=102">線性代數</a>
  <a href="/course/view.php?id=101">資料結構</a>
</main>
"""

EECLASS_COURSES = """
<section class="course-list">
  <a class="course" href="/course/home/501">編譯器</a>
  <a href="https://eeclass.nthu.edu.tw/course/info/502">作業系統</a>
</section>
"""

ELEARN_CONTENT = """
<main id="page-course-view-topics">
 <a href="/mod/assign/view.php?id=9001">作業一</a>
 <a href="/mod/quiz/view.php?id=9002">期中測驗</a>
 <a href="/mod/forum/discuss.php?d=9003">最新公告</a>
 <a href="/mod/resource/view.php?id=9004">第一週教材</a>
 <a href="/mod/assign/view.php?id=9001"><span>作業一</span></a>
</main>
"""

FIXTURES = Path(__file__).parent / "fixtures" / "platforms"


def test_parse_elearn_complete_course_catalog_and_deduplicate() -> None:
    records = parse_courses(ELEARN_COURSES, "https://elearn.nthu.edu.tw/my/courses.php", "elearn")
    assert [(row.remote_id, row.title) for row in records] == [("101", "資料結構"), ("102", "線性代數")]


def test_parse_eeclass_known_course_routes() -> None:
    records = parse_courses(EECLASS_COURSES, "https://eeclass.nthu.edu.tw/dashboard", "eeclass")
    assert [row.remote_id for row in records] == ["501", "502"]


def test_real_eeclass_dashboard_fixture_uses_course_root_route() -> None:
    html = (FIXTURES / "eeclass_dashboard.html").read_text()
    records = parse_courses(html, "https://eeclass.nthu.edu.tw/dashboard", "eeclass")
    assert records
    assert records[0].url == "https://eeclass.nthu.edu.tw/course/101"


@pytest.mark.parametrize(
    ("filename", "kind", "path"),
    [
        ("eeclass_homework_list.html", "assignment", "/course/homework/101"),
        ("eeclass_bulletin_list.html", "announcement", "/course/bulletin/101"),
        ("eeclass_material_list.html", "material", "/media/doc/101"),
    ],
)
def test_real_eeclass_activity_fixtures_cover_protected_routes(filename, kind, path) -> None:
    html = (FIXTURES / filename).read_text()
    records = parse_eeclass_activity_page(html, f"https://eeclass.nthu.edu.tw/course/{kind}/101", "101", kind)
    assert records
    assert any(path in record.url for record in records)


def test_real_eeclass_report_fixture_proves_personal_submitted_ungraded_state() -> None:
    from bs4 import BeautifulSoup

    html = (FIXTURES / "eeclass_homework_report.html").read_text()
    body = BeautifulSoup(html, "html.parser").get_text("\n", strip=True)
    assert "此作業已繳交" in body
    assert _eeclass_labeled_value(body, ("狀態",)) == "尚未批改"
    assert _personal_status("此作業已繳交", "assignment") == "submitted"


def test_real_elearn_dashboard_and_status_fixtures_regress_live_structure() -> None:
    from bs4 import BeautifulSoup

    dashboard = (FIXTURES / "elearn_dashboard.html").read_text()
    assert parse_courses(dashboard, "https://elearn.nthu.edu.tw/my/index.php", "elearn")
    assert BeautifulSoup(dashboard, "html.parser").select_one("a[href='/login/logout.php']")

    open_body = BeautifulSoup(
        (FIXTURES / "elearn_assignment_open.html").read_text(), "html.parser"
    ).get_text("\n", strip=True)
    assert _submission_status(open_body) == ("not_submitted", "personal_submission_status")

    submitted_body = BeautifulSoup(
        (FIXTURES / "elearn_assignment_submitted.html").read_text(), "html.parser"
    ).get_text("\n", strip=True)
    assert _submission_status(submitted_body) == ("submitted", "personal_submission_status")

    completed_quiz = BeautifulSoup(
        (FIXTURES / "elearn_quiz_completed.html").read_text(), "html.parser"
    ).get_text("\n", strip=True)
    assert _quiz_status(completed_quiz) == ("completed", "personal_attempt_status")


def test_course_catalog_extracts_official_code_from_attributes_and_row_context() -> None:
    elearn = parse_courses(
        '<a class="course" data-course-code="11510 CS 135601" href="/course/view.php?id=1">程式設計…</a>',
        "https://elearn.nthu.edu.tw/my/courses.php", "elearn",
    )
    eeclass = parse_courses(
        '<tr><td>課程代碼：11510CS135601</td><td><a href="/course/home/2">程式設計</a></td></tr>',
        "https://eeclass.nthu.edu.tw/dashboard", "eeclass",
    )
    assert elearn[0].course_code == eeclass[0].course_code == "11510CS135601"
    assert normalize_course_code("CHE 5001 分子工程") == "CHE5001"
    assert normalize_course_code("11510PHYS 113301-07 [元課程]") == "11510PHYS113301"
    assert normalize_course_code("2026 離散數學") is None


def test_elearn_meta_course_uses_full_heading_and_keeps_meta_label() -> None:
    assert _clean_elearn_meta_course_title(
        "11510PHYS 113301-07 [元課程]普通物理B"
    ) == "[元課程]普通物理B"


def test_login_form_is_not_misread_as_empty_catalog() -> None:
    login = '<form><input name="id"><input name="password"><img id="captcha_image"></form>'
    assert parse_courses(login, "https://oauth.ccxp.nthu.edu.tw/v1.1/authorize.php", "elearn") == ()


def test_parse_elearn_course_content_by_source_ids() -> None:
    content = parse_course_content(ELEARN_CONTENT, "https://elearn.nthu.edu.tw/course/view.php?id=101", "elearn", "101")
    assert [(row.kind, row.remote_id) for row in content.items] == [
        ("assignment", "9001"), ("quiz", "9002"),
        ("announcement", "9003"), ("material", "9004"),
    ]
    assert all(row.date_precision == DatePrecision.UNKNOWN for row in content.items)


def test_moodle_forum_container_is_not_faked_as_an_announcement() -> None:
    content = parse_course_content(
        '<a href="/mod/forum/view.php?id=77">公告討論區</a>',
        "https://elearn.nthu.edu.tw/course/view.php?id=101", "elearn", "101",
    )
    assert content.items == ()


def test_moodle_forum_pagination_stays_on_same_proven_forum() -> None:
    html = """
      <a href="/mod/forum/view.php?id=77&page=1">2</a>
      <a href="https://elearn.nthu.edu.tw/mod/forum/view.php?id=77&page=2">3</a>
      <a href="/mod/forum/view.php?id=88&page=1">別的討論區</a>
      <a href="https://evil.example/mod/forum/view.php?id=77&page=3">外站</a>
      <a href="/course/view.php?id=77&page=4">非討論區</a>
    """
    assert parse_moodle_forum_pages(html, "https://elearn.nthu.edu.tw/mod/forum/view.php?id=77", "77") == (
        "https://elearn.nthu.edu.tw/mod/forum/view.php?id=77&page=1",
        "https://elearn.nthu.edu.tw/mod/forum/view.php?id=77&page=2",
    )


class _FakeLocator:
    def __init__(self, count: int):
        self._count = count

    async def count(self) -> int:
        return self._count


class _FakeForumPage:
    def __init__(self, pages: dict[str, str], timeout_url: str | None = None):
        self.pages = pages
        self.timeout_url = timeout_url
        self.url = ""
        self.html = ""

    async def load(self, url: str) -> None:
        if url == self.timeout_url:
            raise PlaywrightTimeoutError("fixture timeout")
        self.url = url
        self.html = self.pages[url]

    def locator(self, selector: str) -> _FakeLocator:
        if (
            selector == "body.notloggedin"
            or "page-login-index" in selector
            or "/auth/oauth2/login.php" in selector
        ):
            return _FakeLocator(0)
        recognized = "page-mod-forum-view" in self.html or "forumheaderlist" in self.html
        return _FakeLocator(1 if recognized else 0)

    async def content(self) -> str:
        return self.html

    async def close(self) -> None:
        pass

    def set_default_timeout(self, ms: int) -> None:
        pass


class _FakeForumContext:
    def __init__(self, page: _FakeForumPage):
        self._page = page

    async def new_page(self):
        return self._page


class _FixtureElearnAdapter(ElearnAdapter):
    async def _goto(self, page, url: str) -> None:
        await page.load(url)


def test_forum_followup_reads_multiple_pages_and_deduplicates() -> None:
    first = "https://elearn.nthu.edu.tw/mod/forum/view.php?id=77"
    second = "https://elearn.nthu.edu.tw/mod/forum/view.php?id=77&page=1"
    page = _FakeForumPage({
        first: '<body id="page-mod-forum-view"><a href="/mod/forum/discuss.php?d=1">公告一</a><a href="/mod/forum/view.php?id=77&page=1">下一頁</a></body>',
        second: '<body id="page-mod-forum-view"><a href="/mod/forum/discuss.php?d=1">公告一</a><a href="/mod/forum/discuss.php?d=2">公告二</a></body>',
    })
    adapter = _FixtureElearnAdapter(browser=object())
    complete, items, warnings = asyncio.run(adapter._fetch_forum_discussions(_FakeForumContext(page), first, "101"))
    assert complete is True
    assert [(item.remote_id, item.title) for item in items] == [("1", "公告一"), ("2", "公告二")]
    assert warnings == ()


def test_forum_timeout_keeps_already_fetched_discussions_as_partial() -> None:
    first = "https://elearn.nthu.edu.tw/mod/forum/view.php?id=77"
    second = "https://elearn.nthu.edu.tw/mod/forum/view.php?id=77&page=1"
    page = _FakeForumPage({
        first: '<body id="page-mod-forum-view"><a href="/mod/forum/discuss.php?d=1">已讀公告</a><a href="/mod/forum/view.php?id=77&page=1">下一頁</a></body>',
    }, timeout_url=second)
    adapter = _FixtureElearnAdapter(browser=object())
    complete, items, warnings = asyncio.run(adapter._fetch_forum_discussions(_FakeForumContext(page), first, "101"))
    assert complete is False
    assert [item.remote_id for item in items] == ["1"]
    assert warnings == ("elearn_forum_upstream_timeout",)


def test_forum_page_limit_keeps_records_and_marks_partial() -> None:
    first = "https://elearn.nthu.edu.tw/mod/forum/view.php?id=77"
    second = "https://elearn.nthu.edu.tw/mod/forum/view.php?id=77&page=1"
    page = _FakeForumPage({
        first: '<body id="page-mod-forum-view"><a href="/mod/forum/discuss.php?d=1">公告</a><a href="/mod/forum/view.php?id=77&page=1">下一頁</a></body>',
    })
    adapter = _FixtureElearnAdapter(browser=object())
    adapter.max_forum_pages = 1
    complete, items, warnings = asyncio.run(adapter._fetch_forum_discussions(_FakeForumContext(page), first, "101"))
    assert complete is False
    assert [item.remote_id for item in items] == ["1"]
    assert warnings == ("elearn_forum_page_limit",)


def test_only_explicit_moodle_empty_text_is_complete() -> None:
    assert _is_explicit_empty_catalog("No courses") is True
    assert _is_explicit_empty_catalog("You are not enrolled in any courses") is True
    assert _is_explicit_empty_catalog("載入中…") is False
    assert _is_explicit_empty_catalog("") is False


@pytest.mark.parametrize(
    ("source", "precision", "expected"),
    [
        ("2026-10-04 00:00", DatePrecision.EXACT, "2026-10-03T16:00:00+00:00"),
        ("2026/10/04 23:59", DatePrecision.EXACT, "2026-10-04T15:59:00+00:00"),
        ("2026年10月4日", DatePrecision.DATE_ONLY, "2026-10-04"),
        ("2026年 09月 10日(週四) 12:00", DatePrecision.EXACT, "2026-09-10T04:00:00+00:00"),
        ("期限未提供", DatePrecision.UNKNOWN, None),
        ("10/04 09:00", DatePrecision.UNKNOWN, None),
        ("下週二", DatePrecision.UNKNOWN, None),
    ],
)
def test_date_precision_never_invents_missing_components(source, precision, expected) -> None:
    parsed = parse_nthu_date(source)
    assert parsed.precision == precision
    actual = parsed.due_at.isoformat() if isinstance(parsed.due_at, datetime) else parsed.due_date.isoformat() if parsed.due_date else None
    assert actual == expected
    assert parsed.source_text == source


def test_invalid_calendar_date_remains_unknown() -> None:
    parsed = parse_nthu_date("2026-02-30 12:00")
    assert parsed.precision == DatePrecision.UNKNOWN
    assert parsed.due_at is None


def test_assignment_personal_submission_evidence_is_conservative() -> None:
    page = "Due date: 2026-10-04 23:59\nSubmission status: Submitted for grading\nGrading status: Not graded"
    assert _labeled_value(page, ("Due date",)) == "2026-10-04 23:59"
    assert _submission_status(page) == ("submitted", "personal_submission_status")
    assert _submission_status("Grading status: Graded") == ("unknown", None)
    assert _submission_status("繳交狀態\t已繳交，等待評分中") == ("submitted", "personal_submission_status")
    assert _submission_status("繳交狀態\n目前尚無任何作業繳交") == ("not_submitted", "personal_submission_status")


def test_draft_is_not_treated_as_submitted() -> None:
    assert _submission_status("繳交狀態：草稿（未繳交）") == ("draft", "personal_submission_status")


def test_grade_and_quiz_completion_require_personal_evidence() -> None:
    assert _grade_text("Grade: 87.5 / 100") == "87.5 / 100"
    assert _grade_text("評分狀態：尚未評分\n成績：-") is None
    assert _grade_text("評分狀態\n尚未評分") is None
    assert _quiz_status("作答狀態：已完成") == ("completed", "personal_attempt_status")
    assert _quiz_status("成績：100") == ("unknown", None)
    actual_quiz = "作答狀態\t成績 / 6.00\t回顧作答紀錄\n已經完成\n已經提交2026年 09月 22日\n這個測驗您的最後成績是6.00/6.00"
    assert _quiz_status(actual_quiz) == ("completed", "personal_attempt_status")
    assert _grade_text(actual_quiz) == "6.00/6.00"


def test_eeclass_personal_submission_status_and_course_code_labels() -> None:
    body = "課程代碼：11510CS135601\n繳交狀態：已繳交\n成績：92"
    assert _eeclass_labeled_value(body, ("課程代碼",)) == "11510CS135601"
    assert _personal_status("未繳交", "assignment") == "not_submitted"
    assert _personal_status("已繳交", "assignment") == "submitted"
    assert _personal_status("已完成", "quiz") == "completed"


def test_course_catalog_ignores_platform_tutorials_and_help_overlay():
    html = """<ul class="overlaylist"><li><a href="/course/view.php?id=99">教師指南</a></li></ul>
    <a href="/course/view.php?id=98">操作教學影片</a>
    <main><a href="/course/view.php?id=101">影片製作</a></main>"""
    records = parse_courses(html, "https://elearn.nthu.edu.tw/my/courses.php", "elearn")
    assert [(row.remote_id, row.title) for row in records] == [("101", "影片製作")]


def test_eeclass_grading_state_implies_submitted() -> None:
    assert _personal_status("尚未批改", "assignment") == "submitted"
    assert _personal_status("已批改", "assignment") == "graded"
    assert _personal_status("未繳交", "assignment") == "not_submitted"


def test_eeclass_grade_label_does_not_match_weight_row() -> None:
    assert _eeclass_labeled_value("成績比重\n計算", ("成績",)) is None
    assert _eeclass_labeled_value("成績\n95", ("成績",)) == "95"


def test_parse_eeclass_bulletin_date_infers_year():
    from datetime import datetime, timezone
    from ecourse.parsing.html import parse_eeclass_bulletin_date

    now = datetime(2026, 11, 18, 4, 0, tzinfo=timezone.utc)
    assert parse_eeclass_bulletin_date("人氣: 12, 公告日期 09-26, 課程", now).date().isoformat() == "2026-09-26"
    assert parse_eeclass_bulletin_date("公告日期 12-30", now).date().isoformat() == "2025-12-30"
    assert parse_eeclass_bulletin_date("公告日期 2026-10-06 18:30", now).hour == 18
    assert parse_eeclass_bulletin_date("沒有日期", now) is None
    assert parse_eeclass_bulletin_date("公告日期 02-30", now) is None


def test_eeclass_empty_bulletin_page_does_not_turn_navigation_into_announcements():
    from ecourse.parsing.html import parse_eeclass_activity_page

    html = (
        '<nav><a href="/course/bulletin/101">公告</a>'
        '<a href="/course/bulletin/101?type=1">上架中</a><a href="/course/bulletin/101">已下架</a></nav>'
        '<div id="fs-content">目前沒有公告</div>'
    )
    assert parse_eeclass_activity_page(html, "https://eeclass.nthu.edu.tw/course/bulletin/101", "101", "announcement") == ()


def test_nthu_current_semester_course_code_and_window_filtering():
    from datetime import date, datetime, timezone
    from ecourse.parsing.dates import current_nthu_terms, is_current_nthu_course_code, is_within_current_nthu_term

    fall_day = date(2026, 11, 23)
    assert current_nthu_terms(fall_day) == ("11510",)
    assert is_current_nthu_course_code("11510CS233601", fall_day) is True
    assert is_current_nthu_course_code("11420CS135501", fall_day) is False
    assert is_current_nthu_course_code(None, fall_day) is False
    assert is_within_current_nthu_term(datetime(2026, 9, 6, tzinfo=timezone.utc), fall_day) is True
    assert is_within_current_nthu_term(datetime(2027, 1, 15, tzinfo=timezone.utc), fall_day) is True
    assert is_within_current_nthu_term(datetime(2025, 3, 7, tzinfo=timezone.utc), fall_day) is False
    assert is_within_current_nthu_term(datetime(2026, 5, 1, tzinfo=timezone.utc), fall_day) is False
    assert is_within_current_nthu_term(None, fall_day) is True

    spring_day = date(2027, 3, 15)
    assert current_nthu_terms(spring_day) == ("11520",)
    assert is_current_nthu_course_code("11520CS233601", spring_day) is True
    assert is_current_nthu_course_code("11510CS233601", spring_day) is False


def test_elearn_forum_urls_exclude_global_overlay_and_index_links():
    from ecourse.adapters.elearn import _course_forum_urls

    html = (
        '<header><div class="overlaylist"><a href="/mod/forum/view.php?id=999">平台操作FAQ</a></div></header>'
        '<div id="region-main">'
        '<a href="/mod/forum/view.php?id=101">課程公告</a>'
        '<a href="/mod/assign/index.php?id=45050">作業</a>'
        '<a href="/mod/quiz/index.php?id=45050">測驗卷</a>'
        '<a href="/mod/assign/view.php?id=8001">Assignment 1</a>'
        '</div>'
    )
    assert _course_forum_urls(html, "https://elearn.nthu.edu.tw/course/view.php?id=45050") == [
        "https://elearn.nthu.edu.tw/mod/forum/view.php?id=101"
    ]
    parsed = parse_course_content(html, "https://elearn.nthu.edu.tw/course/view.php?id=45050", "elearn", "45050")
    assert [(item.kind, item.remote_id, item.title) for item in parsed.items] == [
        ("assignment", "8001", "Assignment 1")
    ]


def test_parse_elearn_gradebook_extracts_manual_exam_items_only():
    from ecourse.parsing.html import parse_elearn_gradebook

    html = """
    <div id="region-main">
      <table class="user-grade">
        <tbody>
          <tr class="cat_1 spacer"><td class="level1 category column-itemname"></td></tr>
          <tr>
            <th class="level2 category column-itemname"><a href="#">Exam</a></th>
            <td class="column-grade"></td>
          </tr>
          <tr>
            <th class="level3 item column-itemname"><a href="https://elearn.nthu.edu.tw/mod/assign/view.php?id=242296">作業 Assignment 1</a></th>
            <td class="column-grade">84.00</td>
            <td class="column-range">0–100</td>
          </tr>
          <tr>
            <th class="level3 item column-itemname"><a href="https://elearn.nthu.edu.tw/mod/quiz/view.php?id=242999">測驗 Quiz A</a></th>
            <td class="column-grade">90.00</td>
            <td class="column-range">0–100</td>
          </tr>
          <tr>
            <th class="level2 item column-itemname">手動項目 Presentation</th>
            <td class="column-grade">100.00</td>
            <td class="column-range">0–200</td>
          </tr>
          <tr>
            <th class="level3 item column-itemname">手動項目 Exam 1</th>
            <td class="column-grade">50.00</td>
            <td class="column-range">0–100</td>
          </tr>
          <tr>
            <th class="level3 item column-itemname">手動項目 Take-Home Exam</th>
            <td class="column-grade">-</td>
            <td class="column-range">0–100</td>
          </tr>
          <tr class="lastrow">
            <th class="level1 baggt column-itemname">彙總 課程總分</th>
            <td class="column-grade">75.00</td>
            <td class="column-range">0–100</td>
          </tr>
        </tbody>
      </table>
    </div>
    """
    items = parse_elearn_gradebook(html, "https://elearn.nthu.edu.tw/grade/report/user/index.php?id=45050", "45050")
    assert [(i.kind, i.title, i.grade_text, i.grading_status_text) for i in items] == [
        ("grade", "Presentation", "100.00 / 200", "成績簿"),
        ("grade", "Exam 1", "50.00 / 100", "成績簿"),
    ]


def test_parse_eeclass_score_page_extracts_published_scores():
    from ecourse.parsing.html import parse_eeclass_score_page

    html = """
    <div id="fs-content">
      <table>
        <thead>
          <tr>
            <th>姓名</th>
            <th>作業1 (0%)</th>
            <th>作業2 (0%)</th>
            <th>Lab1 (4%)</th>
            <th>Midterm (15%)</th>
            <th>Final (20%)</th>
            <th>等級</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>陳靖婷 115062113</td>
            <td>-</td>
            <td>不開放</td>
            <td>100</td>
            <td>100</td>
            <td>尚未批改</td>
            <td>E</td>
          </tr>
        </tbody>
      </table>
    </div>
    """
    items = parse_eeclass_score_page(html, "https://eeclass.nthu.edu.tw/course/score/33843", "33843")
    assert [(i.kind, i.title, i.grade_text, i.grading_status_text) for i in items] == [
        ("grade", "Lab1 (4%)", "100", "成績計算"),
        ("grade", "Midterm (15%)", "100", "成績計算"),
    ]


def test_elearn_catalog_waits_for_enrollments_instead_of_help_links():
    from unittest.mock import AsyncMock
    from ecourse.adapters.elearn_http import NeedsBrowser

    adapter = ElearnAdapter(None)
    help_only = """<nav><a href="/course/view.php?id=12">課程</a></nav>
        <a href="/course/view.php?id=abc">錯誤連結</a>
        <div class="overlaylist"><a href="/course/view.php?id=99">指南</a></div>
        <a href="/course/view.php?id=98">操作教學影片</a>
        <div class="d-none"><span data-region="empty-message">No courses</span></div>"""
    http = AsyncMock()
    http.get_text.return_value = (help_only, adapter.courses_url)
    with pytest.raises(NeedsBrowser):
        asyncio.run(adapter._discover_courses_http(http))
    http.get_text.return_value = (help_only + '<div data-region="empty-message">沒有課程</div>', adapter.courses_url)
    empty = asyncio.run(adapter._discover_courses_http(http))
    assert empty.complete and not empty.records


def test_elearn_catalog_uses_full_course_code_from_later_card():
    from ecourse.parsing.dates import current_nthu_terms
    code = current_nthu_terms()[0] + "CS135500"
    html = f"""<div><a href="/course/view.php?id=3">資料結構</a></div>
        <article data-course-code="{code}"><a href="/course/view.php?id=3">資料結構</a></article>"""
    courses = parse_courses(html, ElearnAdapter.courses_url, "elearn")
    assert len(courses) == 1 and courses[0].course_code == code


def test_elearn_meta_course_recovers_term_from_detail_before_filtering():
    from unittest.mock import AsyncMock
    from ecourse.adapters.elearn import _complete_course_details
    from ecourse.adapters.elearn_http import NeedsBrowser
    from ecourse.parsing.dates import current_nthu_terms, is_current_nthu_course_code

    adapter = ElearnAdapter(None)
    html = '<main><a href="/course/view.php?id=4">[元課程]普通物理…</a></main>'
    http = AsyncMock()
    http.get_text.return_value = (html, adapter.courses_url)
    with pytest.raises(NeedsBrowser):
        asyncio.run(adapter._discover_courses_http(http))
    course, = parse_courses(html, adapter.courses_url, "elearn")
    code = current_nthu_terms()[0] + "PHYS113301"
    result = _complete_course_details(course, [f"{code}-07 [元課程]普通物理B"])
    assert result.title == "[元課程]普通物理B"
    assert result.course_code == code and is_current_nthu_course_code(result.course_code)


def test_dynamic_elearn_catalog_ignores_navigation_and_marks_missing_codes_partial():
    from unittest.mock import AsyncMock
    from playwright.async_api import async_playwright
    from ecourse.adapters.base import AdapterStatus, SessionVerification
    from ecourse.parsing.dates import current_nthu_terms

    async def check():
        async with async_playwright() as driver:
            if not Path(driver.chromium.executable_path).exists():
                pytest.skip("Install Playwright Chromium for catalog tests")
            browser = await driver.chromium.launch()
            context = await browser.new_context()
            adapter = ElearnAdapter(browser, use_http=False, timeout_ms=3000)
            adapter._fetch_context = AsyncMock(return_value=context)
            adapter._verify_page = AsyncMock(return_value=SessionVerification(AdapterStatus.CONNECTED))
            code = current_nthu_terms()[0] + "PHYS113301"

            async def respond(route):
                if route.request.url == adapter.courses_url:
                    html = """<nav><a href="/course/view.php?id=12">課程</a></nav>
                    <div class="overlaylist"><a href="/course/view.php?id=99">指南</a></div>
                    <main></main><script>setTimeout(() => document.querySelector("main").innerHTML =
                    '<a href="/course/view.php?id=4">[元課程]物理…</a><a href="/course/view.php?id=5">未辨識</a>', 150)</script>"""
                else:
                    html = f"<main><h1>{code}-07 [元課程]物理學</h1></main>" if route.request.url.endswith("id=4") else "<main>無課號</main>"
                await route.fulfill(content_type="text/html; charset=utf-8", body=html)

            await context.route("**/*", respond)
            result = await adapter.discover_courses({})
            assert [(row.remote_id, row.course_code) for row in result.records] == [("4", code)]
            assert not result.complete and "elearn_course_code_incomplete" in result.warnings
            await browser.close()

    asyncio.run(check())
