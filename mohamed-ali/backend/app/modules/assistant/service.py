from __future__ import annotations

import logging
import os
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.errors import error_payload
from app.core.config import settings
from app.modules.assistant.models import ChatHistory
from app.modules.assistant.schemas import (
    ASSISTANT_DISCLAIMER,
    ChatHistoryItem,
    AskResponse,
    ChatHistoryListResponse,
    ChatResponse,
    HistoryTurn,
)

log = logging.getLogger(__name__)

# يقرأ الإعدادات من Settings (.env أو متغيرات البيئة) مع التوافق مع الأسماء القديمة
AI_SERVICE_URL = (
    os.getenv("SUTECH_AI_SERVICE_URL")
    or os.getenv("AI_SERVICE_URL")
    or settings.ai_service_url
    or "http://127.0.0.1:8001"
).rstrip("/")

AI_INTERNAL_API_KEY = (
    os.getenv("SUTECH_AI_INTERNAL_API_KEY")
    or os.getenv("AI_INTERNAL_API_KEY")
    or settings.ai_internal_api_key
    or ""
).strip()

AI_TIMEOUT_SECONDS = 25.0


def _demo_ai_reply(question: str) -> dict:
    """Offline FAQ response used only when a local demo has no AI service configured."""
    arabic = any("\u0600" <= char <= "\u06ff" for char in question)
    lowered = question.casefold()
    needs_office = any(word in lowered for word in ("refund", "complaint", "استرداد", "شكوى", "مشكلة"))
    if arabic:
        answer = (
            "دي إجابة تجريبية للعرض من نظام المواصلات. راجع صفحة الخطوط والاشتراكات لمواعيدك وحالة حجزك."
            if not needs_office else
            "دي إجابة تجريبية للعرض. قدم طلبك من صفحة الطلبات، ولو الموضوع مستعجل تواصل مع إدارة النقل."
        )
        sources = ["بيانات النقل التجريبية"]
    else:
        answer = (
            "This is a demo reply from the transport system. Check Lines and Subscriptions for your route and booking."
            if not needs_office else
            "This is a demo reply. Submit your request from Requests, or contact the Transport Office if urgent."
        )
        sources = ["Demo transport data"]
    return {"answer": answer, "sources": sources, "needs_office": needs_office}


