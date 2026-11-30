import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.subscriptions.common import (
    HOLD_DURATION,
    LIVE_SUB_STATUSES,
    CurrentUser,
    cairo_today,
    emit_event,
    err,
    guardian_children_rows,
    line_info,
    pick_lang,
    record_audit,
    stop_by_id,
    stop_info,
    student_standing,
    user_basic,
    utcnow,
)
from app.modules.subscriptions.models import (
    BookingWindow,
    BookingWindowAction,
    BookingWindowHistory,
    Subscription,
    SubscriptionStatus,
    Term,
)
from app.modules.subscriptions.schemas import BookingWindowUpdateIn, SubscribeIn


async def expire_stale_holds(session: AsyncSession) -> int:
    """24h hold ended with no receipt -> expired and the seat returns. (review_payment never expires.)"""
    res = await session.execute(
        text(
            "UPDATE subscriptions SET status = 'expired', updated_at = now() "
            "WHERE status = 'reserved' AND hold_expires_at < now()"
        )
    )
    count = res.rowcount or 0
    if count:
        await session.commit()
    return count


async def current_term(session: AsyncSession) -> Term:
    term = await session.scalar(select(Term).where(Term.is_current.is_(True)).limit(1))
    if not term:
        raise err(409, "NO_CURRENT_TERM", "No current term is configured")
    return term


async def seats_taken(session: AsyncSession, line_id: uuid.UUID) -> int:
    count = await session.scalar(
        select(func.count())
        .select_from(Subscription)
        .where(Subscription.line_id == line_id, Subscription.status.in_(LIVE_SUB_STATUSES))
    )
    return count or 0


def _compute_window_status(win: Optional[BookingWindow], now: datetime) -> str:
    if not win or not win.opens_at or not win.closes_at:
        return "not_open"
    if now < win.opens_at:
        return "not_open"
    if now <= win.closes_at:
        return "open"
    return "closed"


async def get_booking_window(session: AsyncSession, viewer_role: str) -> dict:
    term = await current_term(session)
    win = await session.scalar(
        select(BookingWindow)
        .options(selectinload(BookingWindow.history))
        .where(BookingWindow.term_id == term.id)
    )
    now = utcnow()
    status = _compute_window_status(win, now)
    is_staff = viewer_role in ("transport_admin", "super_admin")
    history_out = []
    if win:
        for h in win.history:
            by_name = (await user_basic(session, h.by_user_id))["name"] if h.by_user_id else None
            history_out.append(
                {
                    "action": h.action.value,
                    "opens_at": h.opens_at,
                    "closes_at": h.closes_at,
                    "by_name": by_name,
                    "note": h.note if is_staff else None,
                    "at": h.at,
                }
            )
    return {
        "term_name": term.name,
        "status": status,
        "opens_at": win.opens_at if win else None,
        "closes_at": win.closes_at if win else None,
        "history": history_out,
    }


