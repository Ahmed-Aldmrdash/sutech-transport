"""Overview contract (openapi 367edcd sg.overview / ops.overview). Uses a FAKE provider: it proves the shapes,
auth operations, date rule and derivations, not any real data."""
import unittest
import uuid
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.exceptions import HTTPException as SHE

from app.common.errors import http_exception_handler, validation_exception_handler
from app.modules.stats import overview_router as ovr
from app.modules.stats.overview_schemas import (
    OfficeQueues, OpsOverviewResponse, OverviewEmergency, OverviewEvent, OverviewLine, SgOverviewResponse,
)
from app.modules.stats.overview_service import DayInfo, OverviewService
from app.security.permissions import ENDPOINT_ROLES

CAIRO = ZoneInfo("Africa/Cairo")
NOW = datetime(2026, 11, 29, 23, 40, tzinfo=CAIRO)
LINE = {"line_id": "l1", "code": "LN-04", "name": "المعادي"}


def line(status="in_progress", sub=10, rode=6, ng=2, ab=1, delay=None):
    return OverviewLine(line=LINE, bus={"plate": "ABC 123", "bus_type": "coaster", "driver_name": "x"},
                        replaced=False, status=status, subscribers=sub, rode=rode, not_going=ng, absent=ab,
                        delay_minutes=delay)


class FakeProvider:
    def __init__(self, lines, service_day=True):
        self._lines, self._sd = lines, service_day

    async def day_info(self, day):
        return DayInfo(self._sd, date(2026, 11, 26))

    async def lines(self, day):
        return self._lines

    async def emergencies(self, day):
        return [OverviewEmergency(sos_id="s1", type="medical", status="open", line=LINE, raised_at=NOW)]

    async def events(self, day):
        return [OverviewEvent(event_id="e1", reference="EV-1", kind="open_day", title="t", status="confirmed",
                              departs_at="2026-11-29T08:00", destination="d", students_count=3, buses=1)]

    async def violations_new(self, day):
        return 4

    async def queues(self):
        return OfficeQueues(emergencies_open=1, gps_offline=2, requests_new=3, complaints_new=4, events_waiting=5)


class SchemaShape(unittest.TestCase):
    def test_top_level_keys_match_openapi(self):
        sg = {"date", "is_today", "is_service_day", "previous_service_day", "generated_at", "totals", "lines",
              "emergencies", "events", "violations_new"}
        self.assertEqual(set(SgOverviewResponse.model_fields), sg)
        self.assertEqual(set(OpsOverviewResponse.model_fields), sg | {"queues"})
        self.assertEqual(set(OfficeQueues.model_fields),
                         {"emergencies_open", "gps_offline", "requests_new", "complaints_new", "events_waiting"})

    def test_strict_and_bounds(self):
        with self.assertRaises(ValidationError):
            OverviewLine(line=LINE, bus={"plate": "p", "bus_type": "van", "driver_name": "d"}, replaced=False,
                         status="ended", subscribers=0, rode=0, not_going=0, absent=0)
        with self.assertRaises(ValidationError):
            line(delay=0)  # openapi: delay_minutes is null or > 0
        with self.assertRaises(ValidationError):
            line(sub=-1)
        with self.assertRaises(ValidationError):
            OverviewLine(**{**line().model_dump(), "extra": 1})


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_totals_derived_and_shape(self):
        svc = OverviewService(FakeProvider([line("in_progress", 10, 6, 2, 1, 5), line("ended", 4, 4, 0, 0)]), NOW)
        out = await svc.sg_overview(None)
        self.assertEqual(out.totals.model_dump(), dict(lines=2, lines_running=1, lines_delayed=1, subscribers=14,
                                                       rode=10, not_going=2, absent=1))
        self.assertTrue(out.is_today)
        self.assertIsNone(out.previous_service_day)  # service day: no "previous"
        self.assertEqual(out.date, date(2026, 11, 29))

    async def test_previous_service_day_only_on_non_service_day(self):
        out = await OverviewService(FakeProvider([], service_day=False), NOW).sg_overview(None)
        self.assertEqual(out.previous_service_day, date(2026, 11, 26))
        self.assertEqual(out.totals.lines, 0)

    async def test_ops_adds_queues(self):
        out = await OverviewService(FakeProvider([line()]), NOW).ops_overview(None)
        self.assertEqual(out.queues.gps_offline, 2)

    async def test_date_rule(self):
        svc = OverviewService(FakeProvider([line()]), NOW)
        ok = await svc.sg_overview(date(2026, 10, 29))  # exactly 31 days back
        self.assertFalse(ok.is_today)
        for bad in (date(2026, 10, 28), date(2026, 11, 30)):
            with self.assertRaises(Exception) as cm:
                await svc.sg_overview(bad)
            self.assertEqual(cm.exception.status_code, 422)
            self.assertEqual(cm.exception.detail["code"], "DATE_INVALID")

    async def test_today_uses_cairo_not_utc(self):
        late = datetime(2026, 11, 29, 23, 50, tzinfo=timezone.utc)  # 01:50 on the 30th in Cairo
        out = await OverviewService(FakeProvider([]), late).sg_overview(None)
        self.assertEqual(out.date, date(2026, 11, 30))


