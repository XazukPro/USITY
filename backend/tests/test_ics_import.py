import pytest

from app.ics_import import CalendarImportError, parse_calendar


def make_ics(events):
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + events + "END:VCALENDAR\r\n"
    ).encode()


def event(
    uid="a",
    summary="Анализ. Подгруппа 2",
    rule="RRULE:FREQ=WEEKLY;INTERVAL=2;UNTIL=20261229T100000\r\n",
    extra="",
):
    return (
        "BEGIN:VEVENT\r\nUID:"
        + uid
        + "\r\nDTSTART;TZID=Europe/Moscow:20261201T083000\r\n"
        "DTEND;TZID=Europe/Moscow:20261201T100500\r\nSUMMARY:" + summary + "\r\n"
        "DESCRIPTION:Иванов И.И. Тестовая группа\r\nLOCATION:А-101\r\n"
        + rule
        + extra
        + "END:VEVENT\r\n"
    )


def test_local_until_biweekly_folding_and_floating_exdate():
    data = make_ics(
        event(
            summary="Аналитическая гео\r\n метрия. Подгруппа 2",
            extra="EXDATE:20261215T083000\r\n",
        )
    )
    result = parse_calendar(data)
    item = result["series"][0]
    assert item["subject"] == "Аналитическая геометрия"
    assert item["subgroup"] == 2
    assert item["location"] == "А-101"
    assert [x["start"] for x in item["occurrences"]] == [
        "2026-12-01T08:30:00+03:00",
        "2026-12-29T08:30:00+03:00",
    ]
    assert item["kind"] is None
    assert any("часов" in w.lower() for w in result["warnings"])


def test_single_event_without_location_is_preserved():
    result = parse_calendar(make_ics(event(rule="")))
    assert len(result["series"][0]["occurrences"]) == 1
    assert result["series"][0]["occurrences"][0]["end"] == "2026-12-01T10:05:00+03:00"


def test_invalid_or_unbounded_input_is_rejected():
    with pytest.raises(CalendarImportError):
        parse_calendar(b"not a calendar")
    with pytest.raises(CalendarImportError):
        parse_calendar(make_ics(event(rule="RRULE:FREQ=MINUTELY\r\n")))
    with pytest.raises(CalendarImportError):
        parse_calendar(make_ics(event(rule="RRULE:FREQ=WEEKLY\r\n")))


