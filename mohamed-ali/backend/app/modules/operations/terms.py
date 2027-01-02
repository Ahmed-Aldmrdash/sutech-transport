"""End of term and renewal: the Transportation office starts the next term.

Starting a term ends the current one: every booking still live in it (active, awaiting payment
or held) is closed as expired, the old booking window closes, and each rider who had an active
booking is told they can renew on the same line and stop once booking opens. Lines, buses,
drivers and stops carry over untouched; only the bookings belong to a term.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.audit import write_audit
from app.common.i18n import term_label
from app.modules.auth.models import Account
from app.modules.operations.service import err, utcnow

SEASONS = ("fall", "spring", "summer")


def term_name(season: str, year: int) -> str:
    return f"{season.capitalize()} {year}"


async def list_terms(session: AsyncSession) -> dict[str, Any]:
    from app.modules.subscriptions.router import BookingWindow, Subscription, SubscriptionStatus, Term

    terms = list((await session.scalars(select(Term).order_by(Term.starts_on.desc()))).all())
    counts = dict((await session.execute(
        select(Subscription.term_id, func.count()).where(
            Subscription.status.in_([SubscriptionStatus.active, SubscriptionStatus.expired])
        ).group_by(Subscription.term_id)
    )).all())
    active = dict((await session.execute(
        select(Subscription.term_id, func.count()).where(Subscription.status == SubscriptionStatus.active).group_by(Subscription.term_id)
    )).all())
    windows = {w.term_id: w for w in (await session.scalars(select(BookingWindow))).all()}
    items = []
    for t in terms:
        w = windows.get(t.id)
        items.append({
            "term_id": str(t.id), "name": t.name, "label": term_label(t.name), "starts_on": t.starts_on, "ends_on": t.ends_on,
            "is_current": t.is_current, "fee_piasters": t.fee_piasters, "riders": int(counts.get(t.id, 0)),
            "active_riders": int(active.get(t.id, 0)),
            "booking_opened_at": w.opens_at if w else None, "booking_closes_at": w.closes_at if w else None,
        })
    return {"items": items}


async def start_next_term(session: AsyncSession, actor: Account, data: dict[str, Any]) -> dict[str, Any]:
    from app.modules.subscriptions.router import (
        BookingWindow, GuardianStudentLink, LIVE_SUB_STATUSES, Subscription, SubscriptionStatus, Term, notify,
    )

    season: str = data["season"]
    year: int = data["year"]
    starts_on: date = data["starts_on"]
    ends_on: date = data["ends_on"]
    if season not in SEASONS:
        raise err(422, "VALIDATION_ERROR", "Unknown season")
    if ends_on <= starts_on:
        raise err(422, "TERM_DATES_INVALID", "The term must end after it starts")
    name = term_name(season, year)
    if await session.scalar(select(Term.id).where(Term.name == name)):
        raise err(409, "TERM_EXISTS", "A term with this name already exists")
    current: Optional[Term] = await session.scalar(select(Term).where(Term.is_current.is_(True)).limit(1))
    if current and starts_on <= current.starts_on:
        raise err(422, "TERM_DATES_INVALID", "The new term must start after the current one")

    fee = data.get("fee_piasters")
    if fee is None and current:
        fee = current.fee_piasters
    new = Term(name=name, starts_on=starts_on, ends_on=ends_on, is_current=False, fee_piasters=fee,
               bus_details_from=data.get("bus_details_from"))
    session.add(new)

    renewers: list[Any] = []
    closed = 0
    if current:
        live = list((await session.scalars(select(Subscription).where(
            Subscription.term_id == current.id, Subscription.status.in_(LIVE_SUB_STATUSES)
        ))).all())
        renewers = [s.user_id for s in live if s.status == SubscriptionStatus.active]
        for s in live:
            s.status = SubscriptionStatus.expired
        closed = len(live)
        win = await session.scalar(select(BookingWindow).where(BookingWindow.term_id == current.id))
        if win and win.closes_at and win.closes_at > utcnow():
            win.closes_at = utcnow()
        current.is_current = False
    await session.flush()
    new.is_current = True
    if fee is not None:
        from sqlalchemy import text

        await session.execute(text("UPDATE lines SET price_piasters = :p WHERE is_active"), {"p": int(fee)})

    label_ar = term_label(name, "ar")
    for uid in renewers:
        notify(session, uid, "booking_window", f"بدأ {label_ar}",
               "انتهى اشتراكك في الفصل الدراسي السابق. يمكنك التجديد على الخط والمحطة نفسيهما بضغطة واحدة فور فتح الحجز.",
               "lines", None)
    if renewers:
        parents = (await session.scalars(select(GuardianStudentLink.guardian_account_id).where(
            GuardianStudentLink.student_account_id.in_(renewers)))).all()
        for pid in set(parents):
            notify(session, pid, "booking_window", f"بدأ {label_ar}",
                   "انتهى اشتراك ابنك في الفصل الدراسي السابق، ويمكنه التجديد فور فتح الحجز.", "home", None)

    await write_audit(session, actor_id=actor.id, action="term_started", area="booking", target=str(new.id),
                      detail=f"{name}; {closed} bookings closed")
    await session.commit()
    return {"term_id": str(new.id), "name": name, "label": term_label(name), "closed_bookings": closed,
            "riders_notified": len(renewers)}
