import asyncio
import json
import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import sync_playwright
from sqlalchemy import inspect, select
from sqlalchemy import text as sql

import ecourse.db
from ecourse.adapters.base import CourseItem, FetchResult
from ecourse.adapters.eeclass import EeclassAdapter, _assignment_detail
from ecourse.adapters.elearn import ElearnAdapter, _grade_text
from ecourse.db.models import CourseGroup, CourseSelection, CourseSource, GradeEdit, ItemPreference, LearningItem, Owner, PlatformConnection, SyncJob, SyncScope
from ecourse.grades import GRADE_SCOPE, build_rows, clean_grade, format_number, item_key, parse_score, repeated_coursework, same_grade, split_weight, summarize
from ecourse.parsing.html import parse_eeclass_activity_page
from ecourse.services import Service
from ecourse.worker import Worker

from tests.test_web import ORIGIN, login, web  # noqa: F401  (pytest fixture)


# --- pure calculation -------------------------------------------------------

@pytest.mark.parametrize(("title", "expected"), [
    ("Midterm (15%)", ("Midterm", 15.0)),
    ("作業1（2.5％）", ("作業1", 2.5)),
    ("Lab (A) (4 %)", ("Lab (A)", 4.0)),
    ("Quiz 1 (0%)", ("Quiz 1", 0.0)),
    ("總成績", ("總成績", None)),
    ("(15%)", ("(15%)", None)),
])
def test_split_weight(title, expected):
    assert split_weight(title) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("85", (85.0, 100.0, True)),
    ("85.5 / 100", (85.5, 100.0, False)),
    ("100.00 / 200", (100.0, 200.0, False)),
    ("85 分", (85.0, 100.0, True)),
    ("85%", (85.0, 100.0, True)),
    ("A+", None), ("Completed", None), ("", None), (None, None), ("5 / 0", None), ("85abc", None),
])
def test_parse_score(text, expected):
    assert parse_score(text) == expected


def test_format_number_keeps_zeros_that_matter():
    assert [format_number(value) for value in (45.0, 100.0, 36.5, 81.111, 0.0)] == ["45", "100", "36.5", "81.11", "0"]


def grade(title, text, position=1, kind="grade"):
    return {"id": title, "kind": kind, "title": title, "grade_text": text, "remote_item_id": f"score:1:{position}:{title}"}


def test_summary_counts_only_weighted_numeric_grades():
    rows = build_rows([
        grade("Final (30%)", "A", 4), grade("Midterm (20%)", "80", 3), grade("Lab10 (10%)", "90", 2),
        grade("Lab2 (0%)", "100", 1), grade("總成績", "99", 5),
    ])
    assert [row["name"] for row in rows] == ["Lab2", "Lab10", "Midterm", "Final", "總成績"]  # school page order
    summary = summarize(rows)
    assert summary.pop("progress")["has_text_grade"]  # the Final has a weight but "A" cannot be converted
    assert summary == {"published_weight": "30", "earned": "25", "average": "83.33", "assumed_maximum": True}


def test_summary_uses_the_published_maximum():
    summary = summarize(build_rows([grade("Exam (50%)", "100 / 200")]))
    assert not summary.pop("progress")["has_text_grade"]
    assert summary == {"published_weight": "50", "earned": "25", "average": "50", "assumed_maximum": False}


def progress(*items):
    return summarize(build_rows([grade(title, text, position) for position, (title, text) in enumerate(items, 1)]))["progress"]


def test_progress_bar_splits_the_total_into_earned_lost_and_remaining():
    bar = progress(("Lab1 (5%)", "95"), ("Lab2 (5%)", "88"), ("Midterm (35%)", "81"))
    assert (bar["earned"], bar["lost"], bar["remaining"], bar["scale"]) == ("37.5", "7.5", "55", "100")
    assert bar["segments"] == [
        {"kind": "earned", "start": "0", "width": "37.5"}, {"kind": "lost", "start": "37.5", "width": "7.5"},
        {"kind": "remaining", "start": "45", "width": "55"},
    ]
    assert bar["target"] == {"lowest": 38, "default": 80, "best": "92.5"}


def test_progress_bar_edges():
    kinds = lambda bar: [segment["kind"] for segment in bar["segments"]]
    nothing_lost = progress(("Exam (40%)", "100"))
    assert kinds(nothing_lost) == ["earned", "remaining"] and nothing_lost["lost"] == "0"
    assert kinds(progress(("Exam (40%)", "0"))) == ["lost", "remaining"]
    finished = progress(("Exam (40%)", "90"), ("Final (60%)", "90"))
    assert kinds(finished) == ["earned", "lost"] and finished["target"] is None  # nothing left to plan
    ahead = progress(("Exam (95%)", "100"))
    assert ahead["target"] == {"lowest": 95, "default": 95, "best": "100"}  # the slider never starts below what is earned
    bonus = progress(("Exam (50%)", "120"))
    assert (bonus["earned"], bonus["lost"], bonus["remaining"], bonus["scale"]) == ("60", "0", "50", "110")
    assert sum(float(segment["width"]) for segment in bonus["segments"]) == pytest.approx(100, abs=.02)


@pytest.mark.parametrize(("text", "percent"), [("85", "85"), ("170.00 / 200", "85"), ("0", "0"), ("120", "100"), ("A-", None), ("Completed", None)])
def test_each_row_has_a_bar_length_only_for_numbers(text, percent):
    assert build_rows([grade("Lab", text)])[0]["percent"] == percent


def test_no_summary_without_usable_weights():
    assert summarize(build_rows([grade("Lab1 (0%)", "100"), grade("Quiz", "90", 2)])) is None
    # A category total next to its own parts adds up to more than 100%.
    assert summarize(build_rows([grade("作業 (60%)", "90"), grade("期末 (60%)", "90", 2)])) is None


def test_rows_keep_real_duplicate_columns_but_not_the_same_homework_twice():
    rows = build_rows([
        grade("Quiz (5%)", "90", 1), grade("Quiz (5%)", "80", 2),
        grade("Quiz", "90", kind="quiz"), grade("HW1", "Completed", kind="assignment"), grade("HW2", None, kind="assignment"),
    ])
    assert [(row["name"], row["grade_text"], row["from_coursework"]) for row in rows] == [
        ("Quiz", "90", False), ("Quiz", "80", False), ("HW1", "Completed", True),
    ]


# --- what each platform's grade page answered -------------------------------

SCORE_TABLE = (
    "<table><thead><tr><th>姓名</th><th>Midterm (15%)</th></tr></thead>"
    "<tbody><tr><td>測試生</td><td>{score}</td></tr></tbody></table>"
)


def eeclass_result(score_response):
    def handler(request):
        if request.url.path == "/course/score/101":
            return score_response(request)
        return httpx.Response(200, html="<html><body class='body-course'><div id='fs-content'></div></body></html>")

    state = {"cookies": [{"name": "s", "value": "v", "domain": "eeclass.nthu.edu.tw", "path": "/"}]}
    adapter = EeclassAdapter(object(), use_http=True, http_transport=httpx.MockTransport(handler))
    return asyncio.run(adapter.fetch_course(state, "101"))


def html(body):
    return lambda request: httpx.Response(200, html=f"<html><body><div id='fs-content'><div id='region-main'>{body}</div></div></body></html>")


def slow(request):
    raise httpx.ReadTimeout("slow", request=request)


