import unittest

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import settings
from app.main import app


class WebSocketSecurityTests(unittest.TestCase):
    def close_code(self, origin: str) -> int:
        with self.assertRaises(WebSocketDisconnect) as caught:
            with TestClient(app).websocket_connect("/api/v1/ws", headers={"Origin": origin}):
                pass
        return caught.exception.code

    def test_anonymous_is_asked_to_sign_in(self):
        self.assertEqual(self.close_code(settings.cors_origins[0]), 4401)

    def test_foreign_origin_is_refused(self):
        self.assertEqual(self.close_code("https://evil.example"), 4403)


if __name__ == "__main__":
    unittest.main()
