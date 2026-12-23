"""Import smoke tests: modules load with the declared requirements.

No network, database, AI or PDF rendering. A failure here is a missing
dependency or a system library, not a logic bug. The reports test also
shows whether weasyprint's system libraries load on the machine.
"""
import importlib
import unittest


class ImportSmokeTests(unittest.TestCase):
    def test_assistant_router_imports(self):
        importlib.import_module("app.modules.assistant.router")

    def test_reports_router_imports(self):
        importlib.import_module("app.modules.reports.router")

    def test_app_main_imports(self):
        importlib.import_module("app.main")


if __name__ == "__main__":
    unittest.main()