@pytest.mark.parametrize(("response", "state", "reason", "count"), [
    (html(SCORE_TABLE.format(score="90")), "read", None, 1),
    (html(SCORE_TABLE.format(score="不開放")), "read", None, 0),
    (html("<p>尚無資料</p>"), "empty", None, 0),
    (lambda request: httpx.Response(403), "closed", "http_403", 0),
    (lambda request: httpx.Response(500), "failed", "http_500", 0),
    (slow, "failed", "upstream_timeout", 0),
])
def test_eeclass_reports_how_the_score_page_answered(response, state, reason, count):
    result = eeclass_result(response)
    assert (result.grade_state, result.grade_reason) == (state, reason)
    assert sum(item.kind == "grade" for item in result.records) == count
    assert result.complete is True  # a missing score page never fails the whole course


GRADEBOOK = (
    "<table class='user-grade'><tbody><tr><th class='column-itemname'>手動項目 Exam 1</th>"
    "<td class='column-grade'>{score}</td><td class='column-range'>0–100</td></tr></tbody></table>"
)


@pytest.mark.parametrize(("response", "state", "reason", "count"), [
    (html(GRADEBOOK.format(score="50.00")), "read", None, 1),
    (html(GRADEBOOK.format(score="-")), "read", None, 0),
    (html("<table><tbody><tr><td>別的表格</td></tr></tbody></table>"), "empty", None, 0),
    (lambda request: httpx.Response(404), "failed", "http_404", 0),
    (slow, "failed", "upstream_timeout", 0),
])
def test_elearn_reports_how_the_gradebook_answered(response, state, reason, count):
    def handler(request):
        if request.url.path == "/grade/report/user/index.php":
            return response(request)
        return httpx.Response(200, html="<html><body id='page-course-view-topics'><div id='region-main'></div></body></html>")

    cookies = {"cookies": [{"name": "MoodleSession", "value": "v", "domain": "elearn.nthu.edu.tw", "path": "/"}]}
    adapter = ElearnAdapter(object(), use_http=True, http_transport=httpx.MockTransport(handler))
    result = asyncio.run(adapter.fetch_course(cookies, "7"))
    assert (result.grade_state, result.grade_reason) == (state, reason)
    assert sum(item.kind == "grade" for item in result.records) == count


def edit(weight=None, grade_text=None, seen=None, name=None):
    return {"name": name, "weight": weight, "grade_text": grade_text, "school_grade_text": seen}


def test_own_weights_replace_the_school_weights_by_name():
    items = [grade("Lab (0%)", "90", 1), grade("Lab (0%)", "70", 2), grade("Midterm (20%)", "80", 3), grade("期末考", "60", 4, kind="quiz")]
    rows = build_rows(items, {"2:lab": edit(10.0), "1:midterm": edit(0.0), "1:期末考": edit(30.5), "1:已經不在的項目": edit(50.0)})
    assert [(row["key"], row["weight_text"], row["school_weight_text"], row["custom_weight_text"]) for row in rows] == [
        ("1:lab", "0", "0", None), ("2:lab", "10", "0", "10"), ("1:midterm", "0", "20", "0"), ("1:期末考", "30.5", None, "30.5"),
    ]
    summary = summarize(rows)
    assert (summary["published_weight"], summary["earned"]) == ("40.5", "25.3")  # 7 from the second Lab, 18.3 from the final

    moved = [grade("新的一欄 (0%)", "50", 1)]  # the teacher inserted a column, so every later remote id changed
    for position, item in enumerate(items[:3], 2):
        moved.append({**item, "id": "new", "remote_item_id": f"score:1:{position}:{item['title']}"})
    assert {row["key"]: row["weight_text"] for row in build_rows(moved, {"2:lab": edit(10.0)})}["2:lab"] == "10"


def test_own_grade_is_used_but_the_school_grade_is_kept():
    items = [grade("Midterm (50%)", "81")]
    row = build_rows(items, {"1:midterm": edit(grade_text="90", seen="81")})[0]
    assert (row["grade_text"], row["school_grade_text"], row["custom_grade_text"], row["percent"]) == ("90", "81", "90", "90")
    assert row["school_changed"] is False and summarize([row])["earned"] == "45"

    items[0]["grade_text"] = "85"  # the teacher corrected it afterwards
    row = build_rows(items, {"1:midterm": edit(grade_text="90", seen="81")})[0]
    assert row["school_changed"] is True and row["grade_text"] == "90"  # the owner's value stays until they choose

    items[0]["grade_text"] = "90.0"  # now both agree, so there is nothing left to choose
    row = build_rows(items, {"1:midterm": edit(grade_text="90", seen="81")})[0]
    assert row["school_changed"] is False and row["custom_grade_text"] is None


def test_added_item_merges_with_the_school_item_of_the_same_name():
    own = {"1:final exam": edit(30.0, name="Final Exam"), "1:report": edit(20.0, "88", name="Report")}
    rows = build_rows([grade("Midterm (50%)", "80")], own)
    assert [(row["name"], row["added"], row["grade_text"]) for row in rows] == [("Midterm", False, "80"), ("Final Exam", True, None), ("Report", True, "88")]
    summary = summarize(rows)  # an item without a grade still counts as unpublished
    assert (summary["published_weight"], summary["progress"]["remaining"], summary["progress"]["has_text_grade"]) == ("70", "30", False)

    rows = build_rows([grade("Midterm (50%)", "80"), grade("Final  exam (30%)", "70", 2), grade("Report", "60", 3)], own)
    assert [(row["name"], row["added"], row["grade_text"], row["school_changed"]) for row in rows] == [
        ("Midterm", False, "80", False), ("Final  exam", False, "70", False), ("Report", False, "88", True),
    ]


def test_grade_text_typed_by_the_owner():
    assert item_key("  Final   EXAM ") == "1:final exam" and item_key("Lab", 2) == "2:lab"
    assert clean_grade(" 83 ", "81") == "83" and clean_grade("83", None) == "83"
    assert clean_grade("45", "40.00 / 50") == "45 / 50"  # a bare number keeps the school's maximum
    assert clean_grade("9/10", "40 / 50") == "9/10" and clean_grade("90%", "40 / 50") == "90%"
    for text in ("A+", "", "-5", "8 3", "5/0", "1e9"):
        assert clean_grade(text, "81") is None
    assert same_grade("81", "81.00 / 100") and same_grade("A+", "A+ ") and not same_grade("81", "82") and not same_grade("81", None)


def homework(title, weight, text=None, due=None, kind="assignment"):
    return {"id": title, "kind": kind, "title": title, "grade_text": text, "grade_weight": weight, "due_at": due, "remote_item_id": title}


def test_homework_weight_is_used_and_unscored_homework_is_listed():
    rows = build_rows([
        homework("HW2", 20.0, due="2026-12-06T15:59:00+00:00"), homework("HW1", 15.0, "90", "2026-10-06T10:30:00+00:00"),
        homework("沒寫比重", None), homework("期末專案", 30.0), homework("小考", 5.0, "80", "2026-11-01T00:00:00+00:00", "quiz"),
    ])
    assert [(row["name"], row["weight_text"], row["grade_text"]) for row in rows] == [
        ("HW1", "15", "90"), ("小考", "5", "80"), ("HW2", "20", None), ("期末專案", "30", None),  # by deadline
    ]
    summary = summarize(rows)
    assert (summary["published_weight"], summary["earned"], summary["progress"]["remaining"]) == ("20", "17.5", "80")


def test_homework_weight_is_not_counted_twice():
    # The grade page often lists the same homework under another name.
    items = [grade("作業一 (10%)", "90"), homework("Homework 1", 10.0, "85"), homework("Homework 2", 10.0)]
    assert [(row["name"], row["weight_text"]) for row in build_rows(items)] == [("作業一", "10"), ("Homework 1", None)]
    assert summarize(build_rows(items))["published_weight"] == "10"
    # What the owner typed is never hidden by that rule.
    assert build_rows(items, {"1:homework 2": edit(5.0, "70")})[2]["grade_text"] == "70"
    # A grade page without usable weights does not stop the homework weights.
    items[0] = grade("作業一 (0%)", "90")
    assert [row["weight_text"] for row in build_rows(items)] == ["0", "10", "10"]
    # Same name twice: the one with a score is listed.
    assert [row["grade_text"] for row in build_rows([homework("HW", 10.0, None, "2026-10-01"), homework("HW", 10.0, "70", "2026-11-01")])] == ["70"]


