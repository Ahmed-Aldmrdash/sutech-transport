import uuid
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.subscriptions.common import CurrentUser, get_lang, idempotency_key, require_roles, run_idempotent
from app.modules.subscriptions.schemas import BookingWindowUpdateIn, SubscribeIn
from app.modules.subscriptions.service import (
    cancel_subscription,
    create_subscription,
    get_booking_window,
    get_parent_children,
    my_subscription,
    update_booking_window,
)

router = APIRouter(tags=["subscriptions"])
Db = Depends(get_db_session)
student_only = require_roles("student")
parent_only = require_roles("parent")
window_viewers = require_roles("student", "transport_admin", "super_admin")
window_admins = require_roles("transport_admin", "super_admin")


@router.get("/booking-window")
async def get_window(session: AsyncSession = Db, user: CurrentUser = Depends(window_viewers)):
    return await get_booking_window(session, user.role)


@router.put("/admin/booking-window")
async def put_window(
    body: BookingWindowUpdateIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(window_admins),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session, user.id, key, "PUT /admin/booking-window", lambda: update_booking_window(session, user, body)
    )


@router.get("/subscriptions/me")
async def get_my_subscription(
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
):
    return await my_subscription(session, user.id, lang)


@router.post("/subscriptions", status_code=201)
async def post_subscription(
    body: SubscribeIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session, user.id, key, "POST /subscriptions", lambda: create_subscription(session, user.id, body, lang)
    )


@router.post("/subscriptions/{sub_id}/cancel")
async def post_cancel_subscription(
    sub_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        f"POST /subscriptions/{sub_id}/cancel",
        lambda: cancel_subscription(session, user.id, sub_id, lang),
    )


@router.get("/parent/children")
async def list_parent_children(
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(parent_only),
):
    return await get_parent_children(session, user.id, lang)
