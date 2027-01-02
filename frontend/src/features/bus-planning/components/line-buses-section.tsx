"use client";

import { Pencil, Plus, Save, Trash2, UserPlus, Users } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/choice";
import { Dialog } from "@/components/ui/dialog";
import { TextField } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select-field";
import { DataTable } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import { CallLink } from "@/features/emergencies/components/sos-facts";
import { getOpsFleet, listOpsLines } from "@/features/ops-desk/api";
import { Link } from "@/i18n/navigation";
import type { Locale } from "@/i18n/routing";
import { Role } from "@/lib/auth/roles";
import { formatClockTime, formatNumber, toLatinDigits } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { useSubmit } from "@/lib/hooks/use-submit";
import {
  addLineBus,
  createSupervisor,
  getLineBuses,
  listSupervisors,
  removeAssignment,
  setStudentBus,
  updateAssignment,
  updateLineSettings,
} from "../api";
import { PlanningErrorCode, type LineBus, type LineBuses, type Supervisors } from "../schema";
import { ExpiryBadge, useViewerRole } from "./shared";

const ERRORS = Object.values(PlanningErrorCode);

/**
 * The office's side of a line: its seats and times, its buses with the stops each serves and
 * who drives and supervises it, and every booked student with their bus. Students never see
 * this split, only their own bus from the day the university sets.
 */
export function LineBusesSection({ lineId, onChanged }: { lineId: string; onChanged: () => void }) {
  const state = useAsync((signal) => getLineBuses(lineId, { signal }), [lineId]);
  return (
    <DeskListState state={state}>
      {(data: LineBuses) => (
        <LineBusesBody
          data={data}
          onChanged={() => {
            state.refresh();
            onChanged();
          }}
        />
      )}
    </DeskListState>
  );
}

function LineBusesBody({ data, onChanged }: { data: LineBuses; onChanged: () => void }) {
  const canAct = useViewerRole() === Role.Transport;
  return (
    <>
      {canAct ? <LineSettingsCard data={data} onSaved={onChanged} /> : null}
      <BusesCard data={data} canAct={canAct} onChanged={onChanged} />
      <StudentsCard data={data} canAct={canAct} onChanged={onChanged} />
    </>
  );
}

function LineSettingsCard({ data, onSaved }: { data: LineBuses; onSaved: () => void }) {
  const t = useTranslations("desk.planning.line");
  const locale = useLocale() as Locale;
  const toast = useToast();
  const [seats, setSeats] = useState(String(data.seats));
  const [morning, setMorning] = useState("");
  const [back, setBack] = useState("");
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  async function save() {
    const value = Number(toLatinDigits(seats.trim()));
    const done = await submit(() =>
      updateLineSettings(data.line.line_id, {
        ...(Number.isInteger(value) ? { total_seats: value } : {}),
        ...(morning ? { morning_departure_time: morning } : {}),
        ...(back ? { return_departure_time: back } : {}),
      }),
    );
    if (done) {
      toast.show({ title: t("saved"), tone: Tone.Success });
      onSaved();
    }
  }
  return (
    <Card>
      <CardHeader title={t("settingsTitle")} description={t("settingsLead")} headingLevel={2} />
      <CardBody className="flex flex-col gap-4">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <TextField
            label={t("seats")}
            hint={t("seatsHint", { booked: formatNumber(data.booked, locale) })}
            inputMode="numeric"
            value={seats}
            onChange={(event) => setSeats(event.target.value)}
          />
          <TextField
            type="time"
            label={t("morning")}
            hint={t("keepHint")}
            value={morning}
            onChange={(event) => setMorning(event.target.value)}
          />
          <TextField
            type="time"
            label={t("return")}
            hint={t("keepHint")}
            value={back}
            onChange={(event) => setBack(event.target.value)}
          />
        </div>
        {serverError ? (
          <Alert
            tone={Tone.Danger}
            title={
              serverError === PlanningErrorCode.SeatsBelowBooked
                ? t("belowBooked", { booked: formatNumber(data.booked, locale) })
                : t("error")
            }
          />
        ) : null}
        <div>
          <Button iconStart={<Save />} onClick={() => void save()} isLoading={isSending}>
            {t("save")}
          </Button>
        </div>
      </CardBody>
    </Card>
  );
}

