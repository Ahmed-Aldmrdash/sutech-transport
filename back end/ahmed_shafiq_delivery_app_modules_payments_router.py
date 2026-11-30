import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.payments.schemas import OfficePaymentIn, PaymentDecisionIn, ReceiptIn
from app.modules.payments.service import (
    admin_awaiting_booking,
    admin_decide_payment,
    admin_get_payment,
    admin_list_payments,
    admin_office_payment,
    my_payments,
    payment_instructions,
    submit_receipt,
)
from app.modules.subscriptions.common import CurrentUser, get_lang, idempotency_key, require_roles, run_idempotent

router = APIRouter(tags=["payments"])
Db = Depends(get_db_session)
student_only = require_roles("student")
finance_office = require_roles("finance", "super_admin")


@router.get("/payments/instructions")
async def get_payment_instructions(
    session: AsyncSession = Db, user: CurrentUser = Depends(student_only)
):
    return await payment_instructions(session, user.id)


@router.get("/payments/me")
async def get_my_payments(
    session: AsyncSession = Db, user: CurrentUser = Depends(student_only)
):
    return await my_payments(session, user.id)


@router.post("/payments/receipt", status_code=201)
async def post_receipt(
    body: ReceiptIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session, user.id, key, "POST /payments/receipt", lambda: submit_receipt(session, user.id, body)
    )


@router.get("/admin/payments")
async def get_admin_payments(
    status: Optional[str] = None,
    q: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Db,
    user: CurrentUser = Depends(finance_office),
):
    return await admin_list_payments(session, status, q, page, page_size)


@router.get("/admin/payments/{payment_id}")
async def get_admin_payment(
    payment_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(finance_office),
):
    return await admin_get_payment(session, payment_id, lang)


@router.patch("/admin/payments/{payment_id}")
async def patch_admin_payment(
    payment_id: uuid.UUID,
    body: PaymentDecisionIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(finance_office),
):
    return await admin_decide_payment(session, user, payment_id, body)


@router.get("/admin/bookings/awaiting-payment")
async def get_awaiting_booking(
    identifier: str,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(finance_office),
):
    return await admin_awaiting_booking(session, identifier, lang)


@router.post("/admin/payments/office", status_code=201)
async def post_office_payment(
    body: OfficePaymentIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(finance_office),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /admin/payments/office",
        lambda: admin_office_payment(session, user, body),
    )
