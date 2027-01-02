"""Abu El Hol: add or update its drivers from a sheet (same rules as the one-by-one form)."""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.audit import write_audit
from app.modules.auth.models import Account
from app.modules.imports import common as c
from app.modules.imports.sheet import header_aliases, read_sheet, template_xlsx
from app.modules.operations.models import Driver
from app.modules.operations.service import cairo_today, utcnow

NATIONAL_ID_RE = re.compile(r"^\d{14}$")

HEADERS = [
    ("name_ar", "اسم السائق بالعربية"),
    ("name_en", "اسم السائق بالإنجليزية"),
    ("phone", "رقم الموبايل"),
    ("national_id", "الرقم القومي"),
    ("license_number", "رقم الرخصة"),
    ("license_expires_on", "تاريخ انتهاء الرخصة"),
]
EXTRA = {
    "name_ar": ("الاسم", "اسم السائق", "الاسم عربي", "driver name ar", "الاسم بالعربية", "الاسم بالعربي",
                "اسم السائق بالعربي", "arabic name"),
    "name_en": ("name", "driver name", "english name", "الاسم انجليزي", "الاسم بالانجليزية", "الاسم بالانجليزي",
                "اسم السائق بالانجليزي"),
    "phone": ("mobile", "phone number", "الموبايل", "التليفون", "رقم الهاتف", "الهاتف", "رقم التليفون",
              "موبايل السائق", "رقم موبايل السائق"),
    "national_id": ("national id", "nid", "id number", "الرقم القومى"),
    "license_number": ("licence number", "license no", "license", "رقم رخصة القيادة", "الرخصة"),
    "license_expires_on": ("licence expires on", "license expiry", "expiry", "license end", "انتهاء الرخصة", "تاريخ الانتهاء"),
}
ALIASES = header_aliases(HEADERS, EXTRA)
REQUIRED = ("name_ar", "phone", "license_number")
FIELDS = ("name_ar", "name_en", "phone_number", "national_id", "license_number", "license_expires_on")


def template() -> bytes:
    return template_xlsx(
        "Drivers",
        HEADERS,
        ["محمد حسن علي", "Mohamed Hassan Ali", "01000009101", "29001010101010", "123456", "2028-06-30"],
        [
            "Required: name_ar, phone, license_number. license_expires_on as YYYY-MM-DD or DD/MM/YYYY.",
            "الإجباري: اسم السائق بالعربية، رقم الموبايل، رقم الرخصة. تاريخ الانتهاء بالشكل 2028-06-30 أو 30/06/2028.",
            "A driver who already exists (same licence number, national ID or phone) is updated.",
            "السائق المسجّل مسبقًا (بنفس رقم الرخصة أو الرقم القومي أو الموبايل) تُحدَّث بياناته.",
            "Photos of the driver and the licence are added from the fleet page after the upload.",
            "تُضاف صور السائق والرخصة من صفحة الأسطول بعد الرفع.",
            "Delete the example row before uploading. Keep the header row as it is.",
            "احذف سطر المثال قبل الرفع، واترك سطر العناوين كما هو.",
        ],
    )


def _clean(v: dict[str, str]) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    name_ar = c.text(v.get("name_ar", ""), 60)
    if len(name_ar) < 3:
        errors.append("NAME_MISSING")
    name_en = c.text(v.get("name_en", ""), 60) or name_ar
    ph = c.phone(v.get("phone", ""))
    if not ph:
        errors.append("PHONE_INVALID")
    nid = None
    if v.get("national_id", "").strip():
        nid = c.digits(v["national_id"])
        if not NATIONAL_ID_RE.match(nid):
            errors.append("NATIONAL_ID_INVALID")
            nid = None
    lic = c.text(v.get("license_number", ""), 20).replace(" ", "")
    if not lic:
        errors.append("LICENSE_MISSING")
    exp = None
    if v.get("license_expires_on", "").strip():
        exp = c.day(v["license_expires_on"])
        if not exp:
            errors.append("DATE_INVALID")
        elif exp < cairo_today():
            errors.append("LICENSE_EXPIRED")
    return {"name_ar": name_ar, "name_en": name_en, "phone_number": ph, "national_id": nid,
            "license_number": lic or None, "license_expires_on": exp}, errors


async def import_drivers(session: AsyncSession, company: Account, file_name: str, content_type: str,
                         data_base64: str, dry_run: bool) -> dict:
    sheet = read_sheet(file_name, content_type, data_base64, ALIASES, REQUIRED)
    cleaned = [(r.number, *_clean(r.values)) for r in sheet]
    phones = {d["phone_number"] for _, d, _ in cleaned if d["phone_number"]}
    lics = {d["license_number"] for _, d, _ in cleaned if d["license_number"]}
    nids = {d["national_id"] for _, d, _ in cleaned if d["national_id"]}
    drivers = list((await session.scalars(select(Driver).where(or_(
        Driver.phone_number.in_(phones or {""}), Driver.license_number.in_(lics or {""}), Driver.national_id.in_(nids or {""}),
    )))).all())

    seen: dict[str, int] = {}
    out: list[dict] = []
    for number, data, errors in cleaned:
        errors = list(errors)
        for key in ("phone_number", "license_number", "national_id"):
            val = data[key]
            if val and f"{key}:{val}" in seen:
                errors.append("DUPLICATE_IN_SHEET")
            if val:
                seen.setdefault(f"{key}:{val}", number)
        matches = {d.id: d for d in drivers if (
            (data["license_number"] and d.license_number == data["license_number"])
            or (data["national_id"] and d.national_id == data["national_id"])
            or (data["phone_number"] and d.phone_number == data["phone_number"]))}
        driver = None
        if len(matches) > 1:
            errors.append("MATCHES_SEVERAL_DRIVERS")
        elif matches:
            driver = next(iter(matches.values()))
            if driver.company_account_id not in (None, company.id):
                errors.append("DRIVER_OF_ANOTHER_COMPANY")
        if driver is None and not data["license_expires_on"] and "DATE_INVALID" not in errors:
            errors.append("DATE_MISSING")
        label = data["name_ar"]
        key = data["license_number"] or data["phone_number"] or ""
        if errors:
            out.append(c.row_out(number, key, label, "error", sorted(set(errors))))
            continue
        if driver is None:
            if not dry_run:
                driver = Driver(full_name=data["name_en"], company_account_id=company.id, updated_by_company_at=utcnow(),
                                **{k: data[k] for k in FIELDS})
                session.add(driver)
                await session.flush()
                drivers.append(driver)
            out.append(c.row_out(number, key, label, "create", []))
            continue
        changes = [k for k in FIELDS if data[k] is not None and getattr(driver, k) != data[k]]
        if not dry_run and changes:
            for k in changes:
                setattr(driver, k, data[k])
            driver.full_name = driver.name_en or driver.full_name
            driver.company_account_id = company.id
            driver.updated_by_company_at = utcnow()
        out.append(c.row_out(number, key, label, "update" if changes else "unchanged", [], changes))

    result = {"dry_run": dry_run, "summary": c.summary(out), "rows": out, "guardians_created": 0}
    if not dry_run:
        s = result["summary"]
        await write_audit(session, actor_id=company.id, action="drivers_imported", area="bus_company", target=file_name[:200],
                          detail=f"{s['create']} new, {s['update']} updated, {s['error']} skipped")
        await session.commit()
    return result
