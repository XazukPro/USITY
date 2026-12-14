import hmac
import re
import secrets
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from pydantic import Field, field_validator
from sqlalchemy import delete, select, update

from app.auth import token_digest
from app.group_access import SemesterInput, validated_choices
from app.mail_codes import send_code, verify_code
from app.models import (
    Account,
    AccountSession,
    ActionEvent,
    Completion,
    Draft,
    EmailCode,
    GroupDetails,
    Membership,
    SessionToken,
    StudyGroup,
    SubjectChoice,
    TelegramConnectCode,
    TelegramIntegration,
    utc_now,
)
from app.personal_tasks import PersonalTask, TaskReceipt, install_personal_tasks
from app.schemas import InputModel


class Address(InputModel):
    email: str = Field(max_length=254)

    @field_validator("email")
    @classmethod
    def normalize(cls, v):
        v = v.strip().lower()
        if not re.fullmatch(
            r"[a-z0-9_+%-]+(?:\.[a-z0-9_+%-]+)*@[a-z0-9-]+(?:\.[a-z0-9-]+)+", v
        ):
            raise ValueError("Некорректный email")
        return v


class Verify(Address):
    code: str = Field(pattern=r"^[0-9]{6}$")


class Join(InputModel):
    invite: str = Field(min_length=1, max_length=160)


class Choices(InputModel):
    choices: dict[str, int] = Field(max_length=80)


class OwnershipTransfer(InputModel):
    user_id: str = Field(min_length=1, max_length=100)


class SubjectAliases(InputModel):
    subject: str = Field(min_length=1, max_length=200)
    aliases: list[str] = Field(max_length=30)

    @field_validator("aliases")
    @classmethod
    def clean_aliases(cls, values):
        cleaned = [v.strip() for v in values]
        if any(not v or len(v) > 200 for v in cleaned):
            raise ValueError("Некорректное сокращение")
        if len({v.casefold() for v in cleaned}) != len(cleaned):
            raise ValueError("Повторяющееся сокращение")
        return cleaned


