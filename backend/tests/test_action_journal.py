from sqlalchemy.orm import Session

from app.models import ActionEvent


def headers(user):
    return {"Authorization": "Bearer " + user}


def test_journal_is_limited_to_group_admins_and_keeps_source(setup):
    with Session(setup["engine"]) as db, db.begin():
        db.add(
            ActionEvent(
                group_id=setup["group"],
                draft_id=setup["draft"],
                event_key="test-1",
                action="homework_published",
                details={"assignment_id": "a", "text": "Задание"},
            )
        )
    path = f"/groups/{setup['group']}/action-journal"
    admin = setup["client"].get(path, headers=headers(setup["users"]["admin"]))
    assert admin.status_code == 200
    assert admin.json()[0]["action"] == "homework_published"
    assert admin.json()[0]["draft_id"] == setup["draft"]
    assert (
        setup["client"]
        .get(path, headers=headers(setup["users"]["student"]))
        .status_code
        == 403
    )
    assert (
        setup["client"]
        .get(path, headers=headers(setup["users"]["outsider"]))
        .status_code
        == 403
    )


def test_automatic_homework_is_idempotent_and_records_event(setup):
    from sqlalchemy import select

    from app.auto_publication import publish_homework
    from app.models import Assignment, Draft

    with Session(setup["engine"]) as db, db.begin():
        draft = db.get(Draft, setup["draft"])
        draft.proposal_set = {
            "summary": {
                "state": "ready",
                "homework": True,
                "text": "Задачи 1–3",
                "lesson_id": setup["lesson"],
                "subgroups": [],
            },
            "runs": [],
        }
        assignment = publish_homework(db, draft)
        assert assignment is not None
        assert publish_homework(db, draft).id == assignment.id
        assignment_id = assignment.id
    with Session(setup["engine"]) as db:
        assert (
            len(
                list(
                    db.scalars(
                        select(Assignment).where(Assignment.draft_id == setup["draft"])
                    )
                )
            )
            == 1
        )
        event = db.scalar(
            select(ActionEvent).where(ActionEvent.draft_id == setup["draft"])
        )
        assert event.action == "homework_published"
        assert event.details["assignment_id"] == assignment_id


def test_uncertain_or_incomplete_homework_never_autopublishes(setup):
    from sqlalchemy import select

    from app.auto_publication import publish_homework
    from app.models import Assignment, Draft

    with Session(setup["engine"]) as db, db.begin():
        draft = db.get(Draft, setup["draft"])
        for state in ("waiting", "needs_review"):
            draft.proposal_set = {
                "summary": {
                    "state": state,
                    "homework": True,
                    "text": "Задачи 1–3",
                    "lesson_id": setup["lesson"],
                    "subgroups": [],
                },
                "runs": [],
            }
            assert publish_homework(db, draft) is None
        assert (
            db.scalar(select(Assignment).where(Assignment.draft_id == draft.id)) is None
        )


def test_admin_can_correct_automatic_homework_with_version_check(setup):
    from sqlalchemy import select

    from app.auto_publication import publish_homework
    from app.models import Assignment, Draft

    with Session(setup["engine"]) as db, db.begin():
        draft = db.get(Draft, setup["draft"])
        draft.proposal_set = {
            "summary": {
                "state": "ready",
                "homework": True,
                "text": "Задачи 1–3",
                "lesson_id": setup["lesson"],
                "subgroups": [],
            },
            "runs": [],
        }
        assignment = publish_homework(db, draft)
        assignment_id = assignment.id
        event = db.scalar(select(ActionEvent).where(ActionEvent.draft_id == draft.id))
        event_id = event.id
    path = f"/groups/{setup['group']}/action-journal/{event_id}/homework"
    payload = {
        "action": "update",
        "expected_version": 1,
        "text": "Задачи 1–4",
        "lesson_id": setup["lesson"],
        "subgroups": [],
    }
    assert (
        setup["client"]
        .post(path, headers=headers(setup["users"]["student"]), json=payload)
        .status_code
        == 403
    )
    response = setup["client"].post(
        path, headers=headers(setup["users"]["admin"]), json=payload
    )
    assert response.status_code == 200
    assert response.json()["version"] == 2
    assert (
        setup["client"]
        .post(path, headers=headers(setup["users"]["admin2"]), json=payload)
        .status_code
        == 409
    )
    with Session(setup["engine"]) as db:
        assert db.get(Assignment, assignment_id).text == "Задачи 1–4"
        events = list(
            db.scalars(
                select(ActionEvent).where(ActionEvent.draft_id == setup["draft"])
            )
        )
        assert {event.action for event in events} == {
            "homework_published",
            "homework_corrected",
        }


