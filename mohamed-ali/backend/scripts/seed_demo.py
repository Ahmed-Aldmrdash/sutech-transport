from __future__ import annotations

import asyncio
import json
import os
import uuid
from pathlib import Path
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

# Importing the API registers all feature models on the shared metadata.
import app.api.v1.router  # noqa: F401
from app.core.config import settings
from app.db.session import SessionFactory, engine
from app.modules.auth.models import Account
from app.modules.auth.service import normalize_identifier
from app.modules.operations.models import (
    Absence, AbsenceReason, AbsenceStatus, Bus, BusEventRequest, BusLivePosition, BusOwner, BusType, DelayReason,
    Driver, EventRequestStatus, Line, LineAssignment, RiderState, Stop,
    Trip, TripDelay, TripDirection, TripRider, TripStatus,
)
from app.modules.community.models import EventRegistrationWindow, EventStudentRegistration
from app.modules.sos.models import SOSReport
from app.modules.subscriptions.router import (
    ComplaintCategory,
    BookingWindow, GuardianStudentLink, LineChangeDuration, Payment,
    PaymentMethod, PaymentSetting, PaymentStatus, Request, RequestActor,
    RequestKind, RequestStatus, Subscription, SubscriptionStatus, Term, Violation,
    ViolationStatus,
)
from app.modules.assistant.models import ChatHistory

UTC = timezone.utc
LEGACY_IDENTIFIERS = {"SG-1001": "SGO-1001", "EMP-1001": "EMP-2001"}
# The university's real routes (25 lines, 171 stops) with the regular Abu El Hol bus and driver of each.
ROUTES = json.loads((Path(__file__).parent / "data" / "lines_and_stops.json").read_text(encoding="utf-8"))
MAIN_LINE = "7"  # the demo students ride line 7, like the front end's demo data
BUS_TYPES = {"minibus": BusType.minibus, "midibus": BusType.midibus, "coaster": BusType.coaster, "large_bus": BusType.large_bus}


# A 1x1 PNG so the finance desk can open the demo receipt (the files endpoint serves UPLOAD_DIR/<key>).
DEMO_RECEIPT_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e2d4c6a80000000049454e44ae426082"
)
DEMO_RECEIPT_KEY = "d3e0c0de5eed00000000000000000001.png"


def write_demo_receipt() -> str:
    from app.modules.subscriptions.router import UPLOAD_DIR

    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with open(os.path.join(UPLOAD_DIR, DEMO_RECEIPT_KEY), "wb") as handle:
        handle.write(DEMO_RECEIPT_PNG)
    return DEMO_RECEIPT_KEY


def hm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))
TODAY = datetime.now(ZoneInfo("Africa/Cairo")).date()

