from contextlib import contextmanager
from datetime import timedelta
from io import BytesIO
from unittest.mock import Mock

from sqlalchemy import update
from sqlalchemy.orm import Session
from test_live_pipeline import Provider

from app.models import Draft, TelegramInbox, TelegramIntegration, TelegramPhoto, utc_now
from app.telegram import disconnect_topic, process_ready_messages, queue_photo_message
from app.yandex_ocr import OcrRemoteError

PHOTO = b"\xff\xd8\xffsynthetic\xff\xd9"


class Download:
    def __init__(self):
        self.calls = 0

    @contextmanager
    def open(self, file_id):
        assert file_id == "fixture-file"
        self.calls += 1
        yield BytesIO(PHOTO)


def connect(setup):
    with setup["engine"].begin() as db:
        db.execute(
            TelegramIntegration.__table__.insert(),
            {
                "group_id": setup["group"],
                "chat_id": "chat",
                "topic_id": "topic",
                "owner_telegram_id": "owner",
            },
        )


def enqueue(setup):
    result = queue_photo_message(
        setup["engine"],
        "chat",
        "topic",
        100,
        "Подпись",
        utc_now(),
        "fixture-file",
        len(PHOTO),
    )
    with setup["engine"].begin() as db:
        db.execute(
            update(TelegramInbox).values(received_at=utc_now() - timedelta(minutes=1))
        )
    return result


class PrivateStore:
    def __init__(self):
        self.objects = {}

    def put(self, key, stream, mime):
        assert mime == "image/jpeg"
        self.objects[key] = stream.read()

    def open(self, key):
        return BytesIO(self.objects[key])

    def delete(self, key):
        self.objects.pop(key, None)


def process(setup, downloader, ocr):
    return process_ready_messages(
        setup["engine"],
        Provider(),
        "fixture",
        five_agents=True,
        downloader=downloader,
        ocr=ocr,
        photo_storage=setup.setdefault("photo_storage", PrivateStore()),
    )


def test_photo_preserved_and_sent_to_review_only_once(setup):
    connect(setup)
    assert not queue_photo_message(
        setup["engine"], "chat", "other", 1, "", utc_now(), "fixture-file", len(PHOTO)
    )
    assert enqueue(setup)
    assert enqueue(setup)
    download, ocr = Download(), Mock(model="page")
    ocr.recognize.return_value = "синтетический текст"
    result = process(setup, download, ocr)
    assert len(result) == 1 and result[0]
    with Session(setup["engine"]) as db:
        photo = db.get(TelegramPhoto, ("chat", "topic", 100))
        draft = db.get(Draft, result[0])
        assert (
            setup["photo_storage"].objects[photo.blob_key] == PHOTO
            and photo.ocr_raw == "синтетический текст"
        )
        assert photo.ocr_model == "yandex:page"
        assert draft.source_context["messages"][0]["ocr_raw"] == "синтетический текст"
        assert draft.source_context["messages"][0]["attachments"][0]["kind"] == "photo"
        assert draft.status == "pending"
    assert process(setup, download, ocr) == []
    assert download.calls == 1 and ocr.recognize.call_count == 1


def test_transient_ocr_failure_saves_original_and_retries_without_download(setup):
    connect(setup)
    enqueue(setup)
    download, ocr = Download(), Mock(model="page")
    ocr.recognize.side_effect = [OcrRemoteError(True), "результат"]
    assert process(setup, download, ocr) == []
    with Session(setup["engine"]) as db:
        photo = db.get(TelegramPhoto, ("chat", "topic", 100))
        assert (
            setup["photo_storage"].objects[photo.blob_key] == PHOTO
            and photo.ocr_raw is None
            and photo.attempts == 1
        )
        assert photo.retry_at > utc_now() and not photo.failed
    assert process(setup, download, ocr) == []
    with setup["engine"].begin() as db:
        db.execute(
            update(TelegramPhoto).values(retry_at=utc_now() - timedelta(seconds=1))
        )
    assert len(process(setup, download, ocr)) == 1
    assert download.calls == 1 and ocr.recognize.call_count == 2