def test_automatic_mode_publishes_once_from_telegram_pipeline(setup):
    from datetime import timedelta

    from sqlalchemy import select, update
    from test_live_pipeline import Provider

    from app.models import Assignment, TelegramInbox, TelegramIntegration, utc_now
    from app.telegram import process_ready_messages, queue_text_message

    with setup["engine"].begin() as db:
        db.execute(
            TelegramIntegration.__table__.insert(),
            {"group_id": setup["group"], "chat_id": "chat", "topic_id": "topic"},
        )
    assert queue_text_message(
        setup["engine"],
        "chat",
        "topic",
        777,
        "По математике номера 4 и 5 на странице 20",
        utc_now(),
    )
    with setup["engine"].begin() as db:
        db.execute(
            update(TelegramInbox).values(received_at=utc_now() - timedelta(minutes=1))
        )
    ids = process_ready_messages(
        setup["engine"], Provider(), "fixture", five_agents=True, auto_publish=True
    )
    with Session(setup["engine"]) as db:
        assignment = db.scalar(select(Assignment).where(Assignment.draft_id == ids[0]))
        assert assignment is not None
        assert (
            db.scalar(select(ActionEvent).where(ActionEvent.draft_id == ids[0])).action
            == "homework_published"
        )
    assert (
        process_ready_messages(
            setup["engine"], Provider(), "fixture", five_agents=True, auto_publish=True
        )
        == []
    )


def test_automatically_published_homework_cannot_be_published_again(setup):
    from app.auto_publication import publish_homework
    from app.models import Draft

    with Session(setup["engine"]) as db, db.begin():
        draft = db.get(Draft, setup["draft"])
        draft.proposal_set = {
            "summary": {
                "state": "ready",
                "homework": True,
                "text": "Решить",
                "lesson_id": setup["lesson"],
                "subgroups": [],
            },
            "runs": [],
        }
        publish_homework(db, draft)
    path = f"/groups/{setup['group']}/review/{setup['draft']}/decision"
    result = setup["client"].post(
        path,
        headers=headers(setup["users"]["admin"]),
        json={
            "action": "approve",
            "expected_version": 1,
            "lesson_id": setup["lesson"],
            "text": "Решить",
        },
    )
    assert result.status_code == 409


def test_automatic_cancellation_is_versioned_and_logged(setup):
    from sqlalchemy import select

    from app.auto_publication import apply_changes
    from app.models import Assignment, Draft

    with Session(setup["engine"]) as db, db.begin():
        draft = db.get(Draft, setup["draft"])
        assignment = Assignment(
            group_id=setup["group"],
            lesson_id=setup["lesson"],
            draft_id=draft.id,
            text="Сделать задание",
        )
        db.add(assignment)
        db.flush()
        aid = assignment.id
        draft.source_context = {"group_id": setup["group"], "messages": [{"id": 1}]}
        draft.proposal_set = {
            "runs": [
                {
                    "agent_id": "assignment_change",
                    "status": "proposed",
                    "proposals": [
                        {
                            "proposal_type": "assignment_change",
                            "source_ids": [1],
                            "fields": {
                                "kind": "cancel",
                                "assignment_id": aid,
                                "new_text": None,
                                "new_due_date": None,
                            },
                            "assignment_snapshot_version": 1,
                            "uncertainty": [],
                        }
                    ],
                }
            ]
        }
        apply_changes(db, draft)
        assert assignment.cancelled_at is not None
        assert assignment.version == 2
        assert apply_changes(db, draft) == 0
        event = db.scalar(select(ActionEvent).where(ActionEvent.draft_id == draft.id))
        assert event.action == "homework_cancelled"
        assert event.details["previous"]["text"] == "Сделать задание"