ACCOUNTS = [
    dict(identifier="240100101", phone="01000001001", name="Ziad Tamer Nour", name_ar="زياد تامر نور", role="student", faculty="AI & Data Science", faculty_ar="الذكاء الاصطناعي وعلوم البيانات", level=3, guardian_name="Tamer Nour", guardian_name_ar="تامر نور", is_active=True),
    dict(identifier="240100102", phone="01000001002", name="Salma Hany", name_ar="سلمى هاني", role="student", faculty="Computer Science", faculty_ar="علوم الحاسب", level=2, guardian_name="Tamer Nour", guardian_name_ar="تامر نور", is_active=True),
    dict(identifier="01000002000", phone="01000002000", name="Tamer Nour", name_ar="تامر نور", role="parent", is_active=True),
    dict(identifier="ADM-1001", phone="01000003100", name="Mariam Hassan", name_ar="مريم حسن", role="super_admin", is_active=True),
    dict(identifier="TRN-1001", phone="01000003101", name="Transport Admin", name_ar="مسؤول النقل", role="transport_admin", is_active=True),
    dict(identifier="FIN-1001", phone="01000003102", name="Finance User", name_ar="مسؤول الحسابات", role="finance", is_active=True),
    dict(identifier="CLN-1001", phone="01000003106", name="Clinic Office", name_ar="مكتب العيادة", role="clinic", is_active=True),
    dict(identifier="STA-1001", phone="01000003107", name="Student Affairs Office", name_ar="شؤون الطلاب", role="student_affairs", is_active=True),
    dict(identifier="SGO-1001", phone="01000003108", name="Secretary General Office", name_ar="مكتب الأمين العام", role="secretary_general", is_active=True),
    dict(identifier="BUS-1001", phone="01000003105", name="Abu El Hol Company", name_ar="شركة أبو الهول", role="bus_company", is_active=True),
    dict(identifier="DRV-1001", phone="01000004008", name="Kamal Ezzat", name_ar="كمال عزت", role="driver", is_active=True),
    dict(identifier="SUP-1001", phone="01000004009", name="Nour Adel", name_ar="نور عادل", role="supervisor", is_active=True),
    dict(identifier="HSE-1001", phone="01000003103", name="HSE Office", name_ar="مكتب السلامة والصحة المهنية", role="hse", is_active=True),
    dict(identifier="REG-1001", phone="01000003104", name="Registration Office", name_ar="مكتب التسجيل", role="registration", is_active=True),
    dict(identifier="EMP-2001", phone="01000003201", name="University Employee", name_ar="موظف الجامعة", role="employee", is_active=True),
]

async def upsert(session, model, lookup: dict, values: dict):
    row = await session.scalar(select(model).filter_by(**lookup).limit(1))
    if row is None:
        row = model(**{**values, **lookup})
        session.add(row)
    else:
        for key, value in values.items():
            setattr(row, key, value)
    await session.flush()
    return row

