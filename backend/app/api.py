import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.orm import Session

from app.accounts import install_accounts
from app.auth import authenticate, require_group
from app.db import make_engine
from app.group_access import (
    allowed_lessons,
    assignment_audience,
    audience_visible_to,
    subject_group_counts,
)
from app.ics_import import install_ics_import
from app.mail_codes import LoginMail
from app.material_library import (
    BlobCleanup,
    Material,
    _drain,
    _storage,
    install_material_library,
)
from app.models import (
    ActionEvent,
    Assignment,
    AssignmentSubgroup,
    Completion,
    Draft,
    GroupDetails,
    Lesson,
    LessonDetails,
    utc_now,
)
from app.proposal_review import install_proposal_review
from app.review_photo import install_review_photo
from app.schemas import (
    CompletionInput,
    DecisionInput,
    JournalHomeworkDecision,
    LessonBatchUpdate,
    LessonInput,
    LessonUpdate,
    ManualAssignmentInput,
)
from app.telegram import ConnectionDenied, connection_status, issue_connect_code

log = logging.getLogger(__name__)


def lesson_json(lesson):
    return {
        key: getattr(lesson, key)
        for key in ("id", "subject", "starts_at", "ends_at", "teacher", "location")
    }


def _review_needed(draft):
    data = draft.proposal_set or {}
    summary = data.get("summary") or {}
    runs = data.get("runs", [])
    if (
        not summary
        or summary.get("state") == "waiting"
        or any(run.get("status") == "error" for run in runs)
    ):
        return True
    proposals = [proposal for run in runs for proposal in run.get("proposals", [])]
    if any(
        proposal.get("proposal_type")
        in {"material", "assignment_change", "duplicate_conflict"}
        and not proposal.get("decision")
        for proposal in proposals
    ):
        return True
    if summary.get("homework") and not summary.get("auto_publication"):
        return True
    automatic = summary.get("auto_publication") or any(
        (proposal.get("decision") or {}).get("action") == "automatic"
        for proposal in proposals
    )
    return not bool(automatic)


