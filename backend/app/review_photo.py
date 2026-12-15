"""Private review photo endpoint; installed with the API's auth dependencies."""

from contextlib import closing

from fastapi import HTTPException, Response
from sqlalchemy import select

from app.auth import require_group
from app.material_library import _storage
from app.models import Draft, TelegramPhoto
from app.photo_ocr import MAX_PHOTO_BYTES


def install_review_photo(app, DB, Member):
    @app.get("/groups/{group_id}/review/{draft_id}/photos/{message_id}")
    def review_photo(
        group_id: str, draft_id: str, message_id: int, db: DB, member: Member
    ):
        require_group(member, group_id, admin=True)
        draft = db.scalar(
            select(Draft).where(Draft.id == draft_id, Draft.group_id == group_id)
        )
        context = draft.source_context if draft else None
        if not isinstance(context, dict):
            raise HTTPException(404, "Фото недоступно")
        chat, topic = context.get("chat_id"), context.get("topic_id")
        messages = context.get("messages")
        if (
            not isinstance(chat, str)
            or not chat
            or not isinstance(topic, str)
            or not topic
            or not isinstance(messages, list)
        ):
            raise HTTPException(404, "Фото недоступно")
        matches = [
            m
            for m in messages
            if isinstance(m, dict)
            and type(m.get("id")) is int
            and m["id"] == message_id
            and m.get("chat_id") == chat
            and m.get("topic_id") == topic
        ]
        if len(matches) != 1 or not any(
            isinstance(a, dict)
            and a.get("kind") == "photo"
            and a.get("id") == str(message_id)
            for a in (
                matches[0].get("attachments")
                if isinstance(matches[0].get("attachments"), list)
                else []
            )
        ):
            raise HTTPException(404, "Фото недоступно")
        photo = db.get(TelegramPhoto, (chat, topic, message_id))
        key = (
            getattr(photo, "blob_key", None)
            if photo and photo.group_id == group_id
            else None
        )
        if not key:
            raise HTTPException(404, "Фото недоступно")
        try:
            with closing(_storage(app, db).open(key)) as source:
                chunks, total = [], 0
                while True:
                    chunk = source.read(min(65536, MAX_PHOTO_BYTES + 1 - total))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_PHOTO_BYTES:
                        raise HTTPException(413, "Фото слишком большое")
                    chunks.append(chunk)
            image = b"".join(chunks)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, "Не удалось прочитать фото") from exc
        if not image.startswith(b"\xff\xd8\xff"):
            raise HTTPException(415, "Неподдерживаемый формат фото")
        return Response(
            image,
            media_type="image/jpeg",
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": "inline",
            },
        )