class AssistantService:
    """بوابة الربط مع خدمة المساعد الذكي المستقلة وحفظ سجل محادثات الطالب."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def ask(
        self,
        *,
        student_id: UUID,
        question: str,
        history: list[HistoryTurn],
        student_context: dict | None = None,
    ) -> AskResponse:
        headers: dict[str, str] = {
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
        }
        if AI_INTERNAL_API_KEY:
            headers["X-Internal-API-Key"] = AI_INTERNAL_API_KEY

        payload: dict = {
            "question": question,
            "history": [turn.model_dump() for turn in history],
        }
        # student_context يبنيه الباك من الجداول المشتركة (student_context.py، يُمرَّر من الراوتر).
        # أي مفتاح ناقص يعني "لا بيانات"، ولا نرسل الحقل عند غيابه بدل اختراع قيم.
        if student_context is not None:
            payload["student_context"] = student_context

        demo_data = None
        try:
            async with httpx.AsyncClient(timeout=AI_TIMEOUT_SECONDS) as client:
                ai_res = await client.post(
                    f"{AI_SERVICE_URL}/chat",
                    json=payload,
                    headers=headers,
                )
        except httpx.TimeoutException as exc:
            if settings.environment in {"development", "test"}:
                log.warning("AI service timeout (%s); falling back to demo reply", AI_SERVICE_URL)
                demo_data = _demo_ai_reply(question)
            else:
                raise HTTPException(
                    status_code=503,
                    detail=error_payload(
                        "AI_SERVICE_TIMEOUT",
                        "استغرق المساعد الذكي وقتاً أطول من المتوقع، يرجى المحاولة مرة أخرى.",
                    ),
                ) from exc
        except httpx.RequestError as exc:
            if settings.environment in {"development", "test"}:
                log.warning("AI service unreachable (%s: %s); falling back to demo reply", AI_SERVICE_URL, exc)
                demo_data = _demo_ai_reply(question)
            else:
                raise HTTPException(
                    status_code=503,
                    detail=error_payload(
                        "AI_SERVICE_UNAVAILABLE",
                        "خدمة المساعد الذكي غير متاحة حالياً، يرجى المحاولة لاحقاً.",
                    ),
                ) from exc

        if demo_data is None and ai_res.status_code != 200:
            if settings.environment in {"development", "test"}:
                log.warning(
                    "AI service returned HTTP %s from %s; falling back to demo reply (check SUTECH_AI_INTERNAL_API_KEY)",
                    ai_res.status_code,
                    AI_SERVICE_URL,
                )
                demo_data = _demo_ai_reply(question)
            else:
                raise HTTPException(
                    status_code=503,
                    detail=error_payload(
                        "AI_SERVICE_UNAVAILABLE",
                        "خدمة المساعد الذكي غير متاحة حالياً، يرجى المحاولة لاحقاً.",
                    ),
                )

        if demo_data is None:
            try:
                data = ai_res.json()
            except ValueError as exc:
                raise HTTPException(
                    status_code=502,
                    detail=error_payload(
                        "AI_INVALID_RESPONSE",
                        "استجابة غير صالحة من خدمة المساعد الذكي.",
                    ),
                ) from exc
        else:
            data = demo_data
        if not isinstance(data, dict):
            raise HTTPException(
                status_code=502,
                detail=error_payload(
                    "AI_INVALID_RESPONSE",
                    "استجابة غير صالحة من خدمة المساعد الذكي.",
                ),
            )
        if data.get("status") == "error":
            raise HTTPException(
                status_code=503,
                detail=error_payload(
                    "AI_SERVICE_UNAVAILABLE",
                    "خدمة المساعد الذكي غير متاحة حالياً، يرجى المحاولة لاحقاً.",
                ),
            )
        raw_answer = data.get("answer")
        if raw_answer is None:
            raw_answer = data.get("response")  # توافق مؤقت: الخدمة ما زالت ترجع response أيضًا
        ai_answer = str(raw_answer or "").strip()
        if not ai_answer:
            raise HTTPException(
                status_code=502,
                detail=error_payload(
                    "AI_EMPTY_RESPONSE",
                    "لم يتمكن المساعد الذكي من توليد إجابة حالياً.",
                ),
            )
        sources = data.get("sources", [])
        needs_office = data.get("needs_office", False)
        if (
            not isinstance(sources, list)
            or not all(isinstance(item, str) for item in sources)
            or not isinstance(needs_office, bool)
        ):
            raise HTTPException(
                status_code=502,
                detail=error_payload(
                    "AI_INVALID_RESPONSE",
                    "استجابة غير صالحة من خدمة المساعد الذكي.",
                ),
            )

        # حفظ السؤال والإجابة في قاعدة البيانات مرتبطة بـ student_id
        record = ChatHistory(
            student_id=student_id,
            user_question=question,
            ai_response=ai_answer,
        )
        self.session.add(record)
        await self.session.commit()
        await self.session.refresh(record)

        return AskResponse(answer=ai_answer, sources=sources, needs_office=needs_office)

    async def ask_question(
        self,
        *,
        student_id: UUID,
        question: str,
    ) -> ChatResponse:
        headers: dict[str, str] = {
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
        }
        if AI_INTERNAL_API_KEY:
            headers["X-Internal-API-Key"] = AI_INTERNAL_API_KEY

        try:
            async with httpx.AsyncClient(timeout=AI_TIMEOUT_SECONDS) as client:
                ai_res = await client.post(
                    f"{AI_SERVICE_URL}/chat",
                    json={"question": question},
                    headers=headers,
                )
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=503,
                detail=error_payload(
                    "AI_SERVICE_TIMEOUT",
                    "استغرق المساعد الذكي وقتاً أطول من المتوقع، يرجى المحاولة مرة أخرى.",
                ),
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=503,
                detail=error_payload(
                    "AI_SERVICE_UNAVAILABLE",
                    "خدمة المساعد الذكي غير متاحة حالياً، يرجى المحاولة لاحقاً.",
                ),
            ) from exc

        if ai_res.status_code != 200:
            raise HTTPException(
                status_code=503,
                detail=error_payload(
                    "AI_SERVICE_UNAVAILABLE",
                    "خدمة المساعد الذكي غير متاحة حالياً، يرجى المحاولة لاحقاً.",
                ),
            )

        try:
            data = ai_res.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=502,
                detail=error_payload(
                    "AI_INVALID_RESPONSE",
                    "استجابة غير صالحة من خدمة المساعد الذكي.",
                ),
            ) from exc
        if not isinstance(data, dict):
            raise HTTPException(
                status_code=502,
                detail=error_payload(
                    "AI_INVALID_RESPONSE",
                    "استجابة غير صالحة من خدمة المساعد الذكي.",
                ),
            )
        if data.get("status") == "error":
            raise HTTPException(
                status_code=503,
                detail=error_payload(
                    "AI_SERVICE_UNAVAILABLE",
                    "خدمة المساعد الذكي غير متاحة حالياً، يرجى المحاولة لاحقاً.",
                ),
            )
        ai_answer = str(data.get("response") or "").strip()
        if not ai_answer:
            raise HTTPException(
                status_code=502,
                detail=error_payload(
                    "AI_EMPTY_RESPONSE",
                    "لم يتمكن المساعد الذكي من توليد إجابة حالياً.",
                ),
            )

        # حفظ السؤال والإجابة في قاعدة البيانات مرتبطة بـ student_id
        record = ChatHistory(
            student_id=student_id,
            user_question=question,
            ai_response=ai_answer,
        )
        self.session.add(record)
        await self.session.commit()
        await self.session.refresh(record)

        return ChatResponse(
            status="success",
            message_id=record.id,
            question=question,
            response=ai_answer,
            disclaimer=ASSISTANT_DISCLAIMER,
            created_at=record.created_at,
        )

    async def get_student_history(
        self,
        *,
        student_id: UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> ChatHistoryListResponse:
        count_stmt = select(func.count(ChatHistory.id)).where(
            ChatHistory.student_id == student_id
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        offset = (page - 1) * page_size
        stmt = (
            select(ChatHistory)
            .where(ChatHistory.student_id == student_id)
            .order_by(ChatHistory.created_at.desc())
            .limit(page_size)
            .offset(offset)
        )
        rows = (await self.session.execute(stmt)).scalars().all()

        items = [
            ChatHistoryItem(
                id=row.id,
                user_question=row.user_question,
                ai_response=row.ai_response,
                created_at=row.created_at,
            )
            for row in rows
        ]
        return ChatHistoryListResponse(items=items, total=total)
