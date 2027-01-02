from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.reports.generators.formatting import now_cairo
from app.modules.reports.models import AuditLog, ReportExport
from app.modules.reports import policy as reports_policy
from app.modules.reports.schema_map import (
    STUDENT_IDENTIFIER,
    STUDENT_KEY,
    STUDENT_NAME,
    STUDENT_ROLE,
    STUDENT_TABLE,
    subscription_on_day_sql,
)
from app.modules.reports.schemas import AuditArea, ReportFormat, ReportType


FINANCE_INT_KEYS = (
    "subscribers", "paid_count", "collected", "pending_review", "not_paid",
    "refunds_requested", "refunds_approved", "refunds_rejected", "refunded",
)


class ReportsRepository:
    """
    طبقة الوصول لقاعدة البيانات لموديول التقارير وسجل الرقابة:
    - استعلامات قراءة فقط (Read-Only SELECT) من جداول الموديولات الأخرى.
    - كتابة في report_exports.
    - إضافة فقط (Append-Only INSERT) في audit_logs بدون أي UPDATE أو DELETE.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def line_exists(self, line_code: str) -> bool:
        """التحقق من وجود كود الخط (مثل '5' أو '14-2') لإرجاع 404 LINE_NOT_FOUND عند غيابه."""
        stmt = text("SELECT 1 FROM lines WHERE code = :code LIMIT 1")
        result = await self.session.execute(stmt, {"code": line_code})
        return result.scalar_one_or_none() is not None

    async def fetch_roster_rows(
        self,
        *,
        line: str | None,
        lang: str = "ar",
    ) -> list[dict[str, Any]]:
        """
        تقرير كشف الطلاب المشتركين (roster) حسب الوضع الحالي:
        الأعمدة: الخط، اسم الخط، الرقم الجامعي، الاسم، المحطة، ميعاد الركوب.
        """
        name_col = "l.ar_name" if lang == "ar" else "COALESCE(l.en_name, l.ar_name)"
        stop_col = "st.ar_name" if lang == "ar" else "COALESCE(st.en_name, st.ar_name)"

        stmt = text(f"""
            SELECT
                l.code AS line_code,
                {name_col} AS line_name,
                u.{STUDENT_IDENTIFIER} AS student_id,
                u.{STUDENT_NAME} AS student_name,
                {stop_col} AS stop_name,
                st.pickup_time AS pickup_time
            FROM subscriptions sub
            JOIN {STUDENT_TABLE} u ON u.{STUDENT_KEY} = sub.student_id
            JOIN lines l ON l.id = sub.line_id
            LEFT JOIN stops st ON st.id = sub.stop_id
            WHERE sub.status = 'active'
              AND (CAST(:line AS text) IS NULL OR l.code = CAST(:line AS text))
            ORDER BY (substring(l.code from '^[0-9]+'))::int NULLS LAST, l.code, st.stop_order ASC NULLS LAST, u.{STUDENT_IDENTIFIER} ASC
        """)
        result = await self.session.execute(stmt, {"line": line})
        return [dict(row) for row in result.mappings().all()]

    async def fetch_payments_rows(
        self,
        *,
        line: str | None,
        from_date: date,
        to_date: date,
        lang: str = "ar",
    ) -> list[dict[str, Any]]:
        """
        تقرير المدفوعات (payments):
        المبالغ تُجلب بالقرش (amount_piasters: int) وتُحوّل إلى جنيه في Excel/PDF فقط.
        """
        stmt = text(f"""
            SELECT
                p.paid_on AS paid_on,
                p.reference_number AS reference_number,
                u.{STUDENT_IDENTIFIER} AS student_id,
                u.{STUDENT_NAME} AS student_name,
                l.code AS line_code,
                p.method AS method,
                p.amount_piasters AS amount_piasters,
                p.status AS status,
                rev.{STUDENT_NAME} AS reviewed_by
            FROM payments p
            JOIN subscriptions sub ON sub.id = p.subscription_id
            JOIN {STUDENT_TABLE} u ON u.{STUDENT_KEY} = p.user_id
            JOIN lines l ON l.id = sub.line_id
            LEFT JOIN {STUDENT_TABLE} rev ON rev.{STUDENT_KEY} = p.reviewed_by
            WHERE p.paid_on BETWEEN :from_date AND :to_date
              AND (CAST(:line AS text) IS NULL OR l.code = CAST(:line AS text))
            ORDER BY p.paid_on DESC, p.created_at DESC
        """)
        result = await self.session.execute(
            stmt,
            {"line": line, "from_date": from_date, "to_date": to_date},
        )
        return [dict(row) for row in result.mappings().all()]

    async def fetch_attendance_rows(
        self,
        *,
        line: str | None,
        from_date: date,
        to_date: date,
        lang: str = "ar",
    ) -> list[dict[str, Any]]:
        """
        تقرير الحضور اليومي (attendance):
        صف لكل خط في كل يوم تشغيل: المشتركين، ركبوا، قالوا مش رايحين، غابوا، ونسبة الحضور %.
        """
        reports_policy.require_suspended("attendance")
        rode_sql = reports_policy.rode_sql("attendance")
        name_col = "l.ar_name" if lang == "ar" else "COALESCE(l.en_name, l.ar_name)"

        stmt = text(f"""
            SELECT
                t.service_date AS service_date,
                l.code AS line_code,
                {name_col} AS line_name,
                COUNT(DISTINCT sub.student_id) AS subscribed_count,
                COUNT(DISTINCT CASE WHEN tr.state IN ({rode_sql}) THEN tr.student_id END) AS rode_count,
                COUNT(DISTINCT CASE WHEN tr.state = 'not_going' THEN tr.student_id END) AS not_going_count,
                COUNT(DISTINCT CASE WHEN tr.state = 'absent' THEN tr.student_id END) AS absent_count,
                CASE
                    WHEN COUNT(DISTINCT sub.student_id) = 0 THEN 0.0
                    ELSE ROUND(
                        (COUNT(DISTINCT CASE WHEN tr.state IN ({rode_sql}) THEN tr.student_id END)::numeric
                         / COUNT(DISTINCT sub.student_id)::numeric) * 100.0,
                        1
                    )
                END AS attendance_rate
            FROM trips t
            JOIN lines l ON l.id = t.line_id
            LEFT JOIN subscriptions sub
                ON sub.line_id = l.id
               AND {subscription_on_day_sql('sub', 't.service_date')}
            LEFT JOIN trip_riders tr
                ON tr.trip_id = t.id
               AND tr.student_id = sub.student_id
            WHERE t.service_date BETWEEN :from_date AND :to_date
              AND (CAST(:line AS text) IS NULL OR l.code = CAST(:line AS text))
            GROUP BY t.service_date, l.code, {name_col}
            ORDER BY t.service_date DESC, (substring(l.code from '^[0-9]+'))::int NULLS LAST, l.code
        """)
        result = await self.session.execute(
            stmt,
            {"line": line, "from_date": from_date, "to_date": to_date},
        )
        return [dict(row) for row in result.mappings().all()]

    async def fetch_seat_occupancy_rows(
        self,
        *,
        line: str | None,
        from_date: date,
        to_date: date,
        lang: str = "ar",
    ) -> list[dict[str, Any]]:
        """
        تقرير إشغال المقاعد (seat_occupancy):
        الخط، الكراسي، المشتركين، الكراسي الفاضية، متوسط الركاب في اليوم، نسبة الإشغال %.
        """
        reports_policy.require_capacity("seat_occupancy", from_date)
        rode_sql = reports_policy.rode_sql("seat_occupancy")
        name_col = "l.ar_name" if lang == "ar" else "COALESCE(l.en_name, l.ar_name)"

        stmt = text(f"""
            WITH bus_capacity AS (
                SELECT la.line_id AS line_id, SUM(b.capacity) AS seats_total
                FROM line_assignments la
                JOIN buses b ON b.id = la.bus_id
                WHERE la.is_active
                  AND (la.ends_on IS NULL OR la.ends_on >= CURRENT_DATE)
                GROUP BY la.line_id
            ),
            active_subs AS (
                SELECT line_id, COUNT(*) AS subscribed_count
                FROM subscriptions
                WHERE status = 'active'
                GROUP BY line_id
            ),
            daily_riders AS (
                SELECT
                    t.line_id,
                    t.service_date,
                    COUNT(DISTINCT CASE WHEN tr.state IN ({rode_sql}) THEN tr.student_id END) AS day_riders
                FROM trips t
                LEFT JOIN trip_riders tr ON tr.trip_id = t.id
                WHERE t.service_date BETWEEN :from_date AND :to_date
                GROUP BY t.line_id, t.service_date
            ),
            avg_daily AS (
                SELECT
                    line_id,
                    ROUND(COALESCE(AVG(day_riders), 0)::numeric, 1) AS avg_daily_riders
                FROM daily_riders
                GROUP BY line_id
            )
            SELECT
                l.code AS line_code,
                {name_col} AS line_name,
                COALESCE(bc.seats_total, 0) AS seats_total,
                COALESCE(s.subscribed_count, 0) AS subscribed_count,
                GREATEST(COALESCE(bc.seats_total, 0) - COALESCE(s.subscribed_count, 0), 0) AS empty_seats,
                COALESCE(a.avg_daily_riders, 0.0) AS avg_daily_riders,
                CASE
                    WHEN COALESCE(bc.seats_total, 0) = 0 THEN 0.0
                    ELSE ROUND(
                        (COALESCE(s.subscribed_count, 0)::numeric / bc.seats_total::numeric) * 100.0,
                        1
                    )
                END AS occupancy_rate
            FROM lines l
            LEFT JOIN bus_capacity bc ON bc.line_id = l.id
            LEFT JOIN active_subs s ON s.line_id = l.id
            LEFT JOIN avg_daily a ON a.line_id = l.id
            WHERE l.is_active
              AND (CAST(:line AS text) IS NULL OR l.code = CAST(:line AS text))
            ORDER BY (substring(l.code from '^[0-9]+'))::int NULLS LAST, l.code
        """)
        result = await self.session.execute(
            stmt,
            {"line": line, "from_date": from_date, "to_date": to_date},
        )
        return [dict(row) for row in result.mappings().all()]

    async def fetch_finance_summary_rows(
        self,
        *,
        line: str | None,
        from_date: date,
        to_date: date,
        lang: str = "ar",
    ) -> list[dict[str, Any]]:
        """
        الملخص المالي (finance_summary): صف لكل خط، والإجمالي يضيفه الـservice.

        مصدر الجداول: مسودة شفيق (lines, subscriptions, payments, requests) وauth_accounts
        كجدول هوية الطالب (افتراض A في schema mapping، لسه مش مؤكد).
        - subscribers: اشتراكات active حاليا بدون الموظفين (role = 'employee' بتركب ببلاش).
        - paid/collected/pending_review: مدفوعات الفترة حسب paid_on.
        - not_paid: اشتراكات reserved/review_payment بدون دفعة approved (قراءتنا لـ "حاجزين ومدفعوش").
        - الاستردادات: requests من نوع refund اتفتحت في الفترة (بتوقيت القاهرة) ومربوطة باشتراك الخط؛
          الطلب بدون subscription_id مش بيتنسب لخط.
        المبالغ بالقرش، net = collected - refunded من غير قص (الاسترداد ممكن يخص دفعة فترة سابقة).
        """
        pol = reports_policy.finance()
        ts = "q.created_at" if pol.finance_refund_timestamp == "requested_at" else "q.handled_at"
        unattributed = (
            await self.session.execute(
                text(f"""SELECT COUNT(*) FROM requests q
                     WHERE q.kind = 'refund' AND q.subscription_id IS NULL
                       AND ({ts} AT TIME ZONE 'Africa/Cairo')::date BETWEEN :from_date AND :to_date"""),
                {"from_date": from_date, "to_date": to_date},
            )
        ).scalar_one()
        if int(unattributed):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "REFUND_UNATTRIBUTED",
                    "message": f"{int(unattributed)} refund request(s) in this period have no subscription, so no line. "
                    "The report would drop them from every line total; the owner must decide how to attribute them.",
                },
            )
        not_paid_status = (
            "s.status::text IN ('reserved', 'payment_review', 'review_payment')"
            if pol.finance_not_paid_basis == "reserved_without_approved_payment"
            else "s.status = 'active'"
        )
        staff = "NOT (CAST(a.{role} AS text) = ANY(CAST(:staff_roles AS text[])))".format(role=STUDENT_ROLE)
        name_col = "l.ar_name" if lang == "ar" else "COALESCE(l.en_name, l.ar_name)"
        stmt = text(f"""
            SELECT
                l.code AS line,
                {name_col} AS line_name,
                (SELECT COUNT(DISTINCT s.student_id) FROM subscriptions s
                   JOIN {STUDENT_TABLE} a ON a.{STUDENT_KEY} = s.student_id
                  WHERE s.line_id = l.id AND s.status = 'active' AND {staff})
                  AS subscribers,
                (SELECT COUNT(*) FROM payments p JOIN subscriptions s ON s.id = p.subscription_id
                  WHERE s.line_id = l.id AND p.status = 'approved'
                    AND p.paid_on BETWEEN :from_date AND :to_date) AS paid_count,
                (SELECT COALESCE(SUM(p.amount_piasters), 0) FROM payments p
                   JOIN subscriptions s ON s.id = p.subscription_id
                  WHERE s.line_id = l.id AND p.status = 'approved'
                    AND p.paid_on BETWEEN :from_date AND :to_date) AS collected,
                (SELECT COUNT(*) FROM payments p JOIN subscriptions s ON s.id = p.subscription_id
                  WHERE s.line_id = l.id AND p.status = 'pending_review'
                    AND p.paid_on BETWEEN :from_date AND :to_date) AS pending_review,
                (SELECT COUNT(DISTINCT s.student_id) FROM subscriptions s
                   JOIN {STUDENT_TABLE} a ON a.{STUDENT_KEY} = s.student_id
                  WHERE s.line_id = l.id AND {not_paid_status}
                    AND {staff}
                    AND NOT EXISTS (SELECT 1 FROM payments p
                                     WHERE p.subscription_id = s.id AND p.status = 'approved'))
                  AS not_paid,
                (SELECT COUNT(*) FROM requests q JOIN subscriptions s ON s.id = q.subscription_id
                  WHERE s.line_id = l.id AND q.kind = 'refund'
                    AND ({ts} AT TIME ZONE 'Africa/Cairo')::date BETWEEN :from_date AND :to_date)
                  AS refunds_requested,
                (SELECT COUNT(*) FROM requests q JOIN subscriptions s ON s.id = q.subscription_id
                  WHERE s.line_id = l.id AND q.kind = 'refund' AND q.status = 'approved'
                    AND ({ts} AT TIME ZONE 'Africa/Cairo')::date BETWEEN :from_date AND :to_date)
                  AS refunds_approved,
                (SELECT COUNT(*) FROM requests q JOIN subscriptions s ON s.id = q.subscription_id
                  WHERE s.line_id = l.id AND q.kind = 'refund' AND q.status = 'rejected'
                    AND ({ts} AT TIME ZONE 'Africa/Cairo')::date BETWEEN :from_date AND :to_date)
                  AS refunds_rejected,
                (SELECT COALESCE(SUM(q.approved_refund_piasters), 0) FROM requests q
                   JOIN subscriptions s ON s.id = q.subscription_id
                  WHERE s.line_id = l.id AND q.kind = 'refund' AND q.status = 'approved'
                    AND ({ts} AT TIME ZONE 'Africa/Cairo')::date BETWEEN :from_date AND :to_date)
                  AS refunded
            FROM lines l
            WHERE (l.is_active OR EXISTS (SELECT 1 FROM subscriptions s WHERE s.line_id = l.id))
              AND (CAST(:line AS text) IS NULL OR l.code = CAST(:line AS text))
            ORDER BY (substring(l.code from '^[0-9]+'))::int NULLS LAST, l.code
        """)
        result = await self.session.execute(
            stmt, {"line": line, "from_date": from_date, "to_date": to_date, "staff_roles": list(pol.finance_staff_roles)}
        )
        rows = [dict(row) for row in result.mappings().all()]
        for row in rows:
            # SUM() comes back as Decimal: send whole piasters, never "6.00E+6".
            for key in FINANCE_INT_KEYS:
                row[key] = int(row.get(key) or 0)
            row["net"] = row["collected"] - row["refunded"]
        return rows

    async def create_report_export(
        self,
        *,
        requested_by: UUID,
        report_type: ReportType,
        file_format: ReportFormat,
        parameters: dict[str, Any],
    ) -> ReportExport:
        """إنشاء سجل تتبع لعملية التصدير في جدول report_exports."""
        record = ReportExport(
            requested_by=requested_by,
            report_type=report_type,
            file_format=file_format,
            status="processing",
            parameters=parameters,
        )
        self.session.add(record)
        await self.session.flush()
        return record

    async def complete_report_export(
        self,
        record: ReportExport,
        *,
        file_url: str | None = None,
        completed_at: datetime | None = None,
    ) -> ReportExport:
        """تحديث حالة التصدير إلى completed بعد نجاح التوليد."""
        record.status = "completed"
        record.file_url = file_url
        record.completed_at = completed_at or now_cairo()
        await self.session.flush()
        return record

    async def append_audit_log(
        self,
        *,
        actor_id: UUID | None,
        action: str,
        entity_name: str,
        entity_id: UUID | None = None,
        changes: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> AuditLog:
        """
        إضافة سطر جديد إلى سجل العمليات (Append-Only).
        ممنوع نهائياً إضافة أي دوال تعديل أو حذف على AuditLog.
        """
        entry = AuditLog(
            actor_id=actor_id,
            action=action,
            entity_name=entity_name,
            entity_id=entity_id,
            changes=changes,
            ip_address=ip_address,
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def list_audit_logs(
        self,
        *,
        area: AuditArea | None,
        page: int,
        page_size: int,
        q: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """
        جلب سجل العمليات مرتباً من الأحدث للأقدم (GET /admin/audit) مع الفلترة بـ area والترقيم.
        """
        # q searches the actor's identifier and names and the entry's target (file name, reference
        # or entity id). The same fields the frontend reference mock searches (admin-system/mock.ts).
        pattern = None
        if q and q.strip():
            escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
        where_sql = """
            WHERE (CAST(:area AS text) IS NULL OR al.entity_name = CAST(:area AS text))
              AND (CAST(:q AS text) IS NULL
                   OR u.identifier ILIKE CAST(:q AS text) ESCAPE '\\'
                   OR u.name ILIKE CAST(:q AS text) ESCAPE '\\'
                   OR u.name_ar ILIKE CAST(:q AS text) ESCAPE '\\'
                   OR al.changes ->> 'filename' ILIKE CAST(:q AS text) ESCAPE '\\'
                   OR al.changes ->> 'reference' ILIKE CAST(:q AS text) ESCAPE '\\'
                   OR CAST(al.entity_id AS text) ILIKE CAST(:q AS text) ESCAPE '\\')
        """
        count_stmt = text(
            "SELECT count(*) FROM audit_logs al LEFT JOIN auth_accounts u ON u.id = al.actor_id" + where_sql
        )
        total = int(
            (await self.session.execute(count_stmt, {"area": area, "q": pattern})).scalar_one()
        )

        offset = (page - 1) * page_size
        query_stmt = text("""
            SELECT
                al.id AS audit_id,
                al.created_at AS at,
                al.action AS action,
                al.entity_name AS area,
                al.entity_id AS entity_id,
                al.changes AS changes,
                COALESCE(u.name, 'System') AS actor_name,
                u.name_ar AS actor_name_ar,
                u.identifier AS actor_identifier,
                t.identifier AS target_identifier,
                COALESCE(t.name, '') AS target_name,
                t.name_ar AS target_name_ar,
                u.role AS actor_role
            FROM audit_logs al
            LEFT JOIN auth_accounts u ON u.id = al.actor_id
            LEFT JOIN auth_accounts t ON t.id = al.entity_id
            """ + where_sql + """
            ORDER BY al.created_at DESC
            LIMIT :limit OFFSET :offset
        """)
        rows = (
            await self.session.execute(
                query_stmt,
                {"area": area, "q": pattern, "limit": page_size, "offset": offset},
            )
        ).mappings().all()

        return [dict(r) for r in rows], total
