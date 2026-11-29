"use client";

import { CalendarDays, MapPin } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/dialog";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import type { Locale } from "@/i18n/routing";
import {
  formatCalendarDate,
  formatClockTime,
  formatDateTime,
  formatNumber,
  formatPhone,
} from "@/lib/format";
import { useSubmit } from "@/lib/hooks/use-submit";
import { cancelEventRegistration } from "../../registration-api";
import {
  RegistrationErrorCode,
  RegistrationStatus,
  type StudentEvent,
} from "../../registration-schema";
import { RegistrationStatusBadge } from "../registration/registration-status-badge";
import { RegisterDialog } from "./register-dialog";

const ERRORS = Object.values(RegistrationErrorCode);

/** One event: when and where, places left, and registering or giving the place back. */
export function StudentEventCard({
  event,
  onChanged,
}: {
  event: StudentEvent;
  onChanged: () => void;
}) {
  const t = useTranslations("eventRegistration.student");
  const tErrors = useTranslations("eventRegistration.errors");
  const locale = useLocale() as Locale;
  const toast = useToast();
  const [registering, setRegistering] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const { submit, isSending, serverError, clearServerError } = useSubmit(ERRORS);
  const { registration, my_registration: mine } = event;
  const date = formatCalendarDate(event.event_date, locale, "full");
  const time = formatClockTime(event.departs_at, locale);
  const left = Math.max(0, registration.places - registration.registered_count);
  const isOpen = registration.status === RegistrationStatus.Open;

  async function cancel() {
    const done = await submit((idempotencyKey) =>
      cancelEventRegistration(event.event_id, { idempotencyKey }),
    );
    if (!done) return;
    toast.show({ title: t("cancelled"), tone: Tone.Success });
    setCancelling(false);
    onChanged();
  }

  return (
    <Card>
      <CardHeader
        title={event.title}
        headingLevel={2}
        actions={<RegistrationStatusBadge status={registration.status} />}
      />
      <CardBody className="flex flex-col gap-4">
        <ul className="flex flex-col gap-2 text-body-sm text-ink">
          <li className="flex items-start gap-2">
            <CalendarDays aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-ink-muted" />
            {event.returns_at
              ? t("whenReturn", { date, time, back: formatClockTime(event.returns_at, locale) })
              : t("when", { date, time })}
          </li>
          <li className="flex items-start gap-2">
            <MapPin aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-ink-muted" />
            {t("route", { from: event.pickup, to: event.destination })}
          </li>
        </ul>
        {mine ? (
          <Alert tone={Tone.Success} title={t("registered")}>
            {t("registeredAt", {
              time: formatDateTime(mine.registered_at, locale),
              phone: formatPhone(mine.phone),
            })}
          </Alert>
        ) : (
          <p className="text-body-sm text-ink-muted">
            {t("closesAt", { time: formatDateTime(registration.closes_at, locale) })}
            {isOpen ? ` · ${t("placesLeft", { count: formatNumber(left, locale) })}` : null}
          </p>
        )}
        {!mine && isOpen ? (
          <div>
            <Button onClick={() => setRegistering(true)}>{t("register")}</Button>
          </div>
        ) : null}
        {mine && registration.status !== RegistrationStatus.Closed ? (
          <div>
            <Button variant="secondary" onClick={() => setCancelling(true)}>
              {t("cancel")}
            </Button>
          </div>
        ) : null}
      </CardBody>
      {registering ? (
        <RegisterDialog
          event={event}
          onClose={() => setRegistering(false)}
          onDone={() => {
            setRegistering(false);
            onChanged();
          }}
        />
      ) : null}
      {cancelling ? (
        <ConfirmDialog
          open
          onClose={() => {
            setCancelling(false);
            clearServerError();
          }}
          onConfirm={() => void cancel()}
          isConfirming={isSending}
          title={t("cancelDialog.title")}
          description={t("cancelDialog.body")}
          confirmLabel={t("cancel")}
          cancelLabel={t("cancelDialog.keep")}
          destructive
        >
          {serverError ? (
            <Alert tone={Tone.Danger} title={tErrors(serverError, { max: 0 })} />
          ) : null}
        </ConfirmDialog>
      ) : null}
    </Card>
  );
}
