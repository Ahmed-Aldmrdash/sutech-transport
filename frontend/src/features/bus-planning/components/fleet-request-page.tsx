"use client";

import { Check, ExternalLink, Plus, Repeat, X } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { BackLink } from "@/components/ui/back-link";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { TextField } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import type { Locale } from "@/i18n/routing";
import { Role } from "@/lib/auth/roles";
import { formatCalendarDate, formatDateTime, formatNumber } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { useSubmit } from "@/lib/hooks/use-submit";
import { getFleetRequest, replyFleetRequest, reviewFleetUnit } from "../api";
import {
  FleetRequestStatus,
  FleetUnitStatus,
  PlanningErrorCode,
  type FleetRequest,
  type FleetUnit,
} from "../schema";
import { CounterDialog, UnitDialog } from "./fleet-request-dialogs";
import { STATUS_TONE } from "./fleet-requests-page";
import { ExpiryBadge, useMixText, useViewerRole } from "./shared";

const ERRORS = Object.values(PlanningErrorCode);

/**
 * One bus request: the numbers on the table and whose turn it is, every step so far, and once
 * both sides agree, the buses with drivers Abu El Hol sends and the office approves or rejects.
 */
export function FleetRequestPage({ requestId }: { requestId: string }) {
  const t = useTranslations("desk.fleet");
  const state = useAsync((signal) => getFleetRequest(requestId, { signal }), [requestId]);
  return (
    <div className="flex flex-col gap-6">
      <BackLink href="/admin/fleet-requests">{t("back")}</BackLink>
      <DeskListState state={state}>
        {(request: FleetRequest) => <RequestBody request={request} onChanged={state.refresh} />}
      </DeskListState>
    </div>
  );
}