def test_same_quiz_under_another_name_is_listed_once():
    # eeclass lists a quiz on its quiz page and again on the score page, often in another language.
    items = [
        grade("第一次測驗 (20%)", "85", 1), grade("第二次測驗 (20%)", "70", 2), grade("平時成績", "85", 3),
        homework("Quiz 1", 20.0, "85", kind="quiz"), homework("Quiz 2", 20.0, "70.00 / 100", kind="quiz"),
    ]
    assert repeated_coursework(items) == {"Quiz 1", "Quiz 2"}
    rows = build_rows(items)
    assert [(row["name"], row["weight_text"]) for row in rows] == [("第一次測驗", "20"), ("第二次測驗", "20"), ("平時成績", None)]
    assert summarize(rows)["earned"] == "31"  # 17 + 14, each quiz once
    # What the owner typed on the quiz page's entry stays visible.
    assert [row["name"] for row in build_rows(items, {"1:quiz 1": edit(grade_text="95")})][-1] == "Quiz 1"


@pytest.mark.parametrize(("page", "quiz"), [
    (("第一次測驗 (20%)", "85"), ("Quiz 1", 20.0, "84")),  # another score
    (("第一次測驗 (20%)", "85"), ("Quiz 1", 10.0, "85")),  # another weight
    (("第一次測驗 (20%)", "85"), ("Quiz 1", None, "85")),  # no weight to compare
    (("第一次測驗 (0%)", "85"), ("Quiz 1", 0.0, "85")),  # 0% says nothing about which quiz it is
    (("第一次測驗", "85"), ("Quiz 1", 20.0, "85")),
    (("第一次測驗 (20%)", "85"), ("Quiz 1", 20.0, None)),  # not scored yet
])
def test_quizzes_that_may_differ_are_never_merged(page, quiz):
    assert repeated_coursework([grade(*page), homework(*quiz, kind="quiz")]) == set()


def test_each_score_column_hides_at_most_one_quiz():
    quizzes = [homework("Quiz 1", 10.0, "100", kind="quiz"), homework("Quiz 2", 10.0, "100", kind="quiz")]
    assert len(repeated_coursework([grade("第一次測驗 (10%)", "100"), *quizzes])) == 1
    # A column already matched by name cannot hide a second quiz.
    assert repeated_coursework([grade("Quiz 1 (10%)", "100"), *quizzes]) == {"Quiz 1"}


def test_school_total_is_listed_last_and_never_counted():
    own = {"1:report": edit(20.0, "88", name="Report")}
    items = [grade("總成績", "78", 1), grade("Midterm (30%)", "80", 2), grade("平時成績", "85", 3), homework("HW1", None, "90")]
    rows = build_rows(items, own)
    assert [(row["name"], row["is_total"]) for row in rows] == [
        ("Midterm", False), ("平時成績", False), ("HW1", False), ("Report", False), ("總成績", True),
    ]
    assert summarize(rows)["published_weight"] == "50"
    # Only a whole-column name without a weight is a total, and an edited one keeps showing what was typed.
    for items, edits in (
        ([grade("Total quiz score", "78")], {}), ([grade("總成績 (100%)", "78")], {}), ([homework("總成績", None, "78")], {}),
        ([grade("總成績", "78")], {"1:總成績": edit(40.0)}), ([grade("總成績", "78")], {"1:總成績": edit(grade_text="80", seen="78")}),
    ):
        assert [row["is_total"] for row in build_rows(items, edits)] == [False]


def test_own_grade_on_homework_the_school_has_not_scored():
    rows = build_rows([homework("HW1", 20.0)], {"1:hw1": edit(grade_text="90")})
    assert (rows[0]["grade_text"], rows[0]["school_grade_text"], rows[0]["school_changed"]) == ("90", None, False)
    assert build_rows([homework("HW1", 20.0, "85")], {"1:hw1": edit(grade_text="90")})[0]["school_changed"] is True


@pytest.mark.parametrize(("field", "weight"), [
    ("成績比重\n20%", 20.0), ("成績比重\t12.5 %", 12.5), ("成績比重：20％", 20.0), ("成績比重\n0%", 0.0),
    ("成績比重\n-", None), ("成績比重\n\n評分方式\n直接打分數", None), ("成績比重\n250%", None), ("說明\n本次成績比重很高，佔 50%", None), ("", None),
])
def test_homework_page_weight(field, weight):
    item = CourseItem("1", "assignment", "HW", "https://eeclass.nthu.edu.tw/course/homework/1")
    text = f"類型\n個人作業\n繳交期限\n2026-12-06\n已繳交\n125人\n{field}\n評分方式\n直接打分數\n說明\n作業說明"
    detail = _assignment_detail(item, text, "狀態: 已繳交").records[0]
    assert detail.grade_weight == weight and detail.grade_text is None


# --- scores shown on eeclass homework and quiz lists ------------------------

EXAM_LIST = (Path(__file__).parent / "fixtures/platforms/eeclass_exam_list.html").read_text(encoding="utf-8")
EMPTY_ROW = '<tr id="noData" role="noData"><td class="td text-center"> Fixture text </td></tr>'


def exam_list(*scores):
    """The real (de-identified) quiz list page with invented rows put into its table."""
    rows = ""
    for number, value in enumerate(scores, 1):
        rows += (
            f'<tr><td>{number}</td><td><div><a href="/course/exam/{number}"><span>Quiz {number}</span></a></div></td>'
            f"<td>2026-11-0{number} 10:00</td><td><div>{value}</div></td></tr>"
        )
    assert EXAM_LIST.count(EMPTY_ROW) == 1
    return EXAM_LIST.replace(EMPTY_ROW, rows)


@pytest.mark.parametrize(("shown", "grade_text", "status"), [
    ("85", "85", "graded"), ("<a href='#'> 85.5 </a>", "85.5", "graded"), ("17 / 20", "17 / 20", "graded"),
    ("0", "0", "graded"), ("A-", "A-", "graded"),
    ("", "", "unknown"), ("-", "", "unknown"), ("未公布", "", "unknown"), ("2026-12-25 公布", "", "unknown"), ("10:30", "", "unknown"),
])
def test_quiz_score_is_read_from_the_list_page(shown, grade_text, status):
    items = parse_eeclass_activity_page(exam_list("70", shown), "https://eeclass.nthu.edu.tw/course/examList/101", "101", "quiz")
    assert [(item.remote_id, item.title) for item in items] == [("1", "Quiz 1"), ("2", "Quiz 2")]
    assert items[0].grade_text == "70"
    assert (items[1].grade_text, items[1].remote_status) == (grade_text, status)


def test_list_score_needs_a_matching_column_and_survives_a_menu_link():
    link = '<a href="/course/exam/1">Quiz 1</a>'
    parse = lambda body: parse_eeclass_activity_page(f"<html><body>{body}</body></html>", "https://eeclass.nthu.edu.tw/course/examList/101", "101", "quiz")[0]
    table = f"<table><thead><tr><th>標題</th><th>分數</th></tr></thead><tbody><tr><td>{link}</td><td>85</td></tr></tbody></table>"
    assert parse(f"<nav>{link}</nav>{table}").grade_text == "85"
    assert parse(table.replace("分數", "人數")).grade_text is None
    assert parse(table.replace("<td>85</td>", "<td>1</td><td>85</td>")).grade_text is None  # columns do not line up
    assert parse(f"<nav>{link}</nav>").grade_text is None


