import unittest
import uuid
from datetime import datetime, timezone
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
        self.refreshes = 0

    def add(self, record):
        self.added.append(record)

    async def commit(self):
        self.commits += 1

    async def refresh(self, record):
        self.refreshes += 1
        record.id = uuid.uuid4()
        record.created_at = datetime.now(timezone.utc)


class AssistantServiceGuardTests(unittest.IsolatedAsyncioTestCase):
    async def ask(self, reply):
        FakeAIClient.reply = reply
        session = FakeSession()
        service = AssistantService(session)
        with patch.object(assistant_service.httpx, "AsyncClient", FakeAIClient):
            try:
                result = await service.ask_question(student_id=uuid.uuid4(), question="ما سعر الاشتراك؟")
            except HTTPException as exc:
                return session, None, exc
        return session, result, None

    async def test_error_status_is_not_saved_or_returned_as_answer(self):
        engine_text = "ملف الفهرس مش موجود. شغّل build_index.py الأول."
        session, result, exc = await self.ask(
            FakeAIResponse({"status": "error", "response": engine_text})
        )
        self.assertIsNone(result)
        self.assertIsNotNone(exc)
        self.assertEqual(exc.status_code, 503)
        self.assertEqual(exc.detail["code"], "AI_SERVICE_UNAVAILABLE")
        self.assertNotIn(engine_text, exc.detail["message"])
        self.assertEqual(session.added, [])
        self.assertEqual(session.commits, 0)

    async def test_success_status_is_saved_and_returned(self):
        session, result, exc = await self.ask(
            FakeAIResponse({"status": "success", "question": "q", "response": "الاشتراك ١٠٠٠ جنيه"})
        )
        self.assertIsNone(exc)
        self.assertEqual(result.response, "الاشتراك ١٠٠٠ جنيه")
        self.assertEqual(result.status, "success")
        self.assertEqual(len(session.added), 1)
        self.assertEqual(session.added[0].ai_response, "الاشتراك ١٠٠٠ جنيه")
        self.assertEqual(session.commits, 1)

    async def test_existing_non_200_path_unchanged(self):
        session, result, exc = await self.ask(FakeAIResponse({"status": "success"}, status_code=500))
        self.assertEqual(exc.status_code, 503)
        self.assertEqual(exc.detail["code"], "AI_SERVICE_UNAVAILABLE")
        self.assertEqual(session.commits, 0)

    async def test_existing_empty_answer_path_unchanged(self):
        session, result, exc = await self.ask(FakeAIResponse({"status": "success", "response": "  "}))
        self.assertEqual(exc.status_code, 502)
        self.assertEqual(exc.detail["code"], "AI_EMPTY_RESPONSE")
        self.assertEqual(session.commits, 0)


if __name__ == "__main__":
    unittest.main()