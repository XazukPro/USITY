"""Transactional automatic actions; ambiguous proposals remain for review."""

from copy import deepcopy

from fastapi import HTTPException
from sqlalchemy import select

from app.group_access import assignment_audience
from app.models import ActionEvent, Assignment, AssignmentSubgroup, Lesson, utc_now


def publish_homework(db, draft):
    """Publish a complete unambiguous draft once, recording the same transaction."""
    existing = db.scalar(select(Assignment).where(Assignment.draft_id == draft.id))
    if existing is not None:
        return existing
    data = draft.proposal_set or {}
    summary = data.get("summary") or {}
    text = summary.get("text")
    if (
        summary.get("state") != "ready"
        or summary.get("homework") is not True
        or not isinstance(text, str)
        or not text.strip()
        or len(text) > 20000
    ):
        return None
    lesson_id = summary.get("lesson_id")
    groups = summary.get("subgroups")
    if (
        not isinstance(lesson_id, str)
        or not isinstance(groups, list)
        or any(type(g) is not int or not 1 <= g <= 100 for g in groups)
    ):
        return None
    # Conflicting independently proposed actions must be resolved first.
    if any(
        p.get("proposal_type") in {"duplicate_conflict", "assignment_change"}
        for run in data.get("runs", [])
        for p in run.get("proposals", [])
    ):
        return None
    lesson = db.scalar(
        select(Lesson)
        .where(Lesson.id == lesson_id, Lesson.group_id == draft.group_id)
        .with_for_update()
    )
    if lesson is None or lesson.starts_at <= utc_now():
        return None
    try:
        audience = assignment_audience(db, lesson, groups)
    except HTTPException:
        return None
    assignment = Assignment(
        group_id=draft.group_id,
        lesson_id=lesson.id,
        draft_id=draft.id,
        text=text.strip(),
    )
    db.add(assignment)
    db.flush()
    db.add_all(
        AssignmentSubgroup(assignment_id=assignment.id, subgroup=g) for g in audience
    )
    db.add(
        ActionEvent(
            group_id=draft.group_id,
            draft_id=draft.id,
            event_key="homework:" + draft.id,
            action="homework_published",
            details={
                "assignment_id": assignment.id,
                "text": assignment.text,
                "lesson_id": lesson.id,
                "subgroups": audience,
                "assignment_version": assignment.version,
            },
        )
    )
    result = deepcopy(data)
    result["summary"]["auto_publication"] = {
        "assignment_id": assignment.id,
        "assignment_version": assignment.version,
    }
    draft.proposal_set = result
    db.flush()
    return assignment