def test_automatic_change_does_not_override_newer_version(setup):
    from app.auto_publication import apply_changes
    from app.models import Assignment, Draft

    with Session(setup["engine"]) as db, db.begin():
        draft = db.get(Draft, setup["draft"])
        assignment = Assignment(
            group_id=setup["group"],
            lesson_id=setup["lesson"],
            draft_id=draft.id,
            text="Изменено вручную",
            version=2,
        )
        db.add(assignment)
        db.flush()
        draft.source_context = {"group_id": setup["group"], "messages": [{"id": 1}]}
        draft.proposal_set = {
            "runs": [
                {
                    "agent_id": "assignment_change",
                    "status": "proposed",
                    "proposals": [
                        {
                            "proposal_type": "assignment_change",
                            "source_ids": [1],
                            "fields": {
                                "kind": "cancel",
                                "assignment_id": assignment.id,
                                "new_text": None,
                                "new_due_date": None,
                            },
                            "assignment_snapshot_version": 1,
                            "uncertainty": [],
                        }
                    ],
                }
            ]
        }
        assert apply_changes(db, draft) == 0
        assert assignment.cancelled_at is None
        assert assignment.version == 2


def test_automatic_material_link_requires_certain_and_trusted_source(setup):
    from sqlalchemy import select

    from app.auto_publication import publish_link_materials
    from app.material_library import Material
    from app.models import Draft

    with Session(setup["engine"]) as db, db.begin():
        draft = db.get(Draft, setup["draft"])
        draft.source_context = {
            "group_id": setup["group"],
            "messages": [
                {
                    "id": 1,
                    "attachments": [
                        {
                            "id": "1:link:0",
                            "kind": "link",
                            "url": "https://example.test/lecture",
                        }
                    ],
                }
            ],
        }
        draft.proposal_set = {
            "runs": [
                {
                    "agent_id": "material_proposal",
                    "status": "proposed",
                    "proposals": [
                        {
                            "proposal_type": "material",
                            "source_ids": [1],
                            "fields": {
                                "attachment_id": "1:link:0",
                                "category_id": "Лекции",
                                "subject_ids": ["Математика"],
                                "assignment_ids": [],
                            },
                            "uncertainty": [],
                        }
                    ],
                }
            ]
        }
        assert publish_link_materials(db, draft) == 1
        assert publish_link_materials(db, draft) == 0
        item = db.scalar(select(Material).where(Material.group_id == setup["group"]))
        assert item.status == "published" and item.url == "https://example.test/lecture"
        event = db.scalar(select(ActionEvent).where(ActionEvent.draft_id == draft.id))
        assert event.action == "material_published"


def test_automatic_photo_material_copies_original_and_is_idempotent(setup):
    from io import BytesIO

    from sqlalchemy import select

    from app.auto_publication import publish_photo_materials
    from app.material_library import Material
    from app.models import Draft, TelegramIntegration, TelegramPhoto

    class Store:
        def __init__(self):
            self.data = {"a" * 32: b"\xff\xd8\xffsynthetic\xff\xd9"}

        def open(self, key):
            return BytesIO(self.data[key])

        def put(self, key, src, mime):
            self.data[key] = src.read()

        def delete(self, key):
            self.data.pop(key, None)

    store = Store()
    with Session(setup["engine"]) as db, db.begin():
        db.add(
            TelegramIntegration(
                group_id=setup["group"], chat_id="chat", topic_id="topic"
            )
        )
        db.add(
            TelegramPhoto(
                group_id=setup["group"],
                chat_id="chat",
                topic_id="topic",
                message_id=1,
                file_id="fake",
                size_bytes=12,
                blob_key="a" * 32,
            )
        )
        draft = db.get(Draft, setup["draft"])
        draft.source_context = {
            "group_id": setup["group"],
            "chat_id": "chat",
            "topic_id": "topic",
            "messages": [
                {
                    "id": 1,
                    "chat_id": "chat",
                    "topic_id": "topic",
                    "attachments": [{"id": "1", "kind": "photo"}],
                }
            ],
        }
        draft.proposal_set = {
            "runs": [
                {
                    "agent_id": "material_proposal",
                    "status": "proposed",
                    "proposals": [
                        {
                            "proposal_type": "material",
                            "source_ids": [1],
                            "fields": {
                                "attachment_id": "1",
                                "category_id": "Фото",
                                "subject_ids": ["Математика"],
                                "assignment_ids": [],
                            },
                            "uncertainty": [],
                        }
                    ],
                }
            ]
        }
    assert publish_photo_materials(setup["engine"], setup["draft"], store) == 1
    assert publish_photo_materials(setup["engine"], setup["draft"], store) == 0
    with Session(setup["engine"]) as db:
        material = db.scalar(
            select(Material).where(Material.group_id == setup["group"])
        )
        assert material.blob_key != "a" * 32
        assert store.data[material.blob_key] == store.data["a" * 32]
        assert (
            db.scalar(
                select(ActionEvent).where(ActionEvent.draft_id == setup["draft"])
            ).action
            == "material_published"
        )


