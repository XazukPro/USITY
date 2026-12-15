"""Bounded iCalendar preview. No persistence or model inference happens here."""

import re
import secrets
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from icalendar import Calendar

MAX_BYTES = 2_000_000
MAX_EVENTS = 300
MAX_OCCURRENCES = 6000
MAX_DURATION_DAYS = 370
DEFAULT_ZONE = ZoneInfo("Europe/Moscow")


class CalendarImportError(ValueError):
    pass


def _timestamp(value, tz, warnings):
    if not isinstance(value, datetime):
        raise CalendarImportError("Поддерживаются только события с датой и временем")
    if value.tzinfo is None:
        warnings.add(
            "Время без часового пояса трактуется в часовом поясе начала занятия."
        )
        value = value.replace(tzinfo=tz)
    return value


def _values(item, key):
    result = item.get(key)
    if result is None:
        return []
    props = result if isinstance(result, list) else [result]
    return [entry.dt for prop in props for entry in prop.dts]


def _clean(value, limit=500):
    text = str(value or "").strip()
    if len(text) > limit or any(ord(c) < 32 and c not in "\n\t" for c in text):
        raise CalendarImportError("Недопустимый или слишком длинный текст события")
    return text


def _weekly_dates(item, start, end, warnings):
    rule = item.get("RRULE")
    exclusions = {
        _timestamp(value, start.tzinfo, warnings).astimezone(UTC)
        for value in _values(item, "EXDATE")
    }
    if item.get("RDATE") or item.get("RECURRENCE-ID"):
        raise CalendarImportError(
            "Изменения отдельных событий RDATE/RECURRENCE-ID пока не поддерживаются"
        )
    if rule is None:
        return [] if start.astimezone(UTC) in exclusions else [(start, end)]
    if set(rule) - {"FREQ", "INTERVAL", "UNTIL", "COUNT", "WKST"}:
        raise CalendarImportError("Это правило повторения пока не поддерживается")
    if list(rule.get("FREQ", [])) != ["WEEKLY"]:
        raise CalendarImportError("Поддерживаются только еженедельные повторения")
    interval = int(rule.get("INTERVAL", [1])[0])
    count_value = rule.get("COUNT", [None])[0]
    count = int(count_value) if count_value is not None else None
    until_value = rule.get("UNTIL", [None])[0]
    if (
        interval not in (1, 2)
        or (count is None and until_value is None)
        or (count is not None and not 1 <= count <= 54)
    ):
        raise CalendarImportError(
            "Укажите ограниченное повторение раз в одну или две недели"
        )
    if count is not None and until_value is not None:
        raise CalendarImportError("Одновременные COUNT и UNTIL не поддерживаются")
    until = None
    if until_value is not None:
        if isinstance(until_value, date) and not isinstance(until_value, datetime):
            until = datetime.combine(until_value, time.max, start.tzinfo)
        else:
            until = _timestamp(until_value, start.tzinfo, warnings)
        if until.astimezone(UTC) < start.astimezone(UTC) or until - start > timedelta(
            days=MAX_DURATION_DAYS
        ):
            raise CalendarImportError("Период повторения должен быть не более года")
    duration = end.astimezone(UTC) - start.astimezone(UTC)
    results = []
    for i in range(count or 54):
        local = start + timedelta(weeks=i * interval)
        if (local - start).days > MAX_DURATION_DAYS:
            if until is None:
                raise CalendarImportError("Период повторения должен быть не более года")
            break
        if until is not None and local.astimezone(UTC) > until.astimezone(UTC):
            break
        if local.astimezone(UTC) not in exclusions:
            finish = (local.astimezone(UTC) + duration).astimezone(start.tzinfo)
            results.append((local, finish))
    return results


