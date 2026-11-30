import uuid
from datetime import date
from typing import Optional

from pydantic import BaseModel, Field

from app.modules.payments.models import PaymentMethod
from app.modules.subscriptions.common import FileUploadIn


class ReceiptIn(BaseModel):
    subscription_id: uuid.UUID
    method: PaymentMethod
    reference_number: str = Field(min_length=1, max_length=100)
    amount_piasters: int = Field(gt=0)
    paid_on: date
    payer_name: str = Field(min_length=1, max_length=255)
    receipt: FileUploadIn


class PaymentDecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    reason: Optional[str] = None


class OfficePaymentIn(BaseModel):
    subscription_id: uuid.UUID
    reference_number: str = Field(min_length=1, max_length=100)
    amount_piasters: int = Field(gt=0)
    paid_on: date
    payer_name: str = Field(min_length=1, max_length=255)
