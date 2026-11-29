"use client";

import { useLocale, useTranslations } from "next-intl";
import type { ReactNode } from "react";
import type { Locale } from "@/i18n/routing";
import { formatCalendarDate, formatMoney } from "@/lib/format";
import { RequestKind, type GuardianRequest } from "../schema";

/**
 * What the student asked for. A line change: from which line to which, for how long, and why.
 * A refund: the reason, what was paid, the deduction and what should come back.
 */
export function ApprovalDetails({ request, name }: { request: GuardianRequest; name: string }) {
  const t = useTranslations("parent.approvals");
  const tStudent = useTranslations("student");
  const locale = useLocale() as Locale;

  if (request.kind === RequestKind.Refund) {
    const details = request.details;
    return (
      <dl className="flex flex-col divide-y divide-line">
        <Row label={tStudent("requests.refund.reason")}>
          {tStudent(`requests.refund.reasons.${details.reason}.label`)}
        </Row>
        <Row label={t("reason", { name })}>{details.explanation}</Row>
        <Row label={t("refund.paid")}>{formatMoney(details.paid_piasters, locale)}</Row>
        <Row label={tStudent("requests.refund.deduction")}>
          {tStudent("requests.refund.percent", { percent: details.deduction_percent })}
        </Row>
        <Row label={tStudent("requests.refund.estimate")}>
          {details.estimated_refund_piasters === null
            ? tStudent("requests.refund.decidedByUniversity")
            : formatMoney(details.estimated_refund_piasters, locale)}
        </Row>
        {details.attachments.length > 0 ? (
          <Row label={tStudent("requests.refund.documents")}>
            {t("refund.documents", { count: details.attachments.length })}
          </Row>
        ) : null}
      </dl>
    );
  }

  const details = request.details;
  const lineLabel = (line: { code: string; name: string }) =>
    `${tStudent("lineCode", { code: line.code })} · ${line.name}`;
  const day = (value: string) => formatCalendarDate(value, locale);
  return (
    <dl className="flex flex-col divide-y divide-line">
      <Row label={t("from")}>{lineLabel(details.from_line)}</Row>
      <Row label={t("to")}>
        {lineLabel(details.to_line)}
        <span className="block font-normal text-ink">
          {t("stop", { stop: details.to_stop.name })}
        </span>
      </Row>
      <Row label={t("duration")}>
        {details.ends_on
          ? tStudent("requests.lineChange.temporaryRange", {
              from: day(details.starts_on),
              to: day(details.ends_on),
            })
          : tStudent("requests.lineChange.permanentFrom", { from: day(details.starts_on) })}
      </Row>
      <Row label={t("reason", { name })}>{details.reason}</Row>
    </dl>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 py-3 first:pt-0 last:pb-0 sm:flex-row sm:gap-4">
      <dt className="text-body-sm text-ink-muted sm:w-40 sm:shrink-0">{label}</dt>
      <dd className="min-w-0 text-body-sm font-bold break-words text-ink-strong">{children}</dd>
    </div>
  );
}