def install_accounts(app, DB, mail):
    def delivery():
        if mail is None:
            raise HTTPException(503, "Доставка кодов не настроена")
        return mail

    def identity(db: DB, authorization: Annotated[str | None, Header()] = None):
        session = db.get(AccountSession, token_digest(authorization))
        if session is None or session.expires_at <= utc_now():
            raise HTTPException(401, "Войдите снова")
        return session

    Identity = Annotated[AccountSession, Depends(identity)]
    install_personal_tasks(app, DB, Identity)

    def invite(details):
        raw = f"invite:{details.group_id}:{details.invite_nonce}"
        return details.group_id + "." + delivery().mac(raw)

    def profile(db, uid):
        member = db.get(Membership, uid)
        details = db.get(GroupDetails, member.group_id) if member else None
        return {
            "user_id": uid,
            "email": db.get(Account, uid).email,
            "group_id": member.group_id if member else None,
            "group_name": details.name if details else None,
            "subject_names": [s["name"] for s in details.semester["subjects"]]
            if details
            else [],
            "subject_aliases": {
                s["name"]: s.get("aliases", []) for s in details.semester["subjects"]
            }
            if details
            else {},
            "role": member.role if member else None,
            "subjects": [
                {"name": s["name"], "groups": s["groups"]}
                for s in details.semester["subjects"]
                if s["groups"]
            ]
            if details
            else [],
            "choices": {
                s.subject: s.subgroup
                for s in db.scalars(
                    select(SubjectChoice).where(SubjectChoice.user_id == uid)
                )
            },
            "invite_url": "usity://join/" + invite(details)
            if details and member.role == "owner"
            else None,
        }

    def lock_free_account(db, uid):
        db.scalar(select(Account).where(Account.id == uid).with_for_update())
        if db.get(Membership, uid):
            raise HTTPException(409, "Вы уже состоите в группе")

    @app.post("/auth/code", status_code=202)
    def request_code(body: Address, req: Request, db: DB):
        send_code(
            db, delivery(), body.email, req.client.host if req.client else "unknown"
        )
        return {"sent": True}

    @app.post("/auth/verify")
    def verify(body: Verify, req: Request, db: DB):
        return {
            "token": verify_code(
                db,
                delivery(),
                body.email,
                body.code,
                req.client.host if req.client else "unknown",
            )
        }

    @app.get("/account")
    def account(db: DB, session: Identity):
        return {
            **profile(db, session.user_id),
            "session_expires_at": session.expires_at,
        }

    @app.post("/account/logout")
    def logout(db: DB, session: Identity):
        db.delete(session)
        db.commit()
        return {"ok": True}

    @app.delete("/account")
    def delete_account(db: DB, session: Identity):
        from app.material_library import BlobCleanup, Material, _drain, _storage

        uid = session.user_id
        account = db.scalar(select(Account).where(Account.id == uid).with_for_update())
        if account is None:
            raise HTTPException(401, "Войдите снова")
        member = db.get(Membership, uid)
        if member is not None:
            db.scalar(
                select(StudyGroup)
                .where(StudyGroup.id == member.group_id)
                .with_for_update()
            )
            db.refresh(member)
            if member.role == "owner":
                raise HTTPException(409, "Перед удалением передайте права старосты")
        rows = db.scalars(
            select(Material)
            .where(Material.creator == uid, Material.scope == "personal")
            .with_for_update()
        ).all()
        blob_keys = []
        for row in rows:
            if row.blob_key and db.get(BlobCleanup, row.blob_key) is None:
                db.add(BlobCleanup(blob_key=row.blob_key, due=utc_now()))
            if row.blob_key:
                blob_keys.append(row.blob_key)
            db.delete(row)
        db.execute(
            update(Material).where(Material.creator == uid).values(creator="deleted")
        )
        db.execute(
            update(Material).where(Material.reviewed_by == uid).values(reviewed_by=None)
        )
        db.execute(update(Draft).where(Draft.decided_by == uid).values(decided_by=None))
        db.execute(
            update(ActionEvent).where(ActionEvent.actor == uid).values(actor="deleted")
        )
        db.execute(
            update(ActionEvent)
            .where(ActionEvent.checked_by == uid)
            .values(checked_by=None)
        )
        for model in (
            Completion,
            SubjectChoice,
            SessionToken,
            PersonalTask,
            TaskReceipt,
            AccountSession,
        ):
            db.execute(delete(model).where(model.user_id == uid))
        if member is not None:
            db.delete(member)
        db.execute(delete(EmailCode).where(EmailCode.email == account.email))
        db.delete(account)
        db.commit()
        try:
            if blob_keys:
                store = _storage(app, db)
                for key in blob_keys:
                    _drain(db, store, key)
        except Exception:
            pass  # The durable cleanup queue will retry when storage is available.
        return {"deleted": True}

    @app.get("/account/ownership-candidates")
    def ownership_candidates(db: DB, session: Identity):
        member = db.get(Membership, session.user_id)
        if member is None or member.role != "owner":
            raise HTTPException(403, "Только староста может передать права")
        rows = db.execute(
            select(Account.id, Account.email, Membership.role)
            .join(Membership, Membership.user_id == Account.id)
            .where(
                Membership.group_id == member.group_id, Account.id != session.user_id
            )
            .order_by(Account.email)
        )
        return [
            {"user_id": uid, "email": email, "role": role} for uid, email, role in rows
        ]

    @app.post("/account/transfer-ownership")
    def transfer_ownership(body: OwnershipTransfer, db: DB, session: Identity):
        member = db.get(Membership, session.user_id)
        if member is None:
            raise HTTPException(403, "Только староста может передать права")
        db.scalar(
            select(StudyGroup).where(StudyGroup.id == member.group_id).with_for_update()
        )
        db.refresh(member)
        if member.role != "owner":
            raise HTTPException(403, "Только староста может передать права")
        target = db.get(Membership, body.user_id)
        if (
            target is None
            or target.group_id != member.group_id
            or target.user_id == member.user_id
        ):
            raise HTTPException(422, "Выберите другого участника группы")
        member.role = "admin"
        target.role = "owner"
        db.execute(
            delete(TelegramConnectCode).where(
                TelegramConnectCode.group_id == member.group_id
            )
        )
        integration = db.get(TelegramIntegration, member.group_id)
        if integration:
            integration.owner_telegram_id = None
        db.commit()
        return profile(db, session.user_id)

    @app.post("/account/group", status_code=201)
    def create(body: SemesterInput, db: DB, session: Identity):
        delivery()
        uid = session.user_id
        lock_free_account(db, uid)
        group = StudyGroup()
        db.add(group)
        db.flush()
        db.add(
            GroupDetails(
                group_id=group.id,
                name=body.name,
                semester=body.model_dump(mode="json"),
                invite_nonce=secrets.token_hex(16),
            )
        )
        db.add(Membership(user_id=uid, group_id=group.id, role="owner"))
        body.publish(db, group.id)
        db.commit()
        return profile(db, uid)

    @app.post("/account/join")
    def join(body: Join, db: DB, session: Identity):
        uid = session.user_id
        lock_free_account(db, uid)
        gid = body.invite.partition(".")[0]
        details = db.get(GroupDetails, gid)
        if (
            not details
            or not body.invite.isascii()
            or not hmac.compare_digest(invite(details), body.invite)
        ):
            raise HTTPException(404, "Приглашение недействительно")
        db.add(Membership(user_id=uid, group_id=gid, role="student"))
        db.commit()
        return profile(db, uid)

    @app.put("/account/subgroups")
    def choose(body: Choices, db: DB, session: Identity):
        uid = session.user_id
        db.scalar(select(Account).where(Account.id == uid).with_for_update())
        member = db.get(Membership, uid)
        if member is None:
            raise HTTPException(409, "Сначала вступите в группу")
        details = db.get(GroupDetails, member.group_id)
        validated_choices(details.semester, body.choices)
        db.execute(delete(SubjectChoice).where(SubjectChoice.user_id == uid))
        db.add_all(
            SubjectChoice(user_id=uid, subject=n, subgroup=g)
            for n, g in body.choices.items()
        )
        db.commit()
        return profile(db, uid)

    @app.put("/account/subject-aliases")
    def update_aliases(body: SubjectAliases, db: DB, session: Identity):
        member = db.get(Membership, session.user_id)
        if member is None or member.role != "owner":
            raise HTTPException(403, "Только староста может менять сокращения")
        details = db.scalar(
            select(GroupDetails)
            .where(GroupDetails.group_id == member.group_id)
            .with_for_update()
        )
        if details is None:
            raise HTTPException(404, "Группа не найдена")
        semester = dict(details.semester)
        subjects = [dict(s) for s in semester["subjects"]]
        subject = next((s for s in subjects if s["name"] == body.subject), None)
        if subject is None:
            raise HTTPException(404, "Предмет не найден")
        subject["aliases"] = body.aliases
        semester["subjects"] = subjects
        details.semester = semester
        db.commit()
        return profile(db, session.user_id)

    return Identity
