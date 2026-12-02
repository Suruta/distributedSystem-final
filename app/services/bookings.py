import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.domain import booking_rules as rules
from app.errors import Forbidden, NotFound, QuotaExceeded, SlotTaken, Conflict
from app.models import Booking, BookingEvent, Resource, User
from app.schemas import BookingCreate, BookingOut
from app.security import request_fingerprint
from app.services import idempotency


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_booking(db: Session, user: User, data: BookingCreate, idem_key: str) -> tuple[int, dict, bool]:
    """Returns (http_status, body, replayed).

    Concurrency design (READ COMMITTED + explicit locks + DB constraint):
      1. user row locked first -> per-user quota check cannot be bypassed by parallel requests.
         It is taken BEFORE the idempotency insert on purpose: that insert takes an FK
         KEY SHARE lock on the same row, and upgrading it afterwards deadlocks (found by tests);
      2. idempotency key claimed (duplicates serialise on its unique index);
      3. resource row locked FOR SHARE -> it cannot be deactivated mid-booking;
      4. EXCLUDE constraint is the final arbiter against double-booking across all replicas.
    """
    s = get_settings()
    try:
        db.execute(select(User.id).where(User.id == user.id).with_for_update(key_share=True))
        replay = idempotency.begin(db, user.id, idem_key, request_fingerprint(data.model_dump(mode="json")))
        if replay:
            return replay.status_code, replay.body, True

        resource = db.scalar(
            select(Resource).where(Resource.id == data.resource_id).with_for_update(read=True, of=Resource))
        if resource is None or not resource.is_active:
            raise NotFound("Resource not found or inactive")

        now = _now()
        rules.validate_window(data.start_time, data.end_time, now,
                              s.min_booking_minutes, s.max_booking_minutes)

        active = db.scalar(
            select(func.count()).select_from(Booking).where(
                Booking.user_id == user.id,
                Booking.status.in_(rules.ACTIVE_STATUSES),
                Booking.end_time > now))
        if active >= s.max_active_bookings_per_user:
            raise QuotaExceeded(f"At most {s.max_active_bookings_per_user} active bookings per user")

        booking = Booking(resource_id=resource.id, user_id=user.id, start_time=data.start_time,
                          end_time=data.end_time, purpose=data.purpose,
                          status=rules.initial_status(resource.requires_approval))
        db.add(booking)
        try:
            db.flush()
        except IntegrityError as exc:
            if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) == "ex_bookings_no_overlap":
                raise SlotTaken("The resource is already booked for an overlapping time") from exc
            raise
        db.add(BookingEvent(booking_id=booking.id, actor_id=user.id,
                            from_status=None, to_status=booking.status, note="created"))
        db.refresh(booking)
        body = BookingOut.model_validate(booking).model_dump(mode="json")
        idempotency.complete(db, user.id, idem_key, 201, body)
        db.commit()
        return 201, body, False
    except BaseException:
        db.rollback()
        raise


def _locked_booking(db: Session, booking_id: uuid.UUID) -> Booking:
    booking = db.scalar(select(Booking).where(Booking.id == booking_id)
                        .with_for_update(of=Booking).execution_options(populate_existing=True))
    if booking is None:
        raise NotFound("Booking not found")
    return booking


def _transition(db: Session, actor: User, booking_id: uuid.UUID, target: str, note: str | None) -> Booking:
    try:
        booking = _locked_booking(db, booking_id)  # row lock serialises approve/reject/cancel races
        is_admin = actor.role == "admin"
        if not is_admin and booking.user_id != actor.id:
            raise NotFound("Booking not found")  # do not leak existence
        if booking.status == target:
            db.rollback()
            return booking  # idempotent no-op: repeating the same action is safe
        now = _now()
        if target == rules.CANCELLED:
            rules.ensure_cancellable(booking.status, booking.start_time, now, is_admin,
                                     get_settings().cancel_min_notice_minutes)
        else:
            if not is_admin:
                raise Forbidden("Administrator role required")
            rules.ensure_transition(booking.status, target)
            if booking.start_time <= now:
                raise Conflict("Booking has already started")
        db.add(BookingEvent(booking_id=booking.id, actor_id=actor.id,
                            from_status=booking.status, to_status=target, note=note))
        booking.status = target
        db.commit()
        db.refresh(booking)
        return booking
    except BaseException:
        db.rollback()
        raise


def cancel(db: Session, actor: User, booking_id: uuid.UUID, note: str | None = None) -> Booking:
    return _transition(db, actor, booking_id, rules.CANCELLED, note)


def approve(db: Session, actor: User, booking_id: uuid.UUID, note: str | None = None) -> Booking:
    return _transition(db, actor, booking_id, rules.CONFIRMED, note)


def reject(db: Session, actor: User, booking_id: uuid.UUID, note: str | None = None) -> Booking:
    return _transition(db, actor, booking_id, rules.REJECTED, note)


def get_booking(db: Session, actor: User, booking_id: uuid.UUID) -> Booking:
    booking = db.get(Booking, booking_id)
    if booking is None or (actor.role != "admin" and booking.user_id != actor.id):
        raise NotFound("Booking not found")
    return booking


def list_bookings(db: Session, actor: User, *, status: str | None, resource_id: uuid.UUID | None,
                  user_id: uuid.UUID | None, start_from: datetime | None, start_to: datetime | None,
                  limit: int, offset: int) -> tuple[list[Booking], int]:
    q = select(Booking)
    if actor.role == "admin":
        if user_id:
            q = q.where(Booking.user_id == user_id)
    else:
        q = q.where(Booking.user_id == actor.id)
    if status:
        q = q.where(Booking.status == status)
    if resource_id:
        q = q.where(Booking.resource_id == resource_id)
    if start_from:
        q = q.where(Booking.start_time >= start_from)
    if start_to:
        q = q.where(Booking.start_time < start_to)
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    rows = db.scalars(q.order_by(Booking.start_time.desc(), Booking.id).limit(limit).offset(offset)).unique().all()
    return list(rows), total
