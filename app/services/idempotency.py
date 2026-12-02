"""Exactly-once effects for retried mutating requests.

The key row is inserted in the SAME transaction as the business change and carries the
response. Therefore:
  * commit  -> change + key + stored response become visible atomically;
  * crash / rollback -> nothing persists, a retry simply runs again;
  * concurrent duplicates -> INSERT .. ON CONFLICT blocks on the unique index until the
    first transaction finishes, then the duplicate replays the stored response.
"""
import uuid
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.errors import Conflict, IdempotencyMismatch
from app.models import IdempotencyKey


@dataclass
class Replay:
    status_code: int
    body: dict


def begin(db: Session, user_id: uuid.UUID, key: str, fingerprint: str) -> Replay | None:
    """Claim the key. Returns None if we own it (proceed), or the stored response to replay."""
    claimed = db.execute(
        pg_insert(IdempotencyKey)
        .values(user_id=user_id, key=key, request_hash=fingerprint)
        .on_conflict_do_nothing()
        .returning(IdempotencyKey.key)
    ).first()
    if claimed:
        return None

    row = db.execute(
        select(IdempotencyKey)
        .where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key)
        .execution_options(populate_existing=True)
    ).scalar_one()
    if row.request_hash != fingerprint:
        db.rollback()
        raise IdempotencyMismatch("Idempotency-Key was already used with a different request body")
    if row.status_code is None:  # defensive: cannot happen because writers commit atomically
        db.rollback()
        raise Conflict("A request with this Idempotency-Key is still in progress")
    db.rollback()  # release the (read-only) transaction
    return Replay(row.status_code, row.response_body)


def complete(db: Session, user_id: uuid.UUID, key: str, status_code: int, body: dict) -> None:
    db.execute(
        update(IdempotencyKey)
        .where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key)
        .values(status_code=status_code, response_body=body)
    )
