"use client";

import { Send } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { BackLink } from "@/components/ui/back-link";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { ErrorState } from "@/components/ui/error-state";
import { TextAreaField } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { SessionStatus } from "@/features/auth/session/session-store";
import { useSession } from "@/features/auth/session/use-session";
import { CallLink, Fact } from "@/features/emergencies/components/sos-facts";
import { RequestDetails, RequestViewer } from "@/features/requests/components/request-details";
import { useRequestTitle } from "@/features/requests/components/request-list";
import type { Locale } from "@/i18n/routing";
import { Role } from "@/lib/auth/roles";
import { formatDateTime } from "@/lib/format";
import { AsyncStatus, useAsync } from "@/lib/hooks/use-async";
import { useSubmit } from "@/lib/hooks/use-submit";
import { getForwardedComplaint, replyToForwardedComplaint } from "../api";
import {
  FORWARD_REPLY_MAX_LENGTH,
  FORWARD_REPLY_MIN_LENGTH,
  ForwardedErrorCode,
  type ForwardedComplaint,
} from "../forwarded-schema";

const ERRORS = Object.values(ForwardedErrorCode);

/** One forwarded complaint: what the student wrote, what Transportation asks, and the reply. */
export function ForwardedComplaintPage({ forwardId }: { forwardId: string }) {
  const t = useTranslations("desk.forwarded");
  const titleOf = useRequestTitle();
  const state = useAsync((signal) => getForwardedComplaint(forwardId, { signal }), [forwardId]);
  const back = <BackLink href="/admin/forwarded-complaints">{t("back")}</BackLink>;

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
  const item = state.data;
  return (
    <div className="flex flex-col gap-6">
      {back}
      <PageHeader
        eyebrow={`${t(`targets.${item.to}`)} · ${item.request.reference}`}
        title={titleOf(item.request)}
      />
      <div className="grid grid-cols-1 items-start gap-5 desktop:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="flex flex-col gap-5">
          <OfficeNoteCard item={item} />
          <RequestDetails
            request={item.request}
            title={t("complaintTitle")}
            viewer={RequestViewer.Office}
          />
        </div>
        <div className="flex flex-col gap-5">
          <ReplyCard item={item} onDone={state.refresh} />
          <StudentCard item={item} />
        </div>
      </div>
    </div>
  );
}

function OfficeNoteCard({ item }: { item: ForwardedComplaint }) {
  const t = useTranslations("desk.forwarded");
  const locale = useLocale() as Locale;
  return (
    <Alert
      tone={Tone.Info}
      title={t("officeNoteTitle", {
        name: item.forwarded_by,
        date: formatDateTime(item.forwarded_at, locale),
      })}
    >
      {item.office_note}
    </Alert>
  );
}

function ReplyCard({ item, onDone }: { item: ForwardedComplaint; onDone: () => void }) {
  const t = useTranslations("desk.forwarded");
  const locale = useLocale() as Locale;
  const toast = useToast();
  const session = useSession();
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | undefined>();
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  const isSuperAdmin =
    session.status === SessionStatus.SignedIn && session.session.user.role === Role.SuperAdmin;

  if (item.reply) {
    return (
      <Alert
        tone={Tone.Success}
        title={t("repliedTitle", {
          name: item.reply.by_name,
          date: formatDateTime(item.reply.at, locale),
        })}
      >
        {item.reply.note}
      </Alert>
    );
  }
  if (isSuperAdmin) return <Alert tone={Tone.Info} title={t("waitingReply")} />;

  async function send() {
    const text = note.trim();
    if (text.length < FORWARD_REPLY_MIN_LENGTH) {
      setError(t("replyRequired"));
      return;
    }
    setError(undefined);
    const done = await submit(() => replyToForwardedComplaint(item.forward_id, { note: text }));
    if (!done) return;
    toast.show({ title: t("sentToast"), tone: Tone.Success });
    onDone();
  }

  return (
    <Card elevation="raised" className="border-brand">
      <CardHeader title={t("replyTitle")} headingLevel={2} />
      <CardBody className="flex flex-col gap-4">
        <TextAreaField
          label={t("replyLabel")}
          hint={t("replyHint")}
          required
          rows={4}
          maxLength={FORWARD_REPLY_MAX_LENGTH}
          value={note}
          error={error}
          onChange={(event) => setNote(event.target.value)}
        />
        {serverError ? <Alert tone={Tone.Danger} title={t(`errors.${serverError}`)} /> : null}
        <div>
          <Button iconStart={<Send />} onClick={() => void send()} isLoading={isSending}>
            {t("send")}
          </Button>
        </div>
      </CardBody>
    </Card>
  );
}

function StudentCard({ item }: { item: ForwardedComplaint }) {
  const t = useTranslations("desk.requests.detail");
  const { student } = item;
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
        </dl>
      </CardBody>
    </Card>
  );
}
