"""Pydantic schemas for operations and tracking."""

import uuid
from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.modules.operations.models import (
    AbsenceReason,
    BusOwner,
    BusType,
    CheckoutReason,
    DelayReason,
    ReplacementReason,
    ScanMethod,
)


class LocationOut(BaseModel):
    lat: float
    lng: float


class StopOut(BaseModel):
    stop_id: str
    name: str
    order: int
    pickup_time: Optional[str] = None
    location: Optional[LocationOut] = None
    note: Optional[str] = None


class ArrivalCampusOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    from_: str = Field(alias="from")
    to: str


class LineOut(BaseModel):
    line_id: str
    code: str
    name: str
    name_ar: str
    name_en: Optional[str] = None
    price_piasters: int
    bus_type: Optional[str] = None
    seats_total: int
    seats_available: int
    stop_count: int
    first_pickup_time: Optional[str] = None
    campus_arrival: ArrivalCampusOut
    return_departure_time: Optional[str] = None


class DriverContactOut(BaseModel):
    name: str
    phone: Optional[str] = None


class LineBusOut(BaseModel):
    bus_type: str
    plate: str
    driver: Optional[DriverContactOut]


class LineDetailOut(LineOut):
    bus: Optional[LineBusOut] = None
    stops: list[StopOut]


# ---- Admin inputs ----
class StopIn(BaseModel):
    ar_name: str = Field(min_length=1, max_length=255)
    en_name: Optional[str] = Field(default=None, max_length=255)
    order: int = Field(ge=1)
    pickup_time: Optional[str] = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    lat: Optional[float] = None
    lng: Optional[float] = None
    note: Optional[str] = None


class LineCreate(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    ar_name: str
    en_name: Optional[str] = None
    price_piasters: int = Field(default=1_500_000, ge=0)
    bus_type: Optional[BusType] = None
    total_seats: int = Field(default=0, ge=0)
    stops: list[StopIn] = []


class LineUpdate(BaseModel):
    ar_name: Optional[str] = None
    en_name: Optional[str] = None
    price_piasters: Optional[int] = Field(default=None, ge=0)
    bus_type: Optional[BusType] = None
    total_seats: Optional[int] = Field(default=None, ge=0)
    is_active: Optional[bool] = None
    stops: Optional[list[StopIn]] = None


class LineMergeIn(BaseModel):
    from_line_id: uuid.UUID
    into_line_id: uuid.UUID
    mode: str = Field(pattern="^(full|partial)$")
    stop_orders: list[int] | None = None


class DriverIn(BaseModel):
    full_name: str
    phone_number: str
    license_number: str
    user_id: Optional[uuid.UUID] = None


class DriverUpdate(BaseModel):
    full_name: Optional[str] = None
    phone_number: Optional[str] = None
    license_number: Optional[str] = None
    user_id: Optional[uuid.UUID] = None
    is_active: Optional[bool] = None


class BusCompanyDriverIn(BaseModel):
    name_ar: str = Field(min_length=1, max_length=60)
    name_en: str = Field(min_length=1, max_length=60)
    phone: str = Field(pattern=r"^01[0125]\d{8}$")
    license_number: str = Field(min_length=1, max_length=20)
    license_expires_on: date


class BusCompanyDriverAssignment(BaseModel):
    driver_id: uuid.UUID


class BusIn(BaseModel):
    plate_number: str
    bus_code: str
    gps_device_id: Optional[str] = Field(default=None, max_length=64)
    bus_type: BusType
    capacity: Optional[int] = Field(default=None, ge=1)
    owner: BusOwner
    default_driver_id: Optional[uuid.UUID] = None
    is_spare: bool = False


class BusUpdate(BaseModel):
    plate_number: Optional[str] = None
    gps_device_id: Optional[str] = Field(default=None, max_length=64)
    bus_type: Optional[BusType] = None
    capacity: Optional[int] = Field(default=None, ge=1)
    owner: Optional[BusOwner] = None
    default_driver_id: Optional[uuid.UUID] = None
    is_spare: Optional[bool] = None
    is_active: Optional[bool] = None


class AssignmentIn(BaseModel):
    line_id: uuid.UUID
    bus_id: uuid.UUID
    driver_id: Optional[uuid.UUID] = None
    supervisor_user_id: Optional[uuid.UUID] = None
    starts_on: Optional[date] = None


class ReturnTimeIn(BaseModel):
    line_ids: list[uuid.UUID] = []
    return_departure_time: str = Field(pattern=r"^\d{2}:\d{2}$")


# ---- Crew inputs ----
class DelayIn(BaseModel):
    minutes: int
    reason: DelayReason
    note: Optional[str] = Field(default=None, max_length=200)


class ScanIn(BaseModel):
    action: str = Field(pattern="^(board|checkout)$")
    method: ScanMethod
    qr_token: Optional[str] = None
    identifier: Optional[str] = None
    reason: Optional[CheckoutReason] = None
    note: Optional[str] = Field(default=None, max_length=200)


class ReplacementIn(BaseModel):
    bus_id: Optional[uuid.UUID] = None
    driver_id: Optional[uuid.UUID] = None
    reason: ReplacementReason
    note: Optional[str] = None
    sos_id: Optional[uuid.UUID] = None


# ---- Student inputs ----
class AbsenceIn(BaseModel):
    service_date: date
    reason: AbsenceReason
    note: Optional[str] = Field(default=None, max_length=300)


# ---- Bus company portal ----
class BusCompanyReplyIn(BaseModel):
    decision: str = Field(pattern="^(confirm|decline)$")
    bus_ids: list[uuid.UUID] = []
    note: Optional[str] = Field(default=None, max_length=1000)


# ---- GPS ingest ----
class GPSIngestIn(BaseModel):
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    heading: Optional[float] = Field(default=None, ge=0.0, le=360.0)
    speed_kmh: Optional[float] = Field(default=None, ge=0.0)
    recorded_at: Optional[datetime] = None