function RequestBody({ request, onChanged }: { request: FleetRequest; onChanged: () => void }) {
  const t = useTranslations("desk.fleet");
  const tErrors = useTranslations("desk.planning.errors");
  const locale = useLocale() as Locale;
  const mix = useMixText();
  const role = useViewerRole();
  const toast = useToast();
  const [countering, setCountering] = useState(false);
  const [sending, setSending] = useState<{ replaces: string | null } | null>(null);
  const reply = useSubmit(ERRORS);
  const isOffice = role === Role.Transport;
  const isCompany = role === Role.BusCompany;
  const open =
    request.status !== FleetRequestStatus.Agreed && request.status !== FleetRequestStatus.Cancelled;
  const canCounter =
    open &&
    (request.your_turn || (isOffice && request.status === FleetRequestStatus.WaitingCompany));
  const stillNeeded = request.units_needed.some((n) => n.offered < n.count);

  function act(action: "accept" | "cancel") {
    void reply
      .submit(() => replyFleetRequest(request.request_id, { action }))
      .then((next) => {
        if (!next) return;
        toast.show({
          title: t(action === "accept" ? "accepted" : "cancelled"),
          tone: Tone.Success,
        });
        onChanged();
      });
  }

  return (
    <>
      <PageHeader
        title={t("requestTitle", { reference: request.reference })}
        description={mix(request.items)}
        actions={
          <Badge tone={STATUS_TONE[request.status]}>{t(`statuses.${request.status}`)}</Badge>
        }
      />
      <Card elevation="raised">
        <CardBody className="flex flex-col gap-3">
          <p className="text-body text-ink-strong">
            {t("onTable")}: <strong>{mix(request.items)}</strong>
          </p>
          {request.needed_by ? (
            <p className="text-body-sm text-ink-muted">
              {t("neededBy")}: {formatCalendarDate(request.needed_by, locale)}
            </p>
          ) : null}
          {open ? (
            <p className="text-body-sm text-ink-muted">
              {request.your_turn ? t("yourTurnLead") : t("waitingLead")}
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            {open && request.your_turn ? (
              <Button
                iconStart={<Check />}
                isLoading={reply.isSending}
                onClick={() => act("accept")}
              >
                {t("accept")}
              </Button>
            ) : null}
            {canCounter && role !== Role.SuperAdmin ? (
              <Button
                variant="secondary"
                iconStart={<Repeat />}
                onClick={() => setCountering(true)}
              >
                {isOffice && !request.your_turn ? t("change") : t("counter")}
              </Button>
            ) : null}
            {open && isOffice ? (
              <Button
                variant="ghost"
                iconStart={<X />}
                isLoading={reply.isSending}
                onClick={() => act("cancel")}
              >
                {t("cancel")}
              </Button>
            ) : null}
          </div>
          {reply.serverError ? (
            <Alert tone={Tone.Danger} title={tErrors(reply.serverError)} />
          ) : null}
        </CardBody>
      </Card>
      <Card>
        <CardHeader title={t("historyTitle")} headingLevel={2} />
        <CardBody>
          <ol className="flex flex-col gap-3">
            {request.history.map((step, index) => (
              <li
                key={`${step.at}-${String(index)}`}
                className="flex flex-col gap-1 border-s-2 border-line ps-3"
              >
                <span className="text-label text-ink-strong">
                  {t(`steps.${step.action}`, { side: t(`sides.${step.by}`) })}
                  {step.items ? ` · ${mix(step.items)}` : ""}
                </span>
                {step.note ? <span className="text-body-sm">{step.note}</span> : null}
                <span className="text-caption text-ink-muted">
                  {step.by_name} · {formatDateTime(step.at, locale)}
                </span>
              </li>
            ))}
          </ol>
        </CardBody>
      </Card>
      {request.status === FleetRequestStatus.Agreed ? (
        <Card>
          <CardHeader
            title={t("unitsTitle")}
            description={request.units_needed
              .map((n) =>
                t("unitsProgress", {
                  offered: formatNumber(n.offered, locale),
                  count: formatNumber(n.count, locale),
                  type: mix([{ bus_type: n.bus_type, count: n.count }]),
                }),
              )
              .join(" · ")}
            headingLevel={2}
            actions={
              isCompany && stillNeeded ? (
                <Button
                  size="sm"
                  iconStart={<Plus />}
                  onClick={() => setSending({ replaces: null })}
                >
                  {t("addUnit")}
                </Button>
              ) : null
            }
          />
          <CardBody className="flex flex-col gap-3">
            {request.units.length === 0 ? <p className="text-ink-muted">{t("noUnits")}</p> : null}
            {request.units.map((unit) => (
              <UnitCard
                key={unit.unit_id}
                unit={unit}
                canReview={isOffice}
                canReplace={isCompany && stillNeeded === false ? false : isCompany}
                onReplace={() => setSending({ replaces: unit.unit_id })}
                onChanged={onChanged}
              />
            ))}
          </CardBody>
        </Card>
      ) : null}
      {countering ? (
        <CounterDialog
          request={request}
          onClose={() => setCountering(false)}
          onDone={() => {
            setCountering(false);
            onChanged();
          }}
        />
      ) : null}
      {sending ? (
        <UnitDialog
          request={request}
          replaces={sending.replaces}
          onClose={() => setSending(null)}
          onDone={() => {
            setSending(null);
            onChanged();
          }}
        />
      ) : null}
    </>
  );
}

const UNIT_TONE = {
  [FleetUnitStatus.Submitted]: Tone.Info,
  [FleetUnitStatus.Approved]: Tone.Success,
  [FleetUnitStatus.Rejected]: Tone.Danger,
} as const;

function UnitCard({
  unit,
  canReview,
  canReplace,
  onReplace,
  onChanged,
}: {
  unit: FleetUnit;
  canReview: boolean;
  canReplace: boolean;
  onReplace: () => void;
  onChanged: () => void;
}) {
  const t = useTranslations("desk.fleet");
  const tErrors = useTranslations("desk.planning.errors");
  const tAll = useTranslations();
  const locale = useLocale() as Locale;
  const toast = useToast();
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const review = useSubmit(ERRORS);
  const papers = [
    [t("papers.busLicense"), unit.bus_license_photo_url],
    [t("papers.bus"), unit.bus_photo_url],
    [t("papers.driver"), unit.driver.photo_url],
    [t("papers.driverLicense"), unit.driver.license_photo_url],
  ] as const;
  function decide(decision: "approve" | "reject") {
    void review
      .submit(() =>
        reviewFleetUnit(unit.unit_id, {
          decision,
          ...(decision === "reject" ? { reason: reason.trim() } : {}),
        }),
      )
      .then((next) => {
        if (!next) return;
        setRejecting(false);
        toast.show({
          title: t(decision === "approve" ? "approved" : "rejected"),
          tone: Tone.Success,
        });
        onChanged();
      });
  }
  return (
    <div className="flex flex-col gap-2 rounded-md border border-line p-3">
      <div className="flex flex-wrap items-center gap-2">
        <strong>
          <bdi>{unit.plate}</bdi> · {tAll(`student.busType.${unit.bus_type}`)}
        </strong>
        <Badge tone={UNIT_TONE[unit.status]}>{t(`unitStatuses.${unit.status}`)}</Badge>
        <ExpiryBadge state={unit.inspection} label={t("inspection")} />
        <ExpiryBadge state={unit.driver.license} label={t("license")} />
      </div>
      <p className="text-body-sm">
        {t("driverLine", {
          name: unit.driver.name_ar,
          phone: unit.driver.phone,
        })}
        {unit.driver.national_id ? ` · ${t("nationalId")}: ${unit.driver.national_id}` : ""}
      </p>
      <p className="text-caption text-ink-muted">
        {unit.inspection_expires_on
          ? `${t("inspection")}: ${formatCalendarDate(unit.inspection_expires_on, locale)}`
          : ""}
        {unit.driver.license_expires_on
          ? ` · ${t("license")}: ${formatCalendarDate(unit.driver.license_expires_on, locale)}`
          : ""}
      </p>
      <div className="flex flex-wrap gap-3">
        {papers.map(([label, url]) =>
          url ? (
            <a
              key={label}
              href={url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-body-sm text-brand underline-offset-4 focus-ring hover:underline"
            >
              <ExternalLink aria-hidden="true" className="size-4" />
              {label}
            </a>
          ) : null,
        )}
      </div>
      {unit.rejection_reason ? (
        <Alert tone={Tone.Danger} title={t("rejectedBecause", { reason: unit.rejection_reason })} />
      ) : null}
      {canReview && unit.status === FleetUnitStatus.Submitted ? (
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            iconStart={<Check />}
            isLoading={review.isSending}
            onClick={() => decide("approve")}
          >
            {t("approve")}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            iconStart={<X />}
            onClick={() => setRejecting(true)}
          >
            {t("reject")}
          </Button>
        </div>
      ) : null}
      {canReplace && unit.status === FleetUnitStatus.Rejected ? (
        <div>
          <Button size="sm" variant="secondary" iconStart={<Repeat />} onClick={onReplace}>
            {t("sendReplacement")}
          </Button>
        </div>
      ) : null}
      {review.serverError ? <Alert tone={Tone.Danger} title={tErrors(review.serverError)} /> : null}
      {rejecting ? (
        <Dialog
          open
          onClose={() => setRejecting(false)}
          title={t("rejectTitle", { plate: unit.plate })}
          footer={
            <Button
              variant="danger"
              disabled={!reason.trim()}
              isLoading={review.isSending}
              onClick={() => decide("reject")}
            >
              {t("reject")}
            </Button>
          }
        >
          <TextField
            label={t("reason")}
            required
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </Dialog>
      ) : null}
    </div>
  );
}