def test_journal_detail_includes_original_and_can_be_marked_checked(setup):
    with Session(setup["engine"]) as db, db.begin():
        event = ActionEvent(
            group_id=setup["group"],
            draft_id=setup["draft"],
            event_key="one",
            action="material_published",
            details={"material_id": "x"},
        )
        db.add(event)
        db.flush()
        event_id = event.id
    path = f"/groups/{setup['group']}/action-journal/{event_id}"
    result = setup["client"].get(path, headers=headers(setup["users"]["admin"]))
    assert result.status_code == 200
    assert (
        result.json()["draft"]["source_context"]["messages"][0]["text"] == "ДЗ: 4 и 5"
    )
    assert (
        setup["client"]
        .post(path + "/checked", headers=headers(setup["users"]["student"]))
        .status_code
        == 403
    )
    response = setup["client"].post(
        path + "/checked", headers=headers(setup["users"]["admin"])
    )
    assert response.status_code == 200
    assert response.json()["checked_by"] == setup["users"]["admin"]


def test_admin_can_restore_automatically_cancelled_homework(setup):
    from app.models import Assignment, utc_now

    with Session(setup["engine"]) as db, db.begin():
        assignment = Assignment(
            group_id=setup["group"],
            lesson_id=setup["lesson"],
            draft_id=setup["draft"],
            text="ДЗ",
            version=2,
            cancelled_at=utc_now(),
        )
        db.add(assignment)
        db.flush()
        event = ActionEvent(
            group_id=setup["group"],
            draft_id=setup["draft"],
            event_key="cancel",
            action="homework_cancelled",
            details={"assignment_id": assignment.id},
        )
        db.add(event)
        db.flush()
        event_id, assignment_id = event.id, assignment.id
    response = setup["client"].post(
        f"/groups/{setup['group']}/action-journal/{event_id}/homework",
        headers=headers(setup["users"]["admin"]),
        json={"action": "restore", "expected_version": 2},
    )
    assert response.status_code == 200
    with Session(setup["engine"]) as db:
        assignment = db.get(Assignment, assignment_id)
        assert assignment.cancelled_at is None and assignment.version == 3


def test_admin_can_remove_automatically_published_material_with_audit(setup):
    from sqlalchemy import select

    from app.material_library import Material

    with Session(setup["engine"]) as db, db.begin():
        item = Material(
            group_id=setup["group"],
            creator="system",
            scope="group",
            status="published",
            title="Лекция",
            category="Лекции",
            subjects=[],
            url="https://example.test",
        )
        db.add(item)
        db.flush()
        event = ActionEvent(
            group_id=setup["group"],
            draft_id=setup["draft"],
            event_key="mat",
            action="material_published",
            details={"material_id": item.id},
        )
        db.add(event)
        db.flush()
        event_id, item_id = event.id, item.id
    response = setup["client"].post(
        f"/groups/{setup['group']}/action-journal/{event_id}/material/remove",
        headers=headers(setup["users"]["admin"]),
    )
    assert response.status_code == 200
    with Session(setup["engine"]) as db:
        assert db.get(Material, item_id) is None
        assert (
            db.scalar(
                select(ActionEvent).where(ActionEvent.action == "material_removed")
            )
            is not None
        )


