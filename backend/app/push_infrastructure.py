"""Standalone push primitives; callers own authentication, routing and schema setup.

Call metadata.create_all only in local/tests; production needs a reviewed migration.
Enqueue within the transaction that creates the source event. Delivery is at least
once: a worker crash after provider acceptance can cause a duplicate after lease expiry.
Tokens are stored in plaintext because providers require them; protect the database.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Protocol
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    delete,
    insert,
    or_,
    select,
    update,
)

metadata = MetaData()
devices = Table(
    "push_devices",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("user_id", String(100), nullable=False, index=True),
    Column("device_id", String(200), nullable=False),
    Column("platform", String(10), nullable=False),
    Column("token", String(4096), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),
    UniqueConstraint("user_id", "device_id"),
)
deliveries = Table(
    "push_deliveries",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("event_id", String(200), nullable=False),
    Column("user_id", String(100), nullable=False),
    Column(
        "device_id",
        String(36),
        ForeignKey("push_devices.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("payload", JSON, nullable=False),
    Column("status", String(16), nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("available_at", DateTime(timezone=True), nullable=False),
    Column("lease_until", DateTime(timezone=True)),
    Column("claim", String(36)),
    UniqueConstraint("event_id", "device_id"),
)


def _required(value, limit):
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > limit
    ):
        raise ValueError("Invalid push field")
    return value


def register_device(conn, user_id, device_id, platform, token):
    """Replace a user's installation and transfer a reused token to its latest owner.

    Call only after authenticating the user and proving control of the installation.
    Concurrent registrations can raise IntegrityError; caller must retry transaction.
    Pending deliveries for the replaced registration are deliberately discarded.
    """
    _required(user_id, 100)
    _required(device_id, 200)
    if platform not in ("android", "ios"):
        raise ValueError("Unsupported platform")
    _required(token, 4096)
    digest = sha256(token.encode()).hexdigest()
    existing = conn.execute(
        select(devices.c.id).where(
            devices.c.user_id == user_id,
            devices.c.device_id == device_id,
            devices.c.platform == platform,
            devices.c.token_hash == digest,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    old = select(devices.c.id).where(
        or_(
            (devices.c.user_id == user_id) & (devices.c.device_id == device_id),
            devices.c.token_hash == digest,
        )
    )
    # Explicit deletion also works on databases where FK cascades are disabled.
    ids = list(conn.execute(old).scalars())
    if ids:
        conn.execute(delete(deliveries).where(deliveries.c.device_id.in_(ids)))
        conn.execute(delete(devices).where(devices.c.id.in_(ids)))
    registration_id = str(uuid4())
    conn.execute(
        insert(devices).values(
            id=registration_id,
            user_id=user_id,
            device_id=device_id,
            platform=platform,
            token=token,
            token_hash=digest,
        )
    )
    return registration_id


def unregister_device(conn, user_id, device_id):
    ids = list(
        conn.execute(
            select(devices.c.id).where(
                devices.c.user_id == user_id, devices.c.device_id == device_id
            )
        ).scalars()
    )
    if ids:
        conn.execute(delete(deliveries).where(deliveries.c.device_id.in_(ids)))
        conn.execute(delete(devices).where(devices.c.id.in_(ids)))
    return bool(ids)


def enqueue(conn, event_id, user_id, payload, now=None):
    """Queue for current devices of one already-authorized recipient.

    event_id must be globally unique per logical event. A duplicate raises an
    IntegrityError and the caller must roll back; no implicit commit is performed.
    Payload must contain only data appropriate for a lock-screen notification.
    """
    _required(event_id, 200)
    _required(user_id, 100)
    if not isinstance(payload, dict) or not payload:
        raise ValueError("Payload must be a nonempty object")
    now = now or datetime.now(UTC)
    ids = conn.execute(
        select(devices.c.id).where(devices.c.user_id == user_id)
    ).scalars()
    rows = [
        {
            "id": str(uuid4()),
            "event_id": event_id,
            "user_id": user_id,
            "device_id": i,
            "payload": payload,
            "status": "pending",
            "attempts": 0,
            "available_at": now,
        }
        for i in ids
    ]
    if rows:
        conn.execute(insert(deliveries), rows)
    return len(rows)


@dataclass(frozen=True)
class PushMessage:
    platform: str
    token: str = field(repr=False)
    payload: dict = field(repr=False)


class PushProvider(Protocol):
    def send(self, message: PushMessage) -> str:
        """Return 'accepted', 'invalid_token', or 'retry'; do not log tokens."""
        ...


def deliver_one(
    engine, provider: PushProvider, now=None, lease_seconds=60, retry_seconds=60
):
    """Claim and attempt one delivery. Return False if nothing is ready.

    Provider errors are retried without storing exception text. The provider must
    impose its own network timeout shorter than the lease. Expired claims can be
    reclaimed; stale results cannot overwrite a newer claim.
    """
    now = now or datetime.now(UTC)
    if lease_seconds <= 0 or retry_seconds <= 0:
        raise ValueError("Intervals must be positive")
    claim = str(uuid4())
    eligible = or_(
        (deliveries.c.status == "pending") & (deliveries.c.available_at <= now),
        (deliveries.c.status == "sending") & (deliveries.c.lease_until <= now),
    )
    with engine.begin() as conn:
        candidate = (
            select(deliveries.c.id)
            .where(eligible)
            .order_by(deliveries.c.available_at, deliveries.c.id)
            .limit(1)
            .scalar_subquery()
        )
        row = (
            conn.execute(
                update(deliveries)
                .where(deliveries.c.id == candidate, eligible)
                .values(
                    status="sending",
                    claim=claim,
                    lease_until=now + timedelta(seconds=lease_seconds),
                    attempts=deliveries.c.attempts + 1,
                )
                .returning(
                    deliveries.c.id, deliveries.c.device_id, deliveries.c.payload
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            return False
        device = (
            conn.execute(select(devices).where(devices.c.id == row["device_id"]))
            .mappings()
            .first()
        )
    if device is None:
        return True
    try:
        result = provider.send(
            PushMessage(device["platform"], device["token"], row["payload"])
        )
    except Exception:
        result = "retry"
    if result not in ("accepted", "invalid_token", "retry"):
        result = "retry"
    with engine.begin() as conn:
        current = conn.execute(
            select(deliveries.c.id)
            .where(
                deliveries.c.id == row["id"],
                deliveries.c.claim == claim,
                deliveries.c.status == "sending",
            )
            .with_for_update()
        ).first()
        if current is None:
            return True
        if result == "invalid_token":
            conn.execute(
                delete(deliveries).where(deliveries.c.device_id == device["id"])
            )
            conn.execute(delete(devices).where(devices.c.id == device["id"]))
        else:
            conn.execute(
                update(deliveries)
                .where(deliveries.c.id == row["id"], deliveries.c.claim == claim)
                .values(
                    status="sent" if result == "accepted" else "pending",
                    claim=None,
                    lease_until=None,
                    available_at=now + timedelta(seconds=retry_seconds),
                )
            )
    return True
