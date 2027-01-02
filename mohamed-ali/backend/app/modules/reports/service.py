from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from app.common.i18n import person_name, request_lang
from app.modules.reports.generators import (
    MAX_PDF_ROWS,
    build_export_filename,
    generate_excel_report,
    generate_pdf_report,
    now_cairo,
    piasters_to_egp,
)
from app.modules.reports.repository import ReportsRepository
from app.modules.reports.schemas import (
    AuditActorSchema,
    AuditArea,
    AuditLogItemResponse,
    AuditLogListResponse,
    AuditQueryParams,
    ReportAppliedFilters,
    ReportCatalogItem,
    ReportCatalogResponse,
    ReportColumnSchema,
    ReportJsonResponse,
    ReportQueryParams,
    ReportSummaryItem,
    ReportType,
)



# The activity log page only knows these action names (frontend/src/features/admin-system/schema.ts).
# Older write sites used other names; map them, and hide rows the page cannot show (report exports).
_AUDIT_ACTION_ALIASES = {
    "event_created": "event_requested",
    "user_created": "user_added",
    "announcement_published": "announcement_posted",
}
_DISCIPLINE_ACTIONS = {"warning": "student_warned", "suspension": "student_suspended", "ban": "student_banned"}
FRONTEND_AUDIT_ACTIONS = {
    "payment_approved", "payment_rejected", "office_payment", "request_opened", "request_approved",
    "request_rejected", "request_resolved", "complaint_forwarded", "forward_replied", "violation_opened",
    "violation_closed", "announcement_posted", "sos_action", "replacement_sent", "event_requested",
    "event_cancelled", "event_confirmed", "event_declined", "event_registration_opened",
    "event_registration_closed", "user_added", "user_stopped", "user_activated", "user_role_changed",
    "return_time_changed", "booking_opened", "booking_extended", "booking_closed", "student_warned",
    "student_suspended", "student_banned", "discipline_lifted", "line_created", "line_deleted",
    "lines_merged", "driver_updated", "driver_added", "bus_driver_changed",
    "students_imported", "drivers_imported", "term_started", "stop_location_set", "gps_device_added",
    "gps_device_updated",
}
AUDIT_ACTION_AREA = {"user_added": "users", "user_stopped": "users", "user_activated": "users",
                     "user_role_changed": "users", "event_requested": "events", "announcement_posted": "announcements",
                     "student_warned": "discipline", "student_suspended": "discipline", "student_banned": "discipline",
                     "students_imported": "users", "drivers_imported": "fleet", "term_started": "booking",
                     "stop_location_set": "lines", "gps_device_added": "lines", "gps_device_updated": "lines"}


def frontend_audit_action(action: str, detail: object = None) -> str | None:
    if action == "discipline_created":
        action = _DISCIPLINE_ACTIONS.get(str(detail), "student_warned")
    elif action == "user_updated":
        action = "user_stopped" if "active=False" in str(detail or "") else "user_role_changed"
    action = _AUDIT_ACTION_ALIASES.get(action, action)
    return action if action in FRONTEND_AUDIT_ACTIONS else None

AUDIT_SCAN_LIMIT = 20_000

_ROLE_LABELS = {
    "super_admin": ("مدير النظام", "Super admin"), "transport_admin": ("إدارة النقل", "Transportation"),
    "finance": ("المالية", "Finance"), "clinic": ("العيادة", "Clinic"),
    "student_affairs": ("شؤون الطلاب", "Student Affairs"), "secretary_general": ("الأمين العام", "Secretary General"),
    "bus_company": ("أبو الهول", "Abu El Hol"), "hse": ("السلامة والصحة المهنية", "HSE"),
    "registration": ("إدارة التسجيل", "Registration"), "employee": ("موظف", "Employee"),
}
_KIND_LABELS = {
    "official": ("إعلان رسمي", "Official"), "delay": ("تأخير", "Delay"), "service_change": ("تغيير في الخدمة", "Service change"),
    "warning": ("إنذار", "Warning"), "suspension": ("إيقاف مؤقت", "Suspension"), "ban": ("حظر", "Ban"),
}
_IMPORT_RE = re.compile(r"^(\d+) new, (\d+) updated, (\d+) skipped$")


