"""Parent access is limited to children linked to the signed-in guardian."""

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def require_linked_child(session: AsyncSession, guardian_id, student_id: uuid.UUID) -> None:
    from app.modules.subscriptions.router import GuardianStudentLink

    link = await session.scalar(
        select(GuardianStudentLink.id).where(
            GuardianStudentLink.guardian_account_id == guardian_id,
            GuardianStudentLink.student_account_id == student_id,
        ).limit(1)
    )
    if link is None:
        raise HTTPException(
            status_code=403,
            detail={"code": "NOT_YOUR_CHILD", "message": "This student is not linked to your account"},
        )
