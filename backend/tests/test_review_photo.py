"""Review photos use draft provenance and private storage, never client-supplied keys."""

from io import BytesIO

from test_review_api import headers

from app.models import Draft, TelegramPhoto
from app.photo_ocr import MAX_PHOTO_BYTES


class Store:
    def __init__(self, data):
        self.data = data
        self.keys = []
        self.stream = None

    def open(self, key):
        self.keys.append(key)
        self.stream = BytesIO(self.data)
        return self.stream


def prepare(s):
    with s["engine"].begin() as db:
        db.execute(
            Draft.__table__.update()
            .where(Draft.id == s["draft"])
            .values(
                source_context={
                    "chat_id": "chat",
                    "topic_id": "topic",
                    "messages": [
                        {
                            "id": 42,
                            "chat_id": "chat",
                            "topic_id": "topic",
                            "text": "",
                            "attachments": [{"id": "42", "kind": "photo"}],
                        },
                    ],
                }
            )
        )
        db.execute(
            TelegramPhoto.__table__.insert().values(
                chat_id="chat",
                topic_id="topic",
                message_id=42,
                group_id=s["group"],
                file_id="file",
                size_bytes=4,
                blob_key="a" * 32,
                attempts=0,
                failed=False,
            )
        )
    store = Store(b"\xff\xd8\xffx")
    s["client"].app.state.material_storage = store
    return f"/groups/{s['group']}/review/{s['draft']}/photos/42", store


def test_authorization_and_source_binding(setup, monkeypatch):
    s = setup
    path, store = prepare(s)
    assert s["client"].get(path).status_code == 401
    for who in ("student", "outsider"):
        assert s["client"].get(path, headers=headers(s, who)).status_code == 403
    assert (
        s["client"].get(path.replace("/42", "/43"), headers=headers(s)).status_code
        == 404
    )
    assert (
        s["client"]
        .get(path.replace(s["draft"], "missing"), headers=headers(s))
        .status_code
        == 404
    )
    assert (
        s["client"]
        .get(path.replace(s["group"], s["other"]), headers=headers(s))
        .status_code
        == 403
    )
    assert store.keys == []
    result = s["client"].get(path, headers=headers(s))
    assert result.status_code == 200 and result.content == store.data
    assert result.headers["content-type"] == "image/jpeg"
    assert result.headers["cache-control"] == "private, no-store"
    assert result.headers["x-content-type-options"] == "nosniff"
    assert store.keys == ["a" * 32] and store.stream.closed
    with s["engine"].begin() as db:
        db.execute(
            Draft.__table__.update()
            .where(Draft.id == s["draft"])
            .values(
                source_context={
                    "chat_id": "other",
                    "topic_id": "topic",
                    "messages": [
                        {
                            "id": 42,
                            "chat_id": "chat",
                            "topic_id": "topic",
                            "attachments": [{"id": "42", "kind": "photo"}],
                        }
                    ],
                }
            )
        )
    assert s["client"].get(path, headers=headers(s)).status_code == 404
    assert len(store.keys) == 1


def test_rejects_bad_content_and_oversized_objects(setup, monkeypatch):
    path, store = prepare(setup)
    store.data = b"<svg>unsafe</svg>"
    assert setup["client"].get(path, headers=headers(setup)).status_code == 415
    assert store.stream.closed
    store.data = b"\xff\xd8\xff" + b"x" * MAX_PHOTO_BYTES
    assert setup["client"].get(path, headers=headers(setup)).status_code == 413
    assert store.stream.closed
