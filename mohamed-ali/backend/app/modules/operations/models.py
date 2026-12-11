"""Database models for operations (lines, stops, buses, drivers, trips, attendance, absences, GPS)."""

import enum
import uuid
from datetime import date, datetime, time, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

CAIRO = ZoneInfo("Africa/Cairo")
UTC = timezone.utc

DEFAULT_ARRIVAL = (time(8, 30), time(8, 30))


def utcnow() -> datetime:
    return datetime.now(UTC)


def cairo_today() -> date:
    return datetime.now(CAIRO).date()


def pg_enum(py_enum: type[enum.Enum], name: str) -> Enum:
    """Store enum values (snake_case strings) in PostgreSQL."""
    return Enum(py_enum, name=name, values_callable=lambda e: [m.value for m in e])


class BusOwner(str, enum.Enum):
    university = "university"
    abu_el_hol = "abu_el_hol"


class BusType(str, enum.Enum):
    minibus = "minibus"
    coaster = "coaster"
    midibus = "midibus"
    large_bus = "large_bus"


class TripDirection(str, enum.Enum):
    outbound = "outbound"
    return_trip = "return"


class TripStatus(str, enum.Enum):
    not_started = "not_started"
    in_progress = "in_progress"
    ended = "ended"


class RiderState(str, enum.Enum):
    waiting = "waiting"
    boarded = "boarded"
    checked_out = "checked_out"
    not_going = "not_going"
    absent = "absent"


class CheckoutReason(str, enum.Enum):
    unwell = "unwell"
    guardian_pickup = "guardian_pickup"
    personal = "personal"
    other = "other"


class ScanMethod(str, enum.Enum):
    qr = "qr"
    manual = "manual"


class AbsenceReason(str, enum.Enum):
    sick = "sick"
    no_lectures = "no_lectures"
    personal = "personal"
    other = "other"


class AbsenceStatus(str, enum.Enum):
    active = "active"
    cancelled = "cancelled"


class DelayReason(str, enum.Enum):
    traffic = "traffic"
    breakdown = "breakdown"
    weather = "weather"
    closed_road = "closed_road"
    other = "other"


class ReplacementReason(str, enum.Enum):
    breakdown = "breakdown"
    accident = "accident"
    driver_unavailable = "driver_unavailable"
    other = "other"


class EventRequestStatus(str, enum.Enum):
    waiting_company = "waiting_company"
    confirmed = "confirmed"
    declined = "declined"
    cancelled = "cancelled"


class Line(Base):
    __tablename__ = "lines"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    ar_name: Mapped[str] = mapped_column(String(255), nullable=False)
    en_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    price_piasters: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1_500_000)
    bus_type: Mapped[Optional[BusType]] = mapped_column(pg_enum(BusType, "bus_type"), nullable=True)
    total_seats: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    arrival_campus_from: Mapped[time] = mapped_column(Time, nullable=False, default=DEFAULT_ARRIVAL[0])
    arrival_campus_to: Mapped[time] = mapped_column(Time, nullable=False, default=DEFAULT_ARRIVAL[1])
    return_departure_time: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    stops: Mapped[list["Stop"]] = relationship(
        back_populates="line",
        order_by="Stop.stop_order",
        cascade="all, delete-orphan",
    )