async def main() -> None:
    if settings.environment not in {"development", "test"} and not settings.demo_login:
        raise SystemExit("Demo seed is locked to development/test environments (or SUTECH_DEMO_LOGIN=true)")
    if not settings.database_url.startswith("postgresql+"):
        raise SystemExit("Use the shared PostgreSQL database; SQLite is not supported for this backend")

    now = datetime.now(UTC)
    async with SessionFactory() as session:
        # Older seeds used other demo IDs; rename them so a re-seed keeps one account per role.
        for legacy, current in LEGACY_IDENTIFIERS.items():
            row = await session.scalar(select(Account).filter_by(identifier_key=normalize_identifier(legacy)).limit(1))
            if row is not None:
                row.identifier = current
                row.identifier_key = normalize_identifier(current)
        await session.flush()

        accounts = {}
        for data in ACCOUNTS:
            key = normalize_identifier(data["identifier"])
            account = await upsert(session, Account, {"identifier_key": key}, {**data, "identifier_key": key})
            accounts[data["identifier"]] = account

        parent = accounts["01000002000"]
        students = [accounts["240100101"], accounts["240100102"]]
        for student in students:
            await upsert(session, GuardianStudentLink,
                         {"guardian_account_id": parent.id, "student_account_id": student.id}, {})

        # Older seeds linked DRV-1001 to another driver row; a driver account has one driver row.
        for old in await session.scalars(select(Driver).where(Driver.user_id == accounts["DRV-1001"].id)):
            if old.license_number != f"LINE-{MAIN_LINE}-LIC":
                old.user_id = None
        await session.flush()

        lines: dict[str, Line] = {}
        line_stops: dict[str, list[Stop]] = {}
        line_buses: dict[str, Bus] = {}
        line_drivers: dict[str, Driver] = {}
        for index, route in enumerate(ROUTES["lines"], start=1):
            bus_type = BUS_TYPES[route["bus_type"]]
            row = await upsert(session, Line, {"code": route["code"]}, {
                "ar_name": route["name_ar"], "en_name": route["name_en"],
                "price_piasters": ROUTES["price_piasters"], "bus_type": bus_type,
                "total_seats": route["seats"], "is_active": True,
            })
            stops = []
            for order, stop in enumerate(route["stops"], start=1):
                stops.append(await upsert(session, Stop, {"line_id": row.id, "stop_order": order}, {
                    "ar_name": stop["name_ar"], "en_name": stop["name_en"], "pickup_time": hm(stop["pickup_time"]),
                }))
            is_main = route["code"] == MAIN_LINE
            driver_row = await upsert(session, Driver, {"license_number": f"LINE-{route['code']}-LIC"}, {
                "user_id": accounts["DRV-1001"].id if is_main else None,
                "full_name": route["driver"]["name_ar"], "name_ar": route["driver"]["name_ar"],
                "name_en": route["driver"]["name_en"], "phone_number": route["driver"]["phone"],
                "license_expires_on": TODAY + timedelta(days=365), "is_active": True,
            })
            bus_row = await upsert(session, Bus, {"bus_code": f"LINE-{route['code']}-BUS"}, {
                "plate_number": route["plate"], "bus_type": bus_type, "capacity": route["seats"],
                "owner": BusOwner.abu_el_hol, "default_driver_id": driver_row.id,
                "gps_device_id": f"GPS-LINE-{route['code']}", "is_active": True, "is_spare": False,
            })
            await upsert(session, LineAssignment, {"line_id": row.id, "bus_id": bus_row.id}, {
                "driver_id": driver_row.id, "is_active": True, "starts_on": TODAY - timedelta(days=30),
                "supervisor_user_id": accounts["SUP-1001"].id if is_main else None,
                "supervisor_user_ids": [str(accounts["SUP-1001"].id)] if is_main else [],
            })
            lines[route["code"]], line_stops[route["code"]] = row, stops
            line_buses[route["code"]], line_drivers[route["code"]] = bus_row, driver_row

        # Lines from older seeds (DEMO-01 to DEMO-23) stay in the database but leave the directory.
        for old_line in await session.scalars(select(Line).where(Line.code.like("DEMO-%"))):
            old_line.is_active = False
        await session.execute(
            LineAssignment.__table__.update()
            .where(LineAssignment.line_id.in_(select(Line.id).where(Line.code.like("DEMO-%"))))
            .values(is_active=False)
        )

        line, bus, driver = lines[MAIN_LINE], line_buses[MAIN_LINE], line_drivers[MAIN_LINE]
        stop1, stop2 = line_stops[MAIN_LINE][0], line_stops[MAIN_LINE][3]
        await upsert(session, Driver, {"license_number":"DEMO-LIC-2001"}, {
            "company_account_id":accounts["BUS-1001"].id,"full_name":"Mahmoud Nabil",
            "name_ar":"محمود نبيل","name_en":"Mahmoud Nabil","phone_number":"01000004030",
            "license_expires_on":TODAY+timedelta(days=300),"is_active":True,
        })
        await upsert(session, Bus, {"bus_code":"DEMO-BUS-COMPANY-01"}, {
            "plate_number":"س و ت 2001","bus_type":BusType.minibus,"capacity":14,
            "owner":BusOwner.abu_el_hol,"default_driver_id":None,
            "gps_device_id":"DEMO-GPS-COMPANY-01","is_active":True,"is_spare":True,
        })

        term = await upsert(session, Term, {"name": "Demo Academic Term"}, {
            "starts_on": TODAY - timedelta(days=30), "ends_on": TODAY + timedelta(days=120), "is_current": True,
        })
        await upsert(session, BookingWindow, {"term_id": term.id}, {
            "opens_at": now - timedelta(days=5), "closes_at": now + timedelta(days=60), "history": [],
        })

        subscriptions = []
        for index, student in enumerate(students):
            status = SubscriptionStatus.active if index == 0 else SubscriptionStatus.reserved
            sub = await upsert(session, Subscription, {"user_id": student.id, "term_id": term.id}, {
                "line_id": line.id, "stop_id": stop1.id if index == 0 else stop2.id,
                "status": status, "price_piasters": line.price_piasters,
                "reserved_until": now + timedelta(hours=20) if index else None,
                "start_date": TODAY, "end_date": TODAY + timedelta(days=120),
                "activated_at": now - timedelta(days=1) if index == 0 else None,
            })
            subscriptions.append(sub)
            if index == 0:
                await upsert(session, Payment, {"reference_number": "DEMO-PAY-APPROVED-01"}, {
                    "subscription_id": sub.id, "user_id": student.id, "method": PaymentMethod.bank_transfer,
                    "amount_piasters": line.price_piasters, "paid_on": TODAY - timedelta(days=1),
                    "payer_name": student.name, "status": PaymentStatus.approved,
                    "reviewed_by": accounts["FIN-1001"].id, "reviewed_at": now - timedelta(hours=12),
                })
            else:
                from app.modules.subscriptions.router import StoredFile

                await upsert(session, StoredFile, {"storage_key": DEMO_RECEIPT_KEY},
                             {"content_type": "image/png", "data": DEMO_RECEIPT_PNG})
                await upsert(session, Payment, {"reference_number": "DEMO-PAY-PENDING-02"}, {
                    "subscription_id": sub.id, "user_id": student.id, "method": PaymentMethod.bank_deposit,
                    "amount_piasters": line.price_piasters, "paid_on": TODAY,
                    "payer_name": student.name, "status": PaymentStatus.pending_review,
                    "file_name": "demo-receipt.png", "file_content_type": "image/png",
                    "file_size_bytes": len(DEMO_RECEIPT_PNG), "file_storage_key": write_demo_receipt(),
                })

        trip = await upsert(session, Trip, {
            "line_id": line.id, "bus_id": bus.id, "direction": TripDirection.outbound, "service_date": TODAY,
        }, {"driver_id": driver.id, "supervisor_user_id": accounts["SUP-1001"].id, "supervisor_user_ids": [str(accounts["SUP-1001"].id)], "status": TripStatus.in_progress, "departure_time": time(7, 30), "started_at": now - timedelta(minutes=35)})
        await upsert(session, TripRider, {"trip_id": trip.id, "student_id": students[0].id}, {
            "stop_id": stop1.id, "state": RiderState.boarded, "boarded_at": now - timedelta(minutes=30),
        })
        await upsert(session, TripRider, {"trip_id": trip.id, "student_id": students[1].id}, {
            "stop_id": stop2.id, "state": RiderState.absent,
        })
        await upsert(session, BusLivePosition, {"bus_id": bus.id}, {
            "trip_id": trip.id, "lat": 30.03, "lng": 31.25, "heading": 45.0,
            "speed_kmh": 28.0, "recorded_at": now - timedelta(minutes=1),
        })

        await upsert(session, TripDelay, {"trip_id": trip.id}, {
            "minutes": 8, "reason": DelayReason.traffic, "note": "زحام تجريبي",
            "reported_by": accounts["DRV-1001"].id, "reported_at": now - timedelta(minutes=5),
        })
        await upsert(session, Absence, {"student_id": students[1].id, "service_date": TODAY}, {
            "reason": AbsenceReason.personal, "note": "غياب تجريبي",
            "cutoff_at": now + timedelta(hours=1), "status": AbsenceStatus.active,
        })

        await upsert(session, PaymentSetting, {"key": "instructions"}, {"value": {
            "bank": {
                "bank_name": "بيانات بنك تجريبية", "account_name": "SUtech Transport Demo",
                "account_number": "0000000000000000", "iban": "EG000000000000000000000000000",
                "swift_code": "DEMOEGCAXXX", "currency": "EGP",
            },
            "cashier_room": "045A", "transport_room": "039A",
            "office_hours": "الأحد للخميس من 9 صباحا ل 3 عصرا",
            "receipt_max_bytes": 5242880,
            "receipt_content_types": ["application/pdf", "image/jpeg", "image/png"],
        }})

        await upsert(session, Request, {"reference": "DEMO-REQ-CHANGE-01"}, {
            "kind": RequestKind.change_line, "status": RequestStatus.awaiting_guardian,
            "student_id": students[0].id, "subscription_id": subscriptions[0].id, "language": "ar",
            "description": "طلب تجريبي لتغيير المحطة", "target_line_id": line.id, "target_stop_id": stop2.id,
            "duration": LineChangeDuration.temporary, "starts_on": TODAY, "ends_on": TODAY + timedelta(days=7),
            "guardian_user_id": parent.id, "student_phone": students[0].phone,
        })
        await upsert(session, Request, {"reference": "DEMO-REQ-COMPLAINT-01"}, {
            "kind": RequestKind.complaint, "status": RequestStatus.submitted,
            "student_id": students[1].id, "subscription_id": subscriptions[1].id, "language": "ar",
            "description": "شكوى تجريبية بخصوص تأخير الحافلة", "category": ComplaintCategory.delay,
            "line_id": line.id, "happened_on": TODAY,
        })
        await upsert(session, Violation, {"description": "مخالفة تجريبية لعرض لوحة الإدارة"}, {
            "trip_id": trip.id, "line_id": line.id, "student_id": students[1].id,
            "reported_by_id": accounts["SUP-1001"].id, "rule": "other",
            "status": ViolationStatus.submitted,
        })
        await upsert(session, SOSReport, {"note": "بلاغ تجريبي للعرض"}, {
            "type": "medical", "status": "open", "trip_id": str(trip.id), "line_id": str(line.id),
            "bus_id": str(bus.id), "direction": "outbound", "raised_by_id": str(students[0].id),
            "raised_by_role": "student", "raised_by_name": students[0].name,
            "raised_by_phone": students[0].phone, "location_lat": 30.03, "location_lng": 31.25,
            "riders_on_board": 1,
        })
        event = await upsert(session, BusEventRequest, {"reference": "DEMO-EVENT-01"}, {
            "kind": "open_day", "title": "يوم الجامعة التجريبي", "event_date": TODAY + timedelta(days=7),
            "departs_at": time(10, 0), "returns_at": time(14, 0), "pickup": "بوابة الجامعة",
            "destination": "مركز الفعاليات", "students_count": 20, "bus_type": BusType.coaster,
            "buses_requested": 1, "seats_requested": 20, "status": EventRequestStatus.waiting_company,
            "requested_by_user_id": accounts["TRN-1001"].id,
        })
        await upsert(session, EventRegistrationWindow, {"event_id":event.id}, {
            "opens_at":now,"closes_at":now+timedelta(days=6),"places":20,"is_open":True,
        })
        await upsert(session, EventStudentRegistration, {"event_id":event.id,"student_id":students[0].id}, {
            "phone":students[0].phone,"note":"مشاركة تجريبية",
        })
        if not await session.scalar(select(ChatHistory.id).where(
            ChatHistory.student_id == students[0].id, ChatHistory.user_question == "ازاي اعرف ميعاد الأتوبيس؟"
        ).limit(1)):
            session.add(ChatHistory(student_id=students[0].id, user_question="ازاي اعرف ميعاد الأتوبيس؟",
                                    ai_response="ده سجل تجريبي للمساعد وميعاد الخط ظاهر في صفحة الخطوط"))
        await session.commit()

    print("Demo data is ready in PostgreSQL. OTP codes are returned by the dev auth endpoint.")
    print("Student: 240100101 | Second student: 240100102 | Parent: 01000002000")
    print("Super admin: ADM-1001 | Transport: TRN-1001 | Finance: FIN-1001 | Driver: DRV-1001 | Abu El Hol: BUS-1001")
    print("Use POST /api/v1/auth/otp then /api/v1/auth/login. Never run this seed in production.")
    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(main())


