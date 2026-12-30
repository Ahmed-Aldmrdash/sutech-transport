"""Disposable PostgreSQL for functional tests on Windows, Linux and macOS."""
from __future__ import annotations

import importlib.util
import tempfile
import uuid
from pathlib import Path

from sqlalchemy.engine import make_url

HAVE_PG = any(importlib.util.find_spec(name) is not None for name in ("embedded_postgres", "pgserver"))


class TestPostgres:
    __test__ = False

    def __init__(self) -> None:
        if importlib.util.find_spec("embedded_postgres") is not None:
            import embedded_postgres

            path = Path(tempfile.gettempdir()) / f"suway-test-postgres-{uuid.uuid4().hex}"
            self.server = embedded_postgres.get_server(path, cleanup_mode="delete")
        else:
            import pgserver

            self.server = pgserver.get_server(tempfile.mkdtemp())

    @property
    def url(self):
        return make_url(self.server.get_uri()).set(drivername="postgresql+asyncpg")

    def cleanup(self) -> None:
        self.server.cleanup()
