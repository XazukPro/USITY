"""Photo publication must create a separate private material object."""

from io import BytesIO

from sqlalchemy.orm import Session
from test_proposal_review import decide, mutate, review  # noqa: F401

from app.material_library import Material
from app.models import TelegramPhoto


class MemoryStorage:
    def __init__(self):
        self.objects = {"a" * 32: b"\xff\xd8\xffsynthetic\xff\xd9"}

    def open(self, key):
        return BytesIO(self.objects[key])

    def put(self, key, source, mime):
        self.objects[key] = source.read()

    def delete(self, key):
        self.objects.pop(key, None)


def prepare(s, store=None):
    store = store or MemoryStorage()
    s["proposal_client"].app.state.material_storage = store

    def photo_source(ps, context):
        ps["runs"][3]["proposals"][0]["fields"].update(
            attachment_id="1", category_id="Фото"
        )
        context.update(chat_id="chat", topic_id="topic")
        context["messages"][0].update(
            chat_id="chat", topic_id="topic", attachments=[{"id": "1", "kind": "photo"}]
        )

    mutate(s, photo_source)
    with Session(s["engine"]) as db, db.begin():
        db.add(
            TelegramPhoto(
                group_id=s["group"],
                chat_id="chat",
                topic_id="topic",
                message_id=1,
                file_id="synthetic",
                size_bytes=12,
                blob_key="a" * 32,
            )
        )
    return store


def test_approved_photo_is_independent_of_original(review):  # noqa: F811
    s = review
    store = prepare(s)
    result = decide(s, run=3, text="Фото")
    assert result.status_code == 200, result.text
    with Session(s["engine"]) as db:
        material = db.get(Material, result.json()["material_id"])
        assert material.blob_key != "a" * 32
        assert store.objects[material.blob_key] == store.objects["a" * 32]
    response = s["proposal_client"].delete(
        f"/groups/{s['group']}/materials/{result.json()['material_id']}",
        headers={"Authorization": "Bearer " + s["users"]["admin"]},
    )
    assert response.status_code == 200
    assert store.objects["a" * 32] == b"\xff\xd8\xffsynthetic\xff\xd9"


def test_failed_copy_is_cleaned_and_draft_remains_pending(review):  # noqa: F811
    class FailingStorage(MemoryStorage):
        def put(self, key, source, mime):
            super().put(key, source, mime)
            raise OSError("upload failed after write")

    s = review
    store = prepare(s, FailingStorage())
    result = decide(s, run=3, text="Фото")
    assert result.status_code == 503
    assert list(store.objects) == ["a" * 32]
    with Session(s["engine"]) as db:
        from app.models import Draft

        draft = db.get(Draft, s["draft"])
        assert draft.version == 1
        assert draft.proposal_set["runs"][3]["proposals"][0].get("decision") is None


def test_failed_cleanup_retains_durable_job(review):  # noqa: F811
    from sqlalchemy import select

    from app.material_library import BlobCleanup

    class UnavailableStorage(MemoryStorage):
        def put(self, key, source, mime):
            super().put(key, source, mime)
            raise OSError("upload interrupted")

        def delete(self, key):
            raise OSError("storage unavailable")

    store = prepare(review, UnavailableStorage())
    assert decide(review, run=3).status_code == 503
    with Session(review["engine"]) as db:
        jobs = db.scalars(select(BlobCleanup)).all()
        assert len(jobs) == 1
        assert jobs[0].blob_key in store.objects
        assert jobs[0].blob_key != "a" * 32


def test_student_and_wrong_topic_cannot_publish_photo(review):  # noqa: F811
    store = prepare(review)
    assert decide(review, run=3, who="student").status_code == 403
    mutate(review, lambda ps, context: context.update(topic_id="other"))
    assert decide(review, run=3).status_code == 422
    assert list(store.objects) == ["a" * 32]
