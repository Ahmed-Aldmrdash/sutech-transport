"use client";

import { useTranslations } from "next-intl";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { SheetImport } from "./sheet-import";

const COLUMNS = [
  "student_id",
  "name_en",
  "name_ar",
  "email",
  "phone",
  "faculty",
  "level",
  "guardian_name",
  "guardian_phone",
] as const;

/** Registration's page: upload the students sheet (new students and updates in one go). */
export function StudentImportPage() {
  const t = useTranslations("imports.students");
  return (
    <div className="flex flex-col gap-6">
      <PageHeader title={t("pageTitle")} description={t("pageLead")} />
      <SheetImport kind="students" />
      <Card>
        <CardHeader title={t("columnsTitle")} description={t("columnsLead")} headingLevel={2} />
        <CardBody>
          <dl className="grid gap-3 sm:grid-cols-2">
            {COLUMNS.map((column) => (
              <div key={column} className="rounded-card border border-line p-3">
                <dt className="font-bold text-ink-strong">{t(`columns.${column}.name`)}</dt>
                <dd className="mt-1 text-body text-ink-muted">{t(`columns.${column}.rule`)}</dd>
              </div>
            ))}
          </dl>
        </CardBody>
      </Card>
    </div>
  );
}
