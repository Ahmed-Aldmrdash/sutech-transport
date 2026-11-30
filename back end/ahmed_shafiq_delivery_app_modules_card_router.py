from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.card.service import my_card
from app.modules.subscriptions.common import CurrentUser, get_lang, require_roles

router = APIRouter(tags=["card"])
student_only = require_roles("student")


@router.get("/card/me")
async def get_my_card(
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
):
    return await my_card(session, user.id, lang)