def parse_calendar(data: bytes):
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise CalendarImportError("Файл должен быть не больше 2 МБ")
    try:
        data.decode("utf-8-sig")
        calendar = Calendar.from_ical(data)
    except (ValueError, UnicodeError, TypeError) as exc:
        raise CalendarImportError(
            "Не удалось прочитать файл ICS в кодировке UTF-8"
        ) from exc
    if calendar.name != "VCALENDAR":
        raise CalendarImportError("В файле нет календаря")
    events = list(calendar.walk("VEVENT"))
    if not 0 < len(events) <= MAX_EVENTS:
        raise CalendarImportError("Нужно от 1 до 300 событий календаря")
    warnings = set()
    result = []
    seen_ids = set()
    count = 0
    for index, item in enumerate(events):
        if item.errors or str(item.get("STATUS", "")).upper() == "CANCELLED":
            raise CalendarImportError(
                "В календаре есть некорректное или отменённое событие"
            )
        uid = _clean(item.get("UID"), 200)
        if not uid or uid in seen_ids:
            raise CalendarImportError("У событий должны быть разные идентификаторы UID")
        seen_ids.add(uid)
        try:
            start = _timestamp(item.decoded("DTSTART"), DEFAULT_ZONE, warnings)
            end = _timestamp(item.decoded("DTEND"), start.tzinfo, warnings)
        except (KeyError, ValueError, TypeError) as exc:
            raise CalendarImportError(
                "Не удалось определить время начала и окончания"
            ) from exc
        if (
            not timedelta(0)
            < end.astimezone(UTC) - start.astimezone(UTC)
            <= timedelta(hours=24)
        ):
            raise CalendarImportError("Проверьте продолжительность занятия")
        summary = _clean(item.get("SUMMARY"), 200)
        if not summary:
            raise CalendarImportError("У занятия нет названия")
        match = re.search(r"\.\s*Подгруппа\s+(\d{1,2})\s*$", summary, re.IGNORECASE)
        subgroup = int(match.group(1)) if match else None
        subject = summary[: match.start()].strip() if match else summary
        description = _clean(item.get("DESCRIPTION"))
        teacher = re.sub(
            r"(?:^|\s)[А-ЯA-Z][\d]{1,3}-[\d]{2,4}\s*$", "", description
        ).strip()
        location = _clean(item.get("LOCATION"), 200)
        dates = _weekly_dates(item, start, end, warnings)
        count += len(dates)
        if count > MAX_OCCURRENCES:
            raise CalendarImportError("Слишком много занятий в файле")
        result.append(
            {
                "id": str(index),
                "source_name": summary,
                "subject": subject,
                "teacher": teacher,
                "location": location,
                "subgroup": subgroup,
                "kind": None,
                "selected": True,
                "excluded_dates": [
                    _timestamp(value, start.tzinfo, warnings).isoformat()
                    for value in _values(item, "EXDATE")
                ],
                "occurrences": [
                    {"start": a.isoformat(), "end": b.isoformat()} for a, b in dates
                ],
            }
        )
    return {"series": result, "warnings": sorted(warnings), "occurrence_count": count}


