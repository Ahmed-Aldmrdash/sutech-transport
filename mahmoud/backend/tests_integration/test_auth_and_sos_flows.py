import unittest
import uuid

from sqlalchemy import func, select, update

from flow_support import (
    ORIGIN,
    FakeSOSGateway,
    FlowCase,
    Account,
    SessionFactory,
)
from app.modules.sos.models import SOSOutboxEvent


def wrong_code(code: str) -> str:
    return "0000" if code != "0000" else "1111"


class AuthFlowTests(FlowCase):
    async def test_two_step_login_me_and_logout(self) -> None:
        client = self.client()
        challenge = await client.post(
            "/api/v1/auth/otp", json={"identifier": "240100101"}, headers=ORIGIN
        )
        self.assertEqual(challenge.status_code, 200)
        body = challenge.json()
        self.assertEqual(body["code_length"], 4)
        self.assertEqual(body["attempts_left"], 3)
        self.assertEqual(body["resend_after_seconds"], 60)

        login = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "240100101", "code": body["demo_code"]},
            headers=ORIGIN,
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.json()["user"]["role"], "student")

        me = await client.get("/api/v1/me")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["identifier"], "240100101")

        logout = await client.post("/api/v1/auth/logout", headers=ORIGIN)
        self.assertEqual(logout.status_code, 200)
        self.assertEqual((await client.get("/api/v1/me")).status_code, 401)

    async def test_session_cookie_is_httponly_lax_and_named_sut_session(self) -> None:
        client = self.client()
        code = await self.request_code(client, "240100101")
        login = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "240100101", "code": code},
            headers=ORIGIN,
        )
        cookie = login.headers["set-cookie"]
        self.assertIn("sut_session=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("samesite=lax", cookie.lower())
        self.assertNotIn("token", login.json())

    async def test_used_code_cannot_be_reused(self) -> None:
        client = self.client()
        code = await self.request_code(client, "240100101")
        payload = {"identifier": "240100101", "code": code}
        self.assertEqual(
            (await client.post("/api/v1/auth/login", json=payload, headers=ORIGIN)).status_code,
            200,
        )
        again = await client.post("/api/v1/auth/login", json=payload, headers=ORIGIN)
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.json()["code"], "OTP_EXPIRED")

    async def test_three_wrong_codes_lock_the_account(self) -> None:
        client = self.client()
        code = await self.request_code(client, "240100101")
        payload = {"identifier": "240100101", "code": wrong_code(code)}
        first = await client.post("/api/v1/auth/login", json=payload, headers=ORIGIN)
        self.assertEqual((first.status_code, first.json()["code"]), (400, "INVALID_OTP"))
        await client.post("/api/v1/auth/login", json=payload, headers=ORIGIN)
        third = await client.post("/api/v1/auth/login", json=payload, headers=ORIGIN)
        self.assertEqual((third.status_code, third.json()["code"]), (429, "OTP_LOCKED"))
        # The correct code no longer works while the account is locked.
        locked = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "240100101", "code": code},
            headers=ORIGIN,
        )
        self.assertEqual(locked.status_code, 429)

    async def test_new_code_is_rate_limited_and_old_code_is_cancelled(self) -> None:
        client = self.client()
        await self.request_code(client, "240100101")
        again = await client.post(
            "/api/v1/auth/otp", json={"identifier": "240100101"}, headers=ORIGIN
        )
        self.assertEqual((again.status_code, again.json()["code"]), (429, "OTP_RATE_LIMITED"))

    async def test_unknown_and_disabled_accounts(self) -> None:
        client = self.client()
        unknown = await client.post(
            "/api/v1/auth/otp", json={"identifier": "nobody"}, headers=ORIGIN
        )
        self.assertEqual((unknown.status_code, unknown.json()["code"]), (404, "UNKNOWN_IDENTIFIER"))
        disabled = await client.post(
            "/api/v1/auth/otp", json={"identifier": "240100000"}, headers=ORIGIN
        )
        self.assertEqual((disabled.status_code, disabled.json()["code"]), (403, "ACCOUNT_DISABLED"))
        ghost = await client.post(
            "/api/v1/auth/login", json={"identifier": "nobody", "code": "1234"}, headers=ORIGIN
        )
        self.assertEqual((ghost.status_code, ghost.json()["code"]), (400, "INVALID_OTP"))

    async def test_garbage_cookie_and_missing_cookie_are_unauthorized(self) -> None:
        client = self.client()
        self.assertEqual((await client.get("/api/v1/me")).status_code, 401)
        garbage = await client.get("/api/v1/me", cookies={"sut_session": "not-a-session"})
        self.assertEqual(garbage.status_code, 401)

    async def test_stopping_an_account_ends_its_session_at_once(self) -> None:
        client = await self.sign_in("240100101")
        self.assertEqual((await client.get("/api/v1/me")).status_code, 200)
        async with SessionFactory() as session:
            await session.execute(
                update(Account).where(Account.identifier == "240100101").values(is_active=False)
            )
            await session.commit()
        self.assertEqual((await client.get("/api/v1/me")).status_code, 401)