function BusesCard({
  data,
  canAct,
  onChanged,
}: {
  data: LineBuses;
  canAct: boolean;
  onChanged: () => void;
}) {
  const t = useTranslations("desk.planning.line");
  const tAll = useTranslations();
  const locale = useLocale() as Locale;
  const toast = useToast();
  const number = (value: number) => formatNumber(value, locale);
  const [editing, setEditing] = useState<LineBus | "new" | null>(null);
  const [removing, setRemoving] = useState<LineBus | null>(null);
  const stopName = (id: string) => data.stops.find((s) => s.stop_id === id)?.name ?? "";
  const removal = useSubmit(ERRORS);

  function changed(result: LineBuses, message: string) {
    const extra = result.notified ? ` ${t("notified", { count: number(result.notified) })}` : "";
    const moved = result.driver_moved_from
      ? ` ${t("driverMoved", { code: result.driver_moved_from })}`
      : "";
    toast.show({ title: `${message}${extra}${moved}`, tone: Tone.Success });
    onChanged();
  }

  return (
    <Card>
      <CardHeader
        title={t("busesTitle", { count: number(data.buses.length) })}
        description={t("busesLead", {
          booked: number(data.booked),
          seats: number(data.bus_seats),
          left:
            data.leftover_seats < 0
              ? t("shortBy", { count: number(-data.leftover_seats) })
              : t("emptySeats", { count: number(data.leftover_seats) }),
        })}
        headingLevel={2}
        actions={
          canAct ? (
            <Button size="sm" iconStart={<Plus />} onClick={() => setEditing("new")}>
              {t("addBus")}
            </Button>
          ) : null
        }
      />
      <CardBody>
        <DataTable
          caption={t("busesCaption")}
          rows={data.buses}
          getRowKey={(bus) => bus.assignment_id}
          empty={t("noBuses")}
          columns={[
            {
              key: "bus",
              header: t("bus"),
              cell: (bus) => (
                <span className="flex flex-col gap-1">
                  <span className="font-bold text-ink-strong">
                    {t("busNumber", { number: number(bus.number) })} ·{" "}
                    <bdi>{bus.bus?.plate ?? "—"}</bdi>
                  </span>
                  {bus.bus ? (
                    <span className="text-caption text-ink-muted">
                      {tAll("desk.events.typeSeats", {
                        type: tAll(`student.busType.${bus.bus.bus_type}`),
                        seats: number(bus.bus.seats),
                      })}
                    </span>
                  ) : null}
                  {bus.bus ? (
                    <ExpiryBadge state={bus.bus.inspection} label={t("inspection")} />
                  ) : null}
                </span>
              ),
            },
            {
              key: "driver",
              header: t("driver"),
              cell: (bus) =>
                bus.driver ? (
                  <span className="flex flex-col gap-1">
                    <CallLink name={bus.driver.name} phone={bus.driver.phone} />
                    <ExpiryBadge state={bus.driver.license} label={t("license")} />
                  </span>
                ) : (
                  <Badge tone={Tone.Warning}>{t("noDriver")}</Badge>
                ),
            },
            {
              key: "supervisors",
              header: t("supervisors"),
              cell: (bus) =>
                bus.supervisors.length > 0
                  ? bus.supervisors.map((s) => s.name).join(t("listJoin"))
                  : "—",
            },
            {
              key: "stops",
              header: t("stopsServed"),
              cell: (bus) =>
                bus.stop_ids === null
                  ? t("allStops")
                  : bus.stop_ids.map(stopName).join(t("listJoin")),
            },
            {
              key: "riders",
              header: t("riders"),
              align: "end",
              cell: (bus) => (
                <span className="flex flex-col items-end gap-1">
                  <span className="tabular-nums">
                    {number(bus.riders)}/{number(bus.bus?.seats ?? 0)}
                  </span>
                  {bus.over_capacity ? <Badge tone={Tone.Danger}>{t("overCapacity")}</Badge> : null}
                </span>
              ),
            },
            ...(canAct
              ? [
                  {
                    key: "actions",
                    header: t("actions"),
                    cell: (bus: LineBus) => (
                      <span className="flex flex-wrap gap-2">
                        <Button
                          size="sm"
                          variant="secondary"
                          iconStart={<Pencil />}
                          onClick={() => setEditing(bus)}
                        >
                          {t("edit")}
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          iconStart={<Trash2 />}
                          onClick={() => setRemoving(bus)}
                        >
                          {t("remove")}
                        </Button>
                      </span>
                    ),
                  },
                ]
              : []),
          ]}
        />
      </CardBody>
      {editing ? (
        <BusDialog
          data={data}
          bus={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onDone={(result, message) => {
            setEditing(null);
            changed(result, message);
          }}
        />
      ) : null}
      {removing ? (
        <Dialog
          open
          onClose={() => setRemoving(null)}
          title={t("removeTitle", { number: number(removing.number) })}
          description={t("removeLead")}
          footer={
            <Button
              variant="danger"
              isLoading={removal.isSending}
              onClick={() =>
                void removal
                  .submit(() => removeAssignment(removing.assignment_id))
                  .then((result) => {
                    if (!result) return;
                    setRemoving(null);
                    changed(result, t("removed"));
                  })
              }
            >
              {t("remove")}
            </Button>
          }
        />
      ) : null}
    </Card>
  );
}

function BusDialog({
  data,
  bus,
  onClose,
  onDone,
}: {
  data: LineBuses;
  bus: LineBus | null;
  onClose: () => void;
  onDone: (result: LineBuses, message: string) => void;
}) {
  const t = useTranslations("desk.planning.line");
  const tErrors = useTranslations("desk.planning.errors");
  const tAll = useTranslations();
  const locale = useLocale() as Locale;
  const fleet = useAsync((signal) => getOpsFleet({ signal }), []);
  const lines = useAsync((signal) => listOpsLines({ signal }), []);
  const sups = useAsync((signal) => listSupervisors({ signal }), []);
  const [busId, setBusId] = useState(bus?.bus?.bus_id ?? "");
  const [driverId, setDriverId] = useState(bus?.driver?.driver_id ?? "");
  const [lineId, setLineId] = useState(data.line.line_id);
  const [supervisorIds, setSupervisorIds] = useState<string[]>(
    bus?.supervisors.map((s) => s.user_id) ?? [],
  );
  const [allStops, setAllStops] = useState(bus ? bus.stop_ids === null : true);
  const [stopIds, setStopIds] = useState<string[]>(bus?.stop_ids ?? []);
  const [addingSupervisor, setAddingSupervisor] = useState(false);
  const { submit, isSending, serverError } = useSubmit(ERRORS);

  const fleetData = fleet.status === "success" ? fleet.data : null;
  const busOptions = (fleetData?.items ?? [])
    .filter((item) => item.bus_id === busId || item.line === null)
    .map((item) => ({
      value: item.bus_id,
      label: `${item.plate} · ${tAll("desk.events.typeSeats", {
        type: tAll(`student.busType.${item.bus_type}`),
        seats: formatNumber(item.seats, locale),
      })}`,
    }));
  const drivers = new Map<string, string>();
  for (const item of fleetData?.items ?? []) {
    if (item.driver) {
      const on = item.line ? ` · ${t("onLine", { code: item.line.code })}` : "";
      drivers.set(item.driver.driver_id, `${item.driver.name_ar}${on}`);
    }
  }
  for (const d of fleetData?.spare_drivers ?? [])
    drivers.set(d.driver_id, `${d.name_ar} · ${t("spare")}`);
  if (bus?.driver && !drivers.has(bus.driver.driver_id))
    drivers.set(bus.driver.driver_id, bus.driver.name);
  const supervisors: Supervisors["items"] = sups.status === "success" ? sups.data.items : [];
  const lineOptions =
    lines.status === "success"
      ? lines.data.items.map((item) => ({
          value: item.line.line_id,
          label: tAll("desk.ops.lines.lineValue", { code: item.line.code, name: item.line.name }),
        }))
      : [{ value: data.line.line_id, label: data.line.code }];

  async function save() {
    const stops = allStops ? null : stopIds;
    if (bus) {
      const result = await submit(() =>
        updateAssignment(bus.assignment_id, {
          ...(lineId !== data.line.line_id ? { line_id: lineId } : {}),
          ...(busId && busId !== bus.bus?.bus_id ? { bus_id: busId } : {}),
          driver_id: driverId || null,
          supervisor_ids: supervisorIds,
          ...(lineId === data.line.line_id ? { stop_ids: stops } : {}),
        }),
      );
      if (result) onDone(result, lineId !== data.line.line_id ? t("movedToLine") : t("busSaved"));
      return;
    }
    const result = await submit(() =>
      addLineBus(data.line.line_id, {
        bus_id: busId,
        ...(driverId ? { driver_id: driverId } : {}),
        supervisor_ids: supervisorIds,
        stop_ids: stops,
      }),
    );
    if (result) onDone(result, t("busAdded"));
  }

  const toggle = (list: string[], value: string, on: boolean) =>
    on ? [...new Set([...list, value])] : list.filter((item) => item !== value);

  return (
    <Dialog
      open
      onClose={onClose}
      title={bus ? t("editTitle", { number: formatNumber(bus.number, locale) }) : t("addTitle")}
      description={t("dialogLead")}
      footer={
        <Button
          iconStart={<Save />}
          onClick={() => void save()}
          isLoading={isSending}
          disabled={!busId || (!allStops && stopIds.length === 0)}
        >
          {t("saveBus")}
        </Button>
      }
    >
      <div className="flex flex-col gap-4">
        <SelectField
          label={t("bus")}
          hint={t("busHint")}
          placeholder={t("chooseBus")}
          value={busId}
          options={busOptions}
          onChange={(event) => setBusId(event.target.value)}
        />
        <SelectField
          label={t("driver")}
          hint={t("driverHint")}
          placeholder={t("noDriverOption")}
          value={driverId}
          options={[...drivers].map(([value, label]) => ({ value, label }))}
          onChange={(event) => setDriverId(event.target.value)}
        />
        {bus ? (
          <SelectField
            label={t("moveToLine")}
            hint={t("moveToLineHint")}
            value={lineId}
            options={lineOptions}
            onChange={(event) => setLineId(event.target.value)}
          />
        ) : null}
        <fieldset className="flex flex-col gap-1 rounded-md border border-line p-3">
          <legend className="px-1 text-label text-ink-strong">{t("supervisors")}</legend>
          <p className="text-caption text-ink-muted">{t("supervisorsHint")}</p>
          {supervisors.map((s) => {
            const elsewhere = s.on_bus && s.on_bus.assignment_id !== bus?.assignment_id;
            return (
              <Checkbox
                key={s.user_id}
                label={s.name}
                description={
                  elsewhere && s.on_bus
                    ? t("supervisorBusy", { code: s.on_bus.line_code, plate: s.on_bus.plate })
                    : s.identifier
                }
                disabled={Boolean(elsewhere)}
                checked={supervisorIds.includes(s.user_id)}
                onChange={(event) =>
                  setSupervisorIds((list) => toggle(list, s.user_id, event.target.checked))
                }
              />
            );
          })}
          <div>
            <Button
              size="sm"
              variant="ghost"
              iconStart={<UserPlus />}
              onClick={() => setAddingSupervisor(true)}
            >
              {t("newSupervisor")}
            </Button>
          </div>
        </fieldset>
        {lineId === data.line.line_id ? (
          <fieldset className="flex flex-col gap-1 rounded-md border border-line p-3">
            <legend className="px-1 text-label text-ink-strong">{t("stopsServed")}</legend>
            <Checkbox
              label={t("allStops")}
              checked={allStops}
              onChange={(event) => setAllStops(event.target.checked)}
            />
            {!allStops
              ? data.stops.map((stop) => (
                  <Checkbox
                    key={stop.stop_id}
                    label={`${formatNumber(stop.order, locale)}. ${stop.name}`}
                    description={t("bookedAtStop", { count: formatNumber(stop.booked, locale) })}
                    checked={stopIds.includes(stop.stop_id)}
                    onChange={(event) =>
                      setStopIds((list) => toggle(list, stop.stop_id, event.target.checked))
                    }
                  />
                ))
              : null}
          </fieldset>
        ) : null}
        {serverError ? <Alert tone={Tone.Danger} title={tErrors(serverError)} /> : null}
      </div>
      {addingSupervisor ? (
        <NewSupervisorDialog
          onClose={() => setAddingSupervisor(false)}
          onAdded={() => {
            setAddingSupervisor(false);
            sups.refresh();
          }}
        />
      ) : null}
    </Dialog>
  );
}

function NewSupervisorDialog({ onClose, onAdded }: { onClose: () => void; onAdded: () => void }) {
  const t = useTranslations("desk.planning.line");
  const tErrors = useTranslations("desk.planning.errors");
  const [nameAr, setNameAr] = useState("");
  const [nameEn, setNameEn] = useState("");
  const [phone, setPhone] = useState("");
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  const phoneValue = toLatinDigits(phone).replace(/\s+/g, "");
  const valid = nameAr.trim().length >= 2 && /^01[0125]\d{8}$/.test(phoneValue);
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("newSupervisorTitle")}
      description={t("newSupervisorLead")}
      footer={
        <Button
          iconStart={<Users />}
          disabled={!valid}
          isLoading={isSending}
          onClick={() =>
            void submit(() =>
              createSupervisor({
                name_ar: nameAr.trim(),
                ...(nameEn.trim() ? { name_en: nameEn.trim() } : {}),
                phone: phoneValue,
              }),
            ).then((done) => {
              if (done) onAdded();
            })
          }
        >
          {t("addSupervisor")}
        </Button>
      }
    >
      <div className="flex flex-col gap-3">
        <TextField
          label={t("nameAr")}
          lang="ar"
          value={nameAr}
          onChange={(e) => setNameAr(e.target.value)}
        />
        <TextField
          label={t("nameEn")}
          lang="en"
          dir="ltr"
          value={nameEn}
          onChange={(e) => setNameEn(e.target.value)}
        />
        <TextField
          label={t("phone")}
          type="tel"
          inputMode="tel"
          dir="ltr"
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
        />
        {serverError ? <Alert tone={Tone.Danger} title={tErrors(serverError)} /> : null}
      </div>
    </Dialog>
  );
}