def install_ics_import(app, DB, Member, Identity):
    import base64
    import binascii
    import hashlib
    import json
    from copy import deepcopy
    from typing import Annotated, Literal

    from fastapi import HTTPException
    from pydantic import Field, StringConstraints, model_validator
    from sqlalchemy import select

    from app.auth import require_group
    from app.models import (
        Account,
        ActionEvent,
        GroupDetails,
        Lesson,
        LessonDetails,
        Membership,
        StudyGroup,
    )
    from app.schemas import InputModel

    class Upload(InputModel):
        content: str = Field(min_length=1, max_length=2_700_000)

    class Occurrence(InputModel):
        start: datetime
        end: datetime
        selected: bool = True

    class Series(InputModel):
        id: str = Field(min_length=1, max_length=20)
        source_name: str = Field(max_length=200)
        subject: Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
        ]
        teacher: str = Field(max_length=200)
        location: str = Field(max_length=200)
        subgroup: int | None = Field(default=None, ge=1, le=100)
        kind: Literal["lecture", "seminar", "lab"] | None = None
        selected: bool = True
        existing_count: int = Field(default=0, ge=0)
        excluded_dates: list[str] = Field(default_factory=list, max_length=6000)
        occurrences: list[Occurrence] = Field(max_length=6000)

    class Publication(Upload):
        import_id: str = Field(
            min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$"
        )
        preview_version: str = Field(min_length=64, max_length=64)
        series: list[Series] = Field(min_length=1, max_length=300)

    class GroupImport(Upload):
        name: Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
        ]
        start: date
        end: date
        alternating: bool
        import_id: str = Field(
            min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$"
        )
        series: list[Series] = Field(min_length=1, max_length=300)

        @model_validator(mode="after")
        def semester_dates(self):
            if not 0 <= (self.end - self.start).days <= 366:
                raise ValueError("Семестр должен укладываться в год")
            return self

    def parse(content):
        try:
            raw = base64.b64decode(content, validate=True)
            return parse_calendar(raw)
        except (binascii.Error, ValueError, CalendarImportError) as exc:
            raise HTTPException(422, "Не удалось прочитать ICS: " + str(exc)) from None

    def state(db, group):
        rows = list(
            db.execute(
                select(Lesson, LessonDetails)
                .outerjoin(LessonDetails)
                .where(Lesson.group_id == group)
                .order_by(Lesson.id)
            )
        )
        details = db.get(GroupDetails, group)
        if details is None:
            raise HTTPException(404, "Настройки группы не найдены")
        snapshot = {
            "semester": details.semester,
            "lessons": [
                {
                    "id": lesson.id,
                    "subject": lesson.subject,
                    "start": lesson.starts_at.isoformat(),
                    "end": lesson.ends_at.isoformat(),
                    "teacher": lesson.teacher,
                    "location": lesson.location,
                    "kind": info.kind if info else None,
                    "subgroup": info.subgroup if info else None,
                }
                for lesson, info in rows
            ],
        }
        version = hashlib.sha256(
            json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        return details, rows, version

    def identity(subject, start, subgroup):
        return (subject.casefold().strip(), start.astimezone(UTC), subgroup)

    @app.post("/groups/{group_id}/schedule-import/preview")
    def preview(group_id: str, body: Upload, db: DB, member: Member):
        require_group(member, group_id, admin=True)
        result = parse(body.content)
        details, rows, version = state(db, group_id)
        existing = {
            identity(lesson.subject, lesson.starts_at, info.subgroup if info else None)
            for lesson, info in rows
        }
        for item in result["series"]:
            item["existing_count"] = sum(
                identity(
                    item["subject"],
                    datetime.fromisoformat(o["start"]),
                    item["subgroup"],
                )
                in existing
                for o in item["occurrences"]
            )
        result["preview_version"] = version
        result["subjects"] = [
            subject["name"] for subject in details.semester.get("subjects", [])
        ]
        return result

    def apply(group_id, body, db, member, *, compare_only, setup_hash=None):
        require_group(member, group_id, admin=True)
        payload = body.model_dump(mode="json")
        payload_hash = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        group = db.scalar(
            select(GroupDetails)
            .where(GroupDetails.group_id == group_id)
            .with_for_update()
        )
        if group is None:
            raise HTTPException(404, "Настройки группы не найдены")
        event_key = "schedule_import:" + body.import_id
        existing_event = db.scalar(
            select(ActionEvent).where(
                ActionEvent.group_id == group_id, ActionEvent.event_key == event_key
            )
        )
        if existing_event:
            if existing_event.details.get("payload_hash") != payload_hash:
                raise HTTPException(409, "Идентификатор импорта уже использован")
            return existing_event.details["result"]
        parsed = parse(body.content)
        original = {item["id"]: item for item in parsed["series"]}
        if len(original) != len(body.series) or {
            item.id for item in body.series
        } != set(original):
            raise HTTPException(422, "Список событий изменился; загрузите файл снова")
        details, rows, version = state(db, group_id)
        if version != body.preview_version:
            raise HTTPException(409, "Расписание изменилось; обновите предпросмотр")
        existing = {
            identity(
                lesson.subject, lesson.starts_at, info.subgroup if info else None
            ): (lesson, info)
            for lesson, info in rows
        }
        semester = deepcopy(details.semester)
        subjects = semester.get("subjects", [])
        by_name = {s["name"].casefold().strip(): s for s in subjects}
        next_id = max((s["id"] for s in subjects), default=-1) + 1
        created = skipped = conflicting = 0
        conflict_examples = []
        for item in body.series:
            if not item.selected:
                continue
            source = original[item.id]
            if len(item.occurrences) != len(source["occurrences"]):
                raise HTTPException(422, "Неверное количество повторений")
            subject = by_name.get(item.subject.casefold())
            if subject is None:
                if len(subjects) >= 80:
                    raise HTTPException(422, "Слишком много предметов")
                subject = {
                    "id": next_id,
                    "name": item.subject,
                    "groups": 0,
                    "kinds": ["lecture", "seminar", "lab"] if item.kind is None else [],
                    "aliases": [],
                }
                next_id += 1
                subjects.append(subject)
                by_name[item.subject.casefold()] = subject
            if item.kind is not None and item.kind not in subject["kinds"]:
                subject["kinds"].append(item.kind)
            subject["groups"] = max(subject.get("groups", 0), item.subgroup or 0)
            for occurrence, src in zip(
                item.occurrences, source["occurrences"], strict=True
            ):
                if not occurrence.selected:
                    continue
                if occurrence.start.tzinfo is None or occurrence.end.tzinfo is None:
                    raise HTTPException(422, "Укажите часовой пояс занятия")
                start = occurrence.start.astimezone(UTC)
                end = occurrence.end.astimezone(UTC)
                source_start = datetime.fromisoformat(src["start"]).astimezone(UTC)
                if not timedelta(0) < end - start <= timedelta(hours=24) or abs(
                    start - source_start
                ) > timedelta(days=370):
                    raise HTTPException(422, "Проверьте время и дату занятия")
                key = identity(subject["name"], start, item.subgroup)
                if key in existing:
                    old, info = existing[key]
                    if (
                        old.ends_at != end
                        or old.teacher != item.teacher
                        or old.location != item.location
                        or (
                            item.kind is not None
                            and (info.kind if info else None) != item.kind
                        )
                    ):
                        conflicting += 1
                        if len(conflict_examples) < 30:
                            conflict_examples.append(
                                {
                                    "subject": subject["name"],
                                    "start": occurrence.start.isoformat(),
                                    "existing_teacher": old.teacher,
                                    "incoming_teacher": item.teacher,
                                    "existing_location": old.location,
                                    "incoming_location": item.location,
                                    "existing_kind": info.kind if info else None,
                                    "incoming_kind": item.kind,
                                }
                            )
                    else:
                        skipped += 1
                    continue
                lesson = Lesson(
                    group_id=group_id,
                    subject=subject["name"],
                    teacher=item.teacher.strip(),
                    location=item.location.strip(),
                    starts_at=start,
                    ends_at=end,
                )
                db.add(lesson)
                db.flush()
                info = LessonDetails(
                    lesson_id=lesson.id,
                    kind=item.kind or "unspecified",
                    subgroup=item.subgroup,
                )
                db.add(info)
                existing[key] = (lesson, info)
                created += 1
        if not any(item.selected for item in body.series):
            raise HTTPException(422, "Выберите хотя бы одно занятие")
        semester["subjects"] = subjects
        details.semester = semester
        result = {
            "created": created,
            "unchanged": skipped,
            "conflicts": conflicting,
            "conflict_examples": conflict_examples,
        }
        if setup_hash is not None and not created:
            raise HTTPException(422, "Выберите хотя бы одно занятие с датой")
        if compare_only:
            db.rollback()
            return result
        db.add(
            ActionEvent(
                group_id=group_id,
                event_key=event_key,
                action="schedule_imported",
                actor=member.user_id,
                checked_by=member.user_id,
                checked_at=datetime.now(UTC),
                details={
                    "payload_hash": payload_hash,
                    "result": result,
                    **({"setup_hash": setup_hash} if setup_hash else {}),
                },
            )
        )
        db.commit()
        return result

    @app.post("/groups/{group_id}/schedule-import/compare")
    def compare(group_id: str, body: Publication, db: DB, member: Member):
        return apply(group_id, body, db, member, compare_only=True)

    @app.post("/groups/{group_id}/schedule-import/publish")
    def publish(group_id: str, body: Publication, db: DB, member: Member):
        return apply(group_id, body, db, member, compare_only=False)

    @app.post("/account/group-import/preview")
    def group_import_preview(body: Upload, db: DB, session: Identity):
        if db.get(Membership, session.user_id):
            raise HTTPException(409, "Вы уже состоите в группе")
        result = parse(body.content)
        result["subjects"] = []
        return result

    @app.post("/account/group-import")
    def create_group_import(body: GroupImport, db: DB, session: Identity):
        uid = session.user_id
        db.scalar(select(Account).where(Account.id == uid).with_for_update())
        setup_hash = hashlib.sha256(
            json.dumps(
                body.model_dump(mode="json"), sort_keys=True, ensure_ascii=False
            ).encode()
        ).hexdigest()
        member = db.get(Membership, uid)
        if member is not None:
            event = db.scalar(
                select(ActionEvent).where(
                    ActionEvent.group_id == member.group_id,
                    ActionEvent.event_key == "schedule_import:" + body.import_id,
                    ActionEvent.actor == uid,
                )
            )
            if (
                member.role == "owner"
                and event
                and event.details.get("setup_hash") == setup_hash
            ):
                return {"group_id": member.group_id, **event.details["result"]}
            raise HTTPException(409, "Вы уже состоите в группе")
        # Validate before allocating a group; subsequent writes commit together.
        parse(body.content)
        group = StudyGroup()
        db.add(group)
        db.flush()
        details = GroupDetails(
            group_id=group.id,
            name=body.name,
            invite_nonce=secrets.token_hex(16),
            semester={
                "name": body.name,
                "start": body.start.isoformat(),
                "end": body.end.isoformat(),
                "alternating": body.alternating,
                "subjects": [],
                "slots": [],
            },
        )
        member = Membership(user_id=uid, group_id=group.id, role="owner")
        db.add_all([details, member])
        db.flush()
        version = state(db, group.id)[2]
        publication = Publication(
            content=body.content,
            import_id=body.import_id,
            preview_version=version,
            series=body.series,
        )
        result = apply(
            group.id, publication, db, member, compare_only=False, setup_hash=setup_hash
        )
        return {"group_id": group.id, **result}