def apply_changes(db, draft):
    """Apply unambiguous changes to the exact version the agent inspected."""
    from datetime import date
    from zoneinfo import ZoneInfo

    from app.agents.date_evidence import contains_explicit_date
    from app.models import LessonDetails
    from app.proposal_review import ProposalDecision, _update_assignment

    data = deepcopy(draft.proposal_set or {})
    runs = data.get("runs", [])
    if any(run.get("status") == "error" for run in runs) or any(
        proposal.get("proposal_type") == "duplicate_conflict"
        or proposal.get("uncertainty")
        for run in runs
        for proposal in run.get("proposals", [])
    ):
        return 0
    applied = 0
    for run_index, run in enumerate(runs):
        if (
            run.get("agent_id") != "assignment_change"
            or run.get("status") != "proposed"
        ):
            continue
        for proposal_index, proposal in enumerate(run.get("proposals", [])):
            if (
                proposal.get("proposal_type") != "assignment_change"
                or proposal.get("decision") is not None
                or proposal.get("uncertainty")
            ):
                continue
            fields = proposal.get("fields", {})
            kind = fields.get("kind")
            assignment = db.scalar(
                select(Assignment)
                .where(
                    Assignment.id == fields.get("assignment_id"),
                    Assignment.group_id == draft.group_id,
                )
                .with_for_update()
            )
            if assignment is None or assignment.cancelled_at is not None:
                continue
            before = {
                "text": assignment.text,
                "lesson_id": assignment.lesson_id,
                "version": assignment.version,
            }
            if kind == "cancel":
                body = ProposalDecision(
                    action="approve", expected_version=draft.version
                )
            elif kind == "update":
                new_text = fields.get("new_text")
                new_date = fields.get("new_due_date")
                if new_text is None and new_date is None:
                    continue
                if new_text is not None and (
                    not isinstance(new_text, str) or not new_text.strip()
                ):
                    continue
                lesson = db.get(Lesson, assignment.lesson_id)
                if lesson is None:
                    continue
                target_id = lesson.id
                if new_date:
                    try:
                        target_date = date.fromisoformat(new_date)
                    except ValueError, TypeError:
                        continue
                    messages = draft.source_context.get("messages", [])
                    cited = set(proposal.get("source_ids", []))
                    evidence = "\n".join(
                        str(message.get("text") or "")
                        + "\n"
                        + str(message.get("ocr_raw") or "")
                        for message in messages
                        if isinstance(message, dict) and message.get("id") in cited
                    )
                    if not contains_explicit_date(evidence, target_date):
                        continue
                    details = db.get(LessonDetails, lesson.id)
                    candidates = list(
                        db.scalars(
                            select(Lesson).where(
                                Lesson.group_id == draft.group_id,
                                Lesson.subject == lesson.subject,
                                Lesson.starts_at > utc_now(),
                            )
                        )
                    )
                    candidates = [
                        candidate
                        for candidate in candidates
                        if candidate.starts_at.astimezone(
                            ZoneInfo("Europe/Moscow")
                        ).date()
                        == target_date
                        and (
                            (
                                db.get(LessonDetails, candidate.id).subgroup
                                if db.get(LessonDetails, candidate.id)
                                else None
                            )
                            == (details.subgroup if details else None)
                        )
                    ]
                    if len(candidates) != 1:
                        continue
                    target_id = candidates[0].id
                try:
                    body = ProposalDecision(
                        action="approve",
                        expected_version=draft.version,
                        text=new_text or assignment.text,
                        lesson_id=target_id,
                    )
                except ValueError:
                    continue
            else:
                continue
            try:
                effects = _update_assignment(db, draft, proposal, body)
            except HTTPException:
                continue
            action = "homework_cancelled" if kind == "cancel" else "homework_corrected"
            db.add(
                ActionEvent(
                    group_id=draft.group_id,
                    draft_id=draft.id,
                    event_key=f"change:{draft.id}:{run_index}:{proposal_index}",
                    action=action,
                    details={
                        **effects,
                        "previous": before,
                        "text": assignment.text,
                        "lesson_id": assignment.lesson_id,
                    },
                )
            )
            proposal["decision"] = {
                "action": "automatic",
                "status": "approved",
                "decided_by": "system",
                "decided_at": utc_now().isoformat(),
                **effects,
            }
            applied += 1
    if applied:
        draft.proposal_set = data
        db.flush()
    return applied


def publish_link_materials(db, draft):
    """Publish verified unambiguous HTTPS links once; photos need durable staging."""
    from types import SimpleNamespace

    from app.material_library import Material
    from app.proposal_review import ProposalDecision, _publish_link, _source_attachment

    data = deepcopy(draft.proposal_set or {})
    runs = data.get("runs", [])
    if any(run.get("status") == "error" for run in runs):
        return 0
    applied = 0
    for run_index, run in enumerate(runs):
        if (
            run.get("agent_id") != "material_proposal"
            or run.get("status") != "proposed"
        ):
            continue
        for proposal_index, proposal in enumerate(run.get("proposals", [])):
            if (
                proposal.get("proposal_type") != "material"
                or proposal.get("decision")
                or proposal.get("uncertainty")
            ):
                continue
            try:
                _, attachment = _source_attachment(draft, proposal)
                if attachment.get("kind") != "link":
                    continue
                body = ProposalDecision(
                    action="approve", expected_version=draft.version
                )
                effects = _publish_link(
                    db, draft, proposal, body, SimpleNamespace(user_id="system")
                )
            except HTTPException:
                continue
            material = db.get(Material, effects["material_id"])
            material.reviewed_by = None
            db.add(
                ActionEvent(
                    group_id=draft.group_id,
                    draft_id=draft.id,
                    event_key=f"material:{draft.id}:{run_index}:{proposal_index}",
                    action="material_published",
                    details={
                        **effects,
                        "title": material.title,
                        "url": material.url,
                        "category": material.category,
                        "subjects": material.subjects,
                    },
                )
            )
            proposal["decision"] = {
                "action": "automatic",
                "status": "approved",
                "decided_by": "system",
                "decided_at": utc_now().isoformat(),
                **effects,
            }
            applied += 1
    if applied:
        draft.proposal_set = data
        db.flush()
    return applied


