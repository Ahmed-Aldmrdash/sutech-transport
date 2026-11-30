import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.payments.models import Payment, PaymentStatus
from app.modules.requests.models import (
    ComplaintCategory,
    GuardianDecision,
    LineChangeDuration,
    RefundReason,
    Request,
    RequestActor,
    RequestAttachment,
    RequestEvent,
    RequestKind,
    RequestStatus,
    request_reference_seq,
)
from app.modules.requests.schemas import (
    ComplaintIn,
    GuardianDecisionIn,
    LineChangeIn,
    ModelPermitIn,
    RefundIn,
    RequestActionIn,
)
from app.modules.subscriptions.common import (
    ALLOWED_PHOTO_TYPES,
    ALLOWED_RECEIPT_TYPES,
    CAIRO,
    GUARDIAN_CHANGE_WINDOW,
    MAX_ATTACHMENTS,
    OPEN_REQUEST_STATUSES,
    PAYOUT_DAYS,
    PROCESSING_DAYS,
    REFUND_SCHEDULE,
    CurrentUser,
    FileUploadIn,
    cairo_today,
    decode_file,
    emit_event,
    err,
    file_url,
    guardian_user_for,
    line_info,
    pick_lang,
    record_audit,
    stop_info,
    store_file,
    student_ids_matching,
    user_basic,
    utcnow,
)
from app.modules.subscriptions.models import Subscription, SubscriptionStatus
from app.modules.subscriptions.service import active_subscription, expire_stale_holds, seats_taken

REQUEST_TITLES = {
    "change_line": ("طلب تغيير خط السير", "Line change request"),
    "refund": ("طلب استرداد", "Refund request"),
    "complaint": ("شكوى", "Complaint"),
    "model_permit": ("تصريح مجسم", "Model permit request"),
}

OFFICE_KINDS = {
    "finance": lambda: or_(
        Request.kind == RequestKind.refund,
        (Request.kind == RequestKind.complaint) & (Request.category == ComplaintCategory.payment),
    ),
    "transport_admin": lambda: or_(
        Request.kind.in_((RequestKind.change_line, RequestKind.model_permit)),
        (Request.kind == RequestKind.complaint) & (Request.category != ComplaintCategory.payment),
    ),
}

STAGE_STATUSES = {
    "new": (RequestStatus.submitted,),
    "in_review": (RequestStatus.in_review,),
    "closed": (RequestStatus.approved, RequestStatus.rejected, RequestStatus.resolved),
}

SUGGESTED_REPLIES = {
    "ar": {
        "open": "جاري مراجعة طلبك.",
        "approve": "تمت الموافقة على طلبك.",
        "reject": "نعتذر، لا يمكن قبول الطلب.",
        "resolve": "تم حل الشكوى. شكراً لتواصلك.",
    },
    "en": {
        "open": "Your request is being reviewed.",
        "approve": "Your request has been approved.",
        "reject": "Sorry, we cannot accept this request.",
        "resolve": "Your complaint has been resolved.",
    },
}


def _title(kind: RequestKind, lang: str) -> str:
    ar, en = REQUEST_TITLES[kind.value]
    return en if lang == "en" else ar


def deduction_for(d: date) -> int:
    if d < REFUND_SCHEDULE[0]["from"]:
        return 0
    for row in REFUND_SCHEDULE:
        if row["to"] is None or d <= row["to"]:
            return row["deduction_percent"]
    return 100


async def paid_piasters(session: AsyncSession, sub: Subscription) -> int:
    val = await session.scalar(
        select(func.coalesce(func.sum(Payment.amount_piasters), 0)).where(
            Payment.subscription_id == sub.id, Payment.status == PaymentStatus.approved
        )
    )
    return val or 0


