"use client";

import { Copy, KeyRound, Pencil, Plus, Power, Satellite } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog } from "@/components/ui/dialog";
import { TextField } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import { SelectField } from "@/components/ui/select-field";
import { StatTile } from "@/components/ui/stat-tile";
import { DataTable } from "@/components/ui/table";
import { Tone } from "@/components/ui/tone";
import { useToast } from "@/components/ui/toast";
import { useViewerRole } from "@/features/bus-planning/components/shared";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import { getOpsFleet } from "@/features/ops-desk/api";
import { mapLink } from "@/features/ops-desk/stop-location";
import type { Locale } from "@/i18n/routing";
import { Role } from "@/lib/auth/roles";
import { formatDateTime, formatNumber } from "@/lib/format";
import { AsyncStatus, useAsync } from "@/lib/hooks/use-async";
import { useSubmit } from "@/lib/hooks/use-submit";
import { addGpsDevice, listGpsDevices, newGpsSecret, updateGpsDevice } from "../api";
import {
  DEVICE_ID_PATTERN,
  GpsDeviceState,
  GpsErrorCode,
  type GpsCredentials,
  type GpsDevice,
  type GpsDevices,
} from "../schema";

const ERRORS = Object.values(GpsErrorCode);

const STATE_TONE: Record<GpsDeviceState, Tone> = {
  [GpsDeviceState.Online]: Tone.Success,
  [GpsDeviceState.Stale]: Tone.Warning,
  [GpsDeviceState.Never]: Tone.Neutral,
  [GpsDeviceState.Off]: Tone.Danger,
};

type Open =
  | { kind: "add" }
  | { kind: "edit"; device: GpsDevice }
  | { kind: "secret"; device: GpsDevice }
  | { kind: "toggle"; device: GpsDevice }
  | { kind: "shown"; credentials: GpsCredentials }
  | null;

/** The Transportation office's GPS units: which bus each sits in and whether it is sending. */
export function GpsDevicesPage() {
  const t = useTranslations("desk.gps");
  const state = useAsync((signal) => listGpsDevices({ signal }), []);
  const canAct = useViewerRole() === Role.Transport;
  const [open, setOpen] = useState<Open>(null);
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title={t("title")}
        description={t("lead")}
        actions={
          canAct ? (
            <Button iconStart={<Plus />} onClick={() => setOpen({ kind: "add" })}>
              {t("add")}
            </Button>
          ) : null
        }
      />
      <DeskListState state={state}>
        {(data: GpsDevices) => <DevicesBody data={data} canAct={canAct} onOpen={setOpen} />}
      </DeskListState>
      {open?.kind === "add" || open?.kind === "edit" ? (
        <DeviceDialog
          device={open.kind === "edit" ? open.device : null}
          onClose={() => setOpen(null)}
          onDone={(credentials) => {
            state.refresh();
            setOpen(credentials ? { kind: "shown", credentials } : null);
          }}
        />
      ) : null}
      {open?.kind === "secret" || open?.kind === "toggle" ? (
        <DeviceActionDialog
          kind={open.kind}
          device={open.device}
          onClose={() => setOpen(null)}
          onDone={(credentials) => {
            state.refresh();
            setOpen(credentials ? { kind: "shown", credentials } : null);
          }}
        />
      ) : null}
      {open?.kind === "shown" ? (
        <SecretDialog credentials={open.credentials} onClose={() => setOpen(null)} />
      ) : null}
    </div>
  );
}

