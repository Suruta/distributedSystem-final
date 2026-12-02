import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field

from app.cache import Cache, get_cache
from app.config import get_settings
from app.deps import AdminUser, CurrentUser, DB
from app.schemas import (BuildingOut, BusySlot, FileOut, ResourceCreate, ResourceOut,
                         ResourcePage, ResourceType, ResourceUpdate)
from app.services import resources as svc
from app.storage import ObjectStorage, get_storage

router = APIRouter(tags=["resources"])
CacheDep = Annotated[Cache, Depends(get_cache)]
StorageDep = Annotated[ObjectStorage, Depends(get_storage)]


class BuildingCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    address: str | None = Field(default=None, max_length=255)


@router.post("/buildings", response_model=BuildingOut, status_code=201, summary="Create building (admin)")
def create_building(data: BuildingCreate, _: AdminUser, db: DB):
    return svc.create_building(db, data.name, data.address)


@router.get("/buildings", response_model=list[BuildingOut], summary="List buildings")
def list_buildings(_: CurrentUser, db: DB):
    return svc.list_buildings(db)


@router.post("/resources", response_model=ResourceOut, status_code=201, summary="Create resource (admin)")
def create_resource(data: ResourceCreate, _: AdminUser, db: DB, cache: CacheDep):
    return svc.create_resource(db, data, cache)


@router.get("/resources", response_model=ResourcePage, summary="Filtered, paginated resource list")
def list_resources(
    _: CurrentUser, db: DB, cache: CacheDep,
    building_id: int | None = None,
    type: ResourceType | None = None,
    min_capacity: Annotated[int | None, Query(gt=0)] = None,
    q: Annotated[str | None, Query(max_length=100, description="name contains")] = None,
    available_from: Annotated[datetime | None, Query(description="only resources free for the whole window")] = None,
    available_to: datetime | None = None,
    include_inactive: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    return svc.list_resources(db, cache, building_id=building_id, type=type, min_capacity=min_capacity,
                              q=q, include_inactive=include_inactive, available_from=available_from,
                              available_to=available_to, limit=limit, offset=offset)


@router.get("/resources/{resource_id}", response_model=ResourceOut, summary="Resource details")
def get_resource(resource_id: uuid.UUID, _: CurrentUser, db: DB, cache: CacheDep):
    return svc.get_resource(db, resource_id, cache)


@router.patch("/resources/{resource_id}", response_model=ResourceOut, summary="Update resource (admin)")
def update_resource(resource_id: uuid.UUID, data: ResourceUpdate, _: AdminUser, db: DB, cache: CacheDep):
    return svc.update_resource(db, resource_id, data, cache)


@router.delete("/resources/{resource_id}", status_code=204, summary="Deactivate resource (admin, soft delete)")
def deactivate_resource(resource_id: uuid.UUID, _: AdminUser, db: DB, cache: CacheDep):
    svc.update_resource(db, resource_id, ResourceUpdate(is_active=False), cache)


@router.get("/resources/{resource_id}/availability", response_model=list[BusySlot],
            summary="Busy slots of a resource on a given UTC day")
def availability(resource_id: uuid.UUID, day: date, _: CurrentUser, db: DB):
    return svc.availability(db, resource_id, day)


@router.post("/resources/{resource_id}/files", response_model=FileOut, status_code=201,
             summary="Upload photo/PDF to object storage (admin)")
def upload_file(resource_id: uuid.UUID, admin: AdminUser, db: DB, storage: StorageDep,
                file: Annotated[UploadFile, File()]):
    data = file.file.read(get_settings().max_upload_bytes + 1)
    return svc.add_file(db, admin, resource_id, file.filename or "file", file.content_type or "", data, storage)


@router.get("/resources/{resource_id}/files", response_model=list[FileOut],
            summary="List files with short-lived presigned download URLs")
def list_files(resource_id: uuid.UUID, _: CurrentUser, db: DB, storage: StorageDep):
    return svc.list_files(db, resource_id, storage)
