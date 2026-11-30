import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import HTTPException

from app.modules.auth.security import (
    generate_otp,
    generate_session_token,
    hash_otp,
    hash_session_token,
    mask_phone,
    verify_otp,
)
from app.modules.sos.service import get_crew_sos


class AuthSecurityTests(unittest.TestCase):
    def test_otp_is_four_digits_and_keeps_leading_zeroes(self) -> None:
        code = generate_otp()
        self.assertEqual(len(code), 4)
        self.assertTrue(code.isdigit())

    def test_otp_hash_accepts_only_the_matching_code(self) -> None:
        hashed = hash_otp("240100101", "0123", "test-secret")
        self.assertTrue(verify_otp("240100101", "0123", hashed, "test-secret"))
        self.assertFalse(verify_otp("240100101", "9999", hashed, "test-secret"))
        self.assertFalse(verify_otp("240100102", "0123", hashed, "test-secret"))

    def test_session_cookie_token_is_not_stored_as_its_hash(self) -> None:
        token = generate_session_token()
        self.assertGreaterEqual(len(token), 40)
        self.assertNotEqual(hash_session_token(token), token)
        self.assertEqual(len(hash_session_token(token)), 64)

    def test_phone_mask_keeps_only_the_first_and_last_three_digits(self) -> None:
        self.assertEqual(mask_phone("01000001001"), "010•••••001")


def make_sos_report():
    return SimpleNamespace(
        id=uuid4(),
        type="medical",
        status="open",
        note="Test report",
        trip_id="trip-1",
        line_id="line-1",
        bus_id="bus-1",
        raised_by_id=str(uuid4()),
        raised_by_role="driver",
        raised_by_name="Driver",
        location_lat=None,
        location_lng=None,
        location_fix_at=None,
        riders_on_board=1,
        created_at=datetime.now(UTC),
        actions=[],
    )


class SOSCrewAccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_report_owner_can_read_own_report(self) -> None:
        report = make_sos_report()
        actor = SimpleNamespace(id=report.raised_by_id, role="driver")
        session = SimpleNamespace(scalar=AsyncMock(return_value=report))

        result = await get_crew_sos(
            session,
            actor=actor,
            sos_id=str(report.id),
        )

        self.assertEqual(result["id"], str(report.id))

    async def test_other_crew_member_on_same_trip_gets_not_found(self) -> None:
        report = make_sos_report()
        actor = SimpleNamespace(id=uuid4(), role="supervisor")
        session = SimpleNamespace(scalar=AsyncMock(return_value=report))

        with self.assertRaises(HTTPException) as raised:
            await get_crew_sos(
                session,
                actor=actor,
                sos_id=str(report.id),
            )

        self.assertEqual(raised.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
