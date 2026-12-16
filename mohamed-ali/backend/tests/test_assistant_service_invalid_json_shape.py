import unittest
import uuid
from unittest.mock import patch

from fastapi import HTTPException

from app.modules.assistant import service as assistant_service
from app.modules.assistant.service import AssistantService


class FakeAIResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class FakeAIClient:

    reply = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def post(self, *args, **kwargs):
        return FakeAIClient.reply


class FakeSession:

    def __init__(self):
        self.added = []
        self.commits = 0

    def add(self, record):
        self.added.append(record)

    async def commit(self):
        self.commits += 1

    async def refresh(self, record):
        pass


class InvalidJsonShapeTests(unittest.IsolatedAsyncioTestCase):
    async def ask_with_payload(self, payload):
        FakeAIClient.reply = FakeAIResponse(payload)
        session = FakeSession()
        service = AssistantService(session)
        with patch.object(assistant_service.httpx, "AsyncClient", FakeAIClient):
            with self.assertRaises(HTTPException) as caught:
                await service.ask_question(student_id=uuid.uuid4(), question="سؤال")
        return session, caught.exception

    async def check_rejected(self, payload):
        session, exc = await self.ask_with_payload(payload)
        self.assertEqual(exc.status_code, 502)
        self.assertEqual(exc.detail["code"], "AI_INVALID_RESPONSE")
        self.assertEqual(session.added, [])
        self.assertEqual(session.commits, 0)

    async def test_list_reply_is_rejected(self):
        await self.check_rejected(["a"])

    async def test_null_reply_is_rejected(self):
        await self.check_rejected(None)

    async def test_text_reply_is_rejected(self):
        await self.check_rejected("text")


if __name__ == "__main__":
    unittest.main()