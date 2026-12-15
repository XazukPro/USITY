"""Telegram topic connection and durable text inbox.

Only the connected chat and topic are stored. The bot never trusts a group ID
from a Telegram message; it resolves the group from the active integration.
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.homework import EventBundle, Message
from app.ingestion import SourceNotConnected, ingest_homework
from app.models import (
    Membership,
    TelegramConnectCode,
    TelegramInbox,
    TelegramIntegration,
    TelegramPhoto,
    utc_now,
)

CONNECT_CODE_LIFETIME = timedelta(minutes=10)
QUIET_PERIOD = timedelta(seconds=30)
ADJACENT_WINDOW = timedelta(seconds=90)
MAX_BUNDLE_MESSAGES = 20


class ConnectionDenied(ValueError):
    pass


def _hash(value):
    return sha256(value.encode()).hexdigest()


def issue_connect_code(db: Session, member: Membership) -> tuple[str, datetime]:
    if member.role != "owner":
        raise ConnectionDenied("Код подключения доступен только владельцу")
    code = token_urlsafe(24)
    expires_at = utc_now() + CONNECT_CODE_LIFETIME
    db.merge(
        TelegramConnectCode(
            group_id=member.group_id,
            code_hash=_hash(code),
            expires_at=expires_at,
        )
    )
    db.commit()
    return code, expires_at


def connection_status(db: Session, group_id: str) -> dict:
    integration = db.get(TelegramIntegration, group_id)
    return (
        {"connected": False}
        if integration is None
        else {
            "connected": True,
            "chat_id": integration.chat_id,
            "topic_id": integration.topic_id,
        }
    )


def connect_topic(engine, code: str, chat_id: str, topic_id: str, user_id: str):
    if not code or len(code) > 200 or not all((chat_id, topic_id, user_id)):
        raise ConnectionDenied("Неверный код или тема")
    try:
        with Session(engine) as db, db.begin():
            pending = db.scalar(
                select(TelegramConnectCode)
                .where(TelegramConnectCode.code_hash == _hash(code))
                .with_for_update()
            )
            if pending is None or pending.expires_at <= utc_now():
                raise ConnectionDenied("Код недействителен или истёк")
            existing = db.get(
                TelegramIntegration, pending.group_id, with_for_update=True
            )
            if existing is not None:
                if (
                    existing.chat_id != chat_id
                    or existing.topic_id != topic_id
                    or existing.owner_telegram_id is not None
                ):
                    raise ConnectionDenied("Для группы уже подключена тема")
                existing.owner_telegram_id = user_id
                group_id = pending.group_id
                db.delete(pending)
                return group_id
            if db.scalar(
                select(TelegramIntegration.group_id).where(
                    TelegramIntegration.chat_id == chat_id,
                    TelegramIntegration.topic_id == topic_id,
                )
            ):
                raise ConnectionDenied("Эта тема уже подключена")
            db.add(
                TelegramIntegration(
                    group_id=pending.group_id,
                    chat_id=chat_id,
                    topic_id=topic_id,
                    owner_telegram_id=user_id,
                )
            )
            group_id = pending.group_id
            db.delete(pending)
    except IntegrityError as exc:
        raise ConnectionDenied("Тема уже подключена") from exc
    return group_id


def disconnect_topic(engine, chat_id: str, topic_id: str, user_id: str) -> bool:
    with Session(engine) as db, db.begin():
        integration = db.scalar(
            select(TelegramIntegration)
            .where(
                TelegramIntegration.chat_id == chat_id,
                TelegramIntegration.topic_id == topic_id,
            )
            .with_for_update()
        )
        if integration is None:
            return False
        if integration.owner_telegram_id != user_id:
            raise ConnectionDenied("Отключить тему может только владелец")
        db.execute(
            delete(TelegramInbox).where(TelegramInbox.group_id == integration.group_id)
        )
        db.execute(
            delete(TelegramPhoto).where(
                TelegramPhoto.group_id == integration.group_id,
                TelegramPhoto.blob_key.is_(None),
            )
        )
        db.delete(integration)
    return True


def topic_status(engine, chat_id: str, topic_id: str) -> bool:
    with Session(engine) as db:
        return (
            db.scalar(
                select(TelegramIntegration.group_id).where(
                    TelegramIntegration.chat_id == chat_id,
                    TelegramIntegration.topic_id == topic_id,
                )
            )
            is not None
        )


def queue_text_message(
    engine, chat_id: str, topic_id: str, message_id: int, text: str, sent_at: datetime
) -> bool:
    if (
        type(message_id) is not int
        or message_id <= 0
        or not isinstance(text, str)
        or not text.strip()
        or len(text) > 20000
        or text.lstrip().startswith("/")
        or sent_at.tzinfo is None
        or sent_at.utcoffset() is None
    ):
        return False
    with Session(engine) as db, db.begin():
        integration = db.scalar(
            select(TelegramIntegration)
            .where(
                TelegramIntegration.chat_id == chat_id,
                TelegramIntegration.topic_id == topic_id,
            )
            .with_for_update()
        )
        if integration is None:
            return False
        insert = pg_insert if engine.dialect.name == "postgresql" else sqlite_insert
        db.execute(
            insert(TelegramInbox)
            .values(
                chat_id=chat_id,
                topic_id=topic_id,
                message_id=message_id,
                group_id=integration.group_id,
                text=text,
                sent_at=sent_at,
                received_at=utc_now(),
            )
            .on_conflict_do_nothing(
                index_elements=["chat_id", "topic_id", "message_id"]
            )
        )
    return True


def queue_photo_message(
    engine, chat_id, topic_id, message_id, caption, sent_at, file_id, size_bytes
):
    from app.photo_ocr import MAX_PHOTO_BYTES

    if (
        type(message_id) is not int
        or message_id <= 0
        or not isinstance(caption, str)
        or len(caption) > 20000
        or caption.lstrip().startswith("/")
        or sent_at.tzinfo is None
        or sent_at.utcoffset() is None
        or not isinstance(file_id, str)
        or not 0 < len(file_id) <= 512
        or type(size_bytes) is not int
        or not 0 < size_bytes <= MAX_PHOTO_BYTES
    ):
        return False
    with Session(engine) as db, db.begin():
        integration = db.scalar(
            select(TelegramIntegration)
            .where(
                TelegramIntegration.chat_id == chat_id,
                TelegramIntegration.topic_id == topic_id,
            )
            .with_for_update()
        )
        if integration is None:
            return False
        insert = pg_insert if engine.dialect.name == "postgresql" else sqlite_insert
        result = db.execute(
            insert(TelegramInbox)
            .values(
                chat_id=chat_id,
                topic_id=topic_id,
                message_id=message_id,
                group_id=integration.group_id,
                text=caption,
                sent_at=sent_at,
                received_at=utc_now(),
            )
            .on_conflict_do_nothing(
                index_elements=["chat_id", "topic_id", "message_id"]
            )
        )
        if result.rowcount:
            db.add(
                TelegramPhoto(
                    chat_id=chat_id,
                    topic_id=topic_id,
                    message_id=message_id,
                    group_id=integration.group_id,
                    file_id=file_id,
                    size_bytes=size_bytes,
                    attempts=0,
                    failed=False,
                )
            )
    return True


def _prepare_photos(engine, integration, chunk, downloader, ocr, photo_storage):
    from io import BytesIO

    from app.agents.contracts import Attachment, SourceMessage
    from app.agents.contracts import EventBundle as PhotoBundle
    from app.ingestion import check_source
    from app.material_library import BlobCleanup
    from app.photo_ocr import PhotoOcrError, prepare_photo_ocr
    from app.yandex_ocr import OcrRemoteError

    for row in chunk:
        key = (row.chat_id, row.topic_id, row.message_id)
        with Session(engine) as db:
            photo = db.get(TelegramPhoto, key)
            if photo is None:
                continue
            if photo.ocr_raw is not None:
                continue
            if photo.failed:
                continue
            if (
                (photo.retry_at and photo.retry_at > utc_now())
                or not downloader
                or not ocr
                or not photo_storage
            ):
                return False
            file_id, size, stored_key = photo.file_id, photo.size_bytes, photo.blob_key
        attachment = Attachment(str(row.message_id), "photo", size, "image/jpeg")
        message = SourceMessage(
            row.message_id,
            row.chat_id,
            row.topic_id,
            row.text,
            row.sent_at.isoformat(),
            attachments=(attachment,),
        )
        bundle = PhotoBundle(
            integration.group_id,
            row.chat_id,
            row.topic_id,
            integration.chat_id,
            integration.topic_id,
            (message,),
        )

        def check(value):
            with Session(engine) as db:
                check_source(db, value, value.chat_id)

        class PersistOriginal:
            def recognize(self, image, mime_type, bound_bundle=bundle, bound_key=key):
                blob_key = uuid4().hex
                with Session(engine) as db, db.begin():
                    check_source(db, bound_bundle, bound_bundle.chat_id, lock=True)
                    current = db.get(TelegramPhoto, bound_key, with_for_update=True)
                    if current is None:
                        raise SourceNotConnected("Источник отключен")
                    if current.blob_key is None:
                        db.add(
                            BlobCleanup(
                                blob_key=blob_key, due=utc_now() + timedelta(hours=1)
                            )
                        )
                    else:
                        blob_key = None
                if blob_key is not None:
                    with Session(engine) as db, db.begin():
                        check_source(db, bound_bundle, bound_bundle.chat_id, lock=True)
                        current = db.get(TelegramPhoto, bound_key, with_for_update=True)
                        job = db.get(BlobCleanup, blob_key, with_for_update=True)
                        if current is None or job is None:
                            raise SourceNotConnected(
                                "Источник отключен или время загрузки истекло"
                            )
                        if current.blob_key is None:
                            photo_storage.put(blob_key, BytesIO(image), "image/jpeg")
                            current.blob_key = blob_key
                        db.delete(job)
                return ocr.recognize(image, mime_type)

        try:
            prepared = prepare_photo_ocr(
                bundle,
                row.message_id,
                attachment.id,
                check_source=check,
                open_download=(lambda key=stored_key: photo_storage.open(key))
                if stored_key is not None
                else (lambda identifier=file_id: downloader.open(identifier)),
                ocr=PersistOriginal(),
            )
        except (PhotoOcrError, OcrRemoteError) as exc:
            retry = False
            with Session(engine) as db, db.begin():
                check_source(db, bundle, bundle.chat_id, lock=True)
                current = db.get(TelegramPhoto, key, with_for_update=True)
                if current is not None and current.ocr_raw is None:
                    current.attempts += 1
                    current.failed = (
                        not isinstance(exc, OcrRemoteError)
                        or not exc.retryable
                        or current.attempts >= 3
                    )
                    if not current.failed:
                        retry = True
                        current.retry_at = utc_now() + timedelta(
                            seconds=min(3600, 5 * (2 ** min(current.attempts, 10)))
                        )
            if retry:
                return False
            continue
        with Session(engine) as db, db.begin():
            check_source(db, bundle, bundle.chat_id, lock=True)
            current = db.get(TelegramPhoto, key, with_for_update=True)
            if current is None:
                raise SourceNotConnected("Источник отключен")
            if current.ocr_raw is None:
                current.ocr_raw = prepared.bundle.messages[0].ocr_raw
                provider_name = getattr(ocr, "provider_name", "yandex")
                if not isinstance(provider_name, str):
                    provider_name = "yandex"
                current.ocr_model = (
                    provider_name + ":" + getattr(ocr, "model", "unknown")
                )
                alternative = getattr(
                    prepared.bundle.messages[0].ocr_raw, "alternative", None
                )
                current.ocr_alternative = (
                    alternative if isinstance(alternative, str) else None
                )
                if current.ocr_alternative is not None:
                    current.ocr_alternative_model = "gigachat:" + ocr.alternative_model
                current.retry_at = None
    return True


def _ready_bundles(rows, cutoff):
    """Keep nearby messages together; wait until the latest message is quiet."""
    pending = []
    for row in rows:
        if pending and (
            row.sent_at - pending[-1].sent_at > ADJACENT_WINDOW
            or len(pending) == MAX_BUNDLE_MESSAGES
        ):
            if max(item.received_at for item in pending) <= cutoff:
                yield pending
            pending = []
        pending.append(row)
    if pending and max(item.received_at for item in pending) <= cutoff:
        yield pending


def process_ready_messages(
    engine,
    provider,
    model_version: str,
    *,
    five_agents=False,
    downloader=None,
    ocr=None,
    photo_storage=None,
    auto_publish=False,
) -> list[str | None]:
    """Called by the bot worker; a failed model call leaves messages for retry."""
    cutoff = utc_now() - QUIET_PERIOD
    with Session(engine) as db:
        integrations = list(db.scalars(select(TelegramIntegration)))
    results = []
    for integration in integrations:
        with Session(engine) as db, db.begin():
            rows = list(
                db.scalars(
                    select(TelegramInbox)
                    .where(
                        TelegramInbox.group_id == integration.group_id,
                        TelegramInbox.chat_id == integration.chat_id,
                        TelegramInbox.topic_id == integration.topic_id,
                        TelegramInbox.event_id.is_(None),
                    )
                    .order_by(TelegramInbox.sent_at, TelegramInbox.message_id)
                    .with_for_update()
                )
            )
            for chunk in _ready_bundles(rows, cutoff):
                first, last = chunk[0], chunk[-1]
                event_key = f"{integration.chat_id}:{integration.topic_id}:{first.message_id}:{last.message_id}"
                event_id = "tg:" + _hash(event_key)
                for row in chunk:
                    row.event_id = event_id
        with Session(engine) as db:
            pending = list(
                db.scalars(
                    select(TelegramInbox)
                    .where(
                        TelegramInbox.group_id == integration.group_id,
                        TelegramInbox.chat_id == integration.chat_id,
                        TelegramInbox.topic_id == integration.topic_id,
                        TelegramInbox.event_id.is_not(None),
                        TelegramInbox.processed_at.is_(None),
                    )
                    .order_by(TelegramInbox.sent_at, TelegramInbox.message_id)
                )
            )
        by_event = {}
        for row in pending:
            by_event.setdefault(row.event_id, []).append(row)
        for event_id, chunk in by_event.items():
            if not five_agents:
                with Session(engine) as db:
                    if any(
                        db.get(TelegramPhoto, (r.chat_id, r.topic_id, r.message_id))
                        is not None
                        for r in chunk
                    ):
                        continue
            if not _prepare_photos(
                engine, integration, chunk, downloader, ocr, photo_storage
            ):
                continue
            bundle = EventBundle(
                group_id=integration.group_id,
                topic_id=integration.topic_id,
                messages=tuple(
                    Message(
                        id=row.message_id,
                        text=row.text,
                        sent_at=row.sent_at.astimezone(UTC).isoformat(),
                    )
                    for row in chunk
                ),
            )
            if five_agents:
                from app.live_pipeline import process_bundle

                draft_id = process_bundle(
                    engine,
                    integration,
                    event_id,
                    chunk,
                    provider,
                    auto_publish=auto_publish,
                )
            else:
                draft_id = ingest_homework(
                    engine,
                    event_id,
                    integration.chat_id,
                    bundle,
                    provider,
                    model_version,
                )
            if five_agents and auto_publish and draft_id and photo_storage:
                from app.auto_publication import publish_photo_materials

                publish_photo_materials(engine, draft_id, photo_storage)
            with Session(engine) as marking, marking.begin():
                active = marking.get(TelegramIntegration, integration.group_id)
                if (
                    active is None
                    or active.chat_id != integration.chat_id
                    or active.topic_id != integration.topic_id
                ):
                    raise SourceNotConnected("Источник отключен")
                for row in chunk:
                    current = marking.get(
                        TelegramInbox,
                        (row.chat_id, row.topic_id, row.message_id),
                    )
                    if current is not None and current.event_id == event_id:
                        current.processed_at = utc_now()
            results.append(draft_id)
    return results