class Stop(Base):
    __tablename__ = "stops"
    __table_args__ = (UniqueConstraint("line_id", "stop_order", name="uq_stops_line_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("lines.id"), nullable=False, index=True)
    ar_name: Mapped[str] = mapped_column(String(255), nullable=False)
    en_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    stop_order: Mapped[int] = mapped_column(Integer, nullable=False)
    pickup_time: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    lat: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    lng: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    line: Mapped["Line"] = relationship(back_populates="stops")


class Driver(Base):
    __tablename__ = "drivers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, unique=True, index=True)
    company_account_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("auth_accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    name_ar: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    name_en: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    phone_number: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    license_number: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    license_expires_on: Mapped[date] = mapped_column(Date, nullable=False, default=cairo_today)
    updated_by_company_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class Bus(Base):
    __tablename__ = "buses"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plate_number: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    bus_code: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    gps_device_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, unique=True, index=True)
    bus_type: Mapped[BusType] = mapped_column(pg_enum(BusType, "bus_type"), nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    owner: Mapped[BusOwner] = mapped_column(pg_enum(BusOwner, "bus_owner"), nullable=False, index=True)
    default_driver_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drivers.id"), nullable=True, index=True
    )
    is_spare: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    default_driver: Mapped[Optional["Driver"]] = relationship()


class LineAssignment(Base):
    """Which bus / driver / supervisor normally serves a line."""

    __tablename__ = "line_assignments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("lines.id"), nullable=False, index=True)
    bus_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("buses.id"), nullable=False, index=True)
    driver_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drivers.id"), nullable=True, index=True
    )
    supervisor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False, default=cairo_today)
    ends_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Trip(Base):
    __tablename__ = "trips"
    __table_args__ = (
        UniqueConstraint("line_id", "bus_id", "direction", "service_date", name="uq_trips_line_bus_dir_date"),
        Index("ix_trips_service_date_status", "service_date", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("lines.id"), nullable=False, index=True)
    bus_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("buses.id"), nullable=False, index=True)
    driver_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drivers.id"), nullable=True, index=True
    )
    supervisor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    direction: Mapped[TripDirection] = mapped_column(pg_enum(TripDirection, "trip_direction"), nullable=False)
    service_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    status: Mapped[TripStatus] = mapped_column(
        pg_enum(TripStatus, "trip_status"),
        nullable=False,
        default=TripStatus.not_started,
        index=True,
    )
    departure_time: Mapped[time] = mapped_column(Time, nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    started_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    ended_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    line: Mapped["Line"] = relationship()
    bus: Mapped["Bus"] = relationship()
    driver: Mapped[Optional["Driver"]] = relationship()


class TripRider(Base):
    """One row per subscribed student per trip = roster + attendance record."""

    __tablename__ = "trip_riders"
    __table_args__ = (UniqueConstraint("trip_id", "student_id", name="uq_trip_riders_trip_student"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trip_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trips.id"), nullable=False, index=True)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    stop_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("stops.id"), nullable=True)
    state: Mapped[RiderState] = mapped_column(
        pg_enum(RiderState, "rider_state"),
        nullable=False,
        default=RiderState.waiting,
        index=True,
    )
    boarded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    arrived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_out_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    checkout_reason: Mapped[Optional[CheckoutReason]] = mapped_column(
        pg_enum(CheckoutReason, "checkout_reason"), nullable=True
    )
    checkout_note: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    scan_method: Mapped[Optional[ScanMethod]] = mapped_column(pg_enum(ScanMethod, "scan_method"), nullable=True)
    scanned_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    going_not_reason: Mapped[Optional[AbsenceReason]] = mapped_column(
        pg_enum(AbsenceReason, "absence_reason"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class TripDelay(Base):
    __tablename__ = "trip_delays"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trip_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trips.id"), nullable=False, index=True)
    minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[DelayReason] = mapped_column(pg_enum(DelayReason, "delay_reason"), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    reported_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)


class TripReplacement(Base):
    """Bus/driver swap on one day's trip. Riders and attendance remain on the same trip_id."""

    __tablename__ = "trip_replacements"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trip_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trips.id"), nullable=False, index=True)
    old_bus_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("buses.id"), nullable=False)
    new_bus_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("buses.id"), nullable=False)
    old_driver_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drivers.id"), nullable=True, index=True
    )
    new_driver_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drivers.id"), nullable=True
    )
    reason: Mapped[ReplacementReason] = mapped_column(
        pg_enum(ReplacementReason, "replacement_reason"), nullable=False
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sos_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Absence(Base):
    """Student reports absence for a full service day (both outbound and return trips)."""

    __tablename__ = "absences"
    __table_args__ = (
        Index(
            "uq_absences_active_student_day",
            "student_id",
            "service_date",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    service_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    reason: Mapped[AbsenceReason] = mapped_column(pg_enum(AbsenceReason, "absence_reason"), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[AbsenceStatus] = mapped_column(
        pg_enum(AbsenceStatus, "absence_status"),
        nullable=False,
        default=AbsenceStatus.active,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class BusLivePosition(Base):
    """Latest known GPS fix per bus."""

    __tablename__ = "bus_live_positions"

    bus_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("buses.id"), primary_key=True)
    trip_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("trips.id"), nullable=True, index=True
    )
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    heading: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    speed_kmh: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)


class OpsIdempotencyKey(Base):
    """Replays the stored response when the same Idempotency-Key is sent twice."""

    __tablename__ = "ops_idempotency_keys"
    __table_args__ = (UniqueConstraint("user_id", "key", "endpoint", name="uq_ops_idem_user_key_endpoint"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(120), nullable=False)
    response_body: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class BusEventRequest(Base):
    """Bus company event requests (Abu El Hol portal)."""

    __tablename__ = "bus_event_requests"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    event_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    departs_at: Mapped[time] = mapped_column(Time, nullable=False)
    returns_at: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    pickup: Mapped[str] = mapped_column(String(255), nullable=False)
    destination: Mapped[str] = mapped_column(String(255), nullable=False)
    students_count: Mapped[int] = mapped_column(Integer, nullable=False)
    bus_type: Mapped[BusType] = mapped_column(pg_enum(BusType, "bus_type"), nullable=False)
    buses_requested: Mapped[int] = mapped_column(Integer, nullable=False)
    seats_requested: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[EventRequestStatus] = mapped_column(
        pg_enum(EventRequestStatus, "event_request_status"),
        nullable=False,
        default=EventRequestStatus.waiting_company,
        index=True,
    )
    requested_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    company_reply_bus_ids: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    company_reply_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    company_reply_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    company_reply_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    cancelled_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