async def update_booking_window(
    session: AsyncSession, user: CurrentUser, body: BookingWindowUpdateIn
) -> dict:
    term = await current_term(session)
    win = await session.scalar(
        select(BookingWindow)
        .options(selectinload(BookingWindow.history))
        .where(BookingWindow.term_id == term.id)
        .with_for_update()
    )
    now = utcnow()
    current_status = _compute_window_status(win, now)

    if body.action == BookingWindowAction.open:
        opens_at = body.opens_at or now
        if not body.closes_at or body.closes_at <= opens_at:
            raise err(422, "INVALID_WINDOW", "closes_at must be after opens_at")
        if not win:
            win = BookingWindow(term_id=term.id)
            session.add(win)
        win.opens_at = opens_at
        win.closes_at = body.closes_at
        audit_action = "booking_opened"

    elif body.action == BookingWindowAction.extend:
        if not win or not win.closes_at:
            raise err(409, "NEVER_OPENED", "Booking window has never been opened")
        if not body.closes_at or body.closes_at <= win.closes_at:
            raise err(422, "EXTEND_MUST_BE_LATER", "New closes_at must be later than current closes_at")
        win.closes_at = body.closes_at
        audit_action = "booking_extended"

    else:  # close
        if not win or current_status == "not_open":
            raise err(409, "NEVER_OPENED", "Booking window is not open")
        if current_status == "closed":
            raise err(409, "ALREADY_CLOSED", "Booking window is already closed")
        win.closes_at = now
        audit_action = "booking_closed"

    note_clean = (body.note or "").strip() or None
    win.history.append(
        BookingWindowHistory(
            action=body.action,
            opens_at=win.opens_at,
            closes_at=win.closes_at,
            by_user_id=user.id,
            note=note_clean,
            at=now,
        )
    )
    await record_audit(session, user.id, audit_action, "booking", term.name, note_clean or "")
    await session.commit()

    if body.action in (BookingWindowAction.open, BookingWindowAction.extend):
        await emit_event(
            session,
            "notification.broadcast",
            {"kind": "booking_window", "target": "lines", "term_id": str(term.id)},
        )

    return await get_booking_window(session, user.role)


def payment_summary_out(p) -> dict:
    return {
        "payment_id": str(p.id),
        "subscription_id": str(p.subscription_id),
        "method": p.method.value,
        "reference_number": p.reference_number,
        "amount_piasters": p.amount_piasters,
        "paid_on": p.paid_on,
        "payer_name": p.payer_name,
        "status": p.status.value,
        "rejection_reason": p.rejection_reason,
        "file_name": p.file_name,
        "created_at": p.created_at,
        "reviewed_at": p.reviewed_at,
    }


async def subscription_out(session: AsyncSession, s: Subscription, lang: str = "ar") -> dict:
    line = await line_info(session, s.line_id)
    stop = await stop_by_id(session, s.stop_id)
    latest = s.payments[-1] if s.payments else None
    term_obj = s.term if s.term else await session.get(Term, s.term_id)
    return {
        "id": str(s.id),
        "status": s.status.value,
        "line_id": str(s.line_id),
        "line": pick_lang(lang, line.ar_name, line.en_name) if line else None,
        "line_code": line.code if line else None,
        "stop_id": str(s.stop_id),
        "stop_name": pick_lang(lang, stop.ar_name, stop.en_name) if stop else None,
        "price_piasters": s.price_piasters,
        "hold_expires_at": s.hold_expires_at,
        "activated_at": s.activated_at,
        "term": term_obj.name if term_obj else None,
        "latest_payment": payment_summary_out(latest) if latest else None,
    }


async def my_subscription(session: AsyncSession, student_id: uuid.UUID, lang: str) -> dict:
    await expire_stale_holds(session)
    s = await session.scalar(
        select(Subscription)
        .options(selectinload(Subscription.term), selectinload(Subscription.payments))
        .where(Subscription.student_id == student_id)
        .order_by(Subscription.created_at.desc())
        .limit(1)
    )
    return {"subscription": await subscription_out(session, s, lang) if s else None}


