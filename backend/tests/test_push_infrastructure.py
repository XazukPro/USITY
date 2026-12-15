from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError

from app.push_infrastructure import (
    PushMessage,
    deliver_one,
    deliveries,
    devices,
    enqueue,
    metadata,
    register_device,
    unregister_device,
)


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/push.db")
    metadata.create_all(engine)
    yield engine
    engine.dispose()


class Provider:
    def __init__(self, result):
        self.result = result
        self.messages = []

    def send(self, message):
        self.messages.append(message)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_registration_rotation_transfer_and_scoped_unregister(engine):
    with engine.begin() as conn:
        first = register_device(conn, "alice", "phone", "ios", "token-a")
        assert register_device(conn, "alice", "phone", "ios", "token-a") == first
        assert enqueue(conn, "event", "alice", {"title": "Новое ДЗ"}) == 1
        register_device(conn, "alice", "phone", "ios", "token-b")
        assert conn.execute(select(deliveries)).all() == []
        register_device(conn, "bob", "other", "android", "token-b")
        assert not unregister_device(conn, "alice", "other")
        rows = conn.execute(select(devices)).mappings().all()
        assert [(r["user_id"], r["token"]) for r in rows] == [("bob", "token-b")]
        assert unregister_device(conn, "bob", "other")


def test_queue_transaction_dedup_and_delivery(engine):
    with engine.begin() as conn:
        register_device(conn, "alice", "a", "android", "fake-token")
        register_device(conn, "bob", "b", "ios", "other-token")
        assert enqueue(conn, "event-1", "alice", {"title": "ДЗ"}) == 1
    with pytest.raises(IntegrityError), engine.begin() as conn:
        enqueue(conn, "event-1", "alice", {"title": "ДЗ"})
    provider = Provider("accepted")
    assert deliver_one(engine, provider)
    assert not deliver_one(engine, provider)
    assert provider.messages == [PushMessage("android", "fake-token", {"title": "ДЗ"})]
    assert "fake-token" not in repr(provider.messages[0])
    with engine.connect() as conn:
        assert conn.execute(select(deliveries.c.status)).scalar_one() == "sent"


def test_retry_invalid_token_and_lease_recovery(engine):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    with engine.begin() as conn:
        register_device(conn, "a", "phone", "ios", "fake")
        enqueue(conn, "e", "a", {"title": "test"}, now)
    assert deliver_one(engine, Provider(RuntimeError("secret")), now)
    assert not deliver_one(engine, Provider("accepted"), now)
    assert deliver_one(engine, Provider("invalid_token"), now + timedelta(seconds=60))
    with engine.connect() as conn:
        assert conn.execute(select(devices)).all() == []
        assert conn.execute(select(deliveries)).all() == []


def test_rollback_and_validation(engine):
    with pytest.raises(RuntimeError), engine.begin() as conn:
        register_device(conn, "a", "phone", "ios", "fake")
        raise RuntimeError()
    with engine.begin() as conn:
        assert conn.execute(select(devices)).all() == []
        with pytest.raises(ValueError):
            register_device(conn, "a", "phone", "web", "fake")
        with pytest.raises(ValueError):
            register_device(conn, "a", "phone", "ios", " fake ")


def test_expired_lease_reclaimed_and_stale_result_ignored(engine):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    with engine.begin() as conn:
        register_device(conn, "a", "phone", "ios", "fake")
        enqueue(conn, "e", "a", {"title": "test"}, now)

    class SlowProvider:
        def send(self, message):
            assert deliver_one(engine, Provider("retry"), now + timedelta(seconds=61))
            return "accepted"

    assert deliver_one(engine, SlowProvider(), now)
    with engine.connect() as conn:
        row = conn.execute(select(deliveries)).mappings().one()
        assert row["status"] == "pending"
        assert row["attempts"] == 2
