"use client";

import {
  Armchair,
  Bus,
  FileSpreadsheet,
  Pencil,
  Repeat,
  Route,
  UserPlus,
  Warehouse,
} from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { BackLink } from "@/components/ui/back-link";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { SheetImport } from "@/features/imports/components/sheet-import";
import { StatTile } from "@/components/ui/stat-tile";
import { DataTable } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { SessionStatus } from "@/features/auth/session/session-store";
import { useSession } from "@/features/auth/session/use-session";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import { CallLink } from "@/features/emergencies/components/sos-facts";
import type { Locale } from "@/i18n/routing";
import { Role } from "@/lib/auth/roles";
import { formatCalendarDate, formatNumber } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { getFleet } from "../api";
import { FleetBusState, type Fleet, type FleetBus, type FleetDriver } from "../schema";
import { ChangeDriverDialog } from "./change-driver-dialog";
import { DriverBadges } from "./driver-badges";
import { DriverFormDialog } from "./driver-form-dialog";

const STATE_TONE: Record<FleetBus["today"], Tone> = {
  [FleetBusState.OnLine]: Tone.Info,
  [FleetBusState.Replacement]: Tone.Warning,
  [FleetBusState.Spare]: Tone.Success,
};

/** Only Abu El Hol edits its drivers; the super admin sees the same page without the buttons. */
function useIsCompany(): boolean {
  const state = useSession();
  return state.status === SessionStatus.SignedIn && state.session.user.role === Role.BusCompany;
}

type DriverDialog =
  | { kind: "edit"; driver: FleetDriver }
  | { kind: "add" }
  | { kind: "change"; bus: FleetBus }
  | null;

/** Abu El Hol's buses and drivers, and what each does today. Abu El Hol edits the drivers. */
export function FleetPage() {
  const t = useTranslations("desk.company.fleet");
  const tDrivers = useTranslations("desk.company.drivers");
  const locale = useLocale() as Locale;
  const toast = useToast();
  const state = useAsync((signal) => getFleet({ signal }), []);
  const isCompany = useIsCompany();
  const [dialog, setDialog] = useState<DriverDialog>(null);
  const [importing, setImporting] = useState(false);
  const number = (value: number) => formatNumber(value, locale);

  function done(title: string) {
    setDialog(null);
    toast.show({ title, tone: Tone.Success });
    state.refresh();
  }

  return (
    <div className="flex flex-col gap-6">
      <BackLink href="/admin/bus-company">{t("back")}</BackLink>
      <PageHeader
        title={t("title")}
        description={t("lead")}
        actions={
          isCompany ? (
            <span className="flex flex-wrap gap-2">
              <Button
                variant="secondary"
                iconStart={<FileSpreadsheet />}
                aria-expanded={importing}
                onClick={() => setImporting((open) => !open)}
              >
                {tDrivers("importButton")}
              </Button>
              <Button iconStart={<UserPlus />} onClick={() => setDialog({ kind: "add" })}>
                {tDrivers("addButton")}
              </Button>
            </span>
          ) : null
        }
      />
      {isCompany && importing ? (
        <SheetImport kind="drivers" onImported={() => state.refresh()} />
      ) : null}
      <DeskListState state={state}>
        {(fleet: Fleet) => (
          <>
            <div className="grid grid-cols-2 gap-3 desktop:grid-cols-4">
              <StatTile label={t("total")} value={number(fleet.counts.total)} icon={<Bus />} />
              <StatTile label={t("onLine")} value={number(fleet.counts.on_line)} icon={<Route />} />
              <StatTile
                label={t("spare")}
                value={number(fleet.counts.spare)}
                icon={<Warehouse />}
              />
              <StatTile label={t("seats")} value={number(fleet.counts.seats)} icon={<Armchair />} />
            </div>
            <FleetTable
              items={fleet.items}
              action={
                isCompany
                  ? {
                      header: tDrivers("actions"),
                      cell: (bus) => (
                        <span className="flex flex-wrap gap-2">
                          {bus.driver ? (
                            <Button
                              variant="secondary"
                              size="sm"
                              iconStart={<Pencil />}
                              onClick={() =>
                                bus.driver && setDialog({ kind: "edit", driver: bus.driver })
                              }
                            >
                              {tDrivers("editButton")}
                            </Button>
                          ) : null}
                          <Button
                            variant="secondary"
                            size="sm"
                            iconStart={<Repeat />}
                            onClick={() => setDialog({ kind: "change", bus })}
                          >
                            {tDrivers("changeButton")}
                          </Button>
                        </span>
                      ),
                    }
                  : undefined
              }
            />
            <SpareDrivers
              drivers={fleet.spare_drivers}
              onEdit={isCompany ? (driver) => setDialog({ kind: "edit", driver }) : undefined}
            />
            {dialog?.kind === "change" ? (
              <ChangeDriverDialog
                open
                bus={dialog.bus}
                spares={fleet.spare_drivers}
                onClose={() => setDialog(null)}
                onChanged={() => done(tDrivers("changed", { plate: dialog.bus.plate }))}
              />
            ) : null}
          </>
        )}
      </DeskListState>
      {dialog?.kind === "edit" || dialog?.kind === "add" ? (
        <DriverFormDialog
          key={dialog.kind === "edit" ? dialog.driver.driver_id : "new"}
          open
          driver={dialog.kind === "edit" ? dialog.driver : null}
          onClose={() => setDialog(null)}
          onSaved={(saved) =>
            done(
              tDrivers(dialog.kind === "edit" ? "saved" : "added", {
                name: saved.name,
              }),
            )
          }
        />
      ) : null}
    </div>
  );
}

