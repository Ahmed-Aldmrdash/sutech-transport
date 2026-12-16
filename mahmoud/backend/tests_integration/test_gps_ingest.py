import json
import time
import unittest

from sqlalchemy import func, select, update

from flow_support import FlowCase, SessionFactory
from app.modules.gps.models import GPSDevice
from app.modules.gps.service import derive_device_secret
from app.security.gps import GPS_INGEST_PATH, sign_gps_request
from app.security.nonces import SecurityNonce

URL = GPS_INGEST_PATH
POINT = {"lat": 30.0, "lng": 31.0, "heading": 90, "speed_kmh": 42.5, "recorded_at": "2026-11-22T10:00:00Z"}


def encode(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


def signed_headers(
    body: bytes,
    *,
    device_id: str = "gps_bus_3",
    nonce: str = "aBcDeFgHiJkLmNoP1",
    timestamp: int | None = None,
    key_version: int = 1,
) -> dict[str, str]:
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    signature = sign_gps_request(
        device_id=device_id,
        secret=derive_device_secret(device_id, key_version),
        method="POST",
        path=URL,
        timestamp=stamp,
        nonce=nonce,
        body=body,
    )
    return {
        "X-Device-Id": device_id,
        "X-Timestamp": stamp,
        "X-Nonce": nonce,
        "X-Signature": signature,
        "Content-Type": "application/json",
    }


class GPSIngestTests(FlowCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        async with SessionFactory() as session:
            session.add(GPSDevice(device_id="gps_bus_3", bus_id="bus_3", key_version=1, is_active=True))
            await session.commit()
        self.sink = self.app.state.gps_sink

    async def post(self, body: bytes, headers: dict[str, str]):
        # No browser Origin header: devices are not browsers.
        return await self.client().post(URL, content=body, headers=headers)

    async def test_signed_update_is_accepted_and_bus_comes_from_the_device_row(self) -> None:
        body = encode(POINT)
        response = await self.post(body, signed_headers(body))
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(len(self.sink.records), 1)
        bus_id, point = self.sink.records[0]
        self.assertEqual(bus_id, "bus_3")
        self.assertEqual(point.lat, 30.0)

    async def test_payload_cannot_choose_its_own_bus(self) -> None:
        body = encode({**POINT, "bus_id": "bus_99"})
        response = await self.post(body, signed_headers(body))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.sink.records, [])

    async def test_replayed_request_is_rejected(self) -> None:
        body = encode(POINT)
        headers = signed_headers(body)
        self.assertEqual((await self.post(body, headers)).status_code, 202)
        replay = await self.post(body, headers)
        self.assertEqual((replay.status_code, replay.json()["code"]), (401, "UNAUTHORIZED"))
        self.assertEqual(len(self.sink.records), 1)

    async def test_malformed_payload_does_not_burn_the_nonce(self) -> None:
        bad = encode({**POINT, "lat": 999})
        self.assertEqual((await self.post(bad, signed_headers(bad))).status_code, 422)
        good = encode(POINT)
        retry = await self.post(good, signed_headers(good))  # same nonce, valid body
        self.assertEqual(retry.status_code, 202, retry.text)

    async def test_tampered_stale_and_unsigned_requests_are_rejected(self) -> None:
        body = encode(POINT)
        tampered = await self.post(encode({**POINT, "lat": 31.0}), signed_headers(body))
        stale = await self.post(body, signed_headers(body, timestamp=int(time.time()) - 600))
        missing = await self.post(body, {"Content-Type": "application/json"})
        for response in (tampered, stale, missing):
            self.assertEqual((response.status_code, response.json()["code"]), (401, "UNAUTHORIZED"))
        self.assertEqual(self.sink.records, [])

    async def test_unknown_disabled_and_rotated_devices_are_rejected(self) -> None:
        body = encode(POINT)
        unknown = await self.post(body, signed_headers(body, device_id="gps_bus_404"))
        self.assertEqual(unknown.status_code, 401)

        old_key = signed_headers(body, nonce="rotatedNonce000001")
        async with SessionFactory() as session:
            await session.execute(update(GPSDevice).values(key_version=2))
            await session.commit()
        self.assertEqual((await self.post(body, old_key)).status_code, 401)
        new_key = signed_headers(body, nonce="rotatedNonce000002", key_version=2)
        self.assertEqual((await self.post(body, new_key)).status_code, 202)

        async with SessionFactory() as session:
            await session.execute(update(GPSDevice).values(is_active=False))
            await session.commit()
        later = signed_headers(body, nonce="disabledNonce00001", key_version=2)
        self.assertEqual((await self.post(body, later)).status_code, 401)

    async def test_browser_cookie_session_cannot_post_gps_and_csrf_guard_is_not_involved(self) -> None:
        body = encode(POINT)
        driver = await self.sign_in("DRV-1001")
        response = await driver.post(URL, content=body)  # cookie sent, but no device signature
        self.assertEqual((response.status_code, response.json()["code"]), (401, "UNAUTHORIZED"))

    async def test_nonce_is_stored_with_the_position(self) -> None:
        body = encode(POINT)
        await self.post(body, signed_headers(body))
        async with SessionFactory() as session:
            count = await session.scalar(
                select(func.count()).select_from(SecurityNonce).where(SecurityNonce.purpose == "gps")
            )
        self.assertEqual(count, 1)

    async def test_ingest_needs_the_storage_adapter(self) -> None:
        self.app.state.gps_sink = None
        body = encode(POINT)
        response = await self.post(body, signed_headers(body))
        self.assertEqual((response.status_code, response.json()["code"]), (503, "GPS_INTEGRATION_UNAVAILABLE"))


if __name__ == "__main__":
    unittest.main()