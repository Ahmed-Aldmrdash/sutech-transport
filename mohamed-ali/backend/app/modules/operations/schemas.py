"""Pydantic schemas for operations and tracking."""

import uuid
from datetime import date, datetime, time
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    # Before this day the student sees the line and stop only, and "bus details soon".
    bus_details_from: Optional[date] = None
    bus_pending: bool = False
    stops: list[StopOut]


# ---- Admin inputs ----
class StopIn(BaseModel):
    ar_name: str = Field(min_length=1, max_length=255)
    en_name: Optional[str] = Field(default=None, max_length=255)
    order: int = Field(default=1, ge=1)
    pickup_time: Optional[str] = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    lat: Optional[float] = None
    lng: Optional[float] = None
    note: Optional[str] = None


class LineCreateStopIn(BaseModel):
    ar_name: str = Field(alias="name_ar", min_length=1, max_length=255)
    en_name: str = Field(alias="name_en", min_length=1, max_length=255)
    pickup_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class LineCreateDriverIn(BaseModel):
    name_ar: str = Field(min_length=1, max_length=60)
    name_en: str = Field(min_length=1, max_length=60)
    phone: str = Field(pattern=r"^01[0125]\d{8}$")


HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class LineCreate(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    ar_name: str = Field(alias="name_ar", min_length=1, max_length=255)
    en_name: str = Field(alias="name_en", min_length=1, max_length=255)
    # Seats the office opens for booking on the whole line (buses are chosen later from bookings).
    total_seats: Optional[int] = Field(default=None, ge=1, le=5000)
    morning_departure_time: Optional[str] = Field(default=None, pattern=HHMM)
    return_departure_time: Optional[str] = Field(default=None, pattern=HHMM)
    # Older form: one bus with its driver at once.
    bus_type: Optional[BusType] = None
    plate: Optional[str] = Field(default=None, min_length=1, max_length=20)
    driver: Optional[LineCreateDriverIn] = None
    stops: list[LineCreateStopIn] = Field(min_length=2)

    @model_validator(mode="after")
    def validate_stop_schedule(self):
        times = [time.fromisoformat(stop.pickup_time) for stop in self.stops]
        if any(value >= time(8, 30) for value in times):
            raise ValueError("stop pickup times must be before campus arrival at 08:30")
        if any(current <= previous for previous, current in zip(times, times[1:])):
            raise ValueError("stop pickup times must increase in stop order")
        if self.total_seats is None and not (self.bus_type and self.plate and self.driver):
            raise ValueError("give the line's seats")
        if self.return_departure_time and not ("12:00" <= self.return_departure_time <= "20:00"):
            raise ValueError("return time must be between 12:00 and 20:00")
        return self


class StopTimeIn(BaseModel):
    stop_id: uuid.UUID
    pickup_time: str = Field(pattern=HHMM)


class LineUpdate(BaseModel):
    ar_name: Optional[str] = None
    en_name: Optional[str] = None
    price_piasters: Optional[int] = Field(default=None, ge=0)
    bus_type: Optional[BusType] = None
    total_seats: Optional[int] = Field(default=None, ge=0, le=5000)
    morning_departure_time: Optional[str] = Field(default=None, pattern=HHMM)
    return_departure_time: Optional[str] = Field(default=None, pattern=HHMM)
    stop_times: Optional[list[StopTimeIn]] = None
    is_active: Optional[bool] = None
    stops: Optional[list[StopIn]] = None


# ---- Bookings decide buses ----
class TermSettingsIn(BaseModel):
    fee_piasters: Optional[int] = Field(default=None, ge=0, le=100_000_000)
    bus_details_from: Optional[date] = None


class StopLocationIn(BaseModel):
    # Egypt's bounding box: a point outside it is a typo (swapped lat/lng, a missing digit).
    lat: float = Field(ge=22.0, le=31.8)
    lng: float = Field(ge=24.7, le=36.9)


class TermStartIn(BaseModel):
    season: Literal["fall", "spring", "summer"]
    year: int = Field(ge=2024, le=2100)
    starts_on: date
    ends_on: date
    fee_piasters: Optional[int] = Field(default=None, ge=0, le=100_000_000)
    bus_details_from: Optional[date] = None


class LineBusIn(BaseModel):
    bus_id: uuid.UUID
    driver_id: Optional[uuid.UUID] = None
    supervisor_ids: list[uuid.UUID] = Field(default_factory=list, max_length=4)
    stop_ids: Optional[list[uuid.UUID]] = None


class AssignmentUpdateIn(BaseModel):
    line_id: Optional[uuid.UUID] = None
    bus_id: Optional[uuid.UUID] = None
    driver_id: Optional[uuid.UUID] = None
    supervisor_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=4)
    stop_ids: Optional[list[uuid.UUID]] = None


