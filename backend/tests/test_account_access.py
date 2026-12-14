import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app.api import create_app
from app.db import make_engine
from app.mail_codes import LoginMail
from app.models import Draft, EmailCode
from migrate import migrate


@pytest.fixture
def database_url(tmp_path):
    configured = os.getenv("USITY_TEST_DATABASE_URL", "")
    if not configured.startswith("postgresql"):
        yield f"sqlite:///{tmp_path}/db"
        return
    engine = make_engine(configured)
    schema = "test_account_" + uuid4().hex
    with engine.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        yield (
            make_url(configured)
            .update_query_dict({"options": f"-csearch_path={schema}"})
            .render_as_string(hide_password=False)
        )
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        engine.dispose()


@pytest.fixture
def stand(database_url):
    url = database_url
    migrate(url)
    migrate(url)
    inbox = {}
    with TestClient(
        create_app(url, login_mail=LoginMail(b"x" * 32, inbox.__setitem__))
    ) as client:
        yield client, inbox, url


def login(stand, name):
    c, box, _ = stand
    address = name + "@example.test"
    assert c.post("/auth/code", json={"email": address}).json() == {"sent": True}
    r = c.post("/auth/verify", json={"email": address, "code": box[address]})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_upgrades_existing_groups_without_losing_data(database_url):
    engine = make_engine(database_url)
    with engine.begin() as db:
        db.exec_driver_sql("CREATE TABLE study_groups (id VARCHAR(100) PRIMARY KEY)")
        db.exec_driver_sql("INSERT INTO study_groups (id) VALUES ('existing')")
    migrate(database_url)
    migrate(database_url)
    with engine.connect() as db:
        assert (
            db.exec_driver_sql("SELECT id FROM study_groups").scalar_one() == "existing"
        )
        assert db.exec_driver_sql("SELECT count(*) FROM usity_schema").scalar_one() >= 3
        assert "proposal_set" in {
            column["name"] for column in inspect(db).get_columns("review_drafts")
        }
    engine.dispose()


def test_migration_accepts_existing_agent_column(database_url):
    import app.models  # noqa: F401
    from app.db import Base

    engine = make_engine(database_url)
    Base.metadata.create_all(engine)
    migrate(database_url)
    migrate(database_url)
    with engine.connect() as db:
        columns = inspect(db).get_columns("review_drafts")
        assert sum(column["name"] == "proposal_set" for column in columns) == 1
    engine.dispose()


def semester():
    return {
        "name": "Тест",
        "start": "2026-09-01",
        "end": "2026-09-30",
        "alternating": True,
        "subjects": [{"name": "Алгебра", "id": 1, "groups": 2, "kinds": ["lecture"]}],
        "slots": [
            {
                "subject_id": 1,
                "weekday": 1,
                "start": 600,
                "end": 690,
                "kind": "lecture",
                "room": "201",
                "teacher": "Пример",
                "subgroup": g,
                "pattern": "even",
            }
            for g in [None, 1, 2]
        ],
    }