function DevicesBody({
  data,
  canAct,
  onOpen,
}: {
  data: GpsDevices;
  canAct: boolean;
  onOpen: (open: Open) => void;
}) {
  const t = useTranslations("desk.gps");
  const locale = useLocale() as Locale;
  const number = (value: number) => formatNumber(value, locale);
  const off = data.items.filter((d) => d.state === GpsDeviceState.Off).length;
  return (
    <>
      <div className="grid grid-cols-2 gap-3 desktop:grid-cols-3">
        <StatTile label={t("total")} value={number(data.items.length)} icon={<Satellite />} />
        <StatTile label={t("online")} value={number(data.online)} />
        <StatTile label={t("off")} value={number(off)} />
      </div>
      <DataTable
        caption={t("title")}
        rows={data.items}
        getRowKey={(d) => d.gps_device_id}
        empty={t("empty")}
        columns={[
          {
            key: "device",
            header: t("device"),
            cell: (d) => (
              <span className="flex flex-col">
                <bdi className="font-mono font-bold">{d.device_id}</bdi>
                {d.label ? <span className="text-caption text-ink-muted">{d.label}</span> : null}
              </span>
            ),
          },
          {
            key: "bus",
            header: t("bus"),
            cell: (d) => (d.bus ? <bdi>{d.bus.plate}</bdi> : "—"),
          },
          {
            key: "state",
            header: t("state"),
            cell: (d) => <Badge tone={STATE_TONE[d.state]}>{t(`states.${d.state}`)}</Badge>,
          },
          {
            key: "seen",
            header: t("lastSeen"),
            cell: (d) =>
              d.last_seen_at ? (
                <span className="flex flex-col">
                  <span>{formatDateTime(d.last_seen_at, locale)}</span>
                  {d.last_location ? (
                    <a
                      href={mapLink(d.last_location)}
                      target="_blank"
                      rel="noreferrer"
                      className="text-caption font-bold text-brand underline underline-offset-4 focus-ring"
                    >
                      {t("onMap")}
                    </a>
                  ) : null}
                </span>
              ) : (
                t("neverSeen")
              ),
          },
          ...(canAct
            ? [
                {
                  key: "actions",
                  header: t("actions"),
                  cell: (d: GpsDevice) => (
                    <span className="flex flex-wrap gap-2">
                      <Button
                        variant="secondary"
                        size="sm"
                        iconStart={<Pencil />}
                        onClick={() => onOpen({ kind: "edit", device: d })}
                      >
                        {t("edit")}
                      </Button>
                      <Button
                        variant="secondary"
                        size="sm"
                        iconStart={<KeyRound />}
                        onClick={() => onOpen({ kind: "secret", device: d })}
                      >
                        {t("newSecret")}
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        iconStart={<Power />}
                        onClick={() => onOpen({ kind: "toggle", device: d })}
                      >
                        {d.active ? t("switchOff") : t("switchOn")}
                      </Button>
                    </span>
                  ),
                },
              ]
            : []),
        ]}
      />
      <Alert tone={Tone.Info} title={t("howTitle")}>
        {t("how", { path: data.ingest_path })}
      </Alert>
    </>
  );
}