def create_app(database_url, *, login_mail=None):
    engine = make_engine(database_url)

    @asynccontextmanager
    async def lifespan(app):
        def cleanup():
            with Session(engine) as db:
                try:
                    if db.scalar(
                        select(BlobCleanup.blob_key)
                        .where(BlobCleanup.due <= utc_now())
                        .limit(1)
                    ):
                        _drain(db, _storage(app, db))
                except Exception:
                    log.warning("Material cleanup unavailable", exc_info=True)

        async def cleanup_loop():
            while True:
                await asyncio.sleep(60)
                await asyncio.to_thread(cleanup)

        worker = asyncio.create_task(cleanup_loop())
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
            engine.dispose()

    app = FastAPI(title="USITY API", version="0.1.0", lifespan=lifespan)

    def database():
        with Session(engine) as session:
            yield session

    DB = Annotated[Session, Depends(database)]
    Identity = install_accounts(app, DB, login_mail or LoginMail.configured())

    def current_member(db: DB, authorization: Annotated[str | None, Header()] = None):
        return authenticate(db, authorization)

    Member = Annotated[object, Depends(current_member)]
    install_material_library(app, DB, Member)
    install_proposal_review(app, DB, Member)
    install_review_photo(app, DB, Member)
    install_ics_import(app, DB, Member, Identity)

    @app.get("/me")
    def profile(db: DB, member: Member):
        data = {
            "user_id": member.user_id,
            "group_id": member.group_id,
            "role": member.role,
        }
        if member.role in ("owner", "admin"):
            data["subject_group_counts"] = subject_group_counts(db, member.group_id)
            pending = db.scalars(
                select(Draft).where(
                    Draft.group_id == member.group_id, Draft.status == "pending"
                )
            )
            data["pending_review_count"] = sum(
                1 for draft in pending if _review_needed(draft)
            )
            data["pending_review_count"] += db.scalar(
                select(func.count())
                .select_from(ActionEvent)
                .where(
                    ActionEvent.group_id == member.group_id,
                    ActionEvent.checked_at.is_(None),
                )
            )
        return data

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/groups/{group_id}/telegram")
    def telegram_status(group_id: str, db: DB, member: Member):
        require_group(member, group_id, admin=True)
        return connection_status(db, group_id)

    @app.post("/groups/{group_id}/telegram/connect-code")
    def telegram_connect_code(group_id: str, db: DB, member: Member):
        require_group(member, group_id)
        try:
            code, expires_at = issue_connect_code(db, member)
        except ConnectionDenied as exc:
            raise HTTPException(403, str(exc)) from exc
        return {"code": code, "expires_at": expires_at}

    @app.get("/groups/{group_id}/lessons")
    def lessons(group_id: str, db: DB, member: Member):
        require_group(member, group_id)
        return [
            {**lesson_json(row), "kind": kind or "lecture", "subgroup": subgroup}
            for row, kind, subgroup in db.execute(
                select(Lesson, LessonDetails.kind, LessonDetails.subgroup)
                .outerjoin(LessonDetails)
                .where(Lesson.id.in_(allowed_lessons(member)))
                .order_by(Lesson.starts_at, Lesson.id)
            )
        ]

    @app.post("/groups/{group_id}/lessons", status_code=201)
    def create_lesson(group_id: str, body: LessonInput, db: DB, member: Member):
        require_group(member, group_id, admin=True)
        db.scalar(
            select(GroupDetails)
            .where(GroupDetails.group_id == group_id)
            .with_for_update()
        )
        lesson = Lesson(group_id=group_id, **body.model_dump())
        db.add(lesson)
        db.commit()
        return lesson_json(lesson)

    @app.put("/groups/{group_id}/lessons/{lesson_id}")
    def update_lesson(
        group_id: str, lesson_id: str, body: LessonUpdate, db: DB, member: Member
    ):
        require_group(member, group_id, admin=True)
        row = db.scalar(
            select(Lesson)
            .where(Lesson.id == lesson_id, Lesson.group_id == group_id)
            .with_for_update()
        )
        if row is None:
            raise HTTPException(404, "Пара не найдена")
        if (
            row.starts_at != body.expected_starts_at
            or row.ends_at != body.expected_ends_at
        ):
            raise HTTPException(409, "Пара изменилась, обновите расписание")
        changed_time = row.starts_at != body.starts_at or row.ends_at != body.ends_at
        row.starts_at, row.ends_at = body.starts_at, body.ends_at
        row.teacher, row.location = body.teacher.strip(), body.location.strip()
        if changed_time:
            db.execute(
                update(Assignment)
                .where(Assignment.lesson_id == row.id)
                .values(version=Assignment.version + 1)
            )
        db.add(
            ActionEvent(
                group_id=group_id,
                event_key="lesson-update:" + str(uuid4()),
                action="lesson_updated",
                details={"lesson_id": row.id},
                actor=member.user_id,
            )
        )
        db.commit()
        return lesson_json(row)

    @app.put("/groups/{group_id}/schedule/batch")
    def update_lessons(group_id: str, body: LessonBatchUpdate, db: DB, member: Member):
        require_group(member, group_id, admin=True)
        items = {item.id: item for item in body.lessons}
        rows = db.scalars(
            select(Lesson)
            .where(Lesson.group_id == group_id, Lesson.id.in_(items))
            .order_by(Lesson.id)
            .with_for_update()
        ).all()
        if len(rows) != len(items):
            raise HTTPException(404, "Некоторые пары не найдены")
        for row in rows:
            item = items[row.id]
            if (
                row.starts_at != item.expected_starts_at
                or row.ends_at != item.expected_ends_at
            ):
                raise HTTPException(409, "Расписание изменилось, обновите экран")
        for row in rows:
            item = items[row.id]
            if row.starts_at != item.starts_at or row.ends_at != item.ends_at:
                db.execute(
                    update(Assignment)
                    .where(Assignment.lesson_id == row.id)
                    .values(version=Assignment.version + 1)
                )
            row.starts_at, row.ends_at = item.starts_at, item.ends_at
            row.teacher, row.location = item.teacher.strip(), item.location.strip()
        db.add(
            ActionEvent(
                group_id=group_id,
                event_key="lesson-batch:" + str(uuid4()),
                action="lessons_updated",
                details={"lesson_ids": sorted(items)},
                actor=member.user_id,
            )
        )
        db.commit()
        return {"updated": len(rows)}

    @app.get("/groups/{group_id}/action-journal")
    def action_journal(group_id: str, db: DB, member: Member):
        require_group(member, group_id, admin=True)
        rows = db.scalars(
            select(ActionEvent)
            .where(ActionEvent.group_id == group_id)
            .order_by(ActionEvent.created_at.desc(), ActionEvent.id.desc())
            .limit(200)
        )
        return [
            {
                key: getattr(row, key)
                for key in (
                    "id",
                    "draft_id",
                    "action",
                    "details",
                    "actor",
                    "created_at",
                    "checked_by",
                    "checked_at",
                )
            }
            for row in rows
        ]

    @app.get("/groups/{group_id}/action-journal/{event_id}")
    def action_event(group_id: str, event_id: str, db: DB, member: Member):
        require_group(member, group_id, admin=True)
        event = db.scalar(
            select(ActionEvent).where(
                ActionEvent.group_id == group_id, ActionEvent.id == event_id
            )
        )
        if event is None:
            raise HTTPException(404, "Событие не найдено")
        draft = db.get(Draft, event.draft_id) if event.draft_id else None
        if draft and draft.group_id != group_id:
            raise HTTPException(404, "Событие не найдено")
        assignment_id = event.details.get("assignment_id")
        assignment = db.get(Assignment, assignment_id) if assignment_id else None
        if assignment and assignment.group_id != group_id:
            assignment = None
        groups = (
            list(
                db.scalars(
                    select(AssignmentSubgroup.subgroup).where(
                        AssignmentSubgroup.assignment_id == assignment.id
                    )
                )
            )
            if assignment
            else []
        )
        return {
            "id": event.id,
            "action": event.action,
            "details": event.details,
            "actor": event.actor,
            "created_at": event.created_at,
            "checked_by": event.checked_by,
            "checked_at": event.checked_at,
            "draft": {
                key: getattr(draft, key)
                for key in (
                    "id",
                    "text",
                    "version",
                    "status",
                    "source_context",
                    "model_output",
                    "model_version",
                    "prompt_version",
                    "proposal_set",
                )
            }
            if draft
            else None,
            "assignment": {
                "id": assignment.id,
                "text": assignment.text,
                "lesson_id": assignment.lesson_id,
                "version": assignment.version,
                "cancelled": assignment.cancelled_at is not None,
                "subgroups": groups,
            }
            if assignment
            else None,
        }

    @app.post("/groups/{group_id}/action-journal/{event_id}/checked")
    def check_action_event(group_id: str, event_id: str, db: DB, member: Member):
        require_group(member, group_id, admin=True)
        event = db.scalar(
            select(ActionEvent)
            .where(ActionEvent.group_id == group_id, ActionEvent.id == event_id)
            .with_for_update()
        )
        if event is None:
            raise HTTPException(404, "Событие не найдено")
        if event.checked_at is None:
            event.checked_by = member.user_id
            event.checked_at = utc_now()
            db.commit()
        return {"checked_by": event.checked_by, "checked_at": event.checked_at}

    @app.post("/groups/{group_id}/action-journal/{event_id}/material/remove")
    def remove_journal_material(group_id: str, event_id: str, db: DB, member: Member):
        require_group(member, group_id, admin=True)
        event = db.scalar(
            select(ActionEvent)
            .where(ActionEvent.group_id == group_id, ActionEvent.id == event_id)
            .with_for_update()
        )
        if event is None:
            raise HTTPException(404, "Событие не найдено")
        if event.action != "material_published":
            raise HTTPException(422, "Событие не относится к материалу")
        material = db.scalar(
            select(Material)
            .where(
                Material.group_id == group_id,
                Material.id == event.details.get("material_id"),
                Material.scope == "group",
            )
            .with_for_update()
        )
        if material is None:
            raise HTTPException(409, "Материал уже удалён")
        key = material.blob_key
        if key:
            db.add(BlobCleanup(blob_key=key, due=utc_now()))
            material.blob_key = None
        db.add(
            ActionEvent(
                group_id=group_id,
                draft_id=event.draft_id,
                event_key="admin:" + uuid4().hex,
                action="material_removed",
                actor=member.user_id,
                checked_by=member.user_id,
                checked_at=utc_now(),
                details={
                    "material_id": material.id,
                    "title": material.title,
                    "category": material.category,
                    "subjects": material.subjects,
                },
            )
        )
        event.checked_by = member.user_id
        event.checked_at = utc_now()
        db.delete(material)
        db.commit()
        if key:
            _drain(db, _storage(app, db), key)
        return {"deleted": True}

    @app.post("/groups/{group_id}/action-journal/{event_id}/homework")
    def correct_journal_homework(
        group_id: str,
        event_id: str,
        body: JournalHomeworkDecision,
        db: DB,
        member: Member,
    ):
        require_group(member, group_id, admin=True)
        event = db.scalar(
            select(ActionEvent).where(
                ActionEvent.group_id == group_id, ActionEvent.id == event_id
            )
        )
        if event is None:
            raise HTTPException(404, "Событие не найдено")
        assignment_id = event.details.get("assignment_id")
        if (
            event.action
            not in {
                "homework_published",
                "homework_corrected",
                "homework_cancelled",
                "homework_restored",
            }
            or not assignment_id
        ):
            raise HTTPException(422, "Событие не относится к ДЗ")
        assignment = db.scalar(
            select(Assignment)
            .where(Assignment.id == assignment_id, Assignment.group_id == group_id)
            .with_for_update()
        )
        if assignment is None:
            raise HTTPException(404, "ДЗ не найдено")
        if assignment.version != body.expected_version or (
            (body.action == "restore") != (assignment.cancelled_at is not None)
        ):
            raise HTTPException(409, "ДЗ уже изменено; обновите журнал")
        previous = {
            "text": assignment.text,
            "lesson_id": assignment.lesson_id,
            "version": assignment.version,
        }
        if body.action == "update":
            lesson = db.scalar(
                select(Lesson)
                .where(Lesson.id == body.lesson_id, Lesson.group_id == group_id)
                .with_for_update()
            )
            if lesson is None or lesson.starts_at <= utc_now():
                raise HTTPException(422, "Выберите будущую пару этой группы")
            audience = assignment_audience(db, lesson, body.subgroups)
            assignment.text = body.text
            assignment.lesson_id = lesson.id
            db.execute(
                delete(AssignmentSubgroup).where(
                    AssignmentSubgroup.assignment_id == assignment.id
                )
            )
            db.add_all(
                AssignmentSubgroup(assignment_id=assignment.id, subgroup=g)
                for g in audience
            )
        elif body.action == "cancel":
            assignment.cancelled_at = utc_now()
            audience = []
        else:
            assignment.cancelled_at = None
            audience = list(
                db.scalars(
                    select(AssignmentSubgroup.subgroup).where(
                        AssignmentSubgroup.assignment_id == assignment.id
                    )
                )
            )
        assignment.version += 1
        db.add(
            ActionEvent(
                group_id=group_id,
                draft_id=event.draft_id,
                event_key="admin:" + uuid4().hex,
                action={
                    "update": "homework_corrected",
                    "cancel": "homework_cancelled",
                    "restore": "homework_restored",
                }[body.action],
                actor=member.user_id,
                checked_by=member.user_id,
                checked_at=utc_now(),
                details={
                    "assignment_id": assignment.id,
                    "previous": previous,
                    "text": assignment.text,
                    "lesson_id": assignment.lesson_id,
                    "subgroups": audience,
                    "assignment_version": assignment.version,
                },
            )
        )
        event.checked_by = member.user_id
        event.checked_at = utc_now()
        db.commit()
        return {
            "assignment_id": assignment.id,
            "version": assignment.version,
            "cancelled": assignment.cancelled_at is not None,
        }

    @app.get("/groups/{group_id}/review")
    def review(group_id: str, db: DB, member: Member):
        require_group(member, group_id, admin=True)
        return [
            {
                key: getattr(row, key)
                for key in (
                    "id",
                    "text",
                    "version",
                    "status",
                    "source_context",
                    "model_output",
                    "model_version",
                    "prompt_version",
                    "proposal_set",
                )
            }
            for row in db.scalars(
                select(Draft)
                .where(Draft.group_id == group_id, Draft.status == "pending")
                .order_by(Draft.created_at, Draft.id)
            )
            if _review_needed(row)
        ]

    @app.post("/groups/{group_id}/review/{draft_id}/decision")
    def decision(
        group_id: str, draft_id: str, body: DecisionInput, db: DB, member: Member
    ):
        require_group(member, group_id, admin=True)
        status = "approved" if body.action == "approve" else "rejected"
        current_draft = db.scalar(
            select(Draft)
            .where(Draft.id == draft_id, Draft.group_id == group_id)
            .with_for_update()
        )
        summary = (
            (current_draft.proposal_set or {}).get("summary") if current_draft else None
        )
        if summary is not None and summary.get("auto_publication"):
            raise HTTPException(
                409, "ДЗ уже опубликовано автоматически; измените его в журнале"
            )
        if body.action == "approve" and summary is not None:
            if not summary.get("homework"):
                raise HTTPException(422, "Это предложение не является новым ДЗ")
            if any(
                p.get("proposal_type")
                in {"new_homework", "incomplete_homework", "schedule_binding"}
                and p.get("decision", {}).get("status") == "rejected"
                for run in current_draft.proposal_set.get("runs", [])
                for p in run.get("proposals", [])
            ):
                raise HTTPException(
                    422, "Предложение уже отклонено; создайте новый черновик"
                )
            if body.text in {
                "Ожидается продолжение задания",
                "Предложения требуют проверки",
            }:
                raise HTTPException(422, "Заполните содержание задания")
            if any(
                p.get("proposal_type")
                in {"assignment_change", "material", "duplicate_conflict"}
                and p.get("decision") is None
                for run in current_draft.proposal_set.get("runs", [])
                for p in run.get("proposals", [])
            ):
                raise HTTPException(
                    422,
                    "Сначала обработайте остальные предложения: материалы, изменения и дубли",
                )
        result = db.execute(
            update(Draft)
            .where(
                Draft.id == draft_id,
                Draft.group_id == group_id,
                Draft.status == "pending",
                Draft.version == body.expected_version,
            )
            .values(
                status=status,
                version=Draft.version + 1,
                decided_by=member.user_id,
                decided_at=utc_now(),
                human_output=body.model_dump(exclude_unset=True),
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            db.rollback()
            current = db.scalar(
                select(Draft).where(Draft.id == draft_id, Draft.group_id == group_id)
            )
            if current is None:
                raise HTTPException(404, "Черновик не найден")
            published_id = db.scalar(
                select(Assignment.id).where(Assignment.draft_id == draft_id)
            )
            raise HTTPException(
                409,
                {
                    "message": "Черновик уже обработан или изменен",
                    "current_status": current.status,
                    "current_version": current.version,
                    "assignment_id": published_id,
                },
            )
        if body.action == "approve":
            lesson = db.scalar(
                select(Lesson)
                .where(Lesson.id == body.lesson_id, Lesson.group_id == group_id)
                .with_for_update()
            )
            if lesson is None:
                raise HTTPException(404, "Пара не найдена")
            if lesson.starts_at <= utc_now():
                raise HTTPException(422, "Выберите новый срок: эта пара уже началась")
        assignment_id = None
        if body.action == "approve":
            assignment = Assignment(
                group_id=group_id,
                lesson_id=body.lesson_id,
                draft_id=draft_id,
                text=body.text,
            )
            db.add(assignment)
            db.flush()
            assignment_id = assignment.id
            db.add_all(
                AssignmentSubgroup(assignment_id=assignment_id, subgroup=g)
                for g in assignment_audience(db, lesson, body.subgroups)
            )
        db.commit()
        return {"status": status, "assignment_id": assignment_id}

    @app.post("/groups/{group_id}/assignments/manual", status_code=201)
    def create_manual_assignment(
        group_id: str, body: ManualAssignmentInput, db: DB, member: Member
    ):
        require_group(member, group_id, admin=True)
        lesson = db.scalar(
            select(Lesson)
            .where(Lesson.id == body.lesson_id, Lesson.group_id == group_id)
            .with_for_update()
        )
        if lesson is None:
            raise HTTPException(404, "Пара не найдена")
        if lesson.starts_at <= utc_now():
            raise HTTPException(422, "Выберите будущую пару")
        audience = assignment_audience(db, lesson, body.subgroups)
        draft = Draft(
            group_id=group_id,
            event_id="manual-" + uuid4().hex,
            text=body.text,
            source_context={"messages": []},
            model_output={"kind": "manual"},
            model_version="manual",
            prompt_version="manual",
            status="approved",
            decided_by=member.user_id,
            decided_at=utc_now(),
            human_output=body.model_dump(),
        )
        db.add(draft)
        db.flush()
        assignment = Assignment(
            group_id=group_id, lesson_id=lesson.id, draft_id=draft.id, text=body.text
        )
        db.add(assignment)
        db.flush()
        db.add_all(
            AssignmentSubgroup(assignment_id=assignment.id, subgroup=g)
            for g in audience
        )
        db.commit()
        return {"assignment_id": assignment.id}

    @app.get("/groups/{group_id}/assignments")
    def assignments(
        group_id: str, db: DB, member: Member, include_completed: bool = False
    ):
        require_group(member, group_id)
        completed = exists().where(
            Completion.assignment_id == Assignment.id,
            Completion.user_id == member.user_id,
            Completion.version == Assignment.version,
            Completion.completed.is_(True),
        )
        query = select(Assignment, completed.label("completed")).where(
            Assignment.group_id == group_id,
            Assignment.cancelled_at.is_(None),
            Assignment.lesson_id.in_(allowed_lessons(member)),
            audience_visible_to(member),
        )
        if not include_completed:
            query = query.where(~completed)
        return [
            {
                "id": row.id,
                "lesson_id": row.lesson_id,
                "text": row.text,
                "version": row.version,
                **({"completed": done} if include_completed else {}),
            }
            for row, done in db.execute(query.order_by(Assignment.id))
        ]

    @app.put("/groups/{group_id}/assignments/{assignment_id}/completion")
    def complete(
        group_id: str, assignment_id: str, body: CompletionInput, db: DB, member: Member
    ):
        require_group(member, group_id)
        # Lock the assignment so two devices cannot race an insert or revision change.
        assignment = db.scalar(
            select(Assignment)
            .where(
                Assignment.id == assignment_id,
                Assignment.group_id == group_id,
                Assignment.cancelled_at.is_(None),
                Assignment.lesson_id.in_(allowed_lessons(member)),
                audience_visible_to(member),
            )
            .with_for_update()
        )
        if assignment is None:
            raise HTTPException(404, "ДЗ не найдено")
        if assignment.version != body.version:
            raise HTTPException(409, "ДЗ изменилось, обновите данные")
        # Database-native upsert also serializes writes under SQLite (no FOR UPDATE).
        if engine.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        values = {
            "assignment_id": assignment_id,
            "user_id": member.user_id,
            "version": body.version,
            "completed": body.completed,
            "updated_at": utc_now(),
        }
        db.execute(
            insert(Completion)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["assignment_id", "user_id"], set_=values
            )
        )
        db.commit()
        return {"completed": body.completed, "version": body.version}

    return app
