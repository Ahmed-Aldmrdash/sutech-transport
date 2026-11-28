"use client";

import { useLocale, useTranslations } from "next-intl";
import { DataTable } from "@/components/ui/table";
import type { Locale } from "@/i18n/routing";
import { formatDateTime, formatNumber, formatPhone } from "@/lib/format";
import type { Registrant } from "../../registration-schema";

/** Who registered, oldest first, with a mobile to reach each. */
export function RegistrantsTable({ rows }: { rows: readonly Registrant[] }) {
  const t = useTranslations("eventRegistration.office");
  const locale = useLocale() as Locale;
  return (
    <DataTable
      caption={t("sheet")}
      rows={rows}
      getRowKey={(row) => row.student_id}
      empty={<p className="p-4 text-body-sm text-ink-muted">{t("empty")}</p>}
      columns={[
        {
          key: "name",
          header: t("table.name"),
          cell: (row) => (
            <span className="flex flex-col">
              <span className="font-bold text-ink">{row.name}</span>
              <span className="text-caption text-ink-muted" dir="ltr">
                {row.identifier}
              </span>
            </span>
          ),
        },
        {
          key: "faculty",
          header: t("table.faculty"),
          cell: (row) =>
            [row.faculty, row.level === null ? null : formatNumber(row.level, locale)]
              .filter(Boolean)
              .join(" · ") || "—",
        },
        {
          key: "phone",
          header: t("table.phone"),
          cell: (row) => (
            <a href={`tel:${row.phone}`} dir="ltr" className="text-teal-text underline">
              {formatPhone(row.phone)}
            </a>
          ),
        },
        { key: "note", header: t("table.note"), cell: (row) => row.note ?? "—" },
        {
          key: "registeredAt",
          header: t("table.registeredAt"),
          align: "end",
          cell: (row) => formatDateTime(row.registered_at, locale),
        },
      ]}
    />
  );
}