async def request_out(session: AsyncSession, r: Request, lang: str = "ar") -> dict:
    out = {
        "request_id": str(r.id),
        "reference": r.reference,
        "kind": r.kind.value,
        "status": r.status.value,
        "title": _title(r.kind, lang),
        "description": r.description,
        "language": r.language,
        "created_at": r.created_at,
        "updated_at": r.updated_at,
        "timeline": [
            {"status": e.status.value, "at": e.at, "by": e.by.value, "note": e.note}
            for e in r.events
        ],
        "attachments": [
            {
                "attachment_id": str(a.id),
                "file_name": a.file_name,
                "content_type": a.content_type,
                "size_bytes": a.size_bytes,
                "url": file_url(a.storage_key),
            }
            for a in r.attachments
        ],
    }
    if r.kind == RequestKind.change_line:
        line = await line_info(session, r.target_line_id) if r.target_line_id else None
        out.update(
            {
                "line_id": str(r.target_line_id),
                "stop_id": str(r.target_stop_id),
                "line": pick_lang(lang, line.ar_name, line.en_name) if line else None,
                "duration": r.duration.value if r.duration else None,
                "starts_on": r.starts_on,
                "ends_on": r.ends_on,
                "student_phone": r.student_phone,
                "guardian_name": r.guardian_name,
                "guardian_phone": r.guardian_phone,
                "guardian_consent": r.guardian_consent,
            }
        )
    elif r.kind == RequestKind.refund:
        out.update(
            {
                "reason": r.refund_reason.value if r.refund_reason else None,
                "deduction_percent": r.deduction_percent,
                "estimated_refund_piasters": r.estimated_refund_piasters,
                "approved_refund_piasters": r.approved_refund_piasters,
                "guardian_name": r.guardian_name,
                "guardian_phone": r.guardian_phone,
                "payout_days": PAYOUT_DAYS,
            }
        )
    elif r.kind == RequestKind.model_permit:
        out.update(
            {
                "model_title": r.model_title,
                "model_dimensions": r.model_dimensions,
                "permit_date": r.permit_date,
            }
        )
    else:
        out.update(
            {
                "category": r.category.value if r.category else None,
                "line_id": str(r.line_id) if r.line_id else None,
                "happened_on": r.happened_on,
            }
        )
    return out


def _add_event(
    r: Request,
    status: RequestStatus,
    by: RequestActor,
    user_id: Optional[uuid.UUID],
    note: Optional[str] = None,
) -> None:
    r.status = status
    r.events.append(RequestEvent(status=status, by=by, actor_user_id=user_id, note=note))


async def _next_reference(session: AsyncSession) -> str:
    n = await session.scalar(select(request_reference_seq.next_value()))
    return f"REQ-{datetime.now(CAIRO).year}-{int(n):04d}"


async def _assert_none_open(
    session: AsyncSession, student_id: uuid.UUID, kind: RequestKind
) -> None:
    existing = await session.scalar(
        select(Request.id).where(
            Request.student_id == student_id,
            Request.kind == kind,
            Request.status.in_(OPEN_REQUEST_STATUSES),
        )
    )
    if existing:
        raise err(409, "REQUEST_ALREADY_OPEN")


def _save_attachments(r: Request, files: list[FileUploadIn], allowed: set[str]) -> None:
    if len(files) > MAX_ATTACHMENTS:
        raise err(422, "VALIDATION_ERROR", f"At most {MAX_ATTACHMENTS} files allowed")
    for f in files:
        data = decode_file(f, allowed)
        r.attachments.append(
            RequestAttachment(
                file_name=f.file_name,
                content_type=f.content_type,
                size_bytes=len(data),
                storage_key=store_file(data),
            )
        )


async def _commit_new_request(session: AsyncSession, r: Request, lang: str) -> dict:
    session.add(r)
    await session.commit()
    r_loaded = await session.scalar(
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == r.id)
    )
    await emit_event(
        session,
        "notification.new",
        {"user_id": str(r.student_id), "kind": "request_update", "request_id": str(r.id)},
    )
    if r.status == RequestStatus.guardian_awaiting and r.guardian_user_id:
        await emit_event(
            session,
            "notification.new",
            {
                "user_id": str(r.guardian_user_id),
                "kind": "approval_needed",
                "target": "approvals",
                "request_id": str(r.id),
            },
        )
    return await request_out(session, r_loaded, lang)


async def refund_policy(session: AsyncSession, student_id: uuid.UUID) -> dict:
    today = cairo_today()
    sub = await active_subscription(session, student_id)
    paid = await paid_piasters(session, sub) if sub else None
    ded = deduction_for(today)
    return {
        "schedule": [
            {"from": s["from"], "to": s["to"], "deduction_percent": s["deduction_percent"]}
            for s in REFUND_SCHEDULE
        ],
        "today": today,
        "deduction_percent_today": ded,
        "paid_piasters": paid,
        "estimated_refund_piasters": (paid * (100 - ded)) // 100 if paid is not None else None,
        "payout_days": PAYOUT_DAYS,
        "processing_days": PROCESSING_DAYS,
    }