def test_disconnect_during_ocr_prevents_persisting_ocr(setup):
    connect(setup)
    enqueue(setup)
    download, ocr = Download(), Mock(model="page")

    def disconnect(*_):
        assert disconnect_topic(setup["engine"], "chat", "topic", "owner")
        return "ignored"

    ocr.recognize.side_effect = disconnect
    import pytest

    from app.ingestion import SourceNotConnected

    with pytest.raises(SourceNotConnected):
        process(setup, download, ocr)
    with Session(setup["engine"]) as db:
        photo = db.get(TelegramPhoto, ("chat", "topic", 100))
        assert (
            setup["photo_storage"].objects[photo.blob_key] == PHOTO
            and photo.ocr_raw is None
        )
        assert db.get(TelegramInbox, ("chat", "topic", 100)) is None


def test_permanent_ocr_error_keeps_photo_in_review(setup):
    connect(setup)
    enqueue(setup)
    download, ocr = Download(), Mock(model="page")
    ocr.recognize.side_effect = OcrRemoteError(False)
    result = process(setup, download, ocr)
    assert len(result) == 1 and result[0]
    with Session(setup["engine"]) as db:
        photo = db.get(TelegramPhoto, ("chat", "topic", 100))
        draft = db.get(Draft, result[0])
        assert photo.failed and photo.blob_key
        assert draft.proposal_set["summary"]["state"] == "needs_review"
        assert "photo_ocr" in draft.proposal_set["summary"]["missing_fields"]


def test_failed_photo_upload_leaves_cleanup_intent(setup):
    import pytest
    from sqlalchemy import select

    from app.material_library import BlobCleanup

    connect(setup)
    enqueue(setup)

    class FailedStore(PrivateStore):
        def put(self, key, stream, mime):
            super().put(key, stream, mime)
            raise OSError("synthetic interrupted upload")

    setup["photo_storage"] = store = FailedStore()
    with pytest.raises(OSError):
        process(setup, Download(), Mock(model="page"))
    with Session(setup["engine"]) as db:
        photo = db.get(TelegramPhoto, ("chat", "topic", 100))
        jobs = list(db.scalars(select(BlobCleanup)))
        assert photo.blob_key is None
        assert len(jobs) == 1 and jobs[0].blob_key in store.objects


def test_repeated_temporary_ocr_failures_escalate_to_admin(setup):
    connect(setup)
    enqueue(setup)
    download, ocr = Download(), Mock(model="page")
    ocr.recognize.side_effect = OcrRemoteError(True)
    for _ in range(2):
        assert process(setup, download, ocr) == []
        with setup["engine"].begin() as db:
            db.execute(
                update(TelegramPhoto).values(retry_at=utc_now() - timedelta(seconds=1))
            )
    result = process(setup, download, ocr)
    assert len(result) == 1 and result[0]
    with Session(setup["engine"]) as db:
        photo = db.get(TelegramPhoto, ("chat", "topic", 100))
        draft = db.get(Draft, result[0])
        assert photo.failed and photo.attempts == 3
        assert "photo_ocr" in draft.proposal_set["summary"]["missing_fields"]


def test_two_photo_transcriptions_survive_into_draft(setup):
    from app.gigachat_vision import DualPhotoOcr
    connect(setup)
    enqueue(setup)
    primary = Mock(model='page')
    primary.recognize.return_value = 'ДЗ 640–750'
    secondary = Mock(model='GigaChat-2-Pro')
    secondary.recognize.return_value = 'ДЗ 640–230'
    result = process(setup, Download(), DualPhotoOcr(primary, secondary))
    with Session(setup['engine']) as db:
        photo = db.get(TelegramPhoto, ('chat', 'topic', 100))
        draft = db.get(Draft, result[0])
        assert photo.ocr_raw == 'ДЗ 640–750'
        assert photo.ocr_alternative == 'ДЗ 640–230'
        assert draft.source_context['messages'][0]['ocr_alternative'] == 'ДЗ 640–230'
        assert draft.status == 'pending'


def test_gigachat_is_primary_photo_recognition(setup):
    connect(setup)
    enqueue(setup)
    ocr = Mock(model='GigaChat-2-Pro', provider_name='gigachat')
    ocr.recognize.return_value = 'Матан. ДЗ №640–230 Демидович'
    result = process(setup, Download(), ocr)
    with Session(setup['engine']) as db:
        photo = db.get(TelegramPhoto, ('chat', 'topic', 100))
        draft = db.get(Draft, result[0])
        assert photo.ocr_model == 'gigachat:GigaChat-2-Pro'
        assert photo.ocr_raw == 'Матан. ДЗ №640–230 Демидович'
        assert photo.ocr_alternative is None
        assert draft.source_context['messages'][0]['ocr_raw'] == photo.ocr_raw
        assert draft.status == 'pending'
