import uuid
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.payments.models import Payment, PaymentMethod, PaymentSetting, PaymentStatus
from app.modules.payments.schemas import OfficePaymentIn, PaymentDecisionIn, ReceiptIn
from app.modules.subscriptions.common import (
    ALLOWED_RECEIPT_TYPES,
    DEFAULT_PAYMENT_INSTRUCTIONS,
    HOLD_DURATION,
    CurrentUser,
    decode_file,
    emit_event,
    err,
    file_url,
    line_info,
    pick_lang,
    record_audit,
    stop_by_id,
    store_file,
    student_ids_matching,
    user_basic,
    user_by_identifier,
    utcnow,
)
from app.modules.subscriptions.models import Subscription, SubscriptionStatus
from app.modules.subscriptions.service import expire_stale_holds, payment_summary_out, subscription_out


async def payment_instructions(session: AsyncSession, student_id: uuid.UUID) -> dict:
    row = await session.get(PaymentSetting, "instructions")
    data = {**DEFAULT_PAYMENT_INSTRUCTIONS, **(row.value if row else {})}
    sub = await session.scalar(
        select(Subscription)
        .where(
            Subscription.student_id == student_id,
            Subscription.status.in_(("reserved", "review_payment")),
        )
        .limit(1)
    )
    data["amount_piasters"] = sub.price_piasters if sub else None
    return data


async def my_payments(session: AsyncSession, student_id: uuid.UUID) -> list[dict]:
    rows = (
        await session.scalars(
            select(Payment).where(Payment.student_id == student_id).order_by(Payment.created_at.desc())
        )
    ).all()
    return [payment_summary_out(p) for p in rows]


async def submit_receipt(session: AsyncSession, student_id: uuid.UUID, body: ReceiptIn) -> dict:
    if body.method == PaymentMethod.card_at_office:
        raise err(422, "VALIDATION_ERROR", "Office card payments are recorded by Finance")
    await expire_stale_holds(session)
    sub = await session.scalar(
        select(Subscription).where(Subscription.id == body.subscription_id).with_for_update()
    )
    if not sub or sub.student_id != student_id:
        raise err(404, "NOT_FOUND")
    if sub.status == SubscriptionStatus.expired:
        raise err(409, "HOLD_EXPIRED")
    if sub.status != SubscriptionStatus.reserved:
        raise err(409, "NOT_AWAITING_PAYMENT")
    if body.amount_piasters < sub.price_piasters:
        raise err(422, "AMOUNT_MISMATCH")

    dup = await session.scalar(
        select(Payment.id).where(
            Payment.reference_number == body.reference_number,
            Payment.status != PaymentStatus.rejected,
        )
    )
    if dup:
        raise err(409, "RECEIPT_ALREADY_USED")

    data = decode_file(body.receipt, ALLOWED_RECEIPT_TYPES)
    p = Payment(
        subscription_id=sub.id,
        student_id=student_id,
        method=body.method,
        reference_number=body.reference_number,
        amount_piasters=body.amount_piasters,
        paid_on=body.paid_on,
        payer_name=body.payer_name,
        file_name=body.receipt.file_name,
        file_content_type=body.receipt.content_type,
        file_size_bytes=len(data),
        file_storage_key=store_file(data),
    )
    session.add(p)
    sub.status = SubscriptionStatus.review_payment
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise err(409, "RECEIPT_ALREADY_USED")
    await session.refresh(p)
    return payment_summary_out(p)


async def admin_payment_out(
    session: AsyncSession, p: Payment, lang: str = "ar", detail: bool = False
) -> dict:
    sub = p.subscription or await session.get(Subscription, p.subscription_id)
    stu = await user_basic(session, p.student_id)
    reviewer_name = (await user_basic(session, p.reviewed_by))["name"] if p.reviewed_by else None
    out = {
        **payment_summary_out(p),
        "student": {"student_id": str(p.student_id), **stu},
        "reviewed_by_name": reviewer_name,
        "file_content_type": p.file_content_type,
        "file_url": file_url(p.file_storage_key),
    }
    if detail and sub:
        line = await line_info(session, sub.line_id)
        stop = await stop_by_id(session, sub.stop_id)
        other_rows = (
            await session.scalars(
                select(Payment).where(Payment.subscription_id == sub.id, Payment.id != p.id)
            )
        ).all()
        out.update(
            {
                "line": pick_lang(lang, line.ar_name, line.en_name) if line else None,
                "stop_name": pick_lang(lang, stop.ar_name, stop.en_name) if stop else None,
                "price_piasters": sub.price_piasters,
                "subscription_status": sub.status.value,
                "other_payments": [payment_summary_out(o) for o in other_rows],
            }
        )
    return out