async def create_line_change(
    session: AsyncSession, user: CurrentUser, body: LineChangeIn, lang: str
) -> dict:
    sub = await active_subscription(session, user.id)
    if not sub:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    await _assert_none_open(session, user.id, RequestKind.change_line)
    if body.line_id == sub.line_id:
        raise err(422, "SAME_LINE")
    if not await line_info(session, body.line_id):
        raise err(404, "LINE_NOT_FOUND")
    if not await stop_info(session, body.stop_id, body.line_id):
        raise err(422, "STOP_NOT_ON_LINE")

    today = cairo_today()
    if (
        body.starts_on < today
        or body.starts_on > sub.term.ends_on
        or (
            body.duration == LineChangeDuration.temporary
            and (not body.ends_on or body.ends_on < body.starts_on or body.ends_on > sub.term.ends_on)
        )
    ):
        raise err(422, "INVALID_DATES")

    guardian_user = await guardian_user_for(session, user.id)
    first_status = RequestStatus.guardian_awaiting if guardian_user else RequestStatus.submitted
    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.change_line,
        student_id=user.id,
        subscription_id=sub.id,
        language=lang,
        description=body.reason,
        target_line_id=body.line_id,
        target_stop_id=body.stop_id,
        duration=body.duration,
        starts_on=body.starts_on,
        ends_on=body.ends_on if body.duration == LineChangeDuration.temporary else None,
        student_phone=body.student_phone,
        guardian_name=body.guardian_name,
        guardian_phone=body.guardian_phone,
        guardian_consent=body.guardian_consent if body.guardian_consent is not None else True,
        guardian_user_id=guardian_user,
        status=first_status,
    )
    _add_event(r, first_status, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def create_refund(
    session: AsyncSession, user: CurrentUser, body: RefundIn, lang: str
) -> dict:
    sub = await active_subscription(session, user.id)
    paid = await paid_piasters(session, sub) if sub else 0
    if not sub or paid <= 0:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    await _assert_none_open(session, user.id, RequestKind.refund)

    ded = deduction_for(cairo_today())
    estimated = None
    if body.reason == RefundReason.standard:
        if ded >= 100:
            raise err(422, "REFUND_WINDOW_CLOSED")
        estimated = (paid * (100 - ded)) // 100
    elif not body.documents:
        raise err(422, "DOCUMENTS_REQUIRED")

    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.refund,
        student_id=user.id,
        subscription_id=sub.id,
        language=lang,
        description=body.description,
        refund_reason=body.reason,
        deduction_percent=ded,
        estimated_refund_piasters=estimated,
        guardian_name=body.guardian_name,
        guardian_phone=body.guardian_phone,
        status=RequestStatus.submitted,
    )
    _save_attachments(r, body.documents, ALLOWED_RECEIPT_TYPES)
    _add_event(r, RequestStatus.submitted, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def create_complaint(
    session: AsyncSession, user: CurrentUser, body: ComplaintIn, lang: str
) -> dict:
    await expire_stale_holds(session)
    if body.category == ComplaintCategory.payment:
        sub = await session.scalar(
            select(Subscription)
            .where(Subscription.student_id == user.id)
            .order_by(Subscription.created_at.desc())
            .limit(1)
        )
        if not sub:
            raise err(409, "NO_SUBSCRIPTION")
    else:
        sub = await active_subscription(session, user.id)
        if not sub:
            raise err(409, "NO_ACTIVE_SUBSCRIPTION")

    if body.happened_on > cairo_today():
        raise err(422, "INVALID_DATES")
    if body.line_id and not await line_info(session, body.line_id):
        raise err(404, "LINE_NOT_FOUND")
    await _assert_none_open(session, user.id, RequestKind.complaint)

    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.complaint,
        student_id=user.id,
        subscription_id=sub.id,
        language=lang,
        description=body.description,
        category=body.category,
        line_id=body.line_id,
        happened_on=body.happened_on,
        status=RequestStatus.submitted,
    )
    _save_attachments(r, body.attachments, ALLOWED_PHOTO_TYPES | ALLOWED_RECEIPT_TYPES)
    _add_event(r, RequestStatus.submitted, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def create_model_permit(
    session: AsyncSession, user: CurrentUser, body: ModelPermitIn, lang: str
) -> dict:
    """POST /requests/model-permit: requires active subscription, goes directly to transport_admin."""
    sub = await active_subscription(session, user.id)
    if not sub:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    if body.permit_date < cairo_today() or body.permit_date > sub.term.ends_on:
        raise err(422, "INVALID_DATES")
    await _assert_none_open(session, user.id, RequestKind.model_permit)

    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.model_permit,
        student_id=user.id,
        subscription_id=sub.id,
        language=lang,
        description=body.description or body.model_title,
        model_title=body.model_title,
        model_dimensions=body.model_dimensions,
        permit_date=body.permit_date,
        status=RequestStatus.submitted,
    )
    _save_attachments(r, body.attachments, ALLOWED_PHOTO_TYPES | ALLOWED_RECEIPT_TYPES)
    _add_event(r, RequestStatus.submitted, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def my_requests(
    session: AsyncSession, student_id: uuid.UUID, kind: Optional[str], lang: str
) -> list[dict]:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.student_id == student_id)
    )
    if kind:
        try:
            q = q.where(Request.kind == RequestKind(kind))
        except ValueError:
            raise err(422, "VALIDATION_ERROR", "Unknown request kind")
    rows = (await session.scalars(q.order_by(Request.created_at.desc()))).all()
    return [await request_out(session, r, lang) for r in rows]


