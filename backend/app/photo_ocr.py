"""Unwired photo OCR boundary for a trusted worker; no network or storage implementation.

The caller must bind the download to the selected Telegram attachment and implement
check_source against the current authoritative integration. Checks do not lock the
integration across network calls; persistence must recheck it atomically.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from typing import BinaryIO, Protocol

from app.agents.contracts import EventBundle

MAX_PHOTO_BYTES = 10_000_000
MAX_OCR_CHARS = 20_000
_CHUNK_BYTES = 64 * 1024


class PhotoOcrError(ValueError):
    pass


class OcrProvider(Protocol):
    def recognize(self, image: bytes, mime_type: str) -> str:
        """Decode the untrusted image safely and return raw text, or raise."""
        ...


@dataclass(frozen=True)
class PreparedPhoto:
    bundle: EventBundle
    # The caller must store the original privately before considering it durable.
    image: bytes = field(repr=False)


def prepare_photo_ocr(
    bundle: EventBundle,
    message_id: int,
    attachment_id: str,
    *,
    check_source: Callable[[EventBundle], None],
    open_download: Callable[[], AbstractContextManager[BinaryIO]],
    ocr: OcrProvider,
) -> PreparedPhoto:
    """Prepare one JPEG photo; exceptions leave the original bundle untouched.

    check_source must raise unless the bundle's group, chat and topic remain
    connected. open_download must retrieve *this* attachment from Telegram, not
    from a user-controlled URL, and must enforce its own network timeouts.
    The JPEG signature check is not a full decoder or a security scan.
    """
    bundle.validate_source()
    if not all((bundle.group_id, bundle.chat_id, bundle.topic_id)):
        raise PhotoOcrError("source identifiers are required")
    matches = [
        (message, attachment)
        for message in bundle.messages
        for attachment in message.attachments
        if attachment.id == attachment_id
    ]
    if len(matches) != 1 or matches[0][0].id != message_id:
        raise PhotoOcrError("photo must belong to exactly one source message")
    message, attachment = matches[0]
    if (
        attachment.kind != "photo"
        or attachment.mime_type != "image/jpeg"
        or type(attachment.size_bytes) is not int
        or not 0 < attachment.size_bytes <= MAX_PHOTO_BYTES
        or message.ocr_raw is not None
        or message.ocr_corrected is not None
        or sum(item.kind == "photo" for item in message.attachments) != 1
    ):
        raise PhotoOcrError("unsupported photo or existing OCR")
    check_source(bundle)
    data = bytearray()
    with open_download() as source:
        while True:
            part = source.read(min(_CHUNK_BYTES, MAX_PHOTO_BYTES + 1 - len(data)))
            if not isinstance(part, bytes):
                raise PhotoOcrError("download must return bytes")
            if not part:
                break
            data.extend(part)
            if len(data) > MAX_PHOTO_BYTES:
                raise PhotoOcrError("photo exceeds size limit")
    if len(data) != attachment.size_bytes:
        raise PhotoOcrError("download size differs from metadata")
    if not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
        raise PhotoOcrError("invalid JPEG signature")
    check_source(bundle)
    image = bytes(data)
    raw = ocr.recognize(image, "image/jpeg")
    if not isinstance(raw, str) or len(raw) > MAX_OCR_CHARS:
        raise PhotoOcrError("invalid OCR result")
    check_source(bundle)
    updated = replace(message, ocr_raw=raw)
    return PreparedPhoto(
        replace(
            bundle,
            messages=tuple(updated if m is message else m for m in bundle.messages),
        ),
        image,
    )
