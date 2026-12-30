import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.config import Settings


class AssistantEnvConfigTests(unittest.TestCase):
    def test_settings_loads_ai_url_and_internal_key_from_env_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                "SUTECH_AI_SERVICE_URL=http://127.0.0.1:8001/\n"
                "SUTECH_AI_INTERNAL_API_KEY=test-shared-secret\n",
                encoding="utf-8",
            )
            with patch.dict("os.environ", {}, clear=True):
                loaded = Settings(_env_file=env_path)
            self.assertEqual(loaded.ai_service_url, "http://127.0.0.1:8001/")
            self.assertEqual(loaded.ai_internal_api_key, "test-shared-secret")


if __name__ == "__main__":
    unittest.main()
