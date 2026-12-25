from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from ecourse import submissions
from ecourse.auth.service import create_session
from ecourse.db import models as m
from ecourse.web import create_app


@pytest.fixture
def upload(backend, monkeypatch):
    settings, db, owner = backend
    with db.session() as session:
        connection = session.scalar(select(m.PlatformConnection).where(m.PlatformConnection.platform == "elearn"))
        if not connection:
            connection = m.PlatformConnection(owner_id=owner.id, platform="elearn")
            session.add(connection)
        connection.auth_state = "connected"
        session.flush()
        source = m.CourseSource(connection_id=connection.id, owner_id=owner.id, remote_course_id="123", title="Calculus")
        group = m.CourseGroup(owner_id=owner.id, display_name="Calculus")
        session.add_all([source, group])
        session.flush()
        session.add(m.CourseSelection(owner_id=owner.id, group_id=group.id, source_id=source.id, selection_state="selected"))
        item = m.LearningItem(owner_id=owner.id, source_course_id=source.id, remote_item_id="42", title="HW1",
                              kind="assignment", remote_status="not_submitted",
                              source_url="https://elearn.nthu.edu.tw/mod/assign/view.php?id=42")
        session.add(item)
        session.flush()
        item_id = item.id
    token, auth = create_session(db, owner.id)
    app = create_app(settings)
    app.state.submissions.load_state = lambda *_: {"test": True}
    async def forbidden(*args):
        pytest.fail("unexpected school access")
    monkeypatch.setattr(submissions, "submit_file", forbidden)
    with TestClient(app, base_url=settings.base_url) as client:
        client.cookies.set("ecourse_session", token)
        yield client, db, item_id, {"Origin": settings.base_url, "X-CSRF-Token": auth.csrf_token,
                                    "X-Confirm-Submission": "yes", "X-File-Name": quote("作業.pdf")}


@pytest.mark.parametrize("result", ["submitted", "draft", "unknown"])
def test_file_receipt(upload, monkeypatch, result):
    client, db, item_id, headers = upload
    calls = []
    async def submit(platform, url, state, remote_id, name, content, sandbox, text):
        calls.append((platform, name, content))
        return result
    monkeypatch.setattr(submissions, "submit_file", submit)
    assert 'id="assignment-upload"' in client.get(f"/items/{item_id}").text
    url = f"/api/v1/items/{item_id}/submission"
    response = client.post(url, content=b"sample", headers=headers)
    assert calls == [("elearn", "作業.pdf", b"sample")]
    with db.session() as session:
        status = session.get(m.LearningItem, item_id).remote_status
    if result == "unknown":
        assert status == "not_submitted" and response.status_code == 409
    else:
        assert status == result and response.json()["data"]["status"] == result
        assert client.post(url, content=b"sample", headers=headers).status_code == 409
        assert len(calls) == 1
        assert 'id="assignment-upload"' not in client.get(f"/items/{item_id}").text


def test_upload_guards(upload, monkeypatch):
    client, db, item_id, headers = upload
    url = f"/api/v1/items/{item_id}/submission"
    assert client.post(url, content=b"x").status_code == 403
    for key, value in [("X-File-Name", "..%2Ffile"), ("X-Confirm-Submission", "no")]:
        assert client.post(url, headers={**headers, key: value}, content=b"x").status_code == 409
    assert client.post(url, headers=headers, content=b"").status_code == 409
    monkeypatch.setattr(submissions, "MAX_BYTES", 4)
    assert client.post(url, headers=headers, content=b"12345").status_code == 409
    with db.session() as session:
        session.get(m.LearningItem, item_id).kind = "quiz"
    assert client.post(url, headers=headers, content=b"x").status_code == 409
    assert 'id="assignment-upload"' not in client.get(f"/items/{item_id}").text
    client.cookies.clear()
    assert client.post(url, headers=headers, content=b"x").status_code == 401


@pytest.mark.parametrize("text,attachment", [("純文字", False), ("內容\n第二行", True), ("", True)])
def test_submission_parts(upload, monkeypatch, text, attachment):
    client, _, item_id, headers = upload
    calls = []

    async def submit(platform, url, state, remote_id, name, content, sandbox, answer):
        calls.append((name, content, answer))
        return "submitted"

    monkeypatch.setattr(submissions, "submit_file", submit)
    parts = {"text": (None, text)}
    if attachment:
        parts["file"] = ("作業.pdf", b"sample")
    headers.pop("X-File-Name")
    response = client.post(f"/api/v1/items/{item_id}/submission", headers=headers, files=parts)
    assert response.status_code == 200
    assert calls == [("作業.pdf" if attachment else "", b"sample" if attachment else b"", text)]


@pytest.mark.parametrize("stage, retry", [("開啟作業表單", True), ("核對校方回執", False)])
def test_submission_timeout_stage(upload, monkeypatch, stage, retry, caplog):
    client, _, item_id, headers = upload

    async def fail(*args):
        submissions._stage.set(stage)
        raise TimeoutError("private text")

    monkeypatch.setattr(submissions, "submit_file", fail)
    response = client.post(f"/api/v1/items/{item_id}/submission", headers=headers, content=b"x")
    assert response.status_code == 409
    assert response.json()["retryable"] is retry
    assert stage in response.json()["message"]
    assert "private text" not in caplog.text + response.text


def test_eeclass_grading_is_separate_from_submission(upload):
    client, db, item_id, _ = upload
    with db.session() as session:
        item = session.get(m.LearningItem, item_id)
        source = session.get(m.CourseSource, item.source_course_id)
        connection = session.get(m.PlatformConnection, source.connection_id)
        connection.platform = "eeclass"
        item.source_url = "https://eeclass.nthu.edu.tw/course/homework/42"
        item.remote_status = "submitted"
        item.remote_status_text = "尚未批改"
    html = client.get(f"/items/{item_id}").text
    assert "繳交狀態</strong><span>已繳交" in html
    assert "評分狀態</strong><span>尚未批改" in html
    assert 'id="assignment-upload"' not in html
