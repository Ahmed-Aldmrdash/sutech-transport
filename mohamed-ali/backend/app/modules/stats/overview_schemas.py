"""Response shapes for GET /admin/sg/overview and GET /admin/overview.

Source: frontend/openapi.json at 367edcd (operationIds sg.overview, ops.overview). Every object is
additionalProperties:false there, so extra="forbid" here. Counts are integers >= 0; delay_minutes is null or > 0.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


Count = Field(ge=0)


class LineRef(_Strict):
    line_id: str
    code: str
    name: str


class BusInfo(_Strict):
    plate: str
    bus_type: Literal["minibus", "coaster", "midibus", "large_bus"]
    driver_name: str


class OverviewTotals(_Strict):
    lines: int = Count
    lines_running: int = Count
    lines_delayed: int = Count
    subscribers: int = Count
    rode: int = Count
    not_going: int = Count
    absent: int = Count


class OverviewLine(_Strict):
    line: LineRef
    bus: BusInfo
    replaced: bool
    status: Literal["no_service", "not_started", "in_progress", "ended"]
    subscribers: int = Count
    rode: int = Count
    not_going: int = Count
    absent: int = Count
    delay_minutes: int | None = Field(default=None, gt=0)


class OverviewEmergency(_Strict):
    sos_id: str
    type: Literal["medical", "breakdown", "accident"]
    status: Literal["open", "acknowledged", "closed"]
    line: LineRef
    raised_at: datetime


class OverviewEvent(_Strict):
    event_id: str
    reference: str
    kind: Literal["military_education", "open_day", "competition", "field_trip", "sports", "other"]
    title: str
    status: Literal["waiting_company", "confirmed", "declined", "cancelled"]
    departs_at: str
    destination: str
    students_count: int = Count
    buses: int = Count


class OfficeQueues(_Strict):
    emergencies_open: int = Count
    gps_offline: int = Count
    requests_new: int = Count
    complaints_new: int = Count
    events_waiting: int = Count


class SgOverviewResponse(_Strict):
    date: date
    is_today: bool
    is_service_day: bool
    previous_service_day: date | None
    generated_at: datetime
    totals: OverviewTotals
    lines: list[OverviewLine]
    emergencies: list[OverviewEmergency]
    events: list[OverviewEvent]
    violations_new: int = Count


class OpsOverviewResponse(SgOverviewResponse):
    queues: OfficeQueues