/** Drivers with no bus of their own: the office can send them, Abu El Hol can put them on one. */
function SpareDrivers({
  drivers,
  onEdit,
}: {
  drivers: FleetDriver[];
  onEdit?: (driver: FleetDriver) => void;
}) {
  const t = useTranslations("desk.company.drivers");
  const locale = useLocale() as Locale;
  return (
    <Card>
      <CardHeader title={t("sparesTitle")} description={t("sparesLead")} />
      <CardBody>
        <DataTable
          caption={t("sparesTitle")}
          rows={drivers}
          getRowKey={(driver) => driver.driver_id}
          empty={t("noSpares")}
          columns={[
            {
              key: "driver",
              header: t("driver"),
              cell: (driver) => (
                <span className="flex flex-col items-start gap-1">
                  <CallLink name={driver.name} phone={driver.phone} />
                  <DriverBadges driver={driver} />
                </span>
              ),
            },
            {
              key: "license",
              header: t("license"),
              cell: (driver) =>
                driver.license_number && driver.license_expires_on
                  ? t("licenseValue", {
                      number: driver.license_number,
                      date: formatCalendarDate(driver.license_expires_on, locale),
                    })
                  : t("licenseMissing"),
            },
            ...(onEdit
              ? [
                  {
                    key: "edit",
                    header: t("actions"),
                    cell: (driver: FleetDriver) => (
                      <Button
                        variant="secondary"
                        size="sm"
                        iconStart={<Pencil />}
                        onClick={() => onEdit(driver)}
                      >
                        {t("editButton")}
                      </Button>
                    ),
                  },
                ]
              : []),
          ]}
        />
      </CardBody>
    </Card>
  );
}

/** Every bus with its driver and its day. `action` adds a last column (the office's buttons). */
export function FleetTable({
  items,
  action,
}: {
  items: FleetBus[];
  action?: { header: string; cell: (bus: FleetBus) => ReactNode };
}) {
  const t = useTranslations();
  const locale = useLocale() as Locale;
  return (
    <DataTable
      caption={t("desk.company.fleet.caption")}
      rows={items}
      getRowKey={(bus) => bus.bus_id}
      columns={[
        {
          key: "plate",
          header: t("desk.events.table.plate"),
          cell: (bus) => <bdi className="font-bold text-ink-strong">{bus.plate}</bdi>,
        },
        {
          key: "type",
          header: t("desk.events.table.type"),
          cell: (bus) =>
            t("desk.events.typeSeats", {
              type: t(`student.busType.${bus.bus_type}`),
              seats: formatNumber(bus.seats, locale),
            }),
        },
        {
          key: "line",
          header: t("desk.company.fleet.line"),
          cell: (bus) =>
            bus.line
              ? t("desk.company.reply.onLine", { code: bus.line.code, name: bus.line.name })
              : t("desk.company.reply.spare"),
        },
        {
          key: "driver",
          header: t("desk.events.table.driver"),
          cell: (bus) => (
            <span className="flex flex-col items-start gap-1">
              {bus.driver ? (
                <>
                  <CallLink name={bus.driver_name} phone={bus.driver_phone} />
                  <DriverBadges driver={bus.driver} />
                </>
              ) : (
                <span className="text-ink-muted">{t("desk.company.drivers.noDriver")}</span>
              )}
            </span>
          ),
        },
        {
          key: "today",
          header: t("desk.company.fleet.today"),
          cell: (bus) => (
            <div className="flex flex-col items-start gap-1">
              <Badge tone={STATE_TONE[bus.today]}>
                {bus.covering_line
                  ? t("desk.company.fleet.covering", { code: bus.covering_line.code })
                  : t(`desk.company.fleet.states.${bus.today}`)}
              </Badge>
              {bus.event_today ? (
                <Badge tone={Tone.Brand}>
                  {t("desk.company.fleet.event", { title: bus.event_today.title })}
                </Badge>
              ) : null}
            </div>
          ),
        },
        ...(action ? [{ key: "action", header: action.header, cell: action.cell }] : []),
      ]}
    />
  );
}
