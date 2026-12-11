from contextlib import asynccontextmanager
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import exists, func, select, update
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
from app.mail_codes import LoginMail
from app.material_library import install_material_library
from app.models import (
    Assignment,
    AssignmentSubgroup,
    Completion,
    Draft,
    Lesson,
    LessonDetails,
    utc_now,
)
from app.proposal_review import install_proposal_review
from app.review_photo import install_review_photo
from app.schemas import (
    CompletionInput,
    DecisionInput,
    LessonInput,
    ManualAssignmentInput,
)
from app.telegram import ConnectionDenied, connection_status, issue_connect_code


def lesson_json(lesson):
    return {
        key: getattr(lesson, key)
        for key in ("id", "subject", "starts_at", "ends_at", "teacher", "location")
    }


def create_app(database_url, *, login_mail=None):
    engine = make_engine(database_url)

    @asynccontextmanager
    async def lifespan(app):
        yield
        engine.dispose()

    app = FastAPI(title="USITY API", version="0.1.0", lifespan=lifespan)

    def database():
        with Session(engine) as session:
            yield session

    DB = Annotated[Session, Depends(database)]
    install_accounts(app, DB, login_mail or LoginMail.configured())

    def current_member(db: DB, authorization: Annotated[str | None, Header()] = None):
        return authenticate(db, authorization)

    Member = Annotated[object, Depends(current_member)]
    install_material_library(app, DB, Member)
    install_proposal_review(app, DB, Member)
    install_review_photo(app, DB, Member)

    @app.get("/me")
    def profile(db: DB, member: Member):
        data = {
            "user_id": member.user_id,
            "group_id": member.group_id,
            "role": member.role,
        }
        if member.role in ("owner", "admin"):
            data["subject_group_counts"] = subject_group_counts(db, member.group_id)
            data["pending_review_count"] = db.scalar(
                select(func.count())
                .select_from(Draft)
                .where(Draft.group_id == member.group_id, Draft.status == "pending")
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
        lesson = Lesson(group_id=group_id, **body.model_dump())
        db.add(lesson)
        db.commit()
        return lesson_json(lesson)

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