def test_group_created_atomically_from_ics_and_retry_is_idempotent(stand):
    import base64
    from copy import deepcopy

    client, _, _ = stand
    auth = login(stand, "ics-owner")
    content = base64.b64encode(
        (
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
            "UID:test-course\r\nDTSTART;TZID=Europe/Moscow:20261201T083000\r\n"
            "DTEND;TZID=Europe/Moscow:20261201T100500\r\nSUMMARY:Математика\r\n"
            "RRULE:FREQ=WEEKLY;COUNT=2\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
        ).encode()
    ).decode()
    assert (
        client.post(
            "/account/group-import/preview", json={"content": content}
        ).status_code
        == 401
    )
    preview = client.post(
        "/account/group-import/preview", headers=auth, json={"content": content}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["occurrence_count"] == 2
    assert client.get("/account", headers=auth).json()["group_id"] is None
    payload = {
        "name": "Тестовая группа",
        "start": "2026-09-01",
        "end": "2027-01-31",
        "alternating": True,
        "import_id": "group-import-test",
        "content": content,
        "series": preview.json()["series"],
    }
    broken = deepcopy(payload)
    broken["series"][0]["occurrences"][0]["end"] = broken["series"][0]["occurrences"][
        0
    ]["start"]
    response = client.post("/account/group-import", headers=auth, json=broken)
    assert response.status_code == 422, response.text
    assert client.get("/account", headers=auth).json()["group_id"] is None
    response = client.post("/account/group-import", headers=auth, json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["created"] == 2
    group_id = response.json()["group_id"]
    assert (
        client.post("/account/group-import", headers=auth, json=payload).json()
        == response.json()
    )
    changed = deepcopy(payload)
    changed["name"] = "Другие данные"
    assert (
        client.post("/account/group-import", headers=auth, json=changed).status_code
        == 409
    )
    lessons = client.get(f"/groups/{group_id}/lessons", headers=auth)
    assert lessons.status_code == 200 and len(lessons.json()) == 2
    assert all(lesson["kind"] == "unspecified" for lesson in lessons.json())
    assert client.get("/account", headers=auth).json()["role"] == "owner"


def test_otp_consumption_throttle_expiry_and_logout(stand):
    c, inbox, url = stand
    auth = login(stand, "a")
    email = "a@example.test"
    assert (
        c.post("/auth/verify", json={"email": email, "code": inbox[email]}).status_code
        == 401
    )
    assert c.post("/auth/code", json={"email": email}).status_code == 429
    assert c.get("/account", headers=auth).json()["group_id"] is None
    assert c.post("/account/logout", headers=auth).is_success
    assert c.get("/account", headers=auth).status_code == 401
    email = "b@example.test"
    c.post("/auth/code", json={"email": email})
    wrong = "000000" if inbox[email] != "000000" else "000001"
    for _ in range(5):
        assert (
            c.post("/auth/verify", json={"email": email, "code": wrong}).status_code
            == 401
        )
    assert (
        c.post("/auth/verify", json={"email": email, "code": inbox[email]}).status_code
        == 401
    )
    with make_engine(url).begin() as db:
        db.execute(
            EmailCode.__table__.update().values(
                attempts=0, expires_at=datetime.now(UTC) - timedelta(seconds=1)
            )
        )
    assert (
        c.post("/auth/verify", json={"email": email, "code": inbox[email]}).status_code
        == 401
    )


def test_subject_aliases_are_persisted_and_only_owner_can_edit(stand):
    c, _, _ = stand
    owner, student = login(stand, "owner"), login(stand, "student")
    group = c.post("/account/group", headers=owner, json=semester()).json()
    invite = group["invite_url"].split("/")[-1]
    assert c.post("/account/join", headers=student, json={"invite": invite}).is_success
    body = {"subject": "Алгебра", "aliases": ["алгебре", "алгебраическая математика"]}
    assert (
        c.put("/account/subject-aliases", headers=student, json=body).status_code == 403
    )
    assert c.put("/account/subject-aliases", headers=owner, json=body).is_success
    assert (
        c.get("/account", headers=owner).json()["subject_aliases"]["Алгебра"]
        == body["aliases"]
    )
    assert (
        c.get("/account", headers=student).json()["subject_aliases"]["Алгебра"]
        == body["aliases"]
    )


def test_ownership_transfer_requires_member_and_revokes_old_owner(stand):
    c, _, _ = stand
    owner, student, outsider = [
        login(stand, n) for n in ("owner", "student", "outside")
    ]
    group = c.post("/account/group", headers=owner, json=semester()).json()
    invite = group["invite_url"].split("/")[-1]
    assert c.post("/account/join", headers=student, json={"invite": invite}).is_success
    student_id = c.get("/account", headers=student).json()["user_id"]
    outsider_id = c.get("/account", headers=outsider).json()["user_id"]
    path = "/account/transfer-ownership"
    assert (
        c.post(path, headers=student, json={"user_id": outsider_id}).status_code == 403
    )
    assert c.post(path, headers=owner, json={"user_id": outsider_id}).status_code == 422
    assert c.post(path, headers=owner, json={"user_id": student_id}).is_success
    assert c.get("/account", headers=owner).json()["role"] == "admin"
    assert c.get("/account", headers=student).json()["role"] == "owner"
    assert c.post(path, headers=owner, json={"user_id": student_id}).status_code == 403


def test_delete_account_requires_owner_transfer_and_revokes_all_access(stand):
    c, _, url = stand
    owner, student = login(stand, "owner"), login(stand, "student")
    group = c.post("/account/group", headers=owner, json=semester()).json()
    invite = group["invite_url"].split("/")[-1]
    assert c.post("/account/join", headers=student, json={"invite": invite}).is_success
    assert c.delete("/account", headers=owner).status_code == 409
    student_id = c.get("/account", headers=student).json()["user_id"]
    assert c.put(
        "/account/subgroups", headers=student, json={"choices": {"Алгебра": 1}}
    ).is_success
    assert c.delete("/account", headers=student).json() == {"deleted": True}
    assert c.get("/account", headers=student).status_code == 401
    with Session(make_engine(url)) as db:
        from app.models import Account, Membership, SubjectChoice

        assert db.get(Account, student_id) is None
        assert db.get(Membership, student_id) is None
        assert db.get(SubjectChoice, (student_id, "Алгебра")) is None
    assert c.get("/account", headers=owner).json()["role"] == "owner"


def test_account_delete_cleans_private_files_and_preserves_group_materials(stand):
    from app.material_library import BlobCleanup, Material

    c, _, url = stand
    owner, student = login(stand, "owner"), login(stand, "student")
    group = c.post("/account/group", headers=owner, json=semester()).json()
    assert c.post(
        "/account/join",
        headers=student,
        json={"invite": group["invite_url"].split("/")[-1]},
    ).is_success
    uid = c.get("/account", headers=student).json()["user_id"]
    key = "a" * 32

    class Storage:
        removed = []

        def delete(self, value):
            self.removed.append(value)

    store = Storage()
    c.app.state.material_storage = store
    with Session(make_engine(url)) as db:
        common = {
            "group_id": group["group_id"],
            "creator": uid,
            "status": "published",
            "title": "Учебник",
            "category": "Другое",
            "subjects": [],
        }
        db.add(Material(id="b" * 32, scope="personal", blob_key=key, **common))
        db.add(Material(id="c" * 32, scope="group", **common))
        db.commit()
    assert c.delete("/account", headers=student).json() == {"deleted": True}
    assert store.removed == [key]
    with Session(make_engine(url)) as db:
        assert db.get(Material, "b" * 32) is None
        assert db.get(Material, "c" * 32).creator == "deleted"
        assert db.get(BlobCleanup, key) is None


def test_admin_can_move_lesson_without_replacing_id(stand):
    c, _, _ = stand
    owner, student = login(stand, "owner"), login(stand, "student")
    group = c.post("/account/group", headers=owner, json=semester()).json()
    invite = group["invite_url"].split("/")[-1]
    assert c.post("/account/join", headers=student, json={"invite": invite}).is_success
    path = f"/groups/{group['group_id']}/lessons"
    lesson = c.get(path, headers=owner).json()[0]
    start = datetime.fromisoformat(lesson["starts_at"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(lesson["ends_at"].replace("Z", "+00:00"))
    body = {
        "expected_starts_at": lesson["starts_at"],
        "expected_ends_at": lesson["ends_at"],
        "starts_at": (start + timedelta(hours=1)).isoformat(),
        "ends_at": (end + timedelta(hours=1)).isoformat(),
        "teacher": "Новый преподаватель",
        "location": "404",
    }
    url = f"{path}/{lesson['id']}"
    assert c.put(url, headers=student, json=body).status_code == 403
    changed = c.put(url, headers=owner, json=body)
    assert changed.status_code == 200 and changed.json()["id"] == lesson["id"]
    assert c.put(url, headers=owner, json=body).status_code == 409


def test_batch_lesson_changes_are_atomic_and_admin_only(stand):
    c, _, _ = stand
    owner, student = login(stand, "owner"), login(stand, "student")
    group = c.post("/account/group", headers=owner, json=semester()).json()
    assert c.post(
        "/account/join",
        headers=student,
        json={"invite": group["invite_url"].split("/")[-1]},
    ).is_success
    path = f"/groups/{group['group_id']}"
    original = c.get(path + "/lessons", headers=owner).json()[:2]
    items = []
    for row in original:
        start = datetime.fromisoformat(row["starts_at"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(row["ends_at"].replace("Z", "+00:00"))
        items.append(
            {
                "id": row["id"],
                "expected_starts_at": row["starts_at"],
                "expected_ends_at": row["ends_at"],
                "starts_at": (start + timedelta(hours=1)).isoformat(),
                "ends_at": (end + timedelta(hours=1)).isoformat(),
                "teacher": "Пример",
                "location": "404",
            }
        )
    url = path + "/schedule/batch"
    assert c.put(url, headers=student, json={"lessons": items}).status_code == 403
    bad = [dict(item) for item in items]
    bad[1]["expected_starts_at"] = "2020-01-01T00:00:00Z"
    assert c.put(url, headers=owner, json={"lessons": bad}).status_code == 409
    assert c.get(path + "/lessons", headers=owner).json()[:2] == original
    assert c.put(url, headers=owner, json={"lessons": items}).json() == {"updated": 2}
    assert c.put(url, headers=owner, json={"lessons": items}).status_code == 409


def test_atomic_group_join_and_subgroup_isolation(stand):
    c, _, _ = stand
    owner, student, outsider = [login(stand, n) for n in ["owner", "student", "other"]]
    invalid = semester()
    invalid["slots"][0]["end"] = 500
    assert c.post("/account/group", headers=owner, json=invalid).status_code == 422
    group = c.post("/account/group", headers=owner, json=semester())
    assert group.status_code == 201, group.text
    p = group.json()
    invite = p["invite_url"].split("/")[-1]
    path = "/groups/" + p["group_id"]
    assert (
        c.post("/account/join", headers=student, json={"invite": "bad"}).status_code
        == 404
    )
    assert (
        c.post(
            "/account/join", headers=student, json={"invite": invite, "role": "owner"}
        ).status_code
        == 422
    )
    joined = c.post("/account/join", headers=student, json={"invite": invite}).json()
    assert joined["role"] == "student" and joined["invite_url"] is None
    assert c.post("/account/group", headers=student, json=semester()).status_code == 409
    assert c.get(path + "/review", headers=student).status_code == 403
    assert c.get(path + "/lessons", headers=outsider).status_code in (401, 403)
    assert len(c.get(path + "/lessons", headers=owner).json()) == 6
    assert len(c.get(path + "/lessons", headers=student).json()) == 2
    assert (
        c.put(
            "/account/subgroups", headers=student, json={"choices": {"Алгебра": 3}}
        ).status_code
        == 422
    )
    first = c.put(
        "/account/subgroups", headers=student, json={"choices": {"Алгебра": 1}}
    )
    assert first.json()["choices"] == {"Алгебра": 1}
    group1 = c.get(path + "/lessons", headers=student).json()
    c.put("/account/subgroups", headers=student, json={"choices": {"Алгебра": 2}})
    group2 = c.get(path + "/lessons", headers=student).json()
    assert len(group1) == len(group2) == 4
    assert (
        len({lesson["id"] for lesson in group1} & {lesson["id"] for lesson in group2})
        == 2
    )


def test_code_can_only_create_one_session_concurrently(stand):
    client, inbox, _ = stand
    address = "parallel@example.test"
    assert client.post("/auth/code", json={"email": address}).status_code == 202

    def verify(_):
        return client.post(
            "/auth/verify", json={"email": address, "code": inbox[address]}
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(verify, range(2))) == [200, 401]


def test_admin_chooses_multiple_subgroups_and_student_cannot_guess_assignment(stand):
    c, _, url = stand
    owner, student = [login(stand, name) for name in ["owner", "student"]]
    config = semester()
    start = date.today() + timedelta(days=7)
    config.update(
        start=start.isoformat(),
        end=(start + timedelta(days=30)).isoformat(),
        alternating=False,
    )
    config["subjects"][0]["groups"] = 3
    group = c.post("/account/group", headers=owner, json=config).json()
    group_id = group["group_id"]
    invite = group["invite_url"].split("/")[-1]
    assert c.post("/account/join", headers=student, json={"invite": invite}).is_success
    path = f"/groups/{group_id}"
    lessons = c.get(path + "/lessons", headers=owner).json()
    lesson = next(row for row in lessons if row["subgroup"] is None)
    with Session(make_engine(url)) as db:
        draft = Draft(
            group_id=group_id,
            event_id="synthetic",
            text="Задача",
            source_context={},
            model_output={},
            model_version="test",
            prompt_version="test",
        )
        db.add(draft)
        db.flush()
        decision = path + f"/review/{draft.id}/decision"
        db.commit()
    body = {
        "action": "approve",
        "expected_version": 1,
        "text": "ДЗ",
        "lesson_id": lesson["id"],
    }
    assert (
        c.post(decision, headers=owner, json={**body, "subgroups": [4]}).status_code
        == 422
    )
    published = c.post(decision, headers=owner, json={**body, "subgroups": [1, 3]})
    assert published.is_success, published.text
    assignments = path + "/assignments"
    completion = assignments + "/" + published.json()["assignment_id"] + "/completion"
    for subgroup, visible in [(0, False), (1, True), (2, False), (3, True)]:
        choices = {"Алгебра": subgroup} if subgroup else {}
        assert c.put(
            "/account/subgroups", headers=student, json={"choices": choices}
        ).is_success
        assert bool(c.get(assignments, headers=student).json()) == visible
        result = c.put(
            completion, headers=student, json={"version": 1, "completed": False}
        )
        assert result.status_code == (200 if visible else 404)