class StudentBusIn(BaseModel):
    assignment_id: Optional[uuid.UUID] = None


class BusCountIn(BaseModel):
    bus_type: BusType
    count: int = Field(ge=0, le=500)


class BusPlanIn(BaseModel):
    items: Optional[list[BusCountIn]] = None


class SupervisorIn(BaseModel):
    name_ar: str = Field(min_length=2, max_length=60)
    name_en: Optional[str] = Field(default=None, max_length=60)
    phone: str = Field(pattern=r"^01[0125]\d{8}$")


class FleetRequestIn(BaseModel):
    items: list[BusCountIn] = Field(min_length=1)
    needed_by: Optional[date] = None
    note: Optional[str] = Field(default=None, max_length=500)


class FleetReplyIn(BaseModel):
    action: str = Field(pattern="^(accept|counter|cancel)$")
    items: Optional[list[BusCountIn]] = None
    note: Optional[str] = Field(default=None, max_length=500)


class FileIn(BaseModel):
    file_name: str = Field(max_length=255)
    content_type: str
    data_base64: str


class FleetUnitIn(BaseModel):
    bus_type: BusType
    plate: str = Field(min_length=2, max_length=20)
    inspection_expires_on: date
    bus_license_photo: FileIn
    bus_photo: FileIn
    driver_name_ar: str = Field(min_length=2, max_length=60)
    driver_name_en: Optional[str] = Field(default=None, max_length=60)
    driver_phone: str = Field(pattern=r"^01[0125]\d{8}$")
    driver_national_id: str = Field(pattern=r"^\d{14}$")
    driver_license_number: Optional[str] = Field(default=None, max_length=50)
    driver_license_expires_on: date
    driver_photo: FileIn
    driver_license_photo: FileIn
    replaces_unit_id: Optional[uuid.UUID] = None


class FleetUnitReviewIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    reason: Optional[str] = Field(default=None, max_length=300)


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
    line_ids: list[uuid.UUID] = Field(...)
    return_departure_time: str = Field(pattern=r"^\d{2}:\d{2}$")


# ---- Crew inputs ----
class DelayIn(BaseModel):
    minutes: int
    reason: DelayReason
    note: Optional[str] = Field(..., max_length=200)


class ScanIn(BaseModel):
    action: str = Field(pattern="^(board|checkout)$")
    method: ScanMethod
    qr_token: Optional[str] = Field(..., min_length=1)
    identifier: Optional[str] = Field(..., min_length=1, max_length=20)
    reason: Optional[CheckoutReason] = Field(...)
    note: Optional[str] = Field(..., max_length=200)


class ReplacementIn(BaseModel):
    bus_id: Optional[uuid.UUID] = Field(...)
    driver_id: Optional[uuid.UUID] = Field(...)
    reason: ReplacementReason
    note: Optional[str] = Field(..., max_length=500)
    sos_id: Optional[uuid.UUID] = Field(...)


# ---- Student inputs ----
class AbsenceIn(BaseModel):
    service_date: date
    reason: AbsenceReason
    note: Optional[str] = Field(..., max_length=300)


# ---- Bus company portal ----
class BusCompanyReplyIn(BaseModel):
    decision: str = Field(pattern="^(confirm|decline)$")
    bus_ids: list[uuid.UUID]
    note: Optional[str] = Field(..., max_length=1000)


# ---- GPS ingest ----
class GPSIngestIn(BaseModel):
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    heading: Optional[float] = Field(default=None, ge=0.0, le=360.0)
    speed_kmh: Optional[float] = Field(default=None, ge=0.0)
    recorded_at: Optional[datetime] = None