def publish_photo_materials(engine, draft_id, storage):
    """Publish verified photos using a durable cleanup reservation for each copy."""
    from datetime import timedelta
    from types import SimpleNamespace
    from uuid import uuid4

    from sqlalchemy.orm import Session

    from app.material_library import BlobCleanup, Material, _drain
    from app.models import Draft, TelegramIntegration
    from app.proposal_review import (
        ProposalDecision,
        _photo_metadata,
        _publish_photo,
        _source_attachment,
    )

    if storage is None:
        return 0
    with Session(engine) as db:
        draft = db.get(Draft, draft_id)
        if draft is None:
            return 0
        runs = (draft.proposal_set or {}).get("runs", [])
        if any(run.get("status") == "error" for run in runs):
            return 0
        candidates = [
            (i, j)
            for i, run in enumerate(runs)
            if run.get("agent_id") == "material_proposal"
            and run.get("status") == "proposed"
            for j, p in enumerate(run.get("proposals", []))
            if p.get("proposal_type") == "material"
            and not p.get("decision")
            and not p.get("uncertainty")
        ]
    applied = 0
    for run_index, proposal_index in candidates:
        key = uuid4().hex
        try:
            with Session(engine) as db, db.begin():
                draft = db.scalar(
                    select(Draft).where(Draft.id == draft_id).with_for_update()
                )
                if draft is None:
                    continue
                draft_version = draft.version
                source_group = draft.group_id
                source_chat = draft.source_context.get("chat_id")
                source_topic = draft.source_context.get("topic_id")
                data = deepcopy(draft.proposal_set or {})
                proposal = data["runs"][run_index]["proposals"][proposal_index]
                if proposal.get("decision") or proposal.get("uncertainty"):
                    continue
                _, attachment = _source_attachment(draft, proposal)
                if attachment.get("kind") != "photo":
                    continue
                body = ProposalDecision(
                    action="approve", expected_version=draft.version
                )
                _photo_metadata(db, draft, proposal, body)
                db.add(BlobCleanup(blob_key=key, due=utc_now() + timedelta(hours=1)))
            with Session(engine) as db, db.begin():
                integration = db.scalar(
                    select(TelegramIntegration)
                    .where(
                        TelegramIntegration.group_id == source_group,
                        TelegramIntegration.chat_id == source_chat,
                        TelegramIntegration.topic_id == source_topic,
                    )
                    .with_for_update()
                )
                if integration is None:
                    raise HTTPException(409, "Источник отключён")
                draft = db.scalar(
                    select(Draft).where(Draft.id == draft_id).with_for_update()
                )
                if draft is None or draft.version != draft_version:
                    raise HTTPException(409, "Черновик изменился")
                data = deepcopy(draft.proposal_set or {})
                proposal = data["runs"][run_index]["proposals"][proposal_index]
                if proposal.get("decision") or proposal.get("uncertainty"):
                    raise HTTPException(409, "Предложение уже обработано")
                job = db.get(BlobCleanup, key, with_for_update=True)
                if job is None:
                    raise HTTPException(409, "Резервирование истекло")
                body = ProposalDecision(
                    action="approve", expected_version=draft.version
                )
                app = SimpleNamespace(state=SimpleNamespace(material_storage=storage))
                effects = _publish_photo(
                    db,
                    app,
                    draft,
                    proposal,
                    body,
                    SimpleNamespace(user_id="system"),
                    key,
                )
                material = db.get(Material, effects["material_id"])
                material.reviewed_by = None
                db.add(
                    ActionEvent(
                        group_id=draft.group_id,
                        draft_id=draft.id,
                        event_key=f"material:{draft.id}:{run_index}:{proposal_index}",
                        action="material_published",
                        details={
                            **effects,
                            "title": material.title,
                            "category": material.category,
                            "subjects": material.subjects,
                        },
                    )
                )
                proposal["decision"] = {
                    "action": "automatic",
                    "status": "approved",
                    "decided_by": "system",
                    "decided_at": utc_now().isoformat(),
                    **effects,
                }
                draft.proposal_set = data
                db.delete(job)
            applied += 1
        except HTTPException, KeyError, IndexError, TypeError:
            with Session(engine) as db:
                _drain(db, storage, key)
    return applied