function StudentsCard({
  data,
  canAct,
  onChanged,
}: {
  data: LineBuses;
  canAct: boolean;
  onChanged: () => void;
}) {
  const t = useTranslations("desk.planning.line");
  const tLines = useTranslations("desk.ops.lines");
  const locale = useLocale() as Locale;
  const toast = useToast();
  const [search, setSearch] = useState("");
  const placing = useSubmit(ERRORS);
  const needle = search.trim().toLowerCase();
  const shown = data.students.filter(
    (s) =>
      !needle ||
      s.identifier.toLowerCase().includes(needle) ||
      s.name.toLowerCase().includes(needle),
  );
  const busLabel = (assignmentId: string | null) => {
    const bus = data.buses.find((b) => b.assignment_id === assignmentId);
    return bus
      ? `${t("busNumber", { number: formatNumber(bus.number, locale) })} · ${bus.bus?.plate ?? ""}`
      : t("noBusYet");
  };
  const options = [
    { value: "", label: t("automatic") },
    ...data.buses.map((b) => ({ value: b.assignment_id, label: busLabel(b.assignment_id) })),
  ];
  return (
    <Card>
      <CardHeader
        title={tLines("studentsTitle", { count: formatNumber(data.students.length, locale) })}
        description={t("studentsLead")}
        headingLevel={2}
        actions={<Users aria-hidden="true" className="size-5 text-teal" />}
      />
      <CardBody className="flex flex-col gap-4">
        <TextField
          type="search"
          label={tLines("searchStudent")}
          value={search}
          containerClassName="w-full max-w-sm"
          onChange={(event) => setSearch(event.target.value)}
        />
        <DataTable
          caption={tLines("studentsCaption")}
          rows={shown}
          getRowKey={(s) => s.subscription_id}
          empty={tLines("noStudentMatch")}
          columns={[
            {
              key: "name",
              header: tLines("student"),
              cell: (s) => (
                <Link
                  href={`/admin/students/${s.student_id}`}
                  className="font-bold text-brand underline-offset-4 focus-ring hover:underline"
                >
                  {s.name}
                </Link>
              ),
            },
            {
              key: "id",
              header: tLines("universityId"),
              cell: (s) => <bdi className="tabular-nums">{s.identifier}</bdi>,
            },
            {
              key: "stop",
              header: tLines("stop"),
              cell: (s) =>
                s.pickup_time
                  ? tLines("stopValue", {
                      stop: s.stop_name,
                      time: formatClockTime(s.pickup_time, locale),
                    })
                  : s.stop_name,
            },
            {
              key: "bus",
              header: t("bus"),
              cell: (s) =>
                canAct && data.buses.length > 1 ? (
                  <SelectField
                    label={t("busOf", { name: s.name })}
                    className="min-w-40"
                    containerClassName="[&>label]:sr-only"
                    value={s.manual ? (s.assignment_id ?? "") : ""}
                    options={options.map((o) =>
                      o.value === "" && !s.manual
                        ? { ...o, label: `${t("automatic")} (${busLabel(s.assignment_id)})` }
                        : o,
                    )}
                    disabled={placing.isSending}
                    onChange={(event) => {
                      const value = event.target.value || null;
                      void placing
                        .submit(() => setStudentBus(s.subscription_id, { assignment_id: value }))
                        .then((result) => {
                          if (!result) return;
                          toast.show({
                            title: t("studentPlaced", { name: s.name }),
                            tone: Tone.Success,
                          });
                          onChanged();
                        });
                    }}
                  />
                ) : (
                  <span className="flex items-center gap-2">
                    {busLabel(s.assignment_id)}
                    {s.manual ? <Badge tone={Tone.Info}>{t("byHand")}</Badge> : null}
                  </span>
                ),
            },
          ]}
        />
      </CardBody>
    </Card>
  );
}
