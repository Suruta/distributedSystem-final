import re
import uuid
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cache import Cache
from app.config import get_settings
from app.domain.booking_rules import ACTIVE_STATUSES
from app.errors import Conflict, NotFound, ValidationFailed
from app.models import Booking, Building, Resource, ResourceFile, User
from app.schemas import (FileOut, ResourceCreate, ResourceOut, ResourcePage,
                         ResourceUpdate)
from app.storage import ObjectStorage

ALLOWED_UPLOADS = {"image/png", "image/jpeg", "image/webp", "application/pdf"}


# ---------- buildings ----------
def create_building(db: Session, name: str, address: str | None) -> Building:
    building = Building(name=name.strip(), address=address)
    db.add(building)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise Conflict("Building name already exists") from exc
    return building


def list_buildings(db: Session) -> list[Building]:
    return list(db.scalars(select(Building).order_by(Building.name)))


# ---------- resources ----------
def create_resource(db: Session, data: ResourceCreate, cache: Cache) -> Resource:
    if db.get(Building, data.building_id) is None:
        raise ValidationFailed("building_id does not exist")
    resource = Resource(**data.model_dump())
    db.add(resource)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise Conflict("A resource with this name already exists in the building") from exc
    cache.invalidate_resources()
    return db.get(Resource, resource.id)


def update_resource(db: Session, resource_id: uuid.UUID, data: ResourceUpdate, cache: Cache) -> Resource:
    resource = db.get(Resource, resource_id)
    if resource is None:
        raise NotFound("Resource not found")
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(resource, field, value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise Conflict("A resource with this name already exists in the building") from exc
    cache.invalidate_resources()
    return resource


def get_resource(db: Session, resource_id: uuid.UUID, cache: Cache) -> dict:
    params = {"id": str(resource_id)}
    if (hit := cache.get("resource", params)) is not None:
        return hit
    resource = db.get(Resource, resource_id)
    if resource is None:
        raise NotFound("Resource not found")
    body = ResourceOut.model_validate(resource).model_dump(mode="json")
    cache.set("resource", params, body)
    return body


def list_resources(db: Session, cache: Cache, *, building_id: int | None, type: str | None,
                   min_capacity: int | None, q: str | None, include_inactive: bool,
                   available_from: datetime | None, available_to: datetime | None,
                   limit: int, offset: int) -> dict:
    if (available_from is None) != (available_to is None):
        raise ValidationFailed("available_from and available_to must be provided together")
    if available_from and available_to and available_to <= available_from:
        raise ValidationFailed("available_to must be after available_from")

    params = dict(building_id=building_id, type=type, min_capacity=min_capacity, q=q,
                  include_inactive=include_inactive, limit=limit, offset=offset)
    cacheable = available_from is None  # availability is time-sensitive: never cached
    if cacheable and (hit := cache.get("resource_list", params)) is not None:
        return hit

    stmt = select(Resource)
    if building_id:
        stmt = stmt.where(Resource.building_id == building_id)
    if type:
        stmt = stmt.where(Resource.type == type)
    if min_capacity:
        stmt = stmt.where(Resource.capacity >= min_capacity)
    if q:
        term = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")  # literal match
        stmt = stmt.where(Resource.name.ilike(f"%{term}%", escape="\\"))
    if not include_inactive:
        stmt = stmt.where(Resource.is_active.is_(True))
    if available_from:
        stmt = stmt.where(~exists().where(
            Booking.resource_id == Resource.id,
            Booking.status.in_(ACTIVE_STATUSES),
            Booking.start_time < available_to,
            Booking.end_time > available_from))

    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.scalars(stmt.order_by(Resource.name, Resource.id).limit(limit).offset(offset)).unique().all()
    body = ResourcePage(items=[ResourceOut.model_validate(r) for r in rows],
                        total=total, limit=limit, offset=offset).model_dump(mode="json")
    if cacheable:
        cache.set("resource_list", params, body)
    return body


def availability(db: Session, resource_id: uuid.UUID, day: date) -> list[Booking]:
    if db.get(Resource, resource_id) is None:
        raise NotFound("Resource not found")
    start = datetime.combine(day, time.min, tzinfo=timezone.utc)
    return list(db.scalars(
        select(Booking).where(
            Booking.resource_id == resource_id, Booking.status.in_(ACTIVE_STATUSES),
            Booking.start_time < start + timedelta(days=1), Booking.end_time > start,
        ).order_by(Booking.start_time)).unique())


# ---------- files (object storage) ----------
def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[-100:] or "file"


def add_file(db: Session, admin: User, resource_id: uuid.UUID, filename: str, content_type: str,
             data: bytes, storage: ObjectStorage) -> FileOut:
    if db.get(Resource, resource_id) is None:
        raise NotFound("Resource not found")
    if content_type not in ALLOWED_UPLOADS:
        raise ValidationFailed(f"Unsupported file type. Allowed: {', '.join(sorted(ALLOWED_UPLOADS))}")
    if not data:
        raise ValidationFailed("Empty file")
    if len(data) > get_settings().max_upload_bytes:
        raise ValidationFailed("File too large")

    key = f"resources/{resource_id}/{uuid.uuid4()}-{_safe_name(filename)}"
    storage.put(key, data, content_type)  # 1) blob first ...
    try:  # 2) ... then metadata; compensate (delete blob) if the DB write fails
        row = ResourceFile(resource_id=resource_id, object_key=key, filename=_safe_name(filename),
                           content_type=content_type, size_bytes=len(data), uploaded_by=admin.id)
        db.add(row)
        db.commit()
    except BaseException:
        db.rollback()
        storage.delete(key)
        raise
    return FileOut(id=row.id, filename=row.filename, content_type=row.content_type,
                   size_bytes=row.size_bytes, url=storage.presigned_url(key))


def list_files(db: Session, resource_id: uuid.UUID, storage: ObjectStorage) -> list[FileOut]:
    if db.get(Resource, resource_id) is None:
        raise NotFound("Resource not found")
    rows = db.scalars(select(ResourceFile).where(ResourceFile.resource_id == resource_id)
                      .order_by(ResourceFile.created_at))
    return [FileOut(id=r.id, filename=r.filename, content_type=r.content_type,
                    size_bytes=r.size_bytes, url=storage.presigned_url(r.object_key)) for r in rows]


