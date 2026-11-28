"use client";

import { CalendarX2, FileSpreadsheet } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import type { Locale } from "@/i18n/routing";
import { formatDateTime, formatNumber } from "@/lib/format";
import { useSubmit } from "@/lib/hooks/use-submit";
import { closeEventRegistration } from "../../registration-api";
import {
  RegistrationErrorCode,
  RegistrationStatus,
  type OfficeRegistration,
} from "../../registration-schema";
import type { BusEvent } from "../../schema";
import { RegistrantsTable } from "./registrants-table";

const ERRORS = Object.values(RegistrationErrorCode);

/** Deadline, places taken, the list, its Excel file, and closing early. */
export function OpenedRegistration({
  event,
  data,
  onChanged,
}: {
  event: BusEvent;
  data: OfficeRegistration;
  onChanged: () => void;
}) {
  const t = useTranslations("eventRegistration.office");
  const tErrors = useTranslations("eventRegistration.errors");
  const locale = useLocale() as Locale;
  const toast = useToast();
  const [closing, setClosing] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const { submit, isSending, serverError, clearServerError } = useSubmit(ERRORS);
  const registration = data.registration;
  if (!registration) return null;

  async function close() {
    const done = await submit((idempotencyKey) =>
      closeEventRegistration(event.event_id, { idempotencyKey }),
    );
    if (!done) return;
    toast.show({ title: t("closed"), tone: Tone.Success });
    setClosing(false);
    onChanged();
  }

  async function download() {
    setIsExporting(true);
    try {
      const { downloadRegistrants, registrantsFileName } = await import("../../registrants-export");
      await downloadRegistrants(
        registrantsFileName(event.title, event.event_date),
        data.items,
        {
          sheet: t("sheet"),
          name: t("table.name"),
          identifier: t("table.identifier"),
          faculty: t("table.faculty"),
          level: t("table.level"),
          phone: t("table.phone"),
          note: t("table.note"),
          registeredAt: t("table.registeredAt"),
        },
        (iso) => formatDateTime(iso, locale),
        locale === "ar",
      );
      toast.show({ title: t("exported"), tone: Tone.Success });
    } finally {
      setIsExporting(false);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <dl className="grid grid-cols-1 gap-3 text-body-sm sm:grid-cols-2">
        <div>
          <dt className="text-caption text-ink-muted">{t("closesAt")}</dt>
          <dd className="font-bold text-ink">{formatDateTime(registration.closes_at, locale)}</dd>
        </div>
        <div>
          <dt className="text-caption text-ink-muted">{t("places")}</dt>
          <dd className="font-bold text-ink">
            {t("registered", {
              count: formatNumber(registration.registered_count, locale),
              places: formatNumber(registration.places, locale),
            })}
          </dd>
        </div>
      </dl>
      <RegistrantsTable rows={data.items} />
      <div className="flex flex-wrap gap-3">
        <Button
          variant="secondary"
          iconStart={<FileSpreadsheet />}
          isLoading={isExporting}
          disabled={data.items.length === 0}
          onClick={() => void download()}
        >
          {t("export")}
        </Button>
        {data.can_manage && registration.status !== RegistrationStatus.Closed ? (
          <Button variant="danger" iconStart={<CalendarX2 />} onClick={() => setClosing(true)}>
            {t("close")}
          </Button>
        ) : null}
      </div>
      {closing ? (
        <ConfirmDialog
          open
          onClose={() => {
            setClosing(false);
            clearServerError();
          }}
          onConfirm={() => void close()}
          isConfirming={isSending}
          title={t("closeDialog.title")}
          description={t("closeDialog.body")}
          confirmLabel={t("close")}
          cancelLabel={t("closeDialog.keep")}
          destructive
        >
          {serverError ? (
            <Alert tone={Tone.Danger} title={tErrors(serverError, { max: registration.places })} />
          ) : null}
        </ConfirmDialog>
      ) : null}
    </div>
  );
}
