"""A parent only reaches children linked to the signed-in account."""

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.security.guardian import require_linked_child


def test_unlinked_student_is_refused():
    session = AsyncMock()
    session.scalar.return_value = None
    with pytest.raises(HTTPException) as exc:
        asyncio.run(require_linked_child(session, uuid.uuid4(), uuid.uuid4()))
    assert exc.value.status_code == 403


def test_linked_student_is_allowed():
    session = AsyncMock()
    session.scalar.return_value = uuid.uuid4()
    asyncio.run(require_linked_child(session, uuid.uuid4(), uuid.uuid4()))