def audit_detail_text(action: str, detail: str | None, lang: str) -> str | None:
    """The note in the page's language instead of the stored machine text ("role=finance; active=False")."""
    if not detail:
        return detail
    ar = lang == "ar"
    pick = lambda pair: pair[0] if ar else pair[1]  # noqa: E731
    if action in {"user_updated", "user_stopped", "user_role_changed", "user_activated"} and detail.startswith("role="):
        parts = dict(p.split("=", 1) for p in detail.split("; ") if "=" in p)
        role = pick(_ROLE_LABELS.get(parts.get("role", ""), (parts.get("role", ""),) * 2))
        active = parts.get("active") == "True"
        state = ("نشط" if active else "موقوف") if ar else ("active" if active else "stopped")
        return f"{role} · {state}"
    if action in {"user_added", "user_created"} and detail in _ROLE_LABELS:
        return pick(_ROLE_LABELS[detail])
    if detail in _KIND_LABELS:
        return pick(_KIND_LABELS[detail])
    if action == "term_started" and "; " in detail:
        from app.common.i18n import term_label

        name, closed = detail.split("; ", 1)
        n = closed.split(" ", 1)[0]
        return f"{term_label(name, lang)} · " + (f"أُغلق {n} حجز من الفصل السابق" if ar else f"{n} bookings of the last term closed")
    m = _IMPORT_RE.match(detail)
    if m:
        new, upd, skip = m.groups()
        return (f"{new} جديد، {upd} تحديث، {skip} تم تخطيه" if ar else f"{new} new, {upd} updated, {skip} skipped")
    return detail


