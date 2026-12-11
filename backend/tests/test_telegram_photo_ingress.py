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
        db.execute(TelegramIntegration.__table__.insert(), {
            "group_id": setup["group"], "chat_id": "chat", "topic_id": "topic",
            "owner_telegram_id": "owner",
        })


def enqueue(setup):
    result = queue_photo_message(setup["engine"], "chat", "topic", 100, "Подпись", utc_now(), "fixture-file", len(PHOTO))
    with setup["engine"].begin() as db:
        db.execute(update(TelegramInbox).values(received_at=utc_now() - timedelta(minutes=1)))
    return result


def process(setup, downloader, ocr):
    return process_ready_messages(setup["engine"], Provider(), "fixture", five_agents=True, downloader=downloader, ocr=ocr)


def test_photo_preserved_and_sent_to_review_only_once(setup):
    connect(setup)
    assert not queue_photo_message(setup["engine"], "chat", "other", 1, "", utc_now(), "fixture-file", len(PHOTO))
    assert enqueue(setup)
    assert enqueue(setup)
    download, ocr = Download(), Mock(model="page")
    ocr.recognize.return_value = "синтетический текст"
    result = process(setup, download, ocr)
    assert len(result) == 1 and result[0]
    with Session(setup["engine"]) as db:
        photo = db.get(TelegramPhoto, ("chat", "topic", 100))
        draft = db.get(Draft, result[0])
        assert photo.image == PHOTO and photo.ocr_raw == "синтетический текст"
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
        assert photo.image == PHOTO and photo.ocr_raw is None and photo.attempts == 1
        assert photo.retry_at > utc_now() and not photo.failed
    assert process(setup, download, ocr) == []
    with setup["engine"].begin() as db:
        db.execute(update(TelegramPhoto).values(retry_at=utc_now() - timedelta(seconds=1)))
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
        assert photo.image == PHOTO and photo.ocr_raw is None
        assert db.get(TelegramInbox, ("chat", "topic", 100)) is None