def test_homework_list_score_does_not_claim_pending_work_is_ungraded():
    body = (
        "<table><thead><tr><th>作業</th><th>分數</th></tr></thead><tbody>"
        "<tr><td><a href='/course/homework/1'>HW1</a></td><td>92</td></tr>"
        "<tr><td><a href='/course/homework/2'>HW2</a></td><td>尚未批改</td></tr></tbody></table>"
    )
    items = parse_eeclass_activity_page(body, "https://eeclass.nthu.edu.tw/course/homeworkList/101", "101", "assignment")
    assert [(item.grade_text, item.remote_status) for item in items] == [("92", "graded"), (None, "unknown")]


def test_detail_page_keeps_the_list_score():
    def detail(item, text):
        return _assignment_detail(item, text, None).records[0]

    quiz = CourseItem(remote_id="1", kind="quiz", title="Quiz 1", url="https://eeclass.nthu.edu.tw/course/exam/1", remote_status="graded", grade_text="85")
    kept = detail(quiz, "截止時間: 2026-11-01 10:00\n說明: 期中")
    assert (kept.grade_text, kept.remote_status) == ("85", "graded") and kept.due_at is not None
    assert detail(quiz, "狀態: 未繳交").remote_status == "not_submitted"
    assert detail(replace(quiz, grade_text="", remote_status="unknown"), "成績: 85").grade_text is None
    homework = CourseItem(remote_id="1", kind="assignment", title="HW", url="https://eeclass.nthu.edu.tw/course/homework/1")
    report = _assignment_detail(homework, "說明", "狀態: 已繳交\n成績: 85").records[0]
    assert (report.grade_text, report.remote_status) == ("85", "graded")  # no list score: read from the report page


@pytest.mark.parametrize("description", ["Score breakdown\nPart A 50%", "Score breakdown: 50/50", "Score weighting\n10%", "Score: 100", "成績比重\n10%"])
def test_homework_description_is_never_a_grade(description):
    homework = CourseItem(remote_id="1", kind="assignment", title="HW", url="https://eeclass.nthu.edu.tw/course/homework/1")
    item = _assignment_detail(homework, f"繳交期限\n2026-11-01 10:00\n{description}", None).records[0]
    assert item.grade_text is None and item.remote_status == "unknown" and item.due_at is not None


@pytest.mark.parametrize(("report", "grade"), [
    ("Score\n85", "85"), ("Score: 85.5", "85.5"), ("Score\t17 / 20\t好", "17 / 20"), ("成績 90 分", "90 分"), ("Grade\nA-", "A-"), ("Score A", "A"),
    ("Score breakdown\n50%", None), ("Score\nComment", None), ("Score\n-", None), ("成績\n尚未評分", None), ("Score\n2026-12-25", None),
])
def test_report_page_grade_must_look_like_a_score(report, grade):
    homework = CourseItem(remote_id="1", kind="assignment", title="HW", url="https://eeclass.nthu.edu.tw/course/homework/1")
    item = _assignment_detail(homework, "說明", f"狀態\n已繳交\n{report}").records[0]
    assert (item.grade_text, item.remote_status) == (grade, "graded" if grade else "submitted")


@pytest.mark.parametrize(("text", "grade"), [
    ("Grade to pass: 5.00 out of 10.00", None), ("成績狀態\n尚未評分", None), ("Graded\nYes", None), ("Grade\n-", None),
    ("Grade\t85.00 / 100.00", "85.00 / 100.00"), ("Grade\nSatisfactory", "Satisfactory"), ("Your final grade is 85.00", "85.00"), ("你的最終成績為 85", "85"),
])
def test_elearn_grade_label_is_not_a_prefix(text, grade):
    assert _grade_text(text) == grade


# --- storing grades across syncs --------------------------------------------

def add_course(session, owner_id, connection_id, name, *, state="selected", code=None):
    group = CourseGroup(owner_id=owner_id, display_name=name, course_code=code)
    source = CourseSource(owner_id=owner_id, connection_id=connection_id, remote_course_id=name, title=name)
    session.add_all((group, source)); session.flush()
    session.add(CourseSelection(owner_id=owner_id, group_id=group.id, source_id=source.id, selection_state=state, preference_version=1))
    session.flush()
    return group.id, source.id


def score(position, title, value):
    return CourseItem(
        remote_id=f"score:1:{position}:{title}", kind="grade", title=title, grade_text=value,
        url="https://eeclass.nthu.edu.tw/course/score/1", remote_status="graded", status_evidence="gradebook",
    )


@pytest.fixture
def sync(backend):
    """Run one sync whose only course answers with the given FetchResult."""
    settings, db, owner = backend
    service = Service(settings)
    credential = service.save_credentials(owner.id, "account-a", "secret-a")
    public = service.connect(owner.id, "eeclass", credential["id"])
    with db.session() as session:
        _group_id, source_id = add_course(session, owner.id, public["connection"]["id"], "課程")
        session.add(LearningItem(owner_id=owner.id, source_course_id=source_id, remote_item_id="hw", kind="assignment", title="作業"))

    def run(result):
        service.enqueue_sync(owner.id, "eeclass")
        worker = Worker(settings, worker_id="worker")
        job = worker.claim_job()

        class Adapter:
            async def fetch_course(self, storage_state, remote_id):
                if isinstance(result, Exception):
                    raise result
                return result

        asyncio.run(worker._fetch_selected(job.id, Adapter(), {}))
        with db.session() as session:
            row = session.get(SyncJob, job.id)
            row.state, row.lease_owner, row.lease_until = "succeeded", None, None
            titles = sorted(session.scalars(select(LearningItem.title).where(LearningItem.kind == "grade")))
            scans = session.scalars(select(SyncScope).where(SyncScope.scope_type == GRADE_SCOPE)).all()
            assert len(scans) <= 1  # one current answer per course, not one per hourly sync
            assert session.scalar(select(LearningItem).where(LearningItem.remote_item_id == "hw")) is not None
            return titles, json.loads(scans[0].warnings) if scans else None

    return run


def test_grades_follow_the_school_page_when_the_teacher_changes_columns(sync):
    before = FetchResult((score(1, "Lab1 (4%)", "90"), score(2, "Midterm (15%)", "80")), (), True, grade_state="read")
    assert sync(before) == (["Lab1 (4%)", "Midterm (15%)"], ["read"])

    inserted = FetchResult((score(1, "Lab1 (4%)", "90"), score(2, "Lab2 (4%)", "70"), score(3, "Midterm (15%)", "80")), (), True, grade_state="read")
    assert sync(inserted) == (["Lab1 (4%)", "Lab2 (4%)", "Midterm (15%)"], ["read"])

    hidden = FetchResult((score(1, "Lab1 (4%)", "90"),), (), True, grade_state="read")
    assert sync(hidden) == (["Lab1 (4%)"], ["read"])
    assert sync(FetchResult((), (), True, grade_state="read")) == ([], ["read"])


@pytest.mark.parametrize(("answer", "outcome"), [
    (FetchResult((), (), True, grade_state="failed", grade_reason="upstream_timeout"), ["failed", "upstream_timeout"]),
    (FetchResult((), (), True, grade_state="closed", grade_reason="http_403"), ["closed", "http_403"]),
    (FetchResult((), (), True, grade_state="empty"), ["empty"]),
    (FetchResult((), (), False, ("session_expired",)), ["failed", "session_expired"]),
    (RuntimeError("boom"), ["failed", "course_refresh_failed"]),
])
def test_unreadable_grade_page_never_erases_stored_grades(sync, answer, outcome):
    sync(FetchResult((score(1, "Lab1 (4%)", "90"),), (), True, grade_state="read"))
    assert sync(answer) == (["Lab1 (4%)"], outcome)