class ReportsDomainError(Exception):
    """خطأ قياسي لموديول التقارير يطابق عقد {"code": "UPPER_SNAKE_CASE", "message": "..."}."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class ExportedFileResult:
    content: bytes
    filename: str
    media_type: str


# مصفوفة الصلاحيات المعتمدة في العقد الرسمي
ROLE_REPORT_PERMISSIONS: dict[str, set[ReportType]] = {
    "super_admin": {"roster", "payments", "attendance", "seat_occupancy", "finance_summary"},
    "transport_admin": {"roster", "attendance", "seat_occupancy"},
    "finance": {"roster", "payments", "seat_occupancy", "finance_summary"},
    "secretary_general": {
        "roster", "payments", "attendance", "seat_occupancy", "finance_summary"
    },
}

# تسميات خلايا تقرير المدفوعات حسب لغة الطلب (frontend/src/features/reports/mock.ts).
PAYMENT_STATUS_LABELS: dict[str, tuple[str, str]] = {
    "pending_review": ("قيد المراجعة", "Waiting for review"),
    "approved": ("مقبول", "Approved"),
    "rejected": ("مرفوض", "Rejected"),
}
PAYMENT_METHOD_LABELS: dict[str, tuple[str, str]] = {
    "bank_deposit": ("إيداع بنكي", "Bank deposit"),
    "bank_transfer": ("تحويل بنكي", "Bank transfer"),
    "card_at_office": ("فيزا في مكتب A045", "Visa at office A045"),
}

VALID_REPORT_TYPES: set[str] = {
    "roster", "payments", "attendance", "seat_occupancy", "finance_summary"
}
MAX_ATTENDANCE_DAYS = 31


class ReportsService:
    """طبقة منطق الأعمال والصلاحيات وتنسيق البيانات لموديول التقارير وسجل الرقابة."""

    def __init__(self, repo: ReportsRepository) -> None:
        self.repo = repo

    # ------------------------------------------------------------------
    # 1. كتالوج التقارير المسموحة للدور الحالي (GET /admin/reports)
    # ------------------------------------------------------------------
    def get_catalog_for_role(
        self,
        *,
        role: str,
        lang: Literal["ar", "en"] = "ar",
    ) -> ReportCatalogResponse:
        allowed = ROLE_REPORT_PERMISSIONS.get(role)
        if not allowed:
            raise ReportsDomainError(
                status_code=403,
                code="FORBIDDEN",
                message="You do not have permission to access administrative reports.",
            )

        catalog_defs: list[tuple[ReportType, str, str, str, str, bool]] = [
            (
                "roster",
                "كشف الطلاب المشتركين",
                "Subscribed Students Roster",
                "قائمة الطلاب النشطين على كل خط ومحطاتهم ومواعيد ركوبهم.",
                "Active subscribed students per line with stops and pickup times.",
                False,
            ),
            (
                "payments",
                "تقرير المدفوعات والتحصيل",
                "Payments & Collections Report",
                "سجل الإيصالات والمدفوعات المعتمدة والمرفوضة وتحت المراجعة.",
                "Log of receipts and payments across statuses and payment methods.",
                True,
            ),
            (
                "attendance",
                "تقرير الحضور والغياب اليومي",
                "Daily Attendance Report",
                "إحصائيات الركوب والغياب وبلاغات عدم الحضور لكل خط يومياً (حد أقصى 31 يوماً).",
                "Daily boarding, absence, and not-going counts per line (max 31 days).",
                True,
            ),
            (
                "seat_occupancy",
                "تقرير إشغال المقاعد",
                "Seat Occupancy Report",
                "مقارنة سعة الباصات بعدد المشتركين ومتوسط الركاب اليومي ونسبة الإشغال.",
                "Bus capacity vs active subscriptions, average daily riders, and occupancy rate.",
                True,
            ),
            (
                "finance_summary",
                "الملخص المالي",
                "Finance summary",
                "لكل خط: المبالغ المحصلة، والحجوزات غير المدفوعة، والاستردادات في الفترة، مع الإجمالي والصافي.",
                "Per line: collected, not paid yet and refunds in the period, with totals and net.",
                True,
            ),
        ]

        items = [
            ReportCatalogItem(
                type=r_type,
                title=title_ar if lang == "ar" else title_en,
                description=desc_ar if lang == "ar" else desc_en,
                uses_period=uses_period,
            )
            for r_type, title_ar, title_en, desc_ar, desc_en, uses_period in catalog_defs
            if r_type in allowed
        ]
        return ReportCatalogResponse(items=items)

    # ------------------------------------------------------------------
    # 2. تنفيذ التقرير (JSON أو تصدير XLSX / PDF)
    # ------------------------------------------------------------------
    async def generate_report(
        self,
        *,
        actor_id: UUID,
        actor_role: str,
        raw_report_type: str,
        params: ReportQueryParams,
        lang: Literal["ar", "en"] = "ar",
        ip_address: str | None = None,
    ) -> ReportJsonResponse | ExportedFileResult:
        # الخطوة 1: فحص الصلاحيات أولاً (RBAC - 403)
        allowed_for_role = ROLE_REPORT_PERMISSIONS.get(actor_role)
        if not allowed_for_role:
            raise ReportsDomainError(
                status_code=403,
                code="FORBIDDEN",
                message="You do not have permission to access reports.",
            )

        # الخطوة 2: التحقق من وجود نوع التقرير (404) ثم صلاحية الدور على هذا النوع بالتحديد (403)
        if raw_report_type not in VALID_REPORT_TYPES:
            raise ReportsDomainError(
                status_code=404,
                code="REPORT_NOT_FOUND",
                message=f"Unknown report type '{raw_report_type}'.",
            )

        report_type: ReportType = raw_report_type  # type: ignore[assignment]
        if report_type not in allowed_for_role:
            raise ReportsDomainError(
                status_code=403,
                code="FORBIDDEN",
                message=f"Role '{actor_role}' is not allowed to access '{report_type}' report.",
            )

        # الخطوة 3: التحقق من وجود الخط إذا تم تمرير فلتر line (404)
        normalized_line = params.line.strip() if params.line else None
        if normalized_line:
            exists = await self.repo.line_exists(normalized_line)
            if not exists:
                raise ReportsDomainError(
                    status_code=404,
                    code="LINE_NOT_FOUND",
                    message=f"Line '{normalized_line}' does not exist.",
                )

        # الخطوة 4: التحقق من صحة نطاق التاريخ (422 INVALID_RANGE)
        if params.from_date and params.to_date and params.from_date > params.to_date:
            raise ReportsDomainError(
                status_code=422,
                code="INVALID_RANGE",
                message="'from' date must not be after 'to' date.",
            )

        # ضبط التواريخ الافتراضية للتقارير المعتمدة على فترة
        today = now_cairo().date()
        if report_type == "roster":
            effective_from: date | None = None
            effective_to: date | None = None
        else:
            effective_to = params.to_date or today
            if report_type == "attendance":
                # Agreement: attendance "this week so far". Week starts Sunday
                # (frontend/src/features/reports/mock.ts periodOf: today - getUTCDay()).
                default_from = today - timedelta(days=(today.weekday() + 1) % 7)
            else:
                # Agreement (Reports changes, Nov 13): "this month so far".
                default_from = today.replace(day=1)
            if params.from_date:
                effective_from = params.from_date
            elif params.to_date and params.to_date < default_from:
                effective_from = params.to_date  # same rule as the frontend reference mock
            else:
                effective_from = default_from

        # الخطوة 5: التحقق من الحد الأقصى لفترة تقرير الحضور (422 REPORT_RANGE_TOO_LONG)
        if (
            report_type == "attendance"
            and effective_from is not None
            and effective_to is not None
            and (effective_to - effective_from).days + 1 > MAX_ATTENDANCE_DAYS
        ):
            raise ReportsDomainError(
                status_code=422,
                code="REPORT_RANGE_TOO_LONG",
                message=f"Attendance report date range cannot exceed {MAX_ATTENDANCE_DAYS} days.",
            )

        # الخطوة 6: جلب البيانات وبناء الأعمدة والملخص الموحد
        title = self._get_report_title(report_type, lang)
        columns = self._get_report_columns(report_type, lang)
        all_rows = await self._fetch_rows(
            report_type=report_type,
            line=normalized_line,
            from_date=effective_from,
            to_date=effective_to,
            lang=lang,
        )

        applied_filters = ReportAppliedFilters(
            line=normalized_line,
            from_date=effective_from,
            to_date=effective_to,
        )

        # إذا كان الطلب JSON: نُرجع الصفحة المطلوبة + الملخص بالقيم الداخلية (piasters)
        if params.format == "json":
            total = len(all_rows)
            start_idx = (params.page - 1) * params.page_size
            end_idx = start_idx + params.page_size
            paged_rows = self._localize_rows(report_type, all_rows, lang)[start_idx:end_idx]
            json_summary = self._build_summary(
                report_type=report_type,
                rows=all_rows,
                lang=lang,
                for_export=False,
            )
            return ReportJsonResponse(
                type=report_type,
                title=title,
                columns=columns,
                rows=paged_rows,
                total=total,
                page=params.page,
                page_size=params.page_size,
                filters=applied_filters,
                summary=json_summary,
                generated_at=now_cairo(),
            )

        # الخطوة 7: التحقق من حد 2000 صف قبل توليد PDF (422 REPORT_TOO_LARGE_FOR_PDF)
        if params.format == "pdf" and len(all_rows) > MAX_PDF_ROWS:
            raise ReportsDomainError(
                status_code=422,
                code="REPORT_TOO_LARGE_FOR_PDF",
                message=f"PDF export supports up to {MAX_PDF_ROWS} rows (got {len(all_rows)}). Use XLSX instead.",
            )

        # تجهيز ملخص التصدير (تحويل أي مبالغ مالية من قرش إلى جنيه EGP)
        export_rows = self._localize_rows(report_type, all_rows, lang)
        export_summary = self._build_summary(
            report_type=report_type,
            rows=all_rows,
            lang=lang,
            for_export=True,
        )
        filename = build_export_filename(
            report_type=report_type,
            file_format=params.format,
            filters=applied_filters,
            reference_date=today,
        )

        # تسجيل عملية التصدير في report_exports
        export_record = await self.repo.create_report_export(
            requested_by=actor_id,
            report_type=report_type,
            file_format=params.format,
            parameters={
                "line": normalized_line,
                "from": effective_from.isoformat() if effective_from else None,
                "to": effective_to.isoformat() if effective_to else None,
                "lang": lang,
                "rows_count": len(all_rows),
            },
        )

        if params.format == "xlsx":
            file_bytes = generate_excel_report(
                title=title,
                columns=columns,
                rows=export_rows,
                filters=applied_filters,
                summary=export_summary,
                lang=lang,
            )
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else:
            file_bytes = generate_pdf_report(
                title=title,
                columns=columns,
                rows=export_rows,
                filters=applied_filters,
                summary=export_summary,
                lang=lang,
                logo_data_uri=self._load_official_logo_data_uri(),
            )
            media_type = "application/pdf"

        await self.repo.complete_report_export(export_record)

        # تسجيل التصدير في سجل الرقابة Append-Only (AuditLog)
        await self.repo.append_audit_log(
            actor_id=actor_id,
            action=f"export_report_{params.format}",
            entity_name="reports",
            entity_id=export_record.id,
            changes={
                "report_type": report_type,
                "file_format": params.format,
                "filename": filename,
                "filters": {
                    "line": normalized_line,
                    "from": effective_from.isoformat() if effective_from else None,
                    "to": effective_to.isoformat() if effective_to else None,
                },
                "rows_count": len(all_rows),
            },
            ip_address=ip_address,
        )

        return ExportedFileResult(
            content=file_bytes,
            filename=filename,
            media_type=media_type,
        )

    # ------------------------------------------------------------------
    # 3. سجل العمليات والرقابة (GET /admin/audit - super_admin فقط)
    # ------------------------------------------------------------------
    async def list_audit_logs(
        self,
        *,
        actor_role: str,
        params: AuditQueryParams,
    ) -> AuditLogListResponse:
        if actor_role != "super_admin":
            raise ReportsDomainError(
                status_code=403,
                code="FORBIDDEN",
                message="Only super_admin can access the audit log.",
            )

        # Rows the page can't show (internal actions) are dropped before paging, so every page
        # has page_size rows and `total` matches what the pages hold.
        raw_items, _ = await self.repo.list_audit_logs(
            area=params.area,
            q=params.q,
            page=1,
            page_size=AUDIT_SCAN_LIMIT,
        )
        shown = [
            row for row in raw_items
            if frontend_audit_action(row["action"], (row.get("changes") or {}).get("detail")) is not None
        ]
        total = len(shown)
        start = (params.page - 1) * params.page_size
        raw_items = shown[start:start + params.page_size]

        items: list[AuditLogItemResponse] = []
        for row in raw_items:
            changes = row.get("changes") or {}
            action = frontend_audit_action(row["action"], changes.get("detail"))
            if action is None:
                continue
            # target نص مطلوب في العقد، فالسطر الذي لا هدف له يرسل نصاً فارغاً بدل null.
            target = (
                changes.get("filename")
                or changes.get("reference")
                # An account shows as "ID · name", anything else as a short reference, never a bare UUID.
                or (f'{row["target_identifier"]} · {person_name(row.get("target_name"), row.get("target_name_ar"))}'
                    if row.get("target_identifier") else "")
                or (f'#{str(row["entity_id"])[:8]}' if row.get("entity_id") else "")
            )
            detail = audit_detail_text(row["action"], changes.get("detail") or changes.get("note"), request_lang())

            # ضمان أن area تنتمي للقيم المعتمدة
            area_val: AuditArea = (
                row["area"]
                if row.get("area") in AuditArea.__args__  # type: ignore[attr-defined]
                else AUDIT_ACTION_AREA.get(action, "requests")
            )

            items.append(
                AuditLogItemResponse(
                    audit_id=row["audit_id"],
                    at=row["at"],
                    actor=AuditActorSchema(
                        name=person_name(row.get("actor_name"), row.get("actor_name_ar")) or "System",
                        identifier=row.get("actor_identifier"),
                        role=row.get("actor_role"),
                    ),
                    action=action,
                    area=area_val,
                    target=target,
                    detail=detail,
                )
            )

        return AuditLogListResponse(
            items=items, total=total, page=params.page, page_size=params.page_size
        )

    # ------------------------------------------------------------------
    # دوال مساعدة داخلية لبناء الأعمدة والملخصات وتحميل الشعار
    # ------------------------------------------------------------------
    async def _fetch_rows(
        self,
        *,
        report_type: ReportType,
        line: str | None,
        from_date: date | None,
        to_date: date | None,
        lang: str,
    ) -> list[dict[str, Any]]:
        if report_type == "roster":
            return await self.repo.fetch_roster_rows(line=line, lang=lang)
        if report_type == "payments":
            assert from_date is not None and to_date is not None
            return await self.repo.fetch_payments_rows(
                line=line, from_date=from_date, to_date=to_date, lang=lang
            )
        if report_type == "attendance":
            assert from_date is not None and to_date is not None
            return await self.repo.fetch_attendance_rows(
                line=line, from_date=from_date, to_date=to_date, lang=lang
            )
        if report_type == "finance_summary":
            assert from_date is not None and to_date is not None
            return self._with_finance_total(
                await self.repo.fetch_finance_summary_rows(
                    line=line, from_date=from_date, to_date=to_date, lang=lang
                ),
                lang,
            )
        assert from_date is not None and to_date is not None
        return await self.repo.fetch_seat_occupancy_rows(
            line=line, from_date=from_date, to_date=to_date, lang=lang
        )

    @staticmethod
    def _with_finance_total(rows: list[dict[str, Any]], lang: str) -> list[dict[str, Any]]:
        """Finance summary: the last row is the total (frontend mock: `rows: [...rows, total]`)."""
        keys = (
            "subscribers", "paid_count", "collected", "pending_review", "not_paid",
            "refunds_requested", "refunds_approved", "refunds_rejected", "refunded", "net",
        )
        total: dict[str, Any] = {k: sum(int(r.get(k) or 0) for r in rows) for k in keys}
        total["line"] = "الإجمالي" if lang == "ar" else "Total"
        total["line_name"] = ""
        return [*rows, total]

    def _get_report_title(self, report_type: ReportType, lang: str) -> str:
        titles: dict[ReportType, tuple[str, str]] = {
            "roster": ("كشف الطلاب المشتركين", "Subscribed Students Roster"),
            "payments": ("تقرير المدفوعات والتحصيل", "Payments & Collections Report"),
            "attendance": ("تقرير الحضور والغياب اليومي", "Daily Attendance Report"),
            "seat_occupancy": ("تقرير إشغال المقاعد", "Seat Occupancy Report"),
            "finance_summary": ("الملخص المالي", "Finance summary"),
        }
        ar, en = titles[report_type]
        return ar if lang == "ar" else en

    def _get_report_columns(
        self, report_type: ReportType, lang: str
    ) -> list[ReportColumnSchema]:
        is_ar = lang == "ar"
        if report_type == "roster":
            return [
                ReportColumnSchema(key="line_code", label="الخط" if is_ar else "Line", kind="text"),
                ReportColumnSchema(key="line_name", label="اسم الخط" if is_ar else "Line Name", kind="text"),
                ReportColumnSchema(key="student_id", label="الرقم الجامعي" if is_ar else "Student ID", kind="text"),
                ReportColumnSchema(key="student_name", label="الاسم" if is_ar else "Student Name", kind="text"),
                ReportColumnSchema(key="stop_name", label="المحطة" if is_ar else "Stop", kind="text"),
                ReportColumnSchema(key="pickup_time", label="موعد الركوب" if is_ar else "Pickup Time", kind="time"),
            ]
        if report_type == "payments":
            return [
                ReportColumnSchema(key="paid_on", label="التاريخ" if is_ar else "Date", kind="date"),
                ReportColumnSchema(key="reference_number", label="المرجع" if is_ar else "Reference", kind="text"),
                ReportColumnSchema(key="student_id", label="الرقم الجامعي" if is_ar else "Student ID", kind="text"),
                ReportColumnSchema(key="student_name", label="الاسم" if is_ar else "Student Name", kind="text"),
                ReportColumnSchema(key="line_code", label="الخط" if is_ar else "Line", kind="text"),
                ReportColumnSchema(key="method", label="الطريقة" if is_ar else "Method", kind="text"),
                ReportColumnSchema(key="amount_piasters", label="المبلغ" if is_ar else "Amount", kind="money"),
                ReportColumnSchema(key="status", label="الحالة" if is_ar else "Status", kind="text"),
                ReportColumnSchema(key="reviewed_by", label="المراجع" if is_ar else "Reviewed By", kind="text"),
            ]
        if report_type == "attendance":
            return [
                ReportColumnSchema(key="service_date", label="التاريخ" if is_ar else "Date", kind="date"),
                ReportColumnSchema(key="line_code", label="الخط" if is_ar else "Line", kind="text"),
                ReportColumnSchema(key="line_name", label="اسم الخط" if is_ar else "Line Name", kind="text"),
                ReportColumnSchema(key="subscribed_count", label="المشتركين" if is_ar else "Subscribed", kind="number"),
                ReportColumnSchema(key="rode_count", label="ركبوا الحافلة" if is_ar else "Rode", kind="number"),
                ReportColumnSchema(key="not_going_count", label="لن يذهبوا" if is_ar else "Not Going", kind="number"),
                ReportColumnSchema(key="absent_count", label="الغياب" if is_ar else "Absent", kind="number"),
                ReportColumnSchema(key="attendance_rate", label="نسبة الحضور %" if is_ar else "Attendance %", kind="percent"),
            ]
        if report_type == "finance_summary":
            return [
                ReportColumnSchema(key="line", label="الخط" if is_ar else "Line", kind="text"),
                ReportColumnSchema(key="line_name", label="اسم الخط" if is_ar else "Line name", kind="text"),
                ReportColumnSchema(key="subscribers", label="المشتركين" if is_ar else "Subscribers", kind="number"),
                ReportColumnSchema(key="paid_count", label="دفعوا" if is_ar else "Paid", kind="number"),
                ReportColumnSchema(key="collected", label="المبالغ المحصلة" if is_ar else "Collected", kind="money"),
                ReportColumnSchema(key="pending_review", label="قيد المراجعة" if is_ar else "Waiting for review", kind="number"),
                ReportColumnSchema(key="not_paid", label="حجوزات غير مدفوعة" if is_ar else "Booked, not paid", kind="number"),
                ReportColumnSchema(key="refunds_requested", label="طلبات الاسترداد" if is_ar else "Refunds asked", kind="number"),
                ReportColumnSchema(key="refunds_approved", label="استردادات مقبولة" if is_ar else "Refunds approved", kind="number"),
                ReportColumnSchema(key="refunds_rejected", label="استردادات مرفوضة" if is_ar else "Refunds rejected", kind="number"),
                ReportColumnSchema(key="refunded", label="المسترد" if is_ar else "Refunded", kind="money"),
                ReportColumnSchema(key="net", label="الصافي" if is_ar else "Net", kind="money"),
            ]
        return [
            ReportColumnSchema(key="line_code", label="الخط" if is_ar else "Line", kind="text"),
            ReportColumnSchema(key="line_name", label="اسم الخط" if is_ar else "Line Name", kind="text"),
            ReportColumnSchema(key="seats_total", label="المقاعد" if is_ar else "Total Seats", kind="number"),
            ReportColumnSchema(key="subscribed_count", label="المشتركين" if is_ar else "Subscribed", kind="number"),
            ReportColumnSchema(key="empty_seats", label="المقاعد الفارغة" if is_ar else "Empty Seats", kind="number"),
            ReportColumnSchema(key="avg_daily_riders", label="متوسط الركاب/يوم" if is_ar else "Avg Daily Riders", kind="number"),
            ReportColumnSchema(key="occupancy_rate", label="نسبة الإشغال %" if is_ar else "Occupancy %", kind="percent"),
        ]

    def _localize_rows(
        self, report_type: ReportType, rows: list[dict[str, Any]], lang: str
    ) -> list[dict[str, Any]]:
        """كتابة خلايا الحالة والطريقة في تقرير المدفوعات بلغة الطلب.

        القيمة غير المعروفة تبقى كما هي، فلا نختلق تسمية لحالة أو طريقة لا يعرفها المصدر.
        """
        if report_type != "payments":
            return rows
        index = 0 if lang == "ar" else 1
        localized: list[dict[str, Any]] = []
        for row in rows:
            copy = dict(row)
            for key, labels in (
                ("status", PAYMENT_STATUS_LABELS),
                ("method", PAYMENT_METHOD_LABELS),
            ):
                value = copy.get(key)
                if isinstance(value, str) and value in labels:
                    copy[key] = labels[value][index]
            localized.append(copy)
        return localized

    def _build_summary(
        self,
        *,
        report_type: ReportType,
        rows: list[dict[str, Any]],
        lang: str,
        for_export: bool,
    ) -> list[ReportSummaryItem]:
        is_ar = lang == "ar"
        _ = for_export  # الملخص نصي في JSON وفي الملفات، فلم يبق فرق بين الحالتين
        currency = "ج.م" if is_ar else "EGP"

        def count(value: int) -> str:
            # العقد يطلب value نصاً بأرقام لاتينية (summary.value: string).
            return f"{int(value):,}"

        def money(piasters: int) -> str:
            return f"{piasters_to_egp(piasters):,.2f} {currency}"

        if report_type == "roster":
            distinct_lines = len({r.get("line_code") for r in rows if r.get("line_code")})
            return [
                ReportSummaryItem(
                    label="إجمالي الطلاب المشتركين" if is_ar else "Total Subscribed Students",
                    value=count(len(rows)),
                ),
                ReportSummaryItem(
                    label="عدد الخطوط" if is_ar else "Active Lines",
                    value=count(distinct_lines),
                ),
            ]

        if report_type == "payments":
            approved_piasters = sum(
                int(r.get("amount_piasters") or 0)
                for r in rows
                if r.get("status") == "approved"
            )
            pending_piasters = sum(
                int(r.get("amount_piasters") or 0)
                for r in rows
                if r.get("status") == "pending_review"
            )
            return [
                ReportSummaryItem(
                    label="إجمالي العمليات" if is_ar else "Total Transactions",
                    value=count(len(rows)),
                ),
                ReportSummaryItem(
                    label="إجمالي المعتمد" if is_ar else "Total Approved",
                    value=money(approved_piasters),
                ),
                ReportSummaryItem(
                    label="تحت المراجعة" if is_ar else "Pending Review",
                    value=money(pending_piasters),
                ),
            ]

        if report_type == "attendance":
            total_rode = sum(int(r.get("rode_count") or 0) for r in rows)
            total_absent = sum(int(r.get("absent_count") or 0) for r in rows)
            total_not_going = sum(int(r.get("not_going_count") or 0) for r in rows)
            return [
                ReportSummaryItem(label="إجمالي الركاب" if is_ar else "Total Rode", value=count(total_rode)),
                ReportSummaryItem(label="إجمالي الغياب" if is_ar else "Total Absent", value=count(total_absent)),
                ReportSummaryItem(label="لن يذهبوا" if is_ar else "Not Going", value=count(total_not_going)),
            ]

        if report_type == "finance_summary":
            total = rows[-1] if rows else {}
            return [
                ReportSummaryItem(label="المبالغ المحصلة" if is_ar else "Collected", value=money(int(total.get("collected") or 0))),
                ReportSummaryItem(label="المسترد" if is_ar else "Refunded", value=money(int(total.get("refunded") or 0))),
                ReportSummaryItem(label="الصافي" if is_ar else "Net", value=money(int(total.get("net") or 0))),
                ReportSummaryItem(label="حجوزات غير مدفوعة" if is_ar else "Booked, not paid", value=count(int(total.get("not_paid") or 0))),
            ]

        total_seats = sum(int(r.get("seats_total") or 0) for r in rows)
        total_sub = sum(int(r.get("subscribed_count") or 0) for r in rows)
        overall_rate = round((total_sub / total_seats) * 100.0, 1) if total_seats > 0 else 0.0
        return [
            ReportSummaryItem(label="إجمالي المقاعد" if is_ar else "Total Seats", value=count(total_seats)),
            ReportSummaryItem(label="إجمالي المشتركين" if is_ar else "Total Subscribed", value=count(total_sub)),
            ReportSummaryItem(label="نسبة الإشغال الكلية" if is_ar else "Overall Occupancy", value=f"{overall_rate}%"),
        ]

    @staticmethod
    def _load_official_logo_data_uri() -> str | None:
        """محاولة قراءة شعار الجامعة الرسمي من مجلد الأصول وتحويله إلى Data URI للـ PDF."""
        candidate_paths = [
            Path("app/assets/sutech_logo.png"),
            Path("app/static/sutech_logo.png"),
        ]
        for path in candidate_paths:
            if path.is_file():
                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
                return f"data:image/png;base64,{encoded}"
        return None