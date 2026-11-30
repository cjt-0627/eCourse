from __future__ import annotations

import re

from fastapi.testclient import TestClient
from sqlalchemy import select

from ecourse.auth.service import initialize_owner
from ecourse.config import Settings
from ecourse.db import Database
from ecourse.db.models import (
    Announcement,
    AppSession,
    AuditEvent,
    CourseGroup,
    CourseMaterial,
    CourseSelection,
    CourseSource,
    CredentialSecret,
    LearningItem,
    ManualEvent,
    Owner,
    PlatformConnection,
    SessionState,
)
from ecourse.services import Service
from ecourse.vault import Vault, initialize_key
from ecourse.web import create_app


ORIGIN = "http://localhost:8765"


def _login(client: TestClient, name: str, password: str) -> dict[str, str]:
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


def test_delete_account_removes_all_owner_data_and_preserves_other_owners(tmp_path):
    data_dir, secret_dir, runtime_dir = tmp_path / "data", tmp_path / "secrets", tmp_path / "runtime"
    initialize_key(secret_dir, data_dir)
    settings = Settings(data_dir, secret_dir, runtime_dir=runtime_dir, base_url=ORIGIN)
    db = Database(settings)
    db.initialize()
    service = Service(settings)

    owner_a = initialize_owner(settings, "student_a", "password-a-long")
    with db.session() as session:
        owner_b = Owner(login_name="student_b")
        session.add(owner_b)
        session.flush()
        owner_b_id = owner_b.id
    service.save_credentials(owner_a.id, "student_a", "password-a-long")
    service.save_credentials(owner_b_id, "student_b", "password-b-long")

    vault = Vault(secret_dir)
    with db.session() as session:
        for owner in (owner_a, owner_b):
            conn = PlatformConnection(owner_id=owner.id, platform="elearn", auth_state="connected")
            session.add(conn)
            session.flush()
            session.add(
                SessionState(
                    connection_id=conn.id,
                    encrypted_state=vault.seal({"cookies": []}, platform="elearn", account_id=owner.id, purpose="session"),
                )
            )
            group = CourseGroup(owner_id=owner.id, display_name=f"Course {owner.login_name}")
            session.add(group)
            session.flush()
            src = CourseSource(owner_id=owner.id, connection_id=conn.id, remote_course_id="100", title="Course")
            session.add(src)
            session.flush()
            session.add(CourseSelection(owner_id=owner.id, group_id=group.id, source_id=src.id, selection_state="selected"))
            session.add(CourseMaterial(owner_id=owner.id, source_course_id=src.id, remote_id="m1", title="Notes"))
            session.add(LearningItem(owner_id=owner.id, source_course_id=src.id, remote_item_id="i1", kind="assignment", title="HW1"))
            session.add(Announcement(owner_id=owner.id, source_course_id=src.id, remote_id="a1", title="Notice"))
            session.add(ManualEvent(owner_id=owner.id, group_id=group.id, title="Exam"))
            session.add(AuditEvent(owner_id=owner.id, actor="user", action="test", entity_type="owner", entity_id=owner.id, result="ok"))

    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        headers = _login(client, "student_a", "password-a-long")

        # Connections page renders delete account UI and confirmation dialog
        page = client.get("/settings/connections")
        assert page.status_code == 200
        assert 'data-action="open-delete-account"' in page.text
        assert 'id="delete-account-dialog"' in page.text

        # Delete account A
        deleted = client.delete("/api/v1/auth/account", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json()["data"] == {"deleted": True}

        # Session is now invalid
        assert client.get("/api/v1/auth/me").status_code == 401

    with db.session() as session:
        # Owner A and all related rows are gone
        assert session.get(Owner, owner_a.id) is None
        for model in (
            AppSession,
            CredentialSecret,
            PlatformConnection,
            CourseGroup,
            CourseSource,
            CourseSelection,
            CourseMaterial,
            LearningItem,
            Announcement,
            ManualEvent,
            AuditEvent,
        ):
            assert session.scalars(select(model).where(model.owner_id == owner_a.id)).all() == []

        # Owner B's data is completely intact
        assert session.get(Owner, owner_b_id) is not None
        assert len(session.scalars(select(CourseMaterial).where(CourseMaterial.owner_id == owner_b_id)).all()) == 1
        assert len(session.scalars(select(AuditEvent).where(AuditEvent.owner_id == owner_b_id)).all()) == 1
        assert len(session.scalars(select(SessionState)).all()) == 1