def test_list_scores_update_without_losing_the_due_date(backend):
    settings, db, owner = backend
    service = Service(settings)
    credential = service.save_credentials(owner.id, "account-a", "secret-a")
    public = service.connect(owner.id, "eeclass", credential["id"])
    due = datetime(2026, 11, 1, 2, tzinfo=UTC)
    with db.session() as session:
        _group_id, source_id = add_course(session, owner.id, public["connection"]["id"], "示範課程")
        session.add_all([
            LearningItem(owner_id=owner.id, source_course_id=source_id, remote_item_id="1", kind="quiz", title="Quiz 1", remote_status="unknown", due_at=due, date_precision="exact"),
            LearningItem(owner_id=owner.id, source_course_id=source_id, remote_item_id="2", kind="assignment", title="HW", remote_status="not_submitted", due_at=due, date_precision="exact"),
        ])
    service.enqueue_sync(owner.id, "eeclass")
    worker = Worker(settings, worker_id="worker")
    job = worker.claim_job()

    def listing(remote_id, kind, score):
        item = CourseItem(remote_id=remote_id, kind=kind, title="x", url="https://eeclass.nthu.edu.tw/course/exam/1", grade_text=score, remote_status="graded" if score else "unknown")
        asyncio.run(worker._commit_content(job.id, source_id, [{"item": item, "content_text": None, "published_at": None}], complete=False, warnings=[]))
        with db.session() as session:
            row = session.scalar(select(LearningItem).where(LearningItem.remote_item_id == remote_id))
            assert row.due_at.replace(tzinfo=UTC) == due and row.date_precision == "exact"
            return row.grade_text, row.remote_status

    assert listing("1", "quiz", "85") == ("85", "graded")
    assert listing("1", "quiz", "90") == ("90", "graded")  # regraded
    assert listing("1", "quiz", "") == (None, "unknown")  # withdrawn by the teacher
    assert listing("2", "assignment", "0") == ("0", "not_submitted")  # a zero does not mean it was handed in


def test_homework_weight_is_saved_and_kept_when_a_page_cannot_be_read(sync, backend):
    _settings, db, _owner = backend

    def stored():
        with db.session() as session:
            return session.scalar(select(LearningItem.grade_weight).where(LearningItem.remote_item_id == "hw"))

    item = CourseItem("hw", "assignment", "作業", "https://eeclass.nthu.edu.tw/course/homework/1")
    sync(FetchResult((replace(item, grade_weight=20.0),), ("assignment",), True))
    assert stored() == 20
    sync(FetchResult((item,), ("assignment",), True))
    assert stored() == 20
    sync(FetchResult((replace(item, grade_weight=0.0),), ("assignment",), True))  # the teacher changed it
    assert stored() == 0


# --- the page ---------------------------------------------------------------

def seed_page(db, owner):
    with db.session() as session:
        # Signing in already prepares an eeclass connection for that owner.
        connection = session.scalar(select(PlatformConnection).where(
            PlatformConnection.owner_id == owner.id, PlatformConnection.platform == "eeclass",
        ))
        if connection is None:
            connection = PlatformConnection(owner_id=owner.id, platform="eeclass", auth_state="connected", generation=1)
            session.add(connection); session.flush()
        job = SyncJob(owner_id=owner.id, connection_id=connection.id, generation=1, state="succeeded")
        session.add(job); session.flush()

        def course(name, state, items=(), selection="selected"):
            group_id, source_id = add_course(session, owner.id, connection.id, name, state=selection)
            for position, (kind, title, text) in enumerate(items, 1):
                session.add(LearningItem(
                    owner_id=owner.id, source_course_id=source_id, remote_item_id=f"score:1:{position}:{title}",
                    kind=kind, title=title, remote_status="graded", grade_text=text,
                ))
            if state:
                session.add(SyncScope(job_id=job.id, course_source_id=source_id, scope_type=GRADE_SCOPE, warnings=json.dumps([state])))
            return group_id

        return {
            "weighted": course("作業系統", "read", [("grade", "Midterm (20%)", "80"), ("grade", "Lab1 (10%)", "90")]),
            "stale": course("線性代數", "failed", [("grade", "期中考", "77")]),
            "homework": course("機率", "closed", [("assignment", "HW1", "Completed"), ("assignment", "HW2", None), ("quiz", "期中測驗", "88")]),
            "none": course("歷史", "read"),
            "closed": course("體育", "closed"),
            "failed": course("化學", "failed"),
            "unchecked": course("物理", None),
            "disabled": course("停用課", "read", [("grade", "不該出現", "1")], "disabled"),
        }


def section(page, name):
    """The HTML of the one panel that mentions ``name``."""
    panels = [panel for panel in re.split(r"(?=<section )", page) if name in panel]
    assert len(panels) == 1, name
    return panels[0]


def test_grades_page_shows_every_course(web):  # noqa: F811
    client, _settings, db, owner = web
    assert client.get("/grades", follow_redirects=False).headers["location"] == "/login"
    login(client)
    groups = seed_page(db, owner)
    page = client.get("/grades").text

    assert page.count('class="active" href="/grades"') == 2  # sidebar and mobile menu
    weighted = section(page, "作業系統")
    assert re.search(r"已公布成績比重</dt><dd>30%", weighted)
    assert re.search(r"目前加權得分</dt><dd>25 ", weighted)
    assert re.search(r"已公布部分平均</dt><dd>83.33", weighted)
    assert weighted.index("Midterm") < weighted.index("Lab1") and "比重 20%" in weighted
    assert f'href="/courses/{groups["weighted"]}/grades"' in weighted and "這次沒有讀到" not in weighted
    # Only the summary is visible at first: every score sits in a closed <details>.
    before, details = re.split(r'<details class="grade-details" id="[^"]+">', weighted)
    assert "已公布部分平均" in before and 'class="grade"' not in before
    assert re.search(r"成績明細</span><small>2 項</small></summary>", details)
    assert details.index("</summary>") < details.index("Midterm") < details.index("Lab1") < details.index("</details>")
    assert len(re.findall(r'<details class="grade-details" id="[^"]+">', page)) == 3  # one per course with grades, all closed

    stale = section(page, "線性代數")
    assert "77" in stale and "以下是之前抓到的成績" in stale and "沒有可以計算的比重" in stale
    homework = section(page, "機率")
    assert "Completed" in homework and "作業成績" in homework and "HW2" not in homework
    assert re.search(r"期中測驗</strong></a><small>測驗成績</small></div><svg class=\"grade-meter\".*?width=\"88%\".*?</svg><span class=\"grade\">88<", homework)
    assert re.search(r"作業成績</small></div><span class=\"grade\">Completed<", homework)  # text grades have no bar
    assert "grade-progress" not in homework and "data-grade-goal" not in homework  # no weights, no total
    assert "之前抓到的成績" not in homework  # nothing here came from the closed grade page

    waiting = section(page, "還沒有成績的課程")
    for name, message in (("歷史", "老師還沒公布成績"), ("體育", "沒有開放這門課的成績頁"), ("化學", "這次沒有讀到成績頁"), ("物理", "還沒檢查過成績頁")):
        assert re.search(f"{name}</strong></a><small>[^<]*{message}", waiting)
    assert "停用課" not in page and "不該出現" not in page
    assert "沒有寫滿分的成績，計算時當成滿分 100" not in page
    assert "比重加起來是 100%" in page

    assert re.search(r'<rect class="earned" x="0%" width="25%"', weighted) and re.search(r'<rect class="remaining" x="30%" width="70%"', weighted)
    for label in ("已拿到 25<", "已失去 5<", "還沒公布 70<"):
        assert f"</i>{label}" in weighted  # the numbers are readable without the colours
    assert 'data-earned="25" data-remaining="70" data-scale="100" data-best="95" hidden' in weighted
    assert "還沒公布的成績，平均要 {needed} 分" in weighted  # grades.js fills in the numbers
    assert 'min="25" max="100" step="1" value="80"' in weighted
    assert 'style="' not in page  # inline styles are blocked by the content security policy
    script = re.search(r'<script src="(/static/[0-9a-f]+/grades.js)" defer>', page)
    assert script and client.get(script.group(1)).status_code == 200