function DeviceDialog({
  device,
  onClose,
  onDone,
}: {
  device: GpsDevice | null;
  onClose: () => void;
  onDone: (credentials: GpsCredentials | null) => void;
}) {
  const t = useTranslations("desk.gps");
  const toast = useToast();
  const fleet = useAsync((signal) => getOpsFleet({ signal }), []);
  const [deviceId, setDeviceId] = useState(device?.device_id ?? "");
  const [busId, setBusId] = useState(device?.bus?.bus_id ?? "");
  const [label, setLabel] = useState(device?.label ?? "");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  const buses =
    fleet.status === AsyncStatus.Success
      ? fleet.data.items.map((bus) => ({ value: bus.bus_id, label: bus.plate }))
      : [];

  async function save() {
    const found: Record<string, string> = {};
    const cleanId = deviceId.trim();
    if (!device && !DEVICE_ID_PATTERN.test(cleanId)) found.deviceId = t("deviceIdInvalid");
    if (!busId) found.busId = t("required");
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    if (device) {
      const saved = await submit(() =>
        updateGpsDevice(device.gps_device_id, { bus_id: busId, label: label.trim() }),
      );
      if (saved) {
        toast.show({ title: t("saved"), tone: Tone.Success });
        onDone(null);
      }
      return;
    }
    const added = await submit(() =>
      addGpsDevice({
        device_id: cleanId,
        bus_id: busId,
        ...(label.trim() ? { label: label.trim() } : {}),
      }),
    );
    if (added) onDone(added.credentials);
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={device ? t("editTitle", { id: device.device_id }) : t("addTitle")}
      description={device ? undefined : t("addLead")}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {t("cancel")}
          </Button>
          <Button isLoading={isSending} onClick={() => void save()}>
            {device ? t("save") : t("addConfirm")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {device ? null : (
          <TextField
            label={t("deviceId")}
            hint={t("deviceIdHint")}
            required
            dir="ltr"
            value={deviceId}
            error={errors.deviceId}
            onChange={(event) => setDeviceId(event.target.value)}
          />
        )}
        <SelectField
          label={t("bus")}
          required
          placeholder={t("chooseBus")}
          value={busId}
          error={errors.busId}
          options={buses}
          onChange={(event) => setBusId(event.target.value)}
        />
        <TextField
          label={t("label")}
          hint={t("labelHint")}
          value={label}
          maxLength={120}
          onChange={(event) => setLabel(event.target.value)}
        />
        {serverError ? <Alert tone={Tone.Danger} title={t(`errors.${serverError}`)} /> : null}
      </div>
    </Dialog>
  );
}

function DeviceActionDialog({
  kind,
  device,
  onClose,
  onDone,
}: {
  kind: "secret" | "toggle";
  device: GpsDevice;
  onClose: () => void;
  onDone: (credentials: GpsCredentials | null) => void;
}) {
  const t = useTranslations("desk.gps");
  const toast = useToast();
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  const turningOff = device.active;

  async function confirm() {
    if (kind === "secret") {
      const credentials = await submit(() => newGpsSecret(device.gps_device_id));
      if (credentials) onDone(credentials);
      return;
    }
    const saved = await submit(() =>
      updateGpsDevice(device.gps_device_id, { is_active: !device.active }),
    );
    if (saved) {
      toast.show({ title: turningOff ? t("switchedOff") : t("switchedOn"), tone: Tone.Success });
      onDone(null);
    }
  }

  const title =
    kind === "secret"
      ? t("secretTitle", { id: device.device_id })
      : turningOff
        ? t("offTitle", { id: device.device_id })
        : t("onTitle", { id: device.device_id });
  const body = kind === "secret" ? t("secretBody") : turningOff ? t("offBody") : t("onBody");
  return (
    <ConfirmDialog
      open
      onClose={onClose}
      onConfirm={() => void confirm()}
      isConfirming={isSending}
      destructive={kind === "secret" || turningOff}
      title={title}
      description={body}
      confirmLabel={
        kind === "secret" ? t("newSecret") : turningOff ? t("switchOff") : t("switchOn")
      }
    >
      {serverError ? <Alert tone={Tone.Danger} title={t(`errors.${serverError}`)} /> : null}
    </ConfirmDialog>
  );
}

function SecretDialog({
  credentials,
  onClose,
}: {
  credentials: GpsCredentials;
  onClose: () => void;
}) {
  const t = useTranslations("desk.gps");
  const toast = useToast();
  async function copy() {
    try {
      await navigator.clipboard.writeText(credentials.secret);
      toast.show({ title: t("copied"), tone: Tone.Success });
    } catch {
      toast.show({ title: t("copyFailed"), tone: Tone.Danger });
    }
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("secretShownTitle", { id: credentials.device_id })}
      description={t("secretShownLead")}
      footer={<Button onClick={onClose}>{t("secretDone")}</Button>}
    >
      <div className="flex flex-col gap-4">
        <Alert tone={Tone.Warning} title={t("secretOnce")} />
        <dl className="flex flex-col gap-3">
          <div>
            <dt className="text-label text-ink-muted">{t("deviceId")}</dt>
            <dd>
              <bdi className="font-mono">{credentials.device_id}</bdi>
            </dd>
          </div>
          <div>
            <dt className="text-label text-ink-muted">{t("secret")}</dt>
            <dd className="flex flex-wrap items-center gap-2">
              <code dir="ltr" className="rounded-card bg-surface-alt px-2 py-1 font-mono break-all">
                {credentials.secret}
              </code>
              <Button
                variant="secondary"
                size="sm"
                iconStart={<Copy />}
                onClick={() => void copy()}
              >
                {t("copy")}
              </Button>
            </dd>
          </div>
          <div>
            <dt className="text-label text-ink-muted">{t("endpoint")}</dt>
            <dd>
              <code dir="ltr" className="font-mono">
                POST {credentials.ingest_path}
              </code>
            </dd>
          </div>
        </dl>
      </div>
    </Dialog>
  );
}
