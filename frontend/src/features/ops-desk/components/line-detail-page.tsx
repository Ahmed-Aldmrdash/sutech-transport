"use client";

import { Armchair, Bus } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { BackLink } from "@/components/ui/back-link";
import { ButtonLink } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { DataTable } from "@/components/ui/table";
import { LineBusesSection } from "@/features/bus-planning/components/line-buses-section";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import { CallLink, Fact } from "@/features/emergencies/components/sos-facts";
import type { Locale } from "@/i18n/routing";
import { formatClockTime, formatNumber, todayInCairo } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { getOpsLine } from "../api";
import type { OpsLineDetail } from "../schema";
import { Role } from "@/lib/auth/roles";
import { useViewerRole } from "@/features/bus-planning/components/shared";
import { ChangeCrewButton } from "./change-crew-button";
import { StopLocationCell } from "./stop-location-button";
import { DeleteLineButton } from "./delete-line-button";

/** One line: its seats, stops, buses with the stops each serves, and every booked student. */
export function LineDetailPage({ lineId }: { lineId: string }) {
  const t = useTranslations("desk.ops.lines");
  const state = useAsync((signal) => getOpsLine(lineId, { signal }), [lineId]);
  return (
    <div className="flex flex-col gap-6">
      <BackLink href="/admin/lines">{t("back")}</BackLink>
      <DeskListState state={state}>
        {(line: OpsLineDetail) => <LineDetail line={line} onChanged={state.refresh} />}
      </DeskListState>
    </div>
  );
}

function LineDetail({ line, onChanged }: { line: OpsLineDetail; onChanged: () => void }) {
  const t = useTranslations("desk.ops.lines");
  const locale = useLocale() as Locale;
  const number = (value: number) => formatNumber(value, locale);
  const time = (value: string | null) => (value ? formatClockTime(value, locale) : "—");
  const seats = line.seats ?? line.bus?.seats ?? 0;
  const role = useViewerRole();
  return (
    <>
      <PageHeader
        title={t("lineValue", { code: line.line.code, name: line.line.name })}
        actions={
          <>
            <ButtonLink
              href={`/admin/attendance?line=${line.line.line_id}&date=${todayInCairo()}`}
              variant="secondary"
            >
              {t("whoRode")}
            </ButtonLink>
            {line.today_trip_id ? (
              <ChangeCrewButton tripId={line.today_trip_id} onChanged={onChanged} />
            ) : null}
            <DeleteLineButton line={line} />
          </>
        }
      />
      <Card elevation="raised">
        <CardBody>
          <dl className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <Fact label={t("seatsOpened")} icon={<Armchair />}>
              {t("ridersValue", {
                subscribers: number(line.subscribers),
                seats: number(seats),
                free: number(line.seats_free),
              })}
            </Fact>
            <Fact label={t("buses")} icon={<Bus />}>
              {line.bus ? (
                <>
                  <bdi>{line.bus.plate}</bdi>
                  {(line.buses_count ?? 1) > 1
                    ? ` ${t("moreBuses", { count: number((line.buses_count ?? 1) - 1) })}`
                    : ""}
                </>
              ) : (
                t("noBusYet")
              )}
            </Fact>
            <Fact label={t("driver")}>
              {line.bus?.driver_name ? (
                <CallLink name={line.bus.driver_name} phone={line.bus.driver_phone} />
              ) : (
                "—"
              )}
            </Fact>
          </dl>
        </CardBody>
      </Card>
      <DataTable
        caption={t("stopsTitle")}
        rows={line.stops_list}
        getRowKey={(stop) => String(stop.order)}
        columns={[
          { key: "order", header: "#", cell: (stop) => number(stop.order) },
          { key: "name", header: t("stop"), cell: (stop) => stop.name },
          { key: "time", header: t("pickup"), cell: (stop) => time(stop.pickup_time) },
          {
            key: "riders",
            header: t("ridersAtStop"),
            align: "end",
            cell: (stop) => number(stop.subscribers),
          },
          {
            key: "location",
            header: t("location.column"),
            cell: (stop) => (
              <StopLocationCell
                lineId={line.line.line_id}
                stop={stop}
                canEdit={role === Role.Transport}
                onSaved={onChanged}
              />
            ),
          },
        ]}
      />
      <LineBusesSection lineId={line.line.line_id} onChanged={onChanged} />
    </>
  );
}