async def get_my_request(
    session: AsyncSession, student_id: uuid.UUID, request_id: uuid.UUID, lang: str
) -> dict:
    r = await session.scalar(
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == request_id)
    )
    if not r or r.student_id != student_id:
        raise err(404, "NOT_FOUND")
    return await request_out(session, r, lang)


async def withdraw_request(
    session: AsyncSession, student_id: uuid.UUID, request_id: uuid.UUID, lang: str
) -> dict:
    r = await session.scalar(
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == request_id)
        .with_for_update()
    )
    if not r or r.student_id != student_id:
        raise err(404, "NOT_FOUND")
    if r.status not in (RequestStatus.guardian_awaiting, RequestStatus.submitted):
        raise err(409, "NOT_WITHDRAWABLE")
    _add_event(r, RequestStatus.withdrawn, RequestActor.student, student_id)
    await session.commit()
    return await request_out(session, r, lang)


# ---- Parent approvals (10-minute flip window + can_change_until) ----
def _change_window_end(r: Request) -> Optional[datetime]:
    if not r.guardian_decided_at or r.handled_by is not None:
        return None
    ok_status = (
        r.status == RequestStatus.submitted and r.guardian_decision == GuardianDecision.approved
    ) or (
        r.status == RequestStatus.rejected and r.guardian_decision == GuardianDecision.refused
    )
    end = r.guardian_decided_at + GUARDIAN_CHANGE_WINDOW
    return end if ok_status and utcnow() < end else None


async def parent_approvals(session: AsyncSession, guardian_id: uuid.UUID, lang: str) -> dict:
    rows = (
        await session.scalars(
            select(Request)
            .options(selectinload(Request.events), selectinload(Request.attachments))
            .where(
                Request.kind == RequestKind.change_line,
                Request.guardian_user_id == guardian_id,
                or_(
                    Request.status == RequestStatus.guardian_awaiting,
                    Request.guardian_decided_at.is_not(None),
                ),
            )
            .order_by(Request.created_at.desc())
        )
    ).all()
    approvals = []
    for r in rows:
        stu = await user_basic(session, r.student_id)
        approvals.append(
            {
                "student_id": str(r.student_id),
                "student_name": stu["name"],
                "request": await request_out(session, r, lang),
                "can_change_until": _change_window_end(r),
            }
        )
    return {"approvals": approvals}


async def parent_decide(
    session: AsyncSession,
    guardian: CurrentUser,
    request_id: uuid.UUID,
    approve: bool,
    body: GuardianDecisionIn,
    lang: str,
) -> dict:
    r = await session.scalar(
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == request_id)
        .with_for_update()
    )
    if not r or r.kind != RequestKind.change_line:
        raise err(404, "NOT_FOUND")
    if r.guardian_user_id != guardian.id:
        raise err(403, "NOT_YOUR_CHILD")
    if r.status != RequestStatus.guardian_awaiting and not _change_window_end(r):
        raise err(409, "NOT_AWAITING_GUARDIAN")

    r.guardian_decision = GuardianDecision.approved if approve else GuardianDecision.refused
    r.guardian_decided_at = utcnow()
    _add_event(
        r,
        RequestStatus.submitted if approve else RequestStatus.rejected,
        RequestActor.guardian,
        guardian.id,
        body.note,
    )
    await session.commit()
    await emit_event(
        session,
        "notification.new",
        {"user_id": str(r.student_id), "kind": "request_update", "request_id": str(r.id)},
    )
    return {
        "approval": {
            "student_id": str(r.student_id),
            "request": await request_out(session, r, lang),
            "can_change_until": _change_window_end(r),
        }
    }


