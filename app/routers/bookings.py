import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from app.deps import AdminUser, CurrentUser, DB, IdempotencyKeyHeader
from app.schemas import BookingCreate, BookingDecision, BookingOut, BookingStatus, ErrorOut
from app.services import bookings as svc

router = APIRouter(prefix="/bookings", tags=["bookings"])


class BookingPage(BaseModel):
    items: list[BookingOut]
    total: int
    limit: int
    offset: int


@router.post("", response_model=BookingOut, status_code=201,
             responses={409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
             summary="Create a booking (idempotent via Idempotency-Key header)")
def create_booking(data: BookingCreate, user: CurrentUser, db: DB, response: Response,
                   idempotency_key: IdempotencyKeyHeader):
    status, body, replayed = svc.create_booking(db, user, data, idempotency_key)
    response.status_code = status
    response.headers["Idempotent-Replayed"] = "true" if replayed else "false"
    return body


@router.get("", response_model=BookingPage, summary="List bookings (own; admins see all)")
def list_bookings(
    user: CurrentUser, db: DB,
    status: BookingStatus | None = None,
    resource_id: uuid.UUID | None = None,
    user_id: Annotated[uuid.UUID | None, Query(description="admin only")] = None,
    start_from: datetime | None = None,
    start_to: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    items, total = svc.list_bookings(db, user, status=status, resource_id=resource_id, user_id=user_id,
                                     start_from=start_from, start_to=start_to, limit=limit, offset=offset)
    return BookingPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/{booking_id}", response_model=BookingOut, summary="Booking details")
def get_booking(booking_id: uuid.UUID, user: CurrentUser, db: DB):
    return svc.get_booking(db, user, booking_id)


@router.post("/{booking_id}/cancel", response_model=BookingOut,
             summary="Cancel (owner: >=60 min before start; admin: any time). Repeating is a no-op")
def cancel(booking_id: uuid.UUID, user: CurrentUser, db: DB, body: BookingDecision | None = None):
    return svc.cancel(db, user, booking_id, body.note if body else None)


@router.post("/{booking_id}/approve", response_model=BookingOut, summary="Approve pending booking (admin)")
def approve(booking_id: uuid.UUID, admin: AdminUser, db: DB, body: BookingDecision | None = None):
    return svc.approve(db, admin, booking_id, body.note if body else None)


@router.post("/{booking_id}/reject", response_model=BookingOut, summary="Reject pending booking (admin)")
def reject(booking_id: uuid.UUID, admin: AdminUser, db: DB, body: BookingDecision | None = None):
    return svc.reject(db, admin, booking_id, body.note if body else None)