def test_automatically_processed_material_leaves_pending_list_but_remains_in_journal(
    setup,
):
    from app.models import Draft

    with Session(setup["engine"]) as db, db.begin():
        draft = db.get(Draft, setup["draft"])
        draft.proposal_set = {
            "summary": {"homework": False, "state": "needs_review"},
            "runs": [
                {
                    "status": "proposed",
                    "proposals": [
                        {
                            "proposal_type": "material",
                            "decision": {"action": "automatic", "status": "approved"},
                        }
                    ],
                }
            ],
        }
    response = setup["client"].get(
        f"/groups/{setup['group']}/review", headers=headers(setup["users"]["admin"])
    )
    assert response.status_code == 200 and response.json() == []


def test_failed_photo_copy_is_cleaned_and_waits_for_review(setup):
    from io import BytesIO

    from sqlalchemy import select

    from app.auto_publication import publish_photo_materials
    from app.material_library import Material
    from app.models import Draft, TelegramIntegration, TelegramPhoto

    class Store:
        def __init__(self):
            self.data = {"a" * 32: b"\xff\xd8\xffsynthetic\xff\xd9"}

        def open(self, key):
            return BytesIO(self.data[key])

        def put(self, key, src, mime):
            self.data[key] = src.read()
            raise OSError("failure after upload")

        def delete(self, key):
            self.data.pop(key, None)

    store = Store()
    with Session(setup["engine"]) as db, db.begin():
        db.add(
            TelegramIntegration(
                group_id=setup["group"], chat_id="chat", topic_id="topic"
            )
        )
        db.add(
            TelegramPhoto(
                group_id=setup["group"],
                chat_id="chat",
                topic_id="topic",
                message_id=1,
                file_id="fake",
                size_bytes=12,
                blob_key="a" * 32,
            )
        )
        draft = db.get(Draft, setup["draft"])
        draft.source_context = {
            "group_id": setup["group"],
            "chat_id": "chat",
            "topic_id": "topic",
            "messages": [
                {
                    "id": 1,
                    "chat_id": "chat",
                    "topic_id": "topic",
                    "attachments": [{"id": "1", "kind": "photo"}],
                }
            ],
        }
        draft.proposal_set = {
            "runs": [
                {
                    "agent_id": "material_proposal",
                    "status": "proposed",
                    "proposals": [
                        {
                            "proposal_type": "material",
                            "source_ids": [1],
                            "fields": {
                                "attachment_id": "1",
                                "category_id": "Фото",
                                "subject_ids": ["Математика"],
                                "assignment_ids": [],
                            },
                            "uncertainty": [],
                        }
                    ],
                }
            ]
        }
    assert publish_photo_materials(setup["engine"], setup["draft"], store) == 0
    assert list(store.data) == ["a" * 32]
    with Session(setup["engine"]) as db:
        assert (
            db.scalar(select(Material).where(Material.group_id == setup["group"]))
            is None
        )
        assert (
            db.get(Draft, setup["draft"])
            .proposal_set["runs"][0]["proposals"][0]
            .get("decision")
            is None
        )


def test_automatic_change_requires_explicit_date_evidence(setup):
    from app.auto_publication import apply_changes
    from app.models import Assignment, Draft

    with Session(setup["engine"]) as db, db.begin():
        draft = db.get(Draft, setup["draft"])
        assignment = Assignment(
            group_id=setup["group"],
            lesson_id=setup["lesson"],
            draft_id=draft.id,
            text="Задание",
        )
        db.add(assignment)
        db.flush()
        from zoneinfo import ZoneInfo

        from app.models import Lesson

        lesson = db.get(Lesson, setup["lesson"])
        target_date = (
            lesson.starts_at.astimezone(ZoneInfo("Europe/Moscow")).date().isoformat()
        )
        draft.source_context = {
            "group_id": setup["group"],
            "messages": [{"id": 1, "text": "Дедлайн перенесён"}],
        }
        draft.proposal_set = {
            "runs": [
                {
                    "agent_id": "assignment_change",
                    "status": "proposed",
                    "proposals": [
                        {
                            "proposal_type": "assignment_change",
                            "source_ids": [1],
                            "fields": {
                                "kind": "update",
                                "assignment_id": assignment.id,
                                "new_text": None,
                                "new_due_date": target_date,
                            },
                            "assignment_snapshot_version": 1,
                            "uncertainty": [],
                        }
                    ],
                }
            ]
        }
        assert apply_changes(db, draft) == 0
        assert assignment.version == 1
