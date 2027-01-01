"""assistant.ask contract (agreement :730, openapi 367edcd) against the gateway. No network, no DB."""
import unittest
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.common.errors import error_payload
from app.modules.assistant import router as assistant_router
from app.modules.assistant import service as assistant_service
from app.modules.assistant.schemas import AskRequest, AskResponse
from app.modules.assistant.service import AssistantService


class FakeAIResponse:
    def __init__(self, payload, status_code=200):
        self._payload, self.status_code = payload, status_code

    def json(self):
        return self._payload


class FakeAIClient:
    reply = None
    sent = None

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *e):
        return False

    async def post(self, url, json=None, headers=None):
        FakeAIClient.sent = {"url": url, "json": json, "headers": headers}
        return FakeAIClient.reply


class FakeSession:
    def __init__(self):
        self.added, self.commits = [], 0

    def add(self, r):
        self.added.append(r)

    async def commit(self):
        self.commits += 1

    async def refresh(self, r):
        r.id = uuid.uuid4()
        r.created_at = datetime.now(timezone.utc)


def turns(n):
    return [{"role": "user" if i % 2 == 0 else "assistant", "text": f"t{i}"} for i in range(n)]


class AskSchemaTests(unittest.TestCase):
    def test_history_is_required(self):
        with self.assertRaises(ValidationError):
            AskRequest(question="q")

    def test_history_up_to_ten_turns(self):
        self.assertEqual(len(AskRequest(question="q", history=turns(10)).history), 10)
        with self.assertRaises(ValidationError):
            AskRequest(question="q", history=turns(11))

    def test_role_enum_and_text_limit(self):
        with self.assertRaises(ValidationError):
            AskRequest(question="q", history=[{"role": "system", "text": "x"}])
        with self.assertRaises(ValidationError):
            AskRequest(question="q", history=[{"role": "user", "text": "x" * 4001}])
        AskRequest(question="q", history=[{"role": "user", "text": "x" * 4000}])

    def test_question_bounds(self):
        AskRequest(question="ا" * 500, history=[])
        for bad in ("", "   ", "ا" * 501):
            with self.assertRaises(ValidationError):
                AskRequest(question=bad, history=[])

    def test_response_has_exactly_three_fields(self):
        with self.assertRaises(ValidationError):
            AskResponse(answer="a", sources=[], needs_office=False, response="a")
        self.assertEqual(
            set(AskResponse(answer="a", sources=["s"], needs_office=True).model_dump()),
            {"answer", "sources", "needs_office"},
        )


