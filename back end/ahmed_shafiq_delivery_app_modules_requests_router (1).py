import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.requests.schemas import (
    ComplaintIn,
    GuardianDecisionIn,
    LineChangeIn,
    ModelPermitIn,
    RefundIn,
    RequestActionIn,
)
from app.modules.requests.service import (
    admin_act_on_request,
    admin_get_request,
    admin_list_requests,
    create_complaint,
    create_line_change,
    create_model_permit,
    create_refund,
    get_my_request,
    my_requests,
    parent_approvals,
    parent_decide,
    refund_policy,
    withdraw_request,
)
from app.modules.subscriptions.common import CurrentUser, get_lang, idempotency_key, require_roles, run_idempotent

router = APIRouter(tags=["requests"])
Db = Depends(get_db_session)
student_only = require_roles("student")
parent_only = require_roles("parent")
requests_office = require_roles("finance", "transport_admin", "super_admin")


# Static routes declared BEFORE /requests/{request_id}
@router.get("/requests/me")
async def get_my_requests(
    kind: Optional[str] = None,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
):
    return await my_requests(session, user.id, kind, lang)


@router.get("/requests/refund-policy")
async def get_refund_policy(
    session: AsyncSession = Db, user: CurrentUser = Depends(student_only)
):
    return await refund_policy(session, user.id)


@router.get("/requests/{request_id}")
async def get_request(
    request_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
):
    return await get_my_request(session, user.id, request_id, lang)


@router.post("/requests/line-change", status_code=201)
async def post_line_change(
    body: LineChangeIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /requests/line-change",
        lambda: create_line_change(session, user, body, lang),
    )


@router.post("/requests/refund", status_code=201)
async def post_refund(
    body: RefundIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /requests/refund",
        lambda: create_refund(session, user, body, lang),
    )


@router.post("/requests/complaint", status_code=201)
async def post_complaint(
    body: ComplaintIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /requests/complaint",
        lambda: create_complaint(session, user, body, lang),
    )


@router.post("/requests/model-permit", status_code=201)
async def post_model_permit(
    body: ModelPermitIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /requests/model-permit",
        lambda: create_model_permit(session, user, body, lang),
    )


@router.post("/requests/{request_id}/withdraw")
async def post_withdraw(
    request_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        f"POST /requests/{request_id}/withdraw",
        lambda: withdraw_request(session, user.id, request_id, lang),
    )


# Parent approvals
@router.get("/parent/approvals")
async def get_parent_approvals(
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(parent_only),
):
    return await parent_approvals(session, user.id, lang)


@router.post("/parent/approvals/{request_id}/approve")
async def post_parent_approve(
    request_id: uuid.UUID,
    body: GuardianDecisionIn = GuardianDecisionIn(),
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(parent_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        f"POST /parent/approvals/{request_id}/approve",
        lambda: parent_decide(session, user, request_id, True, body, lang),
    )


@router.post("/parent/approvals/{request_id}/refuse")
async def post_parent_refuse(
    request_id: uuid.UUID,
    body: GuardianDecisionIn = GuardianDecisionIn(),
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(parent_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        f"POST /parent/approvals/{request_id}/refuse",
        lambda: parent_decide(session, user, request_id, False, body, lang),
    )


# Office requests queue
@router.get("/admin/requests")
async def get_admin_requests(
    kind: list[str] = Query(default=[]),
    stage: Optional[str] = None,
    q: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Db,
    user: CurrentUser = Depends(requests_office),
):
    return await admin_list_requests(session, user, kind, stage, q, page, page_size)


@router.get("/admin/requests/{request_id}")
async def get_admin_request(
    request_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(requests_office),
):
    return await admin_get_request(session, user, request_id, lang)


@router.patch("/admin/requests/{request_id}")
async def patch_admin_request(
    request_id: uuid.UUID,
    body: RequestActionIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(requests_office),
):
    return await admin_act_on_request(session, user, request_id, body, lang)
