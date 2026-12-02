from datetime import datetime, timedelta, timezone

import pytest

from app.domain import booking_rules as r
from app.errors import Forbidden, InvalidTransition, ValidationFailed

NOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)


def window(start_offset_h=24, minutes=60):
    start = NOW + timedelta(hours=start_offset_h)
    return start, start + timedelta(minutes=minutes)


def test_valid_window_passes():
    r.validate_window(*window(), NOW, 15, 240)


@pytest.mark.parametrize("kwargs,msg", [
    (dict(start_offset_h=-1), "future"),
    (dict(minutes=10), "Minimum"),
    (dict(minutes=241), "Maximum"),
])
def test_invalid_windows(kwargs, msg):
    with pytest.raises(ValidationFailed, match=msg):
        r.validate_window(*window(**kwargs), NOW, 15, 240)


def test_end_before_start_rejected():
    start, end = window()
    with pytest.raises(ValidationFailed, match="after"):
        r.validate_window(end, start, NOW, 15, 240)


def test_naive_datetimes_rejected():
    start, end = window()
    with pytest.raises(ValidationFailed, match="timezone"):
        r.validate_window(start.replace(tzinfo=None), end.replace(tzinfo=None), NOW, 15, 240)


def test_boundaries_are_inclusive():
    r.validate_window(*window(minutes=15), NOW, 15, 240)
    r.validate_window(*window(minutes=240), NOW, 15, 240)


def test_initial_status():
    assert r.initial_status(True) == r.PENDING
    assert r.initial_status(False) == r.CONFIRMED


@pytest.mark.parametrize("src,dst", [("pending", "confirmed"), ("pending", "rejected"),
                                     ("pending", "cancelled"), ("confirmed", "cancelled")])
def test_allowed_transitions(src, dst):
    r.ensure_transition(src, dst)


@pytest.mark.parametrize("src,dst", [("confirmed", "pending"), ("confirmed", "rejected"),
                                     ("rejected", "confirmed"), ("cancelled", "confirmed"),
                                     ("cancelled", "pending")])
def test_forbidden_transitions(src, dst):
    with pytest.raises(InvalidTransition):
        r.ensure_transition(src, dst)


def test_owner_needs_notice_to_cancel():
    start = NOW + timedelta(minutes=30)
    with pytest.raises(Forbidden):
        r.ensure_cancellable("confirmed", start, NOW, is_admin=False, min_notice_minutes=60)


def test_owner_can_cancel_with_notice():
    r.ensure_cancellable("confirmed", NOW + timedelta(hours=2), NOW, False, 60)


def test_admin_bypasses_notice():
    r.ensure_cancellable("confirmed", NOW + timedelta(minutes=5), NOW, True, 60)


def test_cannot_cancel_rejected():
    with pytest.raises(InvalidTransition):
        r.ensure_cancellable("rejected", NOW + timedelta(days=1), NOW, True, 60)