# ---- Office Queue ----
def _office_visible(role: str, r: Request) -> bool:
    if role == "super_admin":
        return r.status != RequestStatus.guardian_awaiting
    is_finance_item = (r.kind == RequestKind.refund) or (
        r.kind == RequestKind.complaint and r.category == ComplaintCategory.payment
    )
    return (is_finance_item if role == "finance" else not is_finance_item) and (
        r.status != RequestStatus.guardian_awaiting
    )


def _stage(r: Request) -> str:
    if r.status == RequestStatus.submitted:
        return "new"
    if r.status == RequestStatus.in_review:
        return "in_review"
    return "closed"


def _allowed_actions(r: Request) -> list[str]:
    if r.status in (
        RequestStatus.approved,
        RequestStatus.rejected,
        RequestStatus.resolved,
        RequestStatus.withdrawn,
        RequestStatus.guardian_awaiting,
    ):
        return []
    end = ["resolve", "reject"] if r.kind == RequestKind.complaint else ["approve", "reject"]
    return (["open"] if r.status == RequestStatus.submitted else []) + end


async def admin_request_row(session: AsyncSession, r: Request) -> dict:
    stu = await user_basic(session, r.student_id)
    handler_name = (await user_basic(session, r.handled_by))["name"] if r.handled_by else None
    return {
        "request_id": str(r.id),
        "reference": r.reference,
        "kind": r.kind.value,
        "status": r.status.value,
        "stage": _stage(r),
        "title": _title(r.kind, r.language),
        "student": {"name": stu["name"], "identifier": stu["identifier"]},
        "received_at": r.created_at,
        "updated_at": r.updated_at,
        "handled_by_name": handler_name,
    }


async def admin_list_requests(
    session: AsyncSession,
    user: CurrentUser,
    kinds: list[str],
    stage: Optional[str],
    q: Optional[str],
    page: int,
    page_size: int,
) -> dict:
    base = select(Request).where(
        Request.status.not_in((RequestStatus.guardian_awaiting, RequestStatus.withdrawn))
    )
    if user.role in OFFICE_KINDS:
        base = base.where(OFFICE_KINDS[user.role]())
    if kinds:
        valid_kinds = [RequestKind(k) for k in kinds if k in RequestKind._value2member_map_]
        if valid_kinds:
            base = base.where(Request.kind.in_(valid_kinds))
    if stage in STAGE_STATUSES:
        base = base.where(Request.status.in_(STAGE_STATUSES[stage]))
    if q:
        ids = await student_ids_matching(session, q)
        base = base.where(
            or_(
                Request.student_id.in_(ids) if ids else False,
                Request.reference.ilike(f"%{q}%"),
            )
        )
    total = (await session.scalar(select(func.count()).select_from(base.subquery()))) or 0
    rows = (
        await session.scalars(
            base.order_by(Request.created_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).all()

    count_q = select(Request.status, func.count()).where(
        Request.status.in_([s for ss in STAGE_STATUSES.values() for s in ss])
    )
    if user.role in OFFICE_KINDS:
        count_q = count_q.where(OFFICE_KINDS[user.role]())
    counts = dict((await session.execute(count_q.group_by(Request.status))).all())

    return {
        "items": [await admin_request_row(session, r) for r in rows],
        "total": total,
        "counts": {k: sum(counts.get(s, 0) for s in v) for k, v in STAGE_STATUSES.items()},
    }


async def _office_request(
    session: AsyncSession, user: CurrentUser, request_id: uuid.UUID, lock: bool = False
) -> Request:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == request_id)
    )
    if lock:
        q = q.with_for_update()
    r = await session.scalar(q)
    if not r or r.status == RequestStatus.guardian_awaiting:
        raise err(404, "NOT_FOUND")
    if not _office_visible(user.role, r):
        raise err(403, "FORBIDDEN")
    return r