class RouteTests(unittest.TestCase):
    def client(self):
        app = FastAPI()
        app.add_exception_handler(SHE, http_exception_handler)
        app.add_exception_handler(RequestValidationError, validation_exception_handler)
        app.include_router(ovr.router)
        app.dependency_overrides[ovr.get_overview_provider] = lambda: FakeProvider([line()])
        return app, TestClient(app)

    def test_roles_match_contract(self):
        self.assertEqual(set(ENDPOINT_ROLES["sg.overview"]), {"super_admin", "secretary_general"})
        self.assertEqual(set(ENDPOINT_ROLES["ops.overview"]), {"super_admin", "transport_admin"})

    def test_operation_ids_and_paths(self):
        app, _ = self.client()
        paths = app.openapi()["paths"]
        self.assertEqual(paths["/admin/sg/overview"]["get"]["operationId"], "sg.overview")
        self.assertEqual(paths["/admin/overview"]["get"]["operationId"], "ops.overview")

    def test_without_session_both_routes_are_401(self):
        _, c = self.client()
        for path in ("/admin/sg/overview", "/admin/overview"):
            r = c.get(path)
            self.assertEqual(r.status_code, 401, r.text)

    def test_default_provider_names_its_missing_sources(self):
        """The default provider is the draft one; sources nobody owns yet answer 503, never an empty list."""
        import asyncio
        from datetime import date as _d
        from fastapi import HTTPException
        from app.modules.stats.draft_overview import DraftOverviewProvider

        prov = ovr.get_overview_provider(session=None)
        self.assertIsInstance(prov, DraftOverviewProvider)
        for name, args in (("emergencies", (_d(2026, 11, 10),)), ("events", (_d(2026, 11, 10),)),
                           ("violations_new", (_d(2026, 11, 10),)), ("queues", ())):
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(getattr(prov, name)(*args))
            self.assertEqual((cm.exception.status_code, cm.exception.detail["code"]), (503, "OVERVIEW_SOURCE_MISSING"))

    def _open_guards(self):
        app, c = self.client()
        app.dependency_overrides[ovr.sg_guard] = lambda: None  # role guard replaced by a stub
        app.dependency_overrides[ovr.ops_guard] = lambda: None
        return app, c

    def test_bad_date_param_is_422_envelope(self):
        _, c = self._open_guards()
        r = c.get("/admin/sg/overview?date=nope")
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["code"], "VALIDATION_ERROR")

    def test_200_body_has_exactly_the_contract_keys(self):
        _, c = self._open_guards()
        for path, extra in (("/admin/sg/overview", set()), ("/admin/overview", {"queues"})):
            r = c.get(path)
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertEqual(set(body), set(SgOverviewResponse.model_fields) | extra)
            self.assertEqual(set(body["lines"][0]), {"line", "bus", "replaced", "status", "subscribers", "rode",
                                                     "not_going", "absent", "delay_minutes"})


if __name__ == "__main__":
    unittest.main()
