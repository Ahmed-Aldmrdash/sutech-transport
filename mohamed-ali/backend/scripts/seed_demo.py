from __future__ import annotations

import asyncio
import uuid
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
    dict(identifier="SG-1001", phone="01000003108", name="Secretary General Office", name_ar="مكتب الأمين العام", role="secretary_general", is_active=True),
    dict(identifier="BUS-1001", phone="01000003105", name="Abu El Hol Company", name_ar="شركة أبو الهول", role="bus_company", is_active=True),
    dict(identifier="DRV-1001", phone="01000004008", name="Kamal Ezzat", name_ar="كمال عزت", role="driver", is_active=True),
    dict(identifier="SUP-1001", phone="01000004009", name="Nour Adel", name_ar="نور عادل", role="supervisor", is_active=True),
    dict(identifier="HSE-1001", phone="01000003103", name="HSE Office", name_ar="مكتب السلامة والصحة المهنية", role="hse", is_active=True),
    dict(identifier="REG-1001", phone="01000003104", name="Registration Office", name_ar="مكتب التسجيل", role="registration", is_active=True),
    dict(identifier="EMP-1001", phone="01000002001", name="University Employee", name_ar="موظف الجامعة", role="employee", is_active=True),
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
    if settings.environment not in {"development", "test"}:
        raise SystemExit("Demo seed is locked to development/test environments")
    if not settings.database_url.startswith("postgresql+"):
        raise SystemExit("Use the shared PostgreSQL database; SQLite is not supported for this backend")

    now = datetime.now(UTC)
    async with SessionFactory() as session:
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

        line = await upsert(session, Line, {"code": "DEMO-01"}, {
            "ar_name": "خط الجامعة التجريبي", "en_name": "Demo University Line",
            "price_piasters": 1_500_000, "bus_type": BusType.coaster,
            "total_seats": 21, "is_active": True,
        })
        stop1 = await upsert(session, Stop, {"line_id": line.id, "stop_order": 1}, {
            "ar_name": "ميدان التجربة", "en_name": "Demo Square", "pickup_time": time(7, 30),
            "lat": 30.0444, "lng": 31.2357,
        })
        stop2 = await upsert(session, Stop, {"line_id": line.id, "stop_order": 2}, {
            "ar_name": "بوابة الجامعة", "en_name": "University Gate", "pickup_time": time(8, 20),
            "lat": 30.0131, "lng": 31.2785,
        })

        driver = await upsert(session, Driver, {"license_number": "DEMO-LIC-1001"}, {
            "user_id": accounts["DRV-1001"].id, "full_name": "كمال عزت", "name_ar":"كمال عزت", "name_en":"Kamal Ezzat",
            "phone_number": "01000004008", "license_expires_on":TODAY+timedelta(days=365), "is_active": True,
        })
        bus = await upsert(session, Bus, {"bus_code": "DEMO-BUS-01"}, {
            "plate_number": "س و ت 1001", "bus_type": BusType.coaster, "capacity": 21,
            "owner": BusOwner.university, "default_driver_id": driver.id, "gps_device_id": "DEMO-GPS-01",
            "is_active": True, "is_spare": False,
        })
        company_driver = await upsert(session, Driver, {"license_number":"DEMO-LIC-2001"}, {
            "company_account_id":accounts["BUS-1001"].id,"full_name":"Mahmoud Nabil",
            "name_ar":"محمود نبيل","name_en":"Mahmoud Nabil","phone_number":"01000004010",
            "license_expires_on":TODAY+timedelta(days=300),"is_active":True,
        })
        await upsert(session, Bus, {"bus_code":"DEMO-BUS-COMPANY-01"}, {
            "plate_number":"س و ت 2001","bus_type":BusType.minibus,"capacity":14,
            "owner":BusOwner.abu_el_hol,"default_driver_id":None,
            "gps_device_id":"DEMO-GPS-COMPANY-01","is_active":True,"is_spare":True,
        })
        await upsert(session, LineAssignment, {"line_id": line.id, "bus_id": bus.id}, {
            "driver_id": driver.id, "is_active": True,
        })

        # Fill the demo transport directory with predictable, explicitly synthetic routes.
        for index in range(2, 24):
            code = f"DEMO-{index:02d}"
            demo_line = await upsert(session, Line, {"code": code}, {
                "ar_name": f"خط تجريبي {index:02d}", "en_name": f"Demo University Line {index:02d}",
                "price_piasters": 1_500_000, "bus_type": BusType.coaster,
                "total_seats": 21, "is_active": True,
            })
            await upsert(session, Stop, {"line_id": demo_line.id, "stop_order": 1}, {
                "ar_name": f"نقطة تجريبية {index:02d}", "en_name": f"Demo Stop {index:02d}",
                "pickup_time": time(7, 30), "lat": 30.0444 + index / 10000, "lng": 31.2357,
            })
            await upsert(session, Stop, {"line_id": demo_line.id, "stop_order": 2}, {
                "ar_name": "بوابة الجامعة", "en_name": "University Gate", "pickup_time": time(8, 20),
                "lat": 30.0131, "lng": 31.2785,
            })
            demo_driver = await upsert(session, Driver, {"license_number": f"DEMO-LIC-{index:04d}"}, {
                "user_id": None, "full_name": f"Demo Driver {index:02d}", "name_ar": f"سائق تجريبي {index:02d}",
                "name_en": f"Demo Driver {index:02d}", "phone_number": f"01000005{index:03d}",
                "license_expires_on": TODAY + timedelta(days=365), "is_active": True,
            })
            demo_bus = await upsert(session, Bus, {"bus_code": f"{code}-BUS"}, {
                "plate_number": f"DEMO {index:02d}", "bus_type": BusType.coaster, "capacity": 21,
                "owner": BusOwner.university, "default_driver_id": demo_driver.id,
                "gps_device_id": f"{code}-GPS", "is_active": True, "is_spare": False,
            })
            await upsert(session, LineAssignment, {"line_id": demo_line.id, "bus_id": demo_bus.id}, {
                "driver_id": demo_driver.id, "is_active": True,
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
                await upsert(session, Payment, {"reference_number": "DEMO-PAY-PENDING-02"}, {
                    "subscription_id": sub.id, "user_id": student.id, "method": PaymentMethod.bank_deposit,
                    "amount_piasters": line.price_piasters, "paid_on": TODAY,
                    "payer_name": student.name, "status": PaymentStatus.pending_review,
                    "file_name": "demo-receipt.png", "file_content_type": "image/png", "file_size_bytes": 128,
                    "file_storage_key": "demo/demo-receipt.png",
                })

        trip = await upsert(session, Trip, {
            "line_id": line.id, "bus_id": bus.id, "direction": TripDirection.outbound, "service_date": TODAY,
        }, {"driver_id": driver.id, "status": TripStatus.in_progress, "departure_time": time(7, 30), "started_at": now - timedelta(minutes=35)})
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


