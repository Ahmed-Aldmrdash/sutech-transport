"use client";

import { Plus } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/ui/page-header";
import { DataTable } from "@/components/ui/table";
import { Tone } from "@/components/ui/tone";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import { Link } from "@/i18n/navigation";
import type { Locale } from "@/i18n/routing";
import { Role } from "@/lib/auth/roles";
import { formatDate, formatNumber } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { listFleetRequests } from "../api";
import { FleetRequestStatus, type FleetRequestStatusValue, type FleetRequests } from "../schema";
import { NewFleetRequestDialog } from "./fleet-request-dialogs";
import { useMixText, useViewerRole } from "./shared";

export const STATUS_TONE: Record<FleetRequestStatusValue, Tone> = {
  [FleetRequestStatus.WaitingCompany]: Tone.Warning,
  [FleetRequestStatus.WaitingOffice]: Tone.Warning,
  [FleetRequestStatus.Agreed]: Tone.Success,
  [FleetRequestStatus.Cancelled]: Tone.Neutral,
};

/** The term's bus requests with Abu El Hol: the office's and the company's shared list. */
export function FleetRequestsPage() {
  const t = useTranslations("desk.fleet");
  const locale = useLocale() as Locale;
  const mix = useMixText();
  const role = useViewerRole();
  const state = useAsync((signal) => listFleetRequests({ signal }), []);
  const [creating, setCreating] = useState(false);
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title={t("title")}
        description={role === Role.BusCompany ? t("leadCompany") : t("lead")}
        actions={
          role === Role.Transport ? (
            <Button iconStart={<Plus />} onClick={() => setCreating(true)}>
              {t("new")}
            </Button>
          ) : null
        }
      />
      <DeskListState state={state}>
        {(data: FleetRequests) => (
          <DataTable
            caption={t("title")}
            rows={data.items}
            getRowKey={(r) => r.request_id}
            empty={t("empty")}
            columns={[
              {
                key: "ref",
                header: t("reference"),
                cell: (r) => (
                  <Link
                    href={`/admin/fleet-requests/${encodeURIComponent(r.request_id)}`}
                    className="font-bold text-brand underline-offset-4 focus-ring hover:underline"
                  >
                    <bdi>{r.reference}</bdi>
                  </Link>
                ),
              },
              { key: "items", header: t("buses"), cell: (r) => mix(r.items) },
              {
                key: "status",
                header: t("status"),
                cell: (r) => (
                  <span className="flex flex-wrap gap-2">
                    <Badge tone={STATUS_TONE[r.status]}>{t(`statuses.${r.status}`)}</Badge>
                    {r.your_turn ? <Badge tone={Tone.Brand}>{t("yourTurn")}</Badge> : null}
                    {r.units_waiting_review > 0 && role !== Role.BusCompany ? (
                      <Badge tone={Tone.Info}>
                        {t("toReview", { count: formatNumber(r.units_waiting_review, locale) })}
                      </Badge>
                    ) : null}
                  </span>
                ),
              },
              {
                key: "date",
                header: t("sentOn"),
                align: "end",
                cell: (r) => formatDate(r.created_at, locale),
              },
            ]}
          />
        )}
      </DeskListState>
      {creating ? <NewFleetRequestDialog onClose={() => setCreating(false)} /> : null}
    </div>
  );
}