def test_preview_and_publish_preserve_existing_lessons_and_are_idempotent(setup):
    import base64

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.models import Assignment, GroupDetails, Lesson, LessonDetails

    with Session(setup["engine"]) as db, db.begin():
        db.add(
            GroupDetails(
                group_id=setup["group"],
                name="Тест",
                invite_nonce="synthetic",
                semester={
                    "start": "2026-09-01",
                    "end": "2027-01-31",
                    "alternating": True,
                    "subjects": [
                        {
                            "id": 0,
                            "name": "Математика",
                            "groups": 0,
                            "kinds": ["lecture"],
                            "aliases": [],
                        }
                    ],
                    "slots": [],
                },
            )
        )
        db.add(
            Assignment(
                group_id=setup["group"],
                lesson_id=setup["lesson"],
                draft_id=setup["draft"],
                text="Не потерять ДЗ",
            )
        )
    token = {"Authorization": "Bearer " + setup["users"]["admin"]}
    other = {"Authorization": "Bearer " + setup["users"]["student"]}
    url = f"/groups/{setup['group']}/schedule-import"
    content = base64.b64encode(make_ics(event(rule=""))).decode()
    assert (
        setup["client"]
        .post(url + "/preview", headers=other, json={"content": content})
        .status_code
        == 403
    )
    response = setup["client"].post(
        url + "/preview", headers=token, json={"content": content}
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert len(preview["series"]) == 1
    entry = preview["series"][0]
    entry.update(
        subject="Математика", teacher="Иванов", location="А-101", kind="seminar"
    )
    data = {
        "content": content,
        "preview_version": preview["preview_version"],
        "import_id": "test-import-1",
        "series": [entry],
    }
    compared = setup["client"].post(url + "/compare", headers=token, json=data)
    assert compared.status_code == 200 and compared.json()["created"] == 1
    with Session(setup["engine"]) as db:
        assert (
            len(
                list(
                    db.scalars(select(Lesson).where(Lesson.group_id == setup["group"]))
                )
            )
            == 2
        )
    published = setup["client"].post(url + "/publish", headers=token, json=data)
    assert published.status_code == 200, published.text
    assert published.json()["created"] == 1
    assert (
        setup["client"].post(url + "/publish", headers=token, json=data).json()
        == published.json()
    )
    with Session(setup["engine"]) as db:
        assert db.get(Lesson, setup["lesson"]) is not None
        assert (
            db.scalar(
                select(Assignment).where(Assignment.draft_id == setup["draft"])
            ).text
            == "Не потерять ДЗ"
        )
        imported = db.scalar(
            select(Lesson).where(
                Lesson.group_id == setup["group"],
                Lesson.subject == "Математика",
                Lesson.id != setup["lesson"],
                Lesson.id != setup["past"],
            )
        )
        assert imported is not None
        assert db.get(LessonDetails, imported.id).kind == "seminar"


def test_publish_without_type_and_rejects_stale_preview(setup):
    import base64
    from datetime import timedelta

    from sqlalchemy.orm import Session

    from app.models import GroupDetails, Lesson, LessonDetails, utc_now

    with Session(setup["engine"]) as db, db.begin():
        db.add(
            GroupDetails(
                group_id=setup["group"],
                name="Тест",
                invite_nonce="synthetic",
                semester={
                    "start": "2026-09-01",
                    "end": "2027-01-31",
                    "alternating": True,
                    "subjects": [],
                    "slots": [],
                },
            )
        )
    token = {"Authorization": "Bearer " + setup["users"]["admin"]}
    url = f"/groups/{setup['group']}/schedule-import"
    content = base64.b64encode(make_ics(event(rule=""))).decode()
    preview = (
        setup["client"]
        .post(url + "/preview", headers=token, json={"content": content})
        .json()
    )
    data = {
        "content": content,
        "preview_version": preview["preview_version"],
        "import_id": "second",
        "series": preview["series"],
    }
    compared = setup["client"].post(url + "/compare", headers=token, json=data)
    assert compared.status_code == 200 and compared.json()["created"] == 1
    with Session(setup["engine"]) as db, db.begin():
        db.add(
            Lesson(
                group_id=setup["group"],
                subject="Новое",
                teacher="",
                location="",
                starts_at=utc_now() + timedelta(days=10),
                ends_at=utc_now() + timedelta(days=10, hours=1),
            )
        )
    assert (
        setup["client"].post(url + "/publish", headers=token, json=data).status_code
        == 409
    )
    preview = (
        setup["client"]
        .post(url + "/preview", headers=token, json={"content": content})
        .json()
    )
    data.update(preview_version=preview["preview_version"], series=preview["series"])
    published = setup["client"].post(url + "/publish", headers=token, json=data)
    assert published.status_code == 200 and published.json()["created"] == 1
    with Session(setup["engine"]) as db:
        imported = (
            db.query(Lesson).filter_by(group_id=setup["group"], subject="Анализ").one()
        )
        assert db.get(LessonDetails, imported.id).kind == "unspecified"
    lessons = (
        setup["client"].get(f"/groups/{setup['group']}/lessons", headers=token).json()
    )
    assert (
        next(lesson for lesson in lessons if lesson["id"] == imported.id)["kind"]
        == "unspecified"
    )


def test_conflicting_existing_lesson_is_not_overwritten(setup):
    import base64
    from datetime import UTC, datetime

    from sqlalchemy.orm import Session

    from app.models import Assignment, GroupDetails, Lesson, LessonDetails

    with Session(setup["engine"]) as db, db.begin():
        db.add(
            GroupDetails(
                group_id=setup["group"],
                name="Тест",
                invite_nonce="test",
                semester={
                    "start": "2026-09-01",
                    "end": "2027-01-31",
                    "alternating": True,
                    "subjects": [
                        {
                            "id": 0,
                            "name": "Математика",
                            "groups": 2,
                            "kinds": ["lecture"],
                            "aliases": [],
                        }
                    ],
                    "slots": [],
                },
            )
        )
        lesson = db.get(Lesson, setup["lesson"])
        lesson.subject = "Математика"
        lesson.starts_at = datetime(2026, 12, 1, 5, 30, tzinfo=UTC)
        lesson.ends_at = datetime(2026, 12, 1, 7, 5, tzinfo=UTC)
        lesson.teacher = "Старый преподаватель"
        lesson.location = "Старая аудитория"
        db.add(LessonDetails(lesson_id=lesson.id, kind="lecture", subgroup=2))
        db.add(
            Assignment(
                group_id=setup["group"],
                lesson_id=lesson.id,
                draft_id=setup["draft"],
                text="ДЗ",
            )
        )
    headers = {"Authorization": "Bearer " + setup["users"]["admin"]}
    path = f"/groups/{setup['group']}/schedule-import"
    content = base64.b64encode(make_ics(event(rule=""))).decode()
    preview = (
        setup["client"]
        .post(path + "/preview", headers=headers, json={"content": content})
        .json()
    )
    preview["series"][0].update(
        subject="Математика",
        teacher="Старый преподаватель",
        location="Старая аудитория",
    )
    payload = {
        "content": content,
        "preview_version": preview["preview_version"],
        "import_id": "conflict-check",
        "series": preview["series"],
    }
    identical = setup["client"].post(path + "/compare", headers=headers, json=payload)
    assert identical.status_code == 200 and identical.json()["unchanged"] == 1
    preview["series"][0].update(teacher="Новый преподаватель", kind="lecture")
    compared = setup["client"].post(path + "/compare", headers=headers, json=payload)
    assert compared.status_code == 200
    assert compared.json()["conflicts"] == 1
    assert (
        compared.json()["conflict_examples"][0]["existing_teacher"]
        == "Старый преподаватель"
    )
    published = setup["client"].post(path + "/publish", headers=headers, json=payload)
    assert published.status_code == 200 and published.json()["created"] == 0
    with Session(setup["engine"]) as db:
        lesson = db.get(Lesson, setup["lesson"])
        assert lesson.teacher == "Старый преподаватель"
        assert (
            db.query(Assignment).filter_by(draft_id=setup["draft"]).one().lesson_id
            == lesson.id
        )
