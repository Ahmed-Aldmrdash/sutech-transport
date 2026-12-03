from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.errors import error_payload
from app.db.session import SessionFactory, get_db_session
from app.modules.auth.dependencies import require_operation
from app.modules.auth.models import Account
from app.modules.assistant.rate_limit import admit
from app.modules.assistant.schemas import (
    AskRequest,
    AskResponse,
    ChatHistoryListResponse,
)
from app.modules.assistant.service import AssistantService
from app.modules.assistant.student_context import build_student_context

router = APIRouter(tags=["AI Assistant"])


async def get_current_student_id(
    account: Account = Depends(require_operation("assistant.ask")),
) -> UUID:
    """الجلسة المشتركة (sut_session) ثم assistant.ask من سياسة الأدوار المشتركة: student فقط."""
    return account.id


async def enforce_assistant_rate_limit(
    student_id: UUID = Depends(get_current_student_id),
) -> UUID:
    """20 سؤالًا في الدقيقة لكل طالب، 429 RATE_LIMITED. يحتاج جدول assistant_rate_events (migration عند Ali)."""
    decision = await admit(SessionFactory, student_id)
    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail=error_payload("RATE_LIMITED", "تجاوزت الحد المسموح من الأسئلة، حاول بعد قليل."),
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )
    return student_id


def get_assistant_service(
    db: AsyncSession = Depends(get_db_session),
) -> AssistantService:
    return AssistantService(db)


async def _student_context(service: AssistantService, student_id: UUID) -> dict | None:
    session = getattr(service, "session", None)
    return None if session is None else await build_student_context(session, student_id)


@router.post(
    "/assistant/ask",
    response_model=AskResponse,
    operation_id="assistant.ask",
    summary="سؤال المساعد الذكي (assistant.ask)",
)
async def ask_assistant(
    body: AskRequest,
    student_id: UUID = Depends(enforce_assistant_rate_limit),
    service: AssistantService = Depends(get_assistant_service),
) -> AskResponse:
    return await service.ask(
        student_id=student_id,
        question=body.question,
        history=body.history,
        student_context=await _student_context(service, student_id),
    )


@router.get(
    "/chat/history",
    response_model=ChatHistoryListResponse,
    summary="استعراض سجل محادثات الطالب السابقة مع المساعد الذكي",
)
async def list_chat_history(
    student_id: UUID = Depends(get_current_student_id),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    service: AssistantService = Depends(get_assistant_service),
) -> ChatHistoryListResponse:
    return await service.get_student_history(
        student_id=student_id,
        page=page,
        page_size=page_size,
    )