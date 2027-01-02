"""Registration office: create or update students (and link their guardians) from a sheet.

Each row is checked on its own: a row with a problem is reported and skipped, the others go in.
A dry run checks everything and writes nothing, so the office sees exactly what will happen.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.audit import write_audit
from app.modules.auth.models import Account
from app.modules.auth.service import normalize_identifier
from app.modules.imports import common as c
from app.modules.imports.sheet import header_aliases, read_sheet, template_xlsx

STUDENT_ID_RE = re.compile(r"^\d{9}$")

HEADERS = [
    ("student_id", "رقم الطالب"),
    ("name_en", "الاسم بالإنجليزية"),
    ("name_ar", "الاسم بالعربية"),
    ("email", "البريد الإلكتروني"),
    ("phone", "رقم الموبايل"),
    ("faculty", "الكلية بالإنجليزية"),
    ("faculty_ar", "الكلية بالعربية"),
    ("level", "الفرقة"),
    ("guardian_name", "اسم ولي الأمر بالإنجليزية"),
    ("guardian_name_ar", "اسم ولي الأمر بالعربية"),
    ("guardian_phone", "موبايل ولي الأمر"),
]
EXTRA = {
    "student_id": ("id", "university id", "student id", "الرقم الجامعي", "كود الطالب", "رقم جامعي"),
    "name_en": ("name", "english name", "full name", "الاسم انجليزي"),
    "name_ar": ("arabic name", "الاسم", "الاسم عربي", "اسم الطالب"),
    "email": ("e-mail", "mail", "university email", "الايميل", "الإيميل", "البريد"),
    "phone": ("mobile", "phone number", "الموبايل", "رقم الهاتف", "التليفون", "الهاتف", "رقم التليفون",
              "موبايل الطالب", "رقم موبايل الطالب"),
    "faculty": ("department", "program", "القسم"),
    "faculty_ar": ("القسم بالعربية", "الكلية"),
    "level": ("year", "grade", "السنة", "المستوى", "الفرقة الدراسية"),
    "guardian_name": ("parent name", "guardian", "ولي الامر"),
    "guardian_name_ar": ("اسم ولي الامر", "ولي الأمر"),
    "guardian_phone": ("parent phone", "guardian mobile", "parent mobile", "رقم ولي الامر", "موبايل ولي الامر",
                       "هاتف ولي الامر", "تليفون ولي الامر", "رقم هاتف ولي الامر", "رقم موبايل ولي الامر"),
}
ALIASES = header_aliases(HEADERS, EXTRA)
REQUIRED = ("student_id", "name_en")
FIELDS = ("name", "name_ar", "email", "phone", "faculty", "faculty_ar", "level", "guardian_name", "guardian_name_ar")


def template() -> bytes:
    return template_xlsx(
        "Students",
        HEADERS,
        ["240100999", "Ahmed Ali Hassan", "أحمد علي حسن", "240100999@sut.edu.eg", "01000009101",
         "AI & Data Science", "الذكاء الاصطناعي وعلوم البيانات", "3", "Ali Hassan", "علي حسن", "01000009102"],
        [
            "Required columns: student_id (9 digits), name_en, and phone for a new student. Everything else is optional.",
            "الأعمدة الإجبارية: رقم الطالب (9 أرقام)، الاسم بالإنجليزية، ورقم الموبايل للطالب الجديد. الباقي اختياري.",
            "A student who already exists (same ID) is updated; a new ID creates the account.",
            "الطالب المسجّل مسبقًا بالرقم نفسه تُحدَّث بياناته، والرقم الجديد يُنشئ حسابًا جديدًا.",
            "guardian_phone creates the guardian's account (they sign in with this number) and links it to the student.",
            "رقم موبايل ولي الأمر يُنشئ له حسابًا (يدخل بهذا الرقم) ويربطه بالطالب.",
            "Delete the example row before uploading. Keep the header row as it is.",
            "احذف سطر المثال قبل الرفع، واترك سطر العناوين كما هو.",
        ],
    )


def _clean(v: dict[str, str]) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
    errors: list[str] = []
    sid = c.digits(v.get("student_id", ""))
    if not STUDENT_ID_RE.match(sid):
        errors.append("ID_INVALID")
    name_en = c.text(v.get("name_en", ""), 200)
    if len(name_en) < 3:
        errors.append("NAME_MISSING")
    name_ar = c.text(v.get("name_ar", ""), 200) or None
    ph = None
    if v.get("phone", "").strip():
        ph = c.phone(v["phone"])
        if not ph:
            errors.append("PHONE_INVALID")
    em = None
    if v.get("email", "").strip():
        em = c.email(v["email"])
        if not em:
            errors.append("EMAIL_INVALID")
    level = None
    if v.get("level", "").strip():
        d = c.digits(v["level"])
        level = int(d) if d else None
        if level is None or not 1 <= level <= 7:
            errors.append("LEVEL_INVALID")
            level = None
    guardian = None
    gph_raw = v.get("guardian_phone", "").strip()
    if gph_raw:
        gph = c.phone(gph_raw)
        if not gph:
            errors.append("GUARDIAN_PHONE_INVALID")
        elif gph == ph:
            errors.append("GUARDIAN_SAME_PHONE")
        else:
            guardian = {"phone": gph}
    data = {
        "identifier": sid, "name": name_en, "name_ar": name_ar, "email": em, "phone": ph,
        "faculty": c.text(v.get("faculty", ""), 200) or None, "faculty_ar": c.text(v.get("faculty_ar", ""), 200) or None,
        "level": level, "guardian_name": c.text(v.get("guardian_name", ""), 200) or None,
        "guardian_name_ar": c.text(v.get("guardian_name_ar", ""), 200) or None,
    }
    return data, errors, guardian or {}


async def import_students(session: AsyncSession, actor: Account, file_name: str, content_type: str,
                          data_base64: str, dry_run: bool) -> dict:
    from app.modules.subscriptions.router import GuardianStudentLink

    sheet = read_sheet(file_name, content_type, data_base64, ALIASES, REQUIRED)
    cleaned = [(r.number, *_clean(r.values)) for r in sheet]

    ids = {d["identifier"] for _, d, _, _ in cleaned if d["identifier"]}
    phones = {d["phone"] for _, d, _, _ in cleaned if d["phone"]} | {g["phone"] for _, _, _, g in cleaned if g}
    existing_by_key = {a.identifier_key: a for a in (await session.scalars(
        select(Account).where(Account.identifier_key.in_([normalize_identifier(i) for i in ids | phones]))
    )).all()} if ids or phones else {}
    by_phone: dict[str, list[Account]] = {}
    if phones:
        for a in (await session.scalars(select(Account).where(Account.phone.in_(phones)))).all():
            by_phone.setdefault(a.phone, []).append(a)

    seen_ids: dict[str, int] = {}
    seen_phones: dict[str, int] = {}
    out: list[dict] = []
    created = updated = linked = guardians_created = 0
    for number, data, errors, guardian in cleaned:
        sid = data["identifier"]
        errors = list(errors)
        if sid and sid in seen_ids:
            errors.append("DUPLICATE_IN_SHEET")
        if data["phone"] and data["phone"] in seen_phones:
            errors.append("DUPLICATE_PHONE_IN_SHEET")
        account = existing_by_key.get(normalize_identifier(sid)) if sid else None
        if account is not None and account.role != "student":
            errors.append("ID_TAKEN_OTHER_ROLE")
        if account is None and not data["phone"] and "PHONE_INVALID" not in errors:
            errors.append("PHONE_MISSING")  # a new student signs in with a code to this number
        if data["phone"]:
            others = [a for a in by_phone.get(data["phone"], []) if account is None or a.id != account.id]
            if others:
                errors.append("PHONE_TAKEN")
        g_account: Optional[Account] = None
        if guardian:
            g_account = existing_by_key.get(normalize_identifier(guardian["phone"]))
            if g_account is not None and g_account.role != "parent":
                errors.append("GUARDIAN_PHONE_TAKEN")
            elif g_account is None and any(a.role != "parent" for a in by_phone.get(guardian["phone"], [])):
                errors.append("GUARDIAN_PHONE_TAKEN")
        if sid:
            seen_ids.setdefault(sid, number)
        if data["phone"]:
            seen_phones.setdefault(data["phone"], number)
        label = data["name_ar"] or data["name"]
        if errors:
            out.append(c.row_out(number, sid, label, "error", sorted(set(errors))))
            continue

        if account is None:
            action, changes = "create", []
            if not dry_run:
                account = Account(identifier=sid, identifier_key=normalize_identifier(sid), role="student",
                                  is_active=True, **{k: data[k] for k in FIELDS})
                session.add(account)
                await session.flush()
                existing_by_key[account.identifier_key] = account
                by_phone.setdefault(account.phone, []).append(account)
            created += 1
        else:
            changes = [k for k in FIELDS if data[k] is not None and getattr(account, k) != data[k]]
            action = "update" if changes else "unchanged"
            if not dry_run:
                for k in changes:
                    setattr(account, k, data[k])
            updated += 1 if changes else 0

        if guardian:
            if g_account is None:
                changes.append("guardian_created")
                guardians_created += 1
                if not dry_run:
                    g_name = data["guardian_name"] or f"Guardian of {data['name']}"
                    g_name_ar = data["guardian_name_ar"] or (f"ولي أمر {data['name_ar']}" if data["name_ar"] else None)
                    g_account = Account(identifier=guardian["phone"], identifier_key=normalize_identifier(guardian["phone"]),
                                        phone=guardian["phone"], name=g_name, name_ar=g_name_ar, role="parent", is_active=True)
                    session.add(g_account)
                    await session.flush()
                    existing_by_key[g_account.identifier_key] = g_account
                    by_phone.setdefault(g_account.phone, []).append(g_account)
            if g_account is not None and account is not None and account.id is not None:
                link = await session.scalar(select(GuardianStudentLink).where(
                    GuardianStudentLink.guardian_account_id == g_account.id,
                    GuardianStudentLink.student_account_id == account.id))
                if link is None:
                    if "guardian_created" not in changes:
                        changes.append("guardian_linked")
                    linked += 1
                    if not dry_run:
                        session.add(GuardianStudentLink(guardian_account_id=g_account.id, student_account_id=account.id))
            elif g_account is not None:
                changes.append("guardian_linked")
            if action == "unchanged" and changes:
                action = "update"
        out.append(c.row_out(number, sid, label, action, [], changes))

    result = {"dry_run": dry_run, "summary": c.summary(out), "rows": out,
              "guardians_created": guardians_created}
    if not dry_run:
        s = result["summary"]
        await write_audit(session, actor_id=actor.id, action="students_imported", area="users", target=file_name[:200],
                          detail=f"{s['create']} new, {s['update']} updated, {s['error']} skipped")
        await session.commit()
    return result