def test_grade_detail_returns_to_the_grades_page(web):  # noqa: F811
    client, _settings, db, owner = web
    login(client)
    seed_page(db, owner)
    link = re.search(r'href="(/items/[^"]+\?back=/grades)"', client.get("/grades").text).group(1)
    detail = client.get(link).text
    assert 'href="/grades"' in detail and 'class="active" href="/grades"' in detail


def test_same_quiz_is_listed_once_on_both_grade_pages(web):  # noqa: F811
    client, _settings, db, owner = web
    login(client)
    group = seed_page(db, owner)["weighted"]  # its score page has "Midterm (20%)" with 80
    with db.session() as session:
        source_id = session.scalar(select(CourseSelection.source_id).where(CourseSelection.group_id == group))
        for remote_id, title, text in (("1", "期中測驗", "80"), ("2", "課堂測驗", "61")):
            session.add(LearningItem(
                owner_id=owner.id, source_course_id=source_id, remote_item_id=remote_id, kind="quiz",
                title=title, remote_status="graded", grade_text=text, grade_weight=20.0,
            ))
    for page in (section(client.get("/grades").text, "作業系統"), client.get(f"/courses/{group}/grades").text):
        assert "Midterm" in page and "期中測驗" not in page  # the same quiz, already on the score page
        assert "課堂測驗" in page and "Lab1" in page  # everything else stays
    assert "期中測驗" in client.get(f"/courses/{group}/assignments").text  # still listed as a quiz


def test_school_total_row_has_no_weight_note(web):  # noqa: F811
    client, _settings, db, owner = web
    headers = login(client)
    group = seed_page(db, owner)["weighted"]
    with db.session() as session:
        source_id = session.scalar(select(CourseSelection.source_id).where(CourseSelection.group_id == group))
        for position, title, text in ((0, "總成績", "25"), (3, "平時成績", "70")):
            session.add(LearningItem(
                owner_id=owner.id, source_course_id=source_id, remote_item_id=f"score:1:{position}:{title}",
                kind="grade", title=title, remote_status="graded", grade_text=text,
            ))
    page = section(client.get("/grades").text, "作業系統")
    details, dialog = page.split("<dialog", 1)
    assert details.index("Midterm") < details.index("平時成績") < details.index("學校公布總成績")
    assert re.search(r"平時成績</strong></a><small>沒有標示比重</small>", details)
    assert re.search(r"學校公布總成績</strong></a></div>", details)  # no note under it
    assert "平時成績" in dialog and "總成績" not in dialog  # it is a result, so there is nothing to fill in
    client.put("/api/v1/settings/language", headers=headers, json={"locale": "en"})
    assert "Total published by the school" in client.get("/grades").text


def test_grades_page_is_private_to_its_owner_and_translated(web):  # noqa: F811
    client, _settings, db, owner = web
    headers = login(client)
    with db.session() as session:
        other = Owner(login_name="someone-else")
        session.add(other); session.flush()
        session.expunge(other)
    seed_page(db, other)
    empty = client.get("/grades").text
    assert "還沒有可以統計的課程" in empty and "作業系統" not in empty

    seed_page(db, owner)
    client.put("/api/v1/settings/language", headers=headers, json={"locale": "en"})
    page = client.get("/grades").text
    assert "Published weight" in page and "Courses without grades yet" in page
    assert "Your unpublished grades need to average {needed}" in page and "還沒公布的成績" not in page
    visible = re.sub(r"<[^>]+>", " ", page[page.index("<main>"):page.index("</main>")])
    for name in ("作業系統", "線性代數", "機率", "歷史", "體育", "化學", "物理", "期中考", "期中測驗"):
        visible = visible.replace(name, "")
    assert not re.findall(r"[\u4e00-\u9fff]+", visible)  # every interface string has an English version


# --- grades the owner edits ------------------------------------------------

def item(key=None, grade=None, weight=None, name=None, school_grade=None):  # noqa: F811
    return {"key": key, "name": name, "grade": grade, "weight": weight, "school_grade": school_grade}


def save(client, headers, group_id, *items, removed=()):
    return client.put(f"/api/v1/courses/{group_id}/grade-edits", headers=headers, json={"items": list(items), "removed": list(removed)})


def saved(db):
    with db.session() as session:
        return {record.item_key: (record.name, record.weight, record.grade_text, record.school_grade_text) for record in session.scalars(select(GradeEdit))}


def school_grades(db):
    with db.session() as session:
        return sorted((record.title, record.grade_text or "") for record in session.scalars(select(LearningItem)))


def test_own_weights_give_a_course_its_progress_bar(web):  # noqa: F811
    client, _settings, db, owner = web
    headers = login(client)
    group_id = seed_page(db, owner)["homework"]
    before = section(client.get("/grades").text, "機率")
    assert "按「編輯成績」填上" in before and "grade-progress" not in before
    assert 'data-key="1:期中測驗" data-school-grade="88" data-school-weight="" data-seen-grade=""' in before

    assert save(client, headers, group_id, item("1:期中測驗", weight=30), item("1:hw1")).json()["data"]["total"] == 30
    after = section(client.get("/grades").text, "機率")
    assert "已拿到 26.4<" in after and "還沒公布 70<" in after and "測驗成績 · 自己填的比重 30%<" in after
    assert save(client, headers, group_id, item("1:期中測驗", weight=25.554)).status_code == 200
    assert saved(db) == {"1:期中測驗": (None, 25.55, None, None)}  # kept to two decimals
    assert save(client, headers, group_id, item("1:期中測驗")).status_code == 200
    assert saved(db) == {} and "grade-progress" not in section(client.get("/grades").text, "機率")


def test_editing_a_grade_never_changes_the_school_data(web):  # noqa: F811
    client, _settings, db, owner = web
    headers = login(client)
    group_id = seed_page(db, owner)["weighted"]
    original = school_grades(db)
    # A value equal to the school's is not stored, so it keeps following the school page.
    assert save(client, headers, group_id, item("1:midterm", "90", 20, school_grade="80"), item("1:lab1", "90.0", 15)).status_code == 200
    assert saved(db) == {"1:midterm": (None, None, "90", "80"), "1:lab1": (None, 15, None, None)}
    weighted = section(client.get("/grades").text, "作業系統")
    assert "<small>比重 20% · 自己改的成績，學校是 80</small>" in weighted and "<small>自己填的比重 15%</small>" in weighted
    assert '<span class="grade">90</span>' in weighted and "已拿到 31.5<" in weighted  # 90 x 20% + 90 x 15%
    assert "學校的成績已更新" not in weighted
    assert school_grades(db) == original
    assert client.get("/courses/" + group_id + "/grades").text.count("80") >= 1  # the course page still shows the school's grade


