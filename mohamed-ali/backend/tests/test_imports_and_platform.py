"""Sheet imports, GPS device secrets, live tickets and audit notes (3 Jan 2027)."""
import base64
import io

import pytest
from openpyxl import Workbook

from app.modules.imports import common, drivers, students
from app.modules.imports.sheet import SheetError, read_sheet
from app.modules.platform import keys, live
from app.modules.reports.service import audit_detail_text


def _xlsx(rows):
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return base64.b64encode(buf.getvalue()).decode()


def test_phone_forms_people_type():
    assert common.phone("1012345678") == "01012345678"  # Excel dropped the zero
    assert common.phone("+20 101 234 5678") == "01012345678"
    assert common.phone("٠١٠١٢٣٤٥٦٧٨") == "01012345678"
    assert common.phone("0131234567") is None


def test_dates_in_both_orders():
    assert str(common.day("30/06/2028")) == "2028-06-30"
    assert str(common.day("2028-06-30")) == "2028-06-30"
    assert common.day("next year") is None


def test_header_row_found_under_a_title_in_arabic():
    data = _xlsx([["كشف الطلاب"], ["رقم الطالب", "الاسم بالإنجليزية", "الموبايل"], ["240100999", "Ali", "01012345678"]])
    rows = read_sheet("s.xlsx", "", data, students.ALIASES, students.REQUIRED)
    assert rows[0].number == 3 and rows[0].values["student_id"] == "240100999" and rows[0].values["phone"] == "01012345678"


def test_our_own_template_headers_are_understood():
    data = base64.b64encode(students.template()).decode()
    rows = read_sheet("t.xlsx", "", data, students.ALIASES, students.REQUIRED)
    assert rows[0].values["student_id"] == "240100999"
    data = base64.b64encode(drivers.template()).decode()
    rows = read_sheet("t.xlsx", "", data, drivers.ALIASES, drivers.REQUIRED)
    assert rows[0].values["license_number"] == "123456"


def test_sheet_without_the_columns_is_refused():
    with pytest.raises(SheetError) as exc:
        read_sheet("s.xlsx", "", _xlsx([["a", "b"], ["1", "2"]]), students.ALIASES, students.REQUIRED)
    assert exc.value.code == "HEADER_NOT_FOUND"
    with pytest.raises(SheetError) as exc:
        read_sheet("s.xls", "", base64.b64encode(b"\xd0\xcf\x11\xe0old").decode(), students.ALIASES, students.REQUIRED)
    assert exc.value.code == "FILE_TYPE"


def test_student_row_checks():
    data, errors, guardian = students._clean({"student_id": "2401", "name_en": "A", "phone": "0101", "email": "x",
                                              "level": "12", "guardian_phone": "01012345678"})
    assert {"ID_INVALID", "NAME_MISSING", "PHONE_INVALID", "EMAIL_INVALID", "LEVEL_INVALID"} <= set(errors)
    data, errors, guardian = students._clean({"student_id": "240100999", "name_en": "Ali Hassan", "phone": "01012345678",
                                              "guardian_phone": "01012345678"})
    assert errors == ["GUARDIAN_SAME_PHONE"]


def test_driver_row_checks():
    data, errors = drivers._clean({"name_ar": "محمد حسن", "phone": "01112345678", "national_id": "123",
                                   "license_number": "A 12", "license_expires_on": "2020-01-01"})
    assert set(errors) == {"NATIONAL_ID_INVALID", "LICENSE_EXPIRED"} and data["license_number"] == "A12"


def test_gps_secret_depends_on_device_and_version():
    master = b"k" * 43
    a = keys.derive_gps_secret(master, "BUS-1", 1)
    assert len(a) == 43 and a == keys.derive_gps_secret(master, "BUS-1", 1)
    assert a != keys.derive_gps_secret(master, "BUS-1", 2) != keys.derive_gps_secret(master, "BUS-2", 1)


def test_live_ticket_is_single_use():
    import uuid

    uid = uuid.uuid4()
    t = live.issue_ticket(uid)
    assert live.redeem_ticket(t) == uid
    assert live.redeem_ticket(t) is None
    assert live.redeem_ticket("nope") is None


def test_audit_notes_read_like_words():
    assert audit_detail_text("user_updated", "role=finance; active=False", "ar") == "المالية · موقوف"
    assert audit_detail_text("user_updated", "role=finance; active=True", "en") == "Finance · active"
    assert audit_detail_text("announcement_published", "service_change", "ar") == "تغيير في الخدمة"
    assert audit_detail_text("students_imported", "3 new, 1 updated, 2 skipped", "ar") == "3 جديد، 1 تحديث، 2 تم تخطيه"
    assert audit_detail_text("request_approved", "تم", "ar") == "تم"