async def admin_get_request(
    session: AsyncSession, user: CurrentUser, request_id: uuid.UUID, lang: str
) -> dict:
    r = await _office_request(session, user, request_id)
    stu = await user_basic(session, r.student_id)
    sub = await session.get(Subscription, r.subscription_id) if r.subscription_id else None
    seats = None
    if r.kind == RequestKind.change_line and r.target_line_id:
        t = await line_info(session, r.target_line_id)
        seats = max(t.total_seats - (await seats_taken(session, r.target_line_id)), 0) if t else None

    out = await request_out(session, r, lang)
    handler_name = (await user_basic(session, r.handled_by))["name"] if r.handled_by else None
    out.update(
        {
            "stage": _stage(r),
            "student": {
                "student_id": str(r.student_id),
                **stu,
                "subscription_status": sub.status.value if sub else None,
            },
            "allowed_actions": _allowed_actions(r),
            "target_seats_available": seats,
            "reply_language": r.language,
            "suggested_replies": SUGGESTED_REPLIES[r.language],
            "guardian_has_account": (
                r.guardian_user_id is not None if r.kind == RequestKind.change_line else None
            ),
            "handled_by_name": handler_name,
        }
    )
    return out


async def apply_line_change(session: AsyncSession, r: Request) -> None:
    if (
        r.duration == LineChangeDuration.permanent
        and r.applied_at is None
        and r.starts_on
        and r.starts_on <= cairo_today()
    ):
        sub = await session.get(Subscription, r.subscription_id)
        if sub:
            sub.line_id = r.target_line_id
            sub.stop_id = r.target_stop_id
            r.applied_at = utcnow()


async def apply_due_line_changes(session: AsyncSession) -> int:
    n = 0
    rows = (
        await session.scalars(
            select(Request).where(
                Request.kind == RequestKind.change_line,
                Request.status == RequestStatus.approved,
                Request.duration == LineChangeDuration.permanent,
                Request.applied_at.is_(None),
            )
        )
    ).all()
    for r in rows:
        before = r.applied_at
        await apply_line_change(session, r)
        if r.applied_at != before:
            n += 1
    if n:
        await session.commit()
    return n


async def admin_act_on_request(
    session: AsyncSession,
    user: CurrentUser,
    request_id: uuid.UUID,
    body: RequestActionIn,
    lang: str,
) -> dict:
    r = await _office_request(session, user, request_id, lock=True)
    if body.action not in _allowed_actions(r):
        if r.status in (RequestStatus.approved, RequestStatus.rejected, RequestStatus.resolved):
            raise err(409, "REQUEST_CLOSED")
        raise err(422, "ACTION_NOT_ALLOWED")

    actor = RequestActor.finance if user.role == "finance" else RequestActor.transport_office
    note = (body.note or "").strip() or None
    if body.action in ("reject", "resolve") and (not note or len(note) < 5):
        raise err(422, "NOTE_REQUIRED")

    if body.action == "open":
        new_status = RequestStatus.in_review
    elif body.action == "reject":
        new_status = RequestStatus.rejected
    elif body.action == "resolve":
        new_status = RequestStatus.resolved
    else:
        new_status = RequestStatus.approved
        sub = (
            await session.scalar(
                select(Subscription).where(Subscription.id == r.subscription_id).with_for_update()
            )
            if r.subscription_id
            else None
        )
        if r.kind == RequestKind.change_line:
            tgt = await line_info(session, r.target_line_id, lock=True)
            if not tgt or (await seats_taken(session, r.target_line_id)) >= tgt.total_seats:
                raise err(409, "SEAT_UNAVAILABLE")
        elif r.kind == RequestKind.refund and sub:
            paid = await paid_piasters(session, sub)
            if r.refund_reason == RefundReason.standard:
                r.approved_refund_piasters = r.estimated_refund_piasters
            else:
                if body.refund_piasters is None or not (0 <= body.refund_piasters <= paid):
                    raise err(422, "REFUND_AMOUNT_INVALID")
                r.approved_refund_piasters = body.refund_piasters
            sub.status = SubscriptionStatus.cancelled
            sub.cancelled_at = utcnow()

    r.handled_by = user.id
    r.handled_at = utcnow()
    _add_event(r, new_status, actor, user.id, note)
    if new_status == RequestStatus.approved and r.kind == RequestKind.change_line:
        await apply_line_change(session, r)

    audit_action = (
        "request_opened"
        if new_status == RequestStatus.in_review
        else f"request_{new_status.value}"
    )
    await record_audit(session, user.id, audit_action, "requests", r.reference, note or "")
    await session.commit()
    await emit_event(
        session,
        "notification.new",
        {"user_id": str(r.student_id), "kind": "request_update", "request_id": str(r.id)},
    )
    return await admin_get_request(session, user, request_id, lang)
