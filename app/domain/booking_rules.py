"""Pure business rules: no I/O, trivially unit-testable."""
from datetime import datetime, timedelta

from app.errors import Forbidden, InvalidTransition, ValidationFailed

PENDING, CONFIRMED, REJECTED, CANCELLED = "pending", "confirmed", "rejected", "cancelled"
ACTIVE_STATUSES = (PENDING, CONFIRMED)

_TRANSITIONS = {
    PENDING: {CONFIRMED, REJECTED, CANCELLED},
    CONFIRMED: {CANCELLED},
    REJECTED: set(),
    CANCELLED: set(),
}


def initial_status(requires_approval: bool) -> str:
    return PENDING if requires_approval else CONFIRMED


def ensure_transition(current: str, target: str) -> None:
    if target not in _TRANSITIONS[current]:
        raise InvalidTransition(f"Cannot change booking from '{current}' to '{target}'")


def validate_window(start: datetime, end: datetime, now: datetime,
                    min_minutes: int, max_minutes: int) -> None:
    if start.tzinfo is None or end.tzinfo is None:
        raise ValidationFailed("start_time and end_time must include a timezone offset")
    if end <= start:
        raise ValidationFailed("end_time must be after start_time")
    if start <= now:
        raise ValidationFailed("Bookings must start in the future")
    duration = end - start
    if duration < timedelta(minutes=min_minutes):
        raise ValidationFailed(f"Minimum booking length is {min_minutes} minutes")
    if duration > timedelta(minutes=max_minutes):
        raise ValidationFailed(f"Maximum booking length is {max_minutes} minutes")


def ensure_cancellable(status: str, start: datetime, now: datetime,
                       is_admin: bool, min_notice_minutes: int) -> None:
    """Owners need notice; admins may cancel any active booking that has not ended."""
    ensure_transition(status, CANCELLED)
    if not is_admin and start - now < timedelta(minutes=min_notice_minutes):
        raise Forbidden(
            f"Bookings can only be cancelled at least {min_notice_minutes} minutes before start")
