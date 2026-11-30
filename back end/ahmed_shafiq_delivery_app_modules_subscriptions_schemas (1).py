import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.modules.subscriptions.models import BookingWindowAction


class SubscribeIn(BaseModel):
    line_id: uuid.UUID
    stop_id: uuid.UUID


class BookingWindowUpdateIn(BaseModel):
    action: BookingWindowAction
    opens_at: Optional[datetime] = None
    closes_at: Optional[datetime] = None
    note: Optional[str] = Field(default=None, max_length=500)