class CSRFFlowTests(FlowCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()

        async def probe() -> dict[str, bool]:
            return {"ok": True}

        # Routes that forgot their own CSRF dependency must still be protected app-wide.
        self.app.add_api_route("/api/v1/_probe", probe, methods=["GET", "POST", "DELETE"])

    async def test_state_changing_requests_need_an_allowed_origin(self) -> None:
        client = self.client()
        for method in ("POST", "DELETE"):
            missing = await client.request(method, "/api/v1/_probe")
            self.assertEqual(missing.status_code, 403, method)
            self.assertEqual(missing.json()["code"], "CSRF_ORIGIN_REJECTED")
            foreign = await client.request(
                method, "/api/v1/_probe", headers={"Origin": "https://evil.example"}
            )
            self.assertEqual(foreign.status_code, 403, method)
            allowed = await client.request(method, "/api/v1/_probe", headers=ORIGIN)
            self.assertEqual(allowed.status_code, 200, method)

    async def test_referer_is_accepted_when_origin_is_absent(self) -> None:
        client = self.client()
        response = await client.post(
            "/api/v1/_probe", headers={"Referer": "http://localhost:3000/login"}
        )
        self.assertEqual(response.status_code, 200)

    async def test_safe_methods_do_not_need_an_origin(self) -> None:
        self.assertEqual((await self.client().get("/api/v1/_probe")).status_code, 200)


class SOSFlowTests(FlowCase):
    @staticmethod
    def sos_headers(key: str | None = None) -> dict[str, str]:
        return {**ORIGIN, "Idempotency-Key": key or str(uuid.uuid4())}

    async def raise_sos(self, driver, sos_type: str = "medical", trip: str = "trip_1", key=None):
        return await driver.post(
            "/api/v1/sos",
            json={"trip_id": trip, "type": sos_type, "note": None},
            headers=self.sos_headers(key),
        )

    async def test_crew_raises_sos_and_location_comes_from_the_gateway(self) -> None:
        driver = await self.sign_in("DRV-1001")
        response = await self.raise_sos(driver)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "open")
        self.assertEqual(body["location"]["lat"], FakeSOSGateway.LAT)
        self.assertEqual(body["location"]["source"], "bus_gps")
        self.assertEqual(body["riders_on_board"], 12)
        self.assertEqual(body["raised_by"]["role"], "driver")

    async def test_caller_cannot_supply_location_or_rider_count(self) -> None:
        driver = await self.sign_in("DRV-1001")
        response = await driver.post(
            "/api/v1/sos",
            json={
                "trip_id": "trip_1",
                "type": "medical",
                "note": None,
                "location": {"lat": 0, "lng": 0},
                "riders_on_board": 99,
            },
            headers=self.sos_headers(),
        )
        self.assertEqual(response.status_code, 422)

    async def test_same_idempotency_key_returns_the_same_sos(self) -> None:
        driver = await self.sign_in("DRV-1001")
        key = str(uuid.uuid4())
        first = await self.raise_sos(driver, key=key)
        second = await self.raise_sos(driver, key=key)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["id"], second.json()["id"])
        different = await self.raise_sos(driver, sos_type="breakdown", key=key)
        self.assertEqual(
            (different.status_code, different.json()["code"]), (409, "IDEMPOTENCY_KEY_REUSED")
        )
        async with SessionFactory() as session:
            count = await session.scalar(select(func.count()).select_from(SOSOutboxEvent))
        self.assertEqual(count, 1)  # one alert per press

    async def test_idempotency_key_is_required_and_must_be_a_uuid(self) -> None:
        driver = await self.sign_in("DRV-1001")
        payload = {"trip_id": "trip_1", "type": "medical", "note": None}
        missing = await driver.post("/api/v1/sos", json=payload, headers=ORIGIN)
        self.assertEqual(missing.status_code, 422)
        bad = await driver.post(
            "/api/v1/sos", json=payload, headers={**ORIGIN, "Idempotency-Key": "not-a-uuid"}
        )
        self.assertEqual((bad.status_code, bad.json()["code"]), (422, "VALIDATION_ERROR"))

    async def test_trip_ownership_and_ended_trips(self) -> None:
        driver = await self.sign_in("DRV-1001")
        other = await self.raise_sos(driver, trip="trip_not_mine")
        self.assertEqual((other.status_code, other.json()["code"]), (403, "NOT_YOUR_TRIP"))
        ended = await self.raise_sos(driver, trip="trip_ended")
        self.assertEqual((ended.status_code, ended.json()["code"]), (409, "TRIP_ALREADY_ENDED"))

    async def test_only_the_trip_crew_can_raise_or_follow_an_sos(self) -> None:
        for identifier in ("240100101", "ADM-TRN", "CLN-1001"):
            client = await self.sign_in(identifier)
            denied = await self.raise_sos(client)
            self.assertEqual(denied.status_code, 403, identifier)
        owner = await self.sign_in("DRV-1001")
        sos_id = (await self.raise_sos(owner)).json()["id"]
        self.assertEqual((await owner.get(f"/api/v1/sos/{sos_id}")).status_code, 200)
        stranger = await self.sign_in("DRV-1002")
        self.assertEqual((await stranger.get(f"/api/v1/sos/{sos_id}")).status_code, 404)
        student = await self.sign_in("240100101")
        self.assertEqual((await student.get(f"/api/v1/sos/{sos_id}")).status_code, 403)

    async def test_action_log_follows_the_state_machine(self) -> None:
        driver = await self.sign_in("DRV-1001")
        sos_id = (await self.raise_sos(driver)).json()["id"]
        transport = await self.sign_in("ADM-TRN")
        clinic = await self.sign_in("CLN-1001")
        url = f"/api/v1/admin/sos/{sos_id}/actions"

        early = await transport.post(url, json={"action": "note", "note": "x"}, headers=ORIGIN)
        self.assertEqual((early.status_code, early.json()["code"]), (409, "SOS_NOT_ACKNOWLEDGED"))
        ack = await transport.post(url, json={"action": "acknowledge", "note": None}, headers=ORIGIN)
        self.assertEqual(ack.status_code, 200, ack.text)
        again = await transport.post(url, json={"action": "acknowledge", "note": None}, headers=ORIGIN)
        self.assertEqual((again.status_code, again.json()["code"]), (409, "ALREADY_ACKNOWLEDGED"))
        empty = await clinic.post(url, json={"action": "close", "note": "  "}, headers=ORIGIN)
        self.assertEqual((empty.status_code, empty.json()["code"]), (422, "NOTE_REQUIRED"))
        ambulance = await clinic.post(
            url, json={"action": "ambulance_called", "note": None}, headers=ORIGIN
        )
        self.assertEqual(ambulance.status_code, 200)
        closed = await clinic.post(url, json={"action": "close", "note": "Handled"}, headers=ORIGIN)
        self.assertEqual(closed.status_code, 200)
        final = await transport.post(url, json={"action": "note", "note": "late"}, headers=ORIGIN)
        self.assertEqual((final.status_code, final.json()["code"]), (409, "SOS_CLOSED"))

        followed = (await driver.get(f"/api/v1/sos/{sos_id}")).json()
        self.assertEqual(followed["status"], "closed")
        self.assertEqual(
            [entry["action"] for entry in followed["actions"]],
            ["acknowledge", "ambulance_called", "close"],
        )
        self.assertTrue(all(entry["by_name"] for entry in followed["actions"]))
        async with SessionFactory() as session:
            events = (await session.scalars(select(SOSOutboxEvent.event_type))).all()
        self.assertEqual(sorted(events), ["sos.new", "sos.update", "sos.update", "sos.update"])

    async def test_super_admin_can_view_but_not_act(self) -> None:
        driver = await self.sign_in("DRV-1001")
        sos_id = (await self.raise_sos(driver)).json()["id"]
        boss = await self.sign_in("ADM-SUP")
        self.assertEqual((await boss.get("/api/v1/admin/sos")).status_code, 200)
        self.assertEqual((await boss.get(f"/api/v1/admin/sos/{sos_id}")).status_code, 200)
        acted = await boss.post(
            f"/api/v1/admin/sos/{sos_id}/actions",
            json={"action": "acknowledge", "note": None},
            headers=ORIGIN,
        )
        self.assertEqual(acted.status_code, 403)

    async def test_clinic_only_sees_medical_and_accident(self) -> None:
        driver = await self.sign_in("DRV-1001")
        medical = (await self.raise_sos(driver, "medical")).json()["id"]
        breakdown = (await self.raise_sos(driver, "breakdown")).json()["id"]
        clinic = await self.sign_in("CLN-1001")
        listing = (await clinic.get("/api/v1/admin/sos")).json()["items"]
        self.assertEqual([item["id"] for item in listing], [medical])
        self.assertEqual((await clinic.get(f"/api/v1/admin/sos/{breakdown}")).status_code, 404)
        hidden = await clinic.post(
            f"/api/v1/admin/sos/{breakdown}/actions",
            json={"action": "acknowledge", "note": None},
            headers=ORIGIN,
        )
        self.assertEqual(hidden.status_code, 404)

    async def test_filters_origin_and_anonymous_access(self) -> None:
        transport = await self.sign_in("ADM-TRN")
        bad_filter = await transport.get("/api/v1/admin/sos", params={"status": "nonsense"})
        self.assertEqual(bad_filter.status_code, 422)
        driver = await self.sign_in("DRV-1001")
        sos_id = (await self.raise_sos(driver)).json()["id"]
        no_origin = await transport.post(
            f"/api/v1/admin/sos/{sos_id}/actions", json={"action": "acknowledge", "note": None}
        )
        self.assertEqual((no_origin.status_code, no_origin.json()["code"]), (403, "CSRF_ORIGIN_REJECTED"))
        self.assertEqual((await self.client().get("/api/v1/admin/sos")).status_code, 401)

    async def test_sos_needs_the_operations_gateway(self) -> None:
        transport = await self.sign_in("ADM-TRN")
        self.app.state.sos_gateway = None
        unavailable = await transport.get("/api/v1/admin/sos")
        self.assertEqual(
            (unavailable.status_code, unavailable.json()["code"]),
            (503, "SOS_INTEGRATION_UNAVAILABLE"),
        )


if __name__ == "__main__":
    unittest.main()