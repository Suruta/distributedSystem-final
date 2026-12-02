import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

ResourceType = Literal["room", "lab", "equipment"]
BookingStatus = Literal["pending", "confirmed", "rejected", "cancelled"]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- auth / users ----------
class RegisterIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=72)

    @field_validator("password")
    @classmethod
    def strong_enough(cls, v: str) -> str:
        if not (re.search(r"[A-Za-z]", v) and re.search(r"\d", v)):
            raise ValueError("password must contain letters and digits")
        return v

    @field_validator("full_name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        return v.strip()


class UserOut(ORMModel):
    id: uuid.UUID
    email: EmailStr
    full_name: str
    role: str
    created_at: datetime


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


# ---------- resources ----------
class ResourceCreate(BaseModel):
    building_id: int = Field(gt=0)
    name: str = Field(min_length=2, max_length=120)
    type: ResourceType
    capacity: int = Field(gt=0, le=2000)
    description: str | None = Field(default=None, max_length=2000)
    requires_approval: bool = False


class ResourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    capacity: int | None = Field(default=None, gt=0, le=2000)
    description: str | None = Field(default=None, max_length=2000)
    requires_approval: bool | None = None
    is_active: bool | None = None


class BuildingOut(ORMModel):
    id: int
    name: str
    address: str | None


class ResourceOut(ORMModel):
    id: uuid.UUID
    name: str
    type: ResourceType
    capacity: int
    description: str | None
    requires_approval: bool
    is_active: bool
    building: BuildingOut


class ResourcePage(BaseModel):
    items: list[ResourceOut]
    total: int
    limit: int
    offset: int


class FileOut(BaseModel):
    id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    url: str


class BusySlot(BaseModel):
    start_time: datetime
    end_time: datetime
    status: BookingStatus


# ---------- bookings ----------
class BookingCreate(BaseModel):
    resource_id: uuid.UUID
    start_time: datetime
    end_time: datetime
    purpose: str | None = Field(default=None, max_length=500)


class BookingOut(ORMModel):
    id: uuid.UUID
    resource_id: uuid.UUID
    user_id: uuid.UUID
    start_time: datetime
    end_time: datetime
    status: BookingStatus
    purpose: str | None
    created_at: datetime


class BookingDecision(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class ErrorOut(BaseModel):
    code: str
    detail: str