async def admin_list_payments(
    session: AsyncSession,
    status: Optional[str],
    q: Optional[str],
    page: int,
    page_size: int,
) -> dict:
    base = select(Payment)
    if status:
        try:
            base = base.where(Payment.status == PaymentStatus(status))
        except ValueError:
            raise err(422, "VALIDATION_ERROR", "Unknown payment status")
    if q:
        ids = await student_ids_matching(session, q)
        base = base.where(
            or_(
                Payment.student_id.in_(ids) if ids else False,
                Payment.reference_number.ilike(f"%{q}%"),
            )
        )
    total = (await session.scalar(select(func.count()).select_from(base.subquery()))) or 0
    pending_first = Payment.status != PaymentStatus.pending_review
    order_col = (
        func.coalesce(Payment.reviewed_at, Payment.created_at).asc()
        if not status or status == "pending_review"
        else Payment.reviewed_at.desc()
    )
    rows = (
        await session.scalars(
            base.options(selectinload(Payment.subscription))
            .order_by(pending_first, order_col)
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).all()

    count_rows = (
        await session.execute(select(Payment.status, func.count()).group_by(Payment.status))
    ).all()
    counts = dict(count_rows)
    return {
        "items": [await admin_payment_out(session, p) for p in rows],
        "total": total,
        "counts": {s.value: counts.get(s, 0) for s in PaymentStatus},
    }


async def admin_get_payment(session: AsyncSession, payment_id: uuid.UUID, lang: str) -> dict:
    p = await session.scalar(
        select(Payment).options(selectinload(Payment.subscription)).where(Payment.id == payment_id)
    )
    if not p:
        raise err(404, "NOT_FOUND")
    return await admin_payment_out(session, p, lang, detail=True)


async def admin_decide_payment(
    session: AsyncSession, user: CurrentUser, payment_id: uuid.UUID, body: PaymentDecisionIn
) -> dict:
    p = await session.scalar(
        select(Payment)
        .options(selectinload(Payment.subscription))
        .where(Payment.id == payment_id)
        .with_for_update()
    )
    if not p:
        raise err(404, "NOT_FOUND")
    if p.status != PaymentStatus.pending_review:
        raise err(409, "PAYMENT_ALREADY_REVIEWED")

    sub = await session.scalar(
        select(Subscription).where(Subscription.id == p.subscription_id).with_for_update()
    )
    now = utcnow()
    p.reviewed_by = user.id
    p.reviewed_at = now

    if body.decision == "approve":
        p.status = PaymentStatus.approved
        sub.status = SubscriptionStatus.active
        sub.activated_at = now
        sub.hold_expires_at = None
        action, event = "payment_approved", "payment_approved"
    else:
        if not body.reason or len(body.reason.strip()) < 3:
            raise err(422, "REASON_REQUIRED")
        p.status = PaymentStatus.rejected
        p.rejection_reason = body.reason.strip()
        sub.status = SubscriptionStatus.reserved
        sub.hold_expires_at = now + HOLD_DURATION
        action, event = "payment_rejected", "payment_rejected"

    await record_audit(session, user.id, action, "payments", str(p.id), p.reference_number)
    await session.commit()
    await emit_event(session, "notification.new", {"user_id": str(p.student_id), "kind": event})
    return await admin_get_payment(session, p.id, "ar")


async def admin_awaiting_booking(session: AsyncSession, identifier: str, lang: str) -> dict:
    await expire_stale_holds(session)
    sid = await user_by_identifier(session, identifier)
    if not sid:
        raise err(404, "STUDENT_NOT_FOUND")
    sub = await session.scalar(
        select(Subscription)
        .options(selectinload(Subscription.term), selectinload(Subscription.payments))
        .where(
            Subscription.student_id == sid,
            Subscription.status == SubscriptionStatus.reserved,
        )
        .limit(1)
    )
    if not sub:
        raise err(409, "NOT_AWAITING_PAYMENT")
    out = await subscription_out(session, sub, lang)
    out["student"] = {"student_id": str(sid), **(await user_basic(session, sid))}
    return out


async def admin_office_payment(
    session: AsyncSession, user: CurrentUser, body: OfficePaymentIn
) -> dict:
    await expire_stale_holds(session)
    sub = await session.scalar(
        select(Subscription).where(Subscription.id == body.subscription_id).with_for_update()
    )
    if not sub:
        raise err(404, "NOT_FOUND")
    if sub.status == SubscriptionStatus.expired:
        raise err(409, "HOLD_EXPIRED")
    if sub.status != SubscriptionStatus.reserved:
        raise err(409, "NOT_AWAITING_PAYMENT")
    if body.amount_piasters < sub.price_piasters:
        raise err(422, "AMOUNT_MISMATCH")

    dup = await session.scalar(
        select(Payment.id).where(
            Payment.reference_number == body.reference_number,
            Payment.status != PaymentStatus.rejected,
        )
    )
    if dup:
        raise err(409, "RECEIPT_ALREADY_USED")

    now = utcnow()
    p = Payment(
        subscription_id=sub.id,
        student_id=sub.student_id,
        method=PaymentMethod.card_at_office,
        reference_number=body.reference_number,
        amount_piasters=body.amount_piasters,
        paid_on=body.paid_on,
        payer_name=body.payer_name,
        status=PaymentStatus.approved,
        reviewed_by=user.id,
        reviewed_at=now,
    )
    session.add(p)
    sub.status = SubscriptionStatus.active
    sub.activated_at = now
    sub.hold_expires_at = None

    await record_audit(session, user.id, "office_payment", "payments", str(sub.id), body.reference_number)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise err(409, "RECEIPT_ALREADY_USED")

    await emit_event(
        session, "notification.new", {"user_id": str(sub.student_id), "kind": "payment_approved"}
    )
    return await admin_get_payment(session, p.id, "ar")
