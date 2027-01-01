from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator


ASSISTANT_DISCLAIMER = "المساعد الذكي قد يخطئ، المرجع النهائي هو إدارة النقل."


class ChatRequest(BaseModel):
    """طلب إرسال سؤال للمساعد الذكي (POST /api/v1/chat)."""

    question: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="نص سؤال الطالب بالعربية أو الإنجليزية",
    )

    @field_validator("question")
    @classmethod
    def strip_and_validate_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Question must not be empty.")
        return cleaned


class HistoryTurn(BaseModel):
    """دور سابق في المحادثة كما يرسله التطبيق (agreement :730، openapi assistant.ask)."""

    role: Literal["user", "assistant"]
    text: str = Field(..., max_length=4000)


class AskRequest(BaseModel):
    """POST /assistant/ask: السؤال وآخر 10 أدوار (5 أسئلة وردودها) على الأكثر، والتاريخ يأتي من جسم الطلب."""

    question: str = Field(..., min_length=1, max_length=500)
    history: list[HistoryTurn] = Field(..., max_length=10)

    @field_validator("question")
    @classmethod
    def strip_and_validate_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Question must not be empty.")
        return cleaned


class AskResponse(BaseModel):
    """استجابة assistant.ask بالضبط: لا حقول إضافية."""

    model_config = ConfigDict(extra="forbid")

    answer: str
    sources: list[str]
    needs_office: bool


class ChatResponse(BaseModel):
    """استجابة المساعد الذكي للطالب متوافقة مع عقد AI Service وعقد SUtech."""

    status: Literal["success"] = "success"
    message_id: UUID
    question: str
    response: str
    disclaimer: str = ASSISTANT_DISCLAIMER
    created_at: AwareDatetime


class ChatHistoryItem(BaseModel):
    """عنصر واحد في سجل محادثات الطالب السابقة."""

    id: UUID
    user_question: str
    ai_response: str
    created_at: AwareDatetime


class ChatHistoryListResponse(BaseModel):
    """قائمة سجل محادثات الطالب مع الترقيم."""

    items: list[ChatHistoryItem]
    total: int = Field(ge=0)