class AskServiceTests(unittest.IsolatedAsyncioTestCase):
    async def ask(self, reply, history=None, key="", context=None):
        FakeAIClient.reply = reply
        session = FakeSession()
        hist = AskRequest(question="q", history=history or []).history
        with patch.object(assistant_service.httpx, "AsyncClient", FakeAIClient), patch.object(
            assistant_service, "AI_INTERNAL_API_KEY", key
        ):
            try:
                out = await AssistantService(session).ask(
                    student_id=uuid.uuid4(), question="سعر الاشتراك؟", history=hist, student_context=context
                )
                return session, out, None
            except HTTPException as exc:
                return session, None, exc

    async def test_request_history_is_forwarded_as_given_not_read_from_db(self):
        h = turns(4)
        session, out, exc = await self.ask(
            FakeAIResponse({"answer": "a", "sources": ["s1"], "needs_office": False, "response": "a"}), h
        )
        self.assertIsNone(exc)
        self.assertEqual(FakeAIClient.sent["json"]["history"], h)
        self.assertEqual(FakeAIClient.sent["json"]["question"], "سعر الاشتراك؟")
        self.assertTrue(FakeAIClient.sent["url"].endswith("/chat"))

    async def test_student_context_key_omitted_when_unavailable_and_sent_when_given(self):
        ok = FakeAIResponse({"answer": "a", "sources": [], "needs_office": True})
        await self.ask(ok)
        self.assertNotIn("student_context", FakeAIClient.sent["json"])
        await self.ask(ok, context={"name": "x"})
        self.assertEqual(FakeAIClient.sent["json"]["student_context"], {"name": "x"})

    async def test_answer_sources_needs_office_passed_through(self):
        _, out, _ = await self.ask(FakeAIResponse({"answer": "a", "sources": ["x", "y"], "needs_office": True}))
        self.assertEqual((out.answer, out.sources, out.needs_office), ("a", ["x", "y"], True))

    async def test_falls_back_to_response_when_answer_missing(self):
        _, out, _ = await self.ask(FakeAIResponse({"response": "old", "sources": [], "needs_office": False}))
        self.assertEqual(out.answer, "old")

    async def test_bad_sources_or_flag_is_502(self):
        for bad in ({"answer": "a", "sources": "x", "needs_office": False},
                    {"answer": "a", "sources": [1], "needs_office": False},
                    {"answer": "a", "sources": [], "needs_office": "no"}):
            _, out, exc = await self.ask(FakeAIResponse(bad))
            self.assertEqual(exc.status_code, 502)
            self.assertEqual(exc.detail["code"], "AI_INVALID_RESPONSE")

    async def test_internal_key_header_and_default_port(self):
        await self.ask(FakeAIResponse({"answer": "a", "sources": [], "needs_office": False}), key="k")
        self.assertEqual(FakeAIClient.sent["headers"]["X-Internal-API-Key"], "k")
        self.assertIn(":8001", assistant_service.AI_SERVICE_URL) if "SUTECH_AI_SERVICE_URL" not in __import__("os").environ else None

    async def test_engine_error_not_saved_503(self):
        session, _, exc = await self.ask(FakeAIResponse({"status": "error"}, 200))
        self.assertEqual(exc.status_code, 503)
        self.assertEqual(session.added, [])


class AskRouteTests(unittest.TestCase):
    def client(self, allowed=True):
        app = FastAPI()
        app.include_router(assistant_router.router)
        sid = uuid.uuid4()
        calls = {}

        async def fake_student():
            return sid

        async def fake_limit(student_id=None):
            if not allowed:
                raise HTTPException(429, detail=error_payload("RATE_LIMITED", "x"))
            return sid

        class Svc:
            async def ask(self, **kw):
                calls.update(kw)
                return AskResponse(answer="a", sources=["s"], needs_office=False)

        app.dependency_overrides[assistant_router.get_current_student_id] = fake_student
        app.dependency_overrides[assistant_router.enforce_assistant_rate_limit] = fake_limit
        app.dependency_overrides[assistant_router.get_assistant_service] = lambda: Svc()
        return TestClient(app), calls, sid

    def test_post_assistant_ask_shape(self):
        c, calls, sid = self.client()
        r = c.post("/assistant/ask", json={"question": "q", "history": turns(2)})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"answer": "a", "sources": ["s"], "needs_office": False})
        self.assertEqual(calls["student_id"], sid)
        self.assertEqual(len(calls["history"]), 2)

    def test_validation_422_and_old_path_gone(self):
        c, _, _ = self.client()
        self.assertEqual(c.post("/assistant/ask", json={"question": "q"}).status_code, 422)
        self.assertEqual(c.post("/chat", json={"question": "q"}).status_code, 404)

    def test_rate_limited_is_429(self):
        c, _, _ = self.client(allowed=False)
        r = c.post("/assistant/ask", json={"question": "q", "history": []})
        self.assertEqual(r.status_code, 429)

    def test_operation_id_and_roles_match_contract(self):
        from app.security.permissions import ENDPOINT_ROLES
        self.assertEqual(set(ENDPOINT_ROLES["assistant.ask"]), {"student"})
        app = FastAPI(); app.include_router(assistant_router.router)
        self.assertEqual(app.openapi()["paths"]["/assistant/ask"]["post"]["operationId"], "assistant.ask")


if __name__ == "__main__":
    unittest.main()
