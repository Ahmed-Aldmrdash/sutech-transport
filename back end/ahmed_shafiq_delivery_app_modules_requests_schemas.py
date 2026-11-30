import uuid
from datetime import date
from typing import Optional

from pydantic import BaseModel, Field

from app.modules.requests.models import ComplaintCategory, LineChangeDuration, RefundReason
from app.modules.subscriptions.common import FileUploadIn


class LineChangeIn(BaseModel):
    line_id: uuid.UUID
    stop_id: uuid.UUID
    duration: LineChangeDuration
    starts_on: date
    ends_on: Optional[date] = None
    reason: str = Field(min_length=3, max_length=1000)
    student_phone: str
    guardian_name: str
    guardian_phone: str
    guardian_consent: Optional[bool] = True


class RefundIn(BaseModel):
    reason: RefundReason
    description: str = Field(min_length=3, max_length=2000)
    guardian_name: str
    guardian_phone: str
    documents: list[FileUploadIn] = []


class ComplaintIn(BaseModel):
    category: ComplaintCategory
    line_id: Optional[uuid.UUID] = None
    description: str = Field(min_length=3, max_length=2000)
    happened_on: date
    attachments: list[FileUploadIn] = []


class ModelPermitIn(BaseModel):
    model_title: str = Field(min_length=2, max_length=255)
    model_dimensions: str = Field(min_length=2, max_length=120)
    permit_date: date
    description: Optional[str] = Field(default=None, max_length=1000)
    attachments: list[FileUploadIn] = []


class GuardianDecisionIn(BaseModel):
    note: Optional[str] = Field(default=None, max_length=500)


class RequestActionIn(BaseModel):
    action: str = Field(pattern="^(open|approve|reject|resolve)$")
    note: Optional[str] = Field(default=None, max_length=1000)
    refund_piasters: Optional[int] = Field(default=None, ge=0)
