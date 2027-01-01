from __future__ import annotations

from datetime import date, datetime, time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

WatchStatus = Literal[
    "no_service", "no_subscription", "waiting", "on_bus", "arrived", "checked_out", "not_going", "absent"
]


class WatchAddRequest(BaseModel):
    identifier: str = Field(min_length=1, max_length=64)


class WatchLine(BaseModel):
    line_id: UUID
    code: str
    name: str


class WatchedStudent(BaseModel):
    student_id: UUID
    identifier: str
    name: str
    line: WatchLine | None = None
    stop_name: str | None = None
    pickup_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class WatchItem(BaseModel):
    student: WatchedStudent
    status: WatchStatus
    boarded_at: datetime | None = None
    checked_out_at: datetime | None = None
    checkout_reason: str | None = None
    added_at: datetime


class WatchlistResponse(BaseModel):
    items: list[WatchItem]
    date: date
    max: int = Field(default=20, ge=0, le=20)
