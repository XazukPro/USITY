from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
from unittest.mock import Mock

import pytest

from app.agents.contracts import Attachment, EventBundle, SourceMessage
from app.photo_ocr import (
    MAX_OCR_CHARS,
    MAX_PHOTO_BYTES,
    PhotoOcrError,
    prepare_photo_ocr,
)

# Synthetic markers only. A real OCR provider must decode and validate the JPEG.
PHOTO = b"\xff\xd8\xfffixture\xff\xd9"


def source():
    photo = Attachment("photo-1", "photo", len(PHOTO), "image/jpeg")
    message = SourceMessage(
        1, "chat", "topic", "caption", "2026-01-01T00:00:00Z", attachments=(photo,)
    )
    return EventBundle("group", "chat", "topic", "chat", "topic", (message,))


def run(bundle=None, data=PHOTO, check=None, ocr=None, opened=None):
    check = check or Mock()
    ocr = ocr or Mock()
    if not isinstance(ocr.recognize.return_value, str):
        ocr.recognize.return_value = "synthetic text"

    @contextmanager
    def download():
        if opened is not None:
            opened()
        with BytesIO(data) as stream:
            yield stream

    return prepare_photo_ocr(
        bundle or source(),
        1,
        "photo-1",
        check_source=check,
        open_download=download,
        ocr=ocr,
    )


def test_prepares_immutable_bundle_with_raw_ocr_and_original():
    bundle = source()
    check, ocr = Mock(), Mock()
    result = run(bundle, check=check, ocr=ocr)
    assert check.call_count == 3
    ocr.recognize.assert_called_once_with(PHOTO, "image/jpeg")
    assert result.bundle.messages[0].ocr_raw == "synthetic text"
    assert result.bundle.messages[0].ocr_corrected is None
    assert bundle.messages[0].ocr_raw is None
    assert result.image == PHOTO and repr(PHOTO) not in repr(result)


def test_disconnected_or_wrong_source_does_not_download():
    opened, ocr = Mock(), Mock()
    check = Mock(side_effect=PermissionError("disconnected"))
    with pytest.raises(PermissionError):
        run(check=check, ocr=ocr, opened=opened)
    opened.assert_not_called()
    ocr.recognize.assert_not_called()
    with pytest.raises(ValueError):
        run(replace(source(), connected_topic_id="other"), opened=opened)
    opened.assert_not_called()


def test_disconnect_after_download_or_ocr_stops_result():
    for fail_at in (2, 3):
        check = Mock(side_effect=[None] * (fail_at - 1) + [PermissionError()])
        ocr = Mock()
        with pytest.raises(PermissionError):
            run(check=check, ocr=ocr)
        assert ocr.recognize.call_count == fail_at - 2


@pytest.mark.parametrize(
    "data", [b"", b"not a jpeg", PHOTO + b"extra", b"x" * (MAX_PHOTO_BYTES + 1)]
)
def test_bad_download_never_reaches_ocr(data):
    ocr = Mock()
    with pytest.raises(PhotoOcrError):
        run(data=data, ocr=ocr)
    ocr.recognize.assert_not_called()


def test_ambiguous_or_already_processed_photo_is_rejected():
    bundle = source()
    message = bundle.messages[0]
    for changed in (
        replace(message, ocr_raw="existing"),
        replace(message, attachments=message.attachments * 2),
    ):
        with pytest.raises(PhotoOcrError):
            run(replace(bundle, messages=(changed,)))


def test_invalid_or_failed_ocr_does_not_return_bundle():
    for result in ("x" * (MAX_OCR_CHARS + 1), 123):
        ocr = Mock()
        ocr.recognize.return_value = result
        with pytest.raises(PhotoOcrError):
            prepare_photo_ocr(
                source(),
                1,
                "photo-1",
                check_source=Mock(),
                open_download=lambda: BytesIO(PHOTO),
                ocr=ocr,
            )
    ocr = Mock()
    ocr.recognize.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        run(ocr=ocr)


def test_signature_rejected_even_when_size_matches():
    bundle = source()
    message = bundle.messages[0]
    data = b"x" * len(PHOTO)
    ocr = Mock()
    with pytest.raises(PhotoOcrError, match="signature"):
        run(replace(bundle, messages=(message,)), data=data, ocr=ocr)
    ocr.recognize.assert_not_called()