async def create_subscription(
    session: AsyncSession, student_id: uuid.UUID, body: SubscribeIn, lang: str
) -> dict:
    await expire_stale_holds(session)
    if await student_standing(session, student_id) == "banned":
        raise err(403, "STUDENT_BANNED", "Banned students cannot reserve a seat")

    term = await current_term(session)
    win = await session.scalar(select(BookingWindow).where(BookingWindow.term_id == term.id))
    if _compute_window_status(win, utcnow()) != "open":
        raise err(409, "BOOKING_CLOSED", "Booking window is currently closed")

    # Lock line row in Nabil's table so seat count is atomic and capacity comes directly from lines
    line = await line_info(session, body.line_id, lock=True)
    if not line or not line.is_active:
        raise err(404, "LINE_NOT_FOUND")
    if not await stop_info(session, body.stop_id, body.line_id):
        raise err(422, "STOP_NOT_ON_LINE")

    existing_live = await session.scalar(
        select(Subscription.id).where(
            Subscription.student_id == student_id,
            Subscription.term_id == term.id,
            Subscription.status.in_(LIVE_SUB_STATUSES),
        )
    )
    if existing_live:
        raise err(409, "ALREADY_SUBSCRIBED")

    if await seats_taken(session, body.line_id) >= line.total_seats:
        raise err(409, "SEAT_UNAVAILABLE")

    s = Subscription(
        student_id=student_id,
        term_id=term.id,
        line_id=body.line_id,
        stop_id=body.stop_id,
        price_piasters=line.price_piasters,
        hold_expires_at=utcnow() + HOLD_DURATION,
    )
    session.add(s)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise err(409, "ALREADY_SUBSCRIBED")

    s = await session.scalar(
        select(Subscription)
        .options(selectinload(Subscription.term), selectinload(Subscription.payments))
        .where(Subscription.id == s.id)
    )
    return await subscription_out(session, s, lang)


async def cancel_subscription(
    session: AsyncSession, student_id: uuid.UUID, sub_id: uuid.UUID, lang: str
) -> dict:
    await expire_stale_holds(session)
    s = await session.scalar(
        select(Subscription)
        .options(selectinload(Subscription.term), selectinload(Subscription.payments))
        .where(Subscription.id == sub_id)
        .with_for_update()
    )
    if not s or s.student_id != student_id:
        raise err(404, "NOT_FOUND")
    if s.status != SubscriptionStatus.reserved:
        raise err(409, "NOT_CANCELLABLE")
    s.status = SubscriptionStatus.cancelled
    s.cancelled_at = utcnow()
    await session.commit()
    return await subscription_out(session, s, lang)


async def active_subscription(session: AsyncSession, student_id: uuid.UUID) -> Optional[Subscription]:
    return await session.scalar(
        select(Subscription)
        .options(selectinload(Subscription.term), selectinload(Subscription.payments))
        .where(
            Subscription.student_id == student_id,
            Subscription.status == SubscriptionStatus.active,
        )
        .limit(1)
    )


async def get_effective_line(
    session: AsyncSession, student_id: uuid.UUID, on: Optional[date] = None
) -> Optional[tuple[uuid.UUID, uuid.UUID]]:
    """Returns (line_id, stop_id) the student rides on `on`, honouring approved temporary line changes."""
    from app.modules.requests.models import LineChangeDuration, Request, RequestKind, RequestStatus

    on = on or cairo_today()
    sub = await active_subscription(session, student_id)
    if not sub:
        return None
    temp = await session.scalar(
        select(Request)
        .where(
            Request.student_id == student_id,
            Request.kind == RequestKind.change_line,
            Request.status == RequestStatus.approved,
            Request.duration == LineChangeDuration.temporary,
            Request.starts_on <= on,
            Request.ends_on >= on,
        )
        .order_by(Request.handled_at.desc())
        .limit(1)
    )
    return (temp.target_line_id, temp.target_stop_id) if temp else (sub.line_id, sub.stop_id)


async def get_parent_children(session: AsyncSession, guardian_id: uuid.UUID, lang: str) -> dict:
    """GET /parent/children: linked students & their current term subscription summary."""
    await expire_stale_holds(session)
    term = await current_term(session)
    rows = await guardian_children_rows(session, guardian_id)
    children = []
    for row in rows:
        sub = await session.scalar(
            select(Subscription)
            .options(selectinload(Subscription.term), selectinload(Subscription.payments))
            .where(Subscription.student_id == row.id, Subscription.term_id == term.id)
            .order_by(Subscription.created_at.desc())
            .limit(1)
        )
        children.append(
            {
                "student_id": str(row.id),
                "name": row.name,
                "identifier": row.identifier,
                "phone": row.phone,
                "subscription": await subscription_out(session, sub, lang) if sub else None,
            }
        )
    return {"children": children}
