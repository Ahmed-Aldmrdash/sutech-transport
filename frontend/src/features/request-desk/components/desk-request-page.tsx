"use client";

import { useLocale, useTranslations } from "next-intl";
import { BackLink } from "@/components/ui/back-link";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { ErrorState } from "@/components/ui/error-state";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { CallLink, Fact } from "@/features/emergencies/components/sos-facts";
import { RequestDetails, RequestViewer } from "@/features/requests/components/request-details";
import { useRequestTitle } from "@/features/requests/components/request-list";
import { RequestStatusBadge } from "@/features/requests/components/request-status-badge";
import { Timeline } from "@/features/requests/components/request-timeline";
import { Alert } from "@/components/ui/alert";
import { Tone } from "@/components/ui/tone";
import { RequestActor, RequestKind, RequestStatus } from "@/features/requests/schema";
import type { Locale } from "@/i18n/routing";
import { formatDateTime } from "@/lib/format";
import { AsyncStatus, useAsync } from "@/lib/hooks/use-async";
import { getDeskRequest } from "../api";
import type { DeskRequest } from "../schema";
import { DeskActionsCard } from "./desk-actions-card";
import { sectionHref, type DeskSection } from "./desk-sections";

/** One request as the office sees it: what was asked, the student, the history, the answer. */
export function DeskRequestPage({
  section,
  requestId,
}: {
  section: DeskSection;
  requestId: string;
}) {
  const t = useTranslations("desk.requests");
  const titleOf = useRequestTitle();
  const state = useAsync((signal) => getDeskRequest(requestId, { signal }), [requestId]);
  const back = <BackLink href={sectionHref(section)}>{t(`sections.${section}.back`)}</BackLink>;

  if (state.status === AsyncStatus.Loading) {
    return (
      <div className="flex flex-col gap-6">
        {back}
        <Skeleton className="h-10 w-2/3" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }
  if (state.status === AsyncStatus.Error) {
    return (
      <div className="flex flex-col gap-6">
        {back}
        <ErrorState error={state.error} onRetry={state.reload} />
      </div>
    );
  }
  const desk = state.data;
  const { request } = desk;
  return (
    <div className="flex flex-col gap-6">
      {back}
      <PageHeader
        eyebrow={`${t(`kinds.${request.kind}`)} · ${request.reference}`}
        title={titleOf(request)}
        actions={<RequestStatusBadge status={request.status} />}
      />
      <div className="grid grid-cols-1 items-start gap-5 desktop:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="flex flex-col gap-5">
          <RequestDetails
            request={request}
            title={t("detail.asked")}
            viewer={RequestViewer.Office}
          />
          <Timeline events={request.timeline} viewer={RequestViewer.Office} />
        </div>
        <div className="flex flex-col gap-5">
          {desk.allowed_actions.length > 0 ? (
            <DeskActionsCard desk={desk} onDone={state.refresh} />
          ) : null}
          <GuardianCard desk={desk} />
          <StudentCard desk={desk} />
        </div>
      </div>
    </div>
  );
}

function StudentCard({ desk }: { desk: DeskRequest }) {
  const t = useTranslations("desk.requests.detail");
  const { student } = desk;
  return (
    <Card>
      <CardHeader title={t("student")} headingLevel={2} />
      <CardBody>
        <dl className="flex flex-col gap-4">
          <Fact label={t("name")}>{student.name}</Fact>
          <Fact label={t("identifier")}>
            <bdi>{student.identifier}</bdi>
          </Fact>
          <Fact label={t("phone")}>
            <CallLink name={student.name} phone={student.phone} />
          </Fact>
          {student.faculty ? (
            <Fact label={t("faculty")}>
              {student.level
                ? t("facultyLevel", { faculty: student.faculty, level: student.level })
                : student.faculty}
            </Fact>
          ) : null}
          <Fact label={t("line")}>
            {student.line
              ? t("lineValue", { code: student.line.code, name: student.line.name })
              : t("noLine")}
          </Fact>
          {student.subscription_status ? (
            <Fact label={t("subscription")}>
              {t(`subscriptionStatus.${student.subscription_status}`)}
            </Fact>
          ) : null}
          {desk.handled_by_name ? <Fact label={t("handledBy")}>{desk.handled_by_name}</Fact> : null}
        </dl>
      </CardBody>
    </Card>
  );
}

/**
 * The guardian's word on a line change or refund, which is final: the office only ever sees
 * one the guardian approved, or one whose guardian has no account (then the office calls them).
 */
function GuardianCard({ desk }: { desk: DeskRequest }) {
  const t = useTranslations("desk.requests.detail.guardian");
  const locale = useLocale() as Locale;
  const { request } = desk;
  if (request.kind !== RequestKind.LineChange && request.kind !== RequestKind.Refund) return null;
  const { guardian_name: name, guardian_phone: phone } = request.details;
  const approval = request.timeline.find(
    (event) => event.by === RequestActor.Guardian && event.status === RequestStatus.Submitted,
  );
  if (approval) {
    return (
      <Alert
        tone={Tone.Success}
        title={t("approved", { name, date: formatDateTime(approval.at, locale) })}
      >
        {approval.note ?? null}
      </Alert>
    );
  }
  return (
    <Alert tone={Tone.Warning} title={t("noAccountTitle")}>
      <span className="flex flex-col gap-2">
        <span>{t("noAccountBody", { name })}</span>
        <CallLink name={name} phone={phone} />
      </span>
    </Alert>
  );
}