def test_owner_chooses_when_the_school_updates_an_edited_grade(web):  # noqa: F811
    client, _settings, db, owner = web
    headers = login(client)
    group_id = seed_page(db, owner)["weighted"]
    save(client, headers, group_id, item("1:midterm", "90", 25, school_grade="80"))
    with db.session() as session:
        session.scalar(select(LearningItem).where(LearningItem.title == "Midterm (20%)")).grade_text = "85"
    page = section(client.get("/grades").text, "作業系統")
    assert "學校的成績已更新為 85，你填的是 90。" in page and 'data-mine="90" data-weight="25" data-school-grade="85"' in page
    assert 'data-seen-grade="80"' in page

    # Saving something else from the dialog must not answer the question for the owner.
    save(client, headers, group_id, item("1:midterm", "90", 25, school_grade="80"), item("1:lab1", "95", school_grade="90"))
    assert "學校的成績已更新為 85" in client.get("/grades").text

    save(client, headers, group_id, item("1:midterm", "90", 25, school_grade="85"))  # keep mine
    page = section(client.get("/grades").text, "作業系統")
    assert "學校的成績已更新" not in page and '<span class="grade">90</span>' in page
    save(client, headers, group_id, item("1:midterm", None, 25, school_grade="85"))  # use the school's
    page = section(client.get("/grades").text, "作業系統")
    assert '<span class="grade">85</span>' in page and "自己填的比重 25%" in page  # the weight stays


def test_saving_keeps_the_place_on_the_page(web):  # noqa: F811
    """Use the real page in a browser; every request is answered by the test client."""
    client, _settings, db, owner = web
    headers = login(client)
    groups = seed_page(db, owner)
    assert client.post("/api/v1/tutorial/complete", headers=headers).status_code == 200
    assert save(client, headers, groups["homework"], item("1:期中測驗", "60", 30)).status_code == 200

    def serve(route):
        request = route.request
        sent = {name: value for name, value in request.headers.items() if name in ("content-type", "x-csrf-token", "x-ecourse-view")}
        answer = client.request(request.method, request.url, content=request.post_data_buffer, headers={**sent, "Origin": ORIGIN})
        kept = {name: value for name, value in answer.headers.items() if name not in ("content-encoding", "content-length")}
        route.fulfill(status=answer.status_code, headers=kept, body=answer.content)

    with sync_playwright() as driver:
        if not Path(driver.chromium.executable_path).exists():
            pytest.skip("Install Playwright Chromium for browser tests")
        browser = driver.chromium.launch()
        page = browser.new_page(viewport={"width": 1100, "height": 500})
        page.set_default_timeout(5000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", serve)
        page.goto(ORIGIN + "/grades")
        page.locator(f"#details-{groups['weighted']} summary").click()  # opened above the course being edited
        edit = page.locator(f'[data-edit="edit-{groups["homework"]}"]')
        title, button = page.locator(f"#grades-{groups['homework']}").bounding_box(), edit.bounding_box()
        assert button["x"] > title["x"] + title["width"] and button["y"] < title["y"] + title["height"]  # beside the name

        def save_and_compare(press):
            edit.evaluate("button => window.scrollBy({top: button.getBoundingClientRect().top - 120, behavior: 'instant'})")
            before = edit.bounding_box()["y"]
            assert page.evaluate("scrollY") > 100
            with page.expect_navigation():
                press()
            assert abs(edit.bounding_box()["y"] - before) <= 1
            page.locator(".notice-floating").wait_for()
            assert 0 <= page.locator("#notice").bounding_box()["y"] < 100
            assert page.locator(".grade-details[open]").count() == 1

        def edit_a_grade():
            edit.click()
            dialog = page.locator(f"#edit-{groups['homework']}")
            dialog.locator('[data-key="1:期中測驗"] [data-grade]').fill("70")
            dialog.locator("button[type=submit]").click()

        save_and_compare(edit_a_grade)
        assert saved(db)["1:期中測驗"][2] == "70"
        with db.session() as session:
            session.scalar(select(LearningItem).where(LearningItem.title == "期中測驗")).grade_text = "91"
        page.reload()
        assert page.evaluate("scrollY") == 0 and page.locator(".grade-details[open]").count() == 0  # the place is used once
        page.locator(f"#details-{groups['weighted']} summary").click()
        save_and_compare(lambda: page.locator('[data-choose="school"]').click())
        assert saved(db)["1:期中測驗"][2] is None
        page.locator("#notice").wait_for(state="hidden")
        assert not errors
        browser.close()


def test_added_items_can_be_saved_changed_merged_and_removed(web):  # noqa: F811
    client, _settings, db, owner = web
    headers = login(client)
    groups = seed_page(db, owner)
    waiting = section(client.get("/grades").text, "還沒有成績的課程")
    assert f'data-edit="edit-{groups["closed"]}"' in waiting  # nothing published yet, but items can be added

    assert save(client, headers, groups["closed"], item(name=" 期末  報告 ", weight=40), item(name="<b>點名</b>", grade="43/50", weight=10)).status_code == 200
    page = client.get("/grades").text
    sports = section(page, "體育")
    assert "<strong>期末 報告</strong><small>自己新增 · 比重 40%</small>" in sports and "還沒有成績</small>" in sports
    assert "&lt;b&gt;點名&lt;/b&gt;" in sports and "<b>點名" not in sports
    assert "已拿到 8.6<" in sports and "還沒公布 90<" in sports and "之前抓到的成績" not in sports
    assert "/items/None" not in page

    assert save(client, headers, groups["closed"], item("1:期末 報告", "95", 40)).status_code == 200
    assert "已拿到 46.6<" in section(client.get("/grades").text, "體育")
    with db.session() as session:  # the teacher publishes the same item later
        source_id = session.scalar(select(CourseSelection.source_id).where(CourseSelection.group_id == groups["closed"]))
        session.add(LearningItem(owner_id=owner.id, source_course_id=source_id, remote_item_id="score:1:1:期末", kind="grade", title="期末 報告 (40%)", remote_status="graded", grade_text="90"))
    sports = section(client.get("/grades").text, "體育")
    assert sports.count("<strong>期末 報告</strong></a>") == 1 and "學校的成績已更新為 90，你填的是 95。" in sports
    assert "已拿到 46.6<" in sports  # counted once

    assert save(client, headers, groups["closed"], removed=["1:期末 報告"]).status_code == 409  # it is the school's now
    assert save(client, headers, groups["closed"], removed=["1:<b>點名</b>"]).status_code == 200
    assert list(saved(db)) == ["1:期末 報告"]


def test_replacing_an_added_item_with_the_same_name(web):  # noqa: F811
    client, _settings, db, owner = web
    headers = login(client)
    group_id = seed_page(db, owner)["none"]
    save(client, headers, group_id, item(name="Report", weight=90))
    assert save(client, headers, group_id, item(name="report", grade="80", weight=50), removed=["1:report"]).status_code == 200
    assert saved(db) == {"1:report": ("report", 50, "80", None)}


def test_edits_are_checked_before_saving(web):  # noqa: F811
    client, _settings, db, owner = web
    headers = login(client)
    group_id = seed_page(db, owner)["weighted"]  # the school gives 20% and 10%
    for bad, message in (
        ([item("1:midterm", weight=95)], "超過 100%"),
        ([item(name="期末", weight=71)], "超過 100%"),
        ([item("1:midterm", "A+")], "請填數字"),
        ([item(name="  ", weight=5)], "新項目的名稱"),
        ([item(name="MIDTERM (5%)", weight=5)], "同名"),
        ([item(name="期末", weight=5), item(name="期末", weight=6)], "同名"),
        ([item("1:midterm", weight=-1)], "檢查輸入"), ([item("1:midterm", weight=100.5)], "檢查輸入"),
        ([item("1:midterm", weight="abc")], "檢查輸入"), ([item(name="長" * 101)], "檢查輸入"),
    ):
        answer = save(client, headers, group_id, *bad)
        assert answer.status_code == 422 and message in answer.json()["message"], bad
    for stale in ([item("1:不存在", weight=10)], [item("1:midterm"), item("1:midterm")]):
        assert save(client, headers, group_id, *stale).status_code == 409
    assert save(client, headers, group_id, removed=["1:midterm"]).status_code == 409  # only added items can be deleted
    assert save(client, headers, "missing", item("1:midterm", weight=10)).status_code == 404
    assert save(client, {}, group_id, item("1:midterm", weight=10)).status_code == 403  # no CSRF token
    assert saved(db) == {}

    with db.session() as session:  # the school's own weights already add up to 110%
        session.scalar(select(LearningItem).where(LearningItem.title == "Midterm (20%)")).title = "Midterm (100%)"
    assert save(client, headers, group_id, item("1:midterm", "85")).status_code == 200  # a grade can still be corrected
    assert save(client, headers, group_id, item("1:lab1", weight=11)).status_code == 422


def test_edits_are_private_translated_and_removed_with_the_account(web):  # noqa: F811
    client, settings, db, owner = web
    headers = login(client)
    with db.session() as session:
        other = Owner(login_name="someone-else")
        session.add(other); session.flush()
        session.expunge(other)
    other_group = seed_page(db, other)["homework"]
    assert save(client, headers, other_group, item("1:期中測驗", weight=10)).status_code == 404
    Service(settings).save_grade_edits(other.id, other_group, [item("1:期中測驗", "99", 40), item(name="別人的項目", weight=5)], [])
    groups = seed_page(db, owner)
    page = client.get("/grades").text
    assert "自己填的比重" not in page and "別人的項目" not in page

    save(client, headers, groups["weighted"], item("1:midterm", "90", 25, school_grade="1"), item(name="Report", weight=5))
    client.put("/api/v1/settings/language", headers=headers, json={"locale": "en"})
    english = section(client.get("/grades").text, "作業系統").replace("作業系統", "")
    assert "the school&#39;s grade is now 80, and you entered 90." in english and "Added by you" in english and "No grade yet" in english
    assert not re.findall(r"[\u4e00-\u9fff]+", english.replace("(分|%|％)", "").replace("*分?)?", ""))  # labels and placeholders too

    Service(settings).delete_account(other.id)
    assert set(saved(db)) == {"1:midterm", "1:report"}


def test_weights_saved_by_the_previous_version_are_kept(backend):
    from alembic import command
    from alembic.config import Config

    settings, db, owner = backend
    config = Config()
    config.set_main_option("script_location", str(Path(ecourse.db.__file__).parent / "migrations"))
    config.set_main_option("sqlalchemy.url", str(db.url))
    groups = seed_page(db, owner)
    tables = lambda: set(inspect(db.engine).get_table_names())

    command.downgrade(config, "0014")
    assert "grade_weights" in tables() and "grade_edits" not in tables()
    with db.session() as session:
        source_id = session.scalar(select(CourseSelection.source_id).where(CourseSelection.group_id == groups["weighted"]))
        for number, (key, weight) in enumerate((("1:Midterm", 35), ("1:Lab1", 5), ("1:LAB1", 7))):
            session.execute(sql("INSERT INTO grade_weights VALUES (:id, :owner, :source, :key, :weight, :time)"), {
                "id": str(number), "owner": owner.id, "source": source_id, "key": key, "weight": weight, "time": f"2026-12-20 10:00:0{number}.000000",
            })
    db.initialize()
    assert "grade_weights" not in tables()
    assert saved(db) == {"1:midterm": (None, 35, None, None), "1:lab1": (None, 7, None, None)}  # the newer of two equal names
    service = Service(settings)
    course = [course for course in service.list_grades(owner.id) if course["id"] == groups["weighted"]][0]
    assert [row["custom_weight_text"] for row in course["rows"]] == ["35", "7"]

    service.save_grade_edits(owner.id, groups["weighted"], [item(name="自己的", weight=1)], [])
    command.downgrade(config, "0014")  # added items cannot be kept there, the weights can
    with db.session() as session:
        assert session.execute(sql("SELECT COUNT(*) FROM grade_weights")).scalar() == 2
    command.downgrade(config, "0013")
    assert not tables() & {"grade_weights", "grade_edits"}
    db.initialize()
    assert "grade_edits" in tables() and "grade_weights" not in tables()
    with db.session() as session:
        assert session.get(Owner, owner.id) is not None


# --- weights written on homework pages ---------------------------------------

def add_homework(db, group_id, *items):
    with db.session() as session:
        source = session.get(CourseSource, session.scalar(select(CourseSelection.source_id).where(CourseSelection.group_id == group_id)))
        for number, (title, weight, text) in enumerate(items):
            session.add(LearningItem(
                owner_id=source.owner_id, source_course_id=source.id, remote_item_id=f"hw{number}", kind="assignment",
                title=title, remote_status="submitted", grade_weight=weight, grade_text=text,
            ))


def test_course_with_only_homework_weights_is_listed_without_scores(web):  # noqa: F811
    client, _settings, db, owner = web
    headers = login(client)
    groups = seed_page(db, owner)
    add_homework(db, groups["closed"], ("HW1", 15, None), ("HW2", 20, None))
    add_homework(db, groups["none"], ("Warm-up", 0, None))
    page = client.get("/grades").text
    sports = section(page, "體育")
    assert "還沒有公布分數，公布後就會開始計算總分。" in sports and "grade-progress" not in sports and "None" not in sports
    assert sports.count("還沒有成績</small>") == 2 and "<small>作業 · 比重 20%</small>" in sports
    assert "<strong>歷史</strong></a><small>老師還沒公布成績" in page  # a 0% homework is nothing to show yet...
    assert 'data-key="1:warm-up"' in section(page, "還沒有成績的課程")  # ...but its weight can be filled in

    assert save(client, headers, groups["closed"], item("1:hw1", "90")).json()["data"]["total"] == 35
    sports = section(client.get("/grades").text, "體育")
    assert "已拿到 13.5<" in sports and "還沒公布 85<" in sports and "<small>作業成績 · 比重 15% · 自己填的成績</small>" in sports
    client.put("/api/v1/settings/language", headers=headers, json={"locale": "en"})
    english = section(client.get("/grades").text, "體育").replace("體育", "").replace("(分|%|％)", "").replace("*分?)?", "")
    assert "Assignment · Weight 20%" in english and not re.findall(r"[\u4e00-\u9fff]+", english)


def test_upgrade_reads_eeclass_homework_once_more_and_keeps_everything_else(backend):
    from alembic import command
    from alembic.config import Config

    settings, db, owner = backend
    config = Config()
    config.set_main_option("script_location", str(Path(ecourse.db.__file__).parent / "migrations"))
    config.set_main_option("sqlalchemy.url", str(db.url))
    groups = seed_page(db, owner)
    add_homework(db, groups["closed"], ("HW1", 15, "90"))
    checked = datetime(2026, 12, 1, tzinfo=UTC)
    with db.session() as session:
        elearn = PlatformConnection(owner_id=owner.id, platform="elearn", auth_state="connected", generation=1)
        session.add(elearn); session.flush()
        _group, source_id = add_course(session, owner.id, elearn.id, "eLearn 課")
        session.add(LearningItem(owner_id=owner.id, source_course_id=source_id, remote_item_id="e1", kind="assignment", title="eLearn 作業"))
        session.flush()
        for record in session.scalars(select(LearningItem)):
            record.status_checked_at = checked
            session.add(ItemPreference(owner_id=owner.id, item_id=record.id, handled_at=checked))
    with db.session() as session:
        before = (len(session.scalars(select(LearningItem)).all()), len(session.scalars(select(ItemPreference)).all()))

    command.downgrade(config, "0015")
    assert "grade_weight" not in {column["name"] for column in inspect(db.engine).get_columns("learning_items")}
    db.initialize()
    with db.session() as session:
        assert (len(session.scalars(select(LearningItem)).all()), len(session.scalars(select(ItemPreference)).all())) == before
        again = {record.title: record.status_checked_at is None for record in session.scalars(select(LearningItem))}
    assert again["HW1"] is True and again["期中測驗"] is True
    assert again["eLearn 作業"] is False and again["Midterm (20%)"] is False
