"use client";

import { Send } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { DateField } from "@/components/ui/date-field";
import { Dialog } from "@/components/ui/dialog";
import { TextField } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select-field";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { SEATS_BY_BUS_TYPE, type BusType } from "@/features/lines/schema";
import { readFileAsBase64 } from "@/features/payments/receipt-validation";
import { useRouter } from "@/i18n/navigation";
import type { Locale } from "@/i18n/routing";
import { formatNumber, toLatinDigits } from "@/lib/format";
import { useSubmit } from "@/lib/hooks/use-submit";
import { createFleetRequest, replyFleetRequest, submitFleetUnit } from "../api";
import { PLAN_TYPES } from "../mix";
import { PlanningErrorCode, type BusCount, type FleetRequest, type UploadFile } from "../schema";

const ERRORS = Object.values(PlanningErrorCode);
const PHOTO_TYPES = ["image/jpeg", "image/png", "image/webp", "application/pdf"];
const MAX_BYTES = 5 * 1024 * 1024;

function useBusCounts(start: readonly BusCount[]) {
  const [counts, setCounts] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      PLAN_TYPES.map((type) => [type, String(start.find((i) => i.bus_type === type)?.count ?? 0)]),
    ),
  );
  const items: BusCount[] = PLAN_TYPES.map((type) => ({
    bus_type: type,
    count: Math.max(0, Math.floor(Number(toLatinDigits(counts[type] ?? "0")) || 0)),
  })).filter((item) => item.count > 0);
  const fields = (
    <BusCountFields
      counts={counts}
      onChange={(type, v) => setCounts((c) => ({ ...c, [type]: v }))}
    />
  );
  return { items, fields };
}

function BusCountFields({
  counts,
  onChange,
}: {
  counts: Record<string, string>;
  onChange: (type: BusType, value: string) => void;
}) {
  const t = useTranslations("desk.planning");
  const tAll = useTranslations();
  const locale = useLocale() as Locale;
  return (
    <div className="grid grid-cols-2 gap-3">
      {PLAN_TYPES.map((type) => (
        <TextField
          key={type}
          label={t("typeSeats", {
            type: tAll(`student.busType.${type}`),
            seats: formatNumber(SEATS_BY_BUS_TYPE[type], locale),
          })}
          inputMode="numeric"
          value={counts[type] ?? ""}
          onChange={(event) => onChange(type, event.target.value)}
        />
      ))}
    </div>
  );
}

export function NewFleetRequestDialog({ onClose }: { onClose: () => void }) {
  const t = useTranslations("desk.fleet");
  const tErrors = useTranslations("desk.planning.errors");
  const router = useRouter();
  const { items, fields } = useBusCounts([]);
  const [neededBy, setNeededBy] = useState("");
  const [note, setNote] = useState("");
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  async function send() {
    const sent = await submit(() =>
      createFleetRequest({
        items,
        ...(neededBy ? { needed_by: neededBy } : {}),
        ...(note.trim() ? { note: note.trim() } : {}),
      }),
    );
    if (sent) router.push(`/admin/fleet-requests/${encodeURIComponent(sent.request_id)}`);
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("newTitle")}
      description={t("newLead")}
      footer={
        <Button
          iconStart={<Send />}
          disabled={items.length === 0}
          isLoading={isSending}
          onClick={() => void send()}
        >
          {t("send")}
        </Button>
      }
    >
      <div className="flex flex-col gap-4">
        {fields}
        <DateField label={t("neededBy")} value={neededBy} onChange={setNeededBy} />
        <TextField label={t("note")} value={note} onChange={(e) => setNote(e.target.value)} />
        {serverError ? <Alert tone={Tone.Danger} title={tErrors(serverError)} /> : null}
      </div>
    </Dialog>
  );
}

export function CounterDialog({
  request,
  onClose,
  onDone,
}: {
  request: FleetRequest;
  onClose: () => void;
  onDone: (next: FleetRequest) => void;
}) {
  const t = useTranslations("desk.fleet");
  const tErrors = useTranslations("desk.planning.errors");
  const { items, fields } = useBusCounts(request.items);
  const [note, setNote] = useState("");
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("counterTitle")}
      description={t("counterLead")}
      footer={
        <Button
          iconStart={<Send />}
          disabled={items.length === 0}
          isLoading={isSending}
          onClick={() =>
            void submit(() =>
              replyFleetRequest(request.request_id, {
                action: "counter",
                items,
                ...(note.trim() ? { note: note.trim() } : {}),
              }),
            ).then((next) => {
              if (next) onDone(next);
            })
          }
        >
          {t("sendCounter")}
        </Button>
      }
    >
      <div className="flex flex-col gap-4">
        {fields}
        <TextField label={t("note")} value={note} onChange={(e) => setNote(e.target.value)} />
        {serverError ? <Alert tone={Tone.Danger} title={tErrors(serverError)} /> : null}
      </div>
    </Dialog>
  );
}

type FileName = "bus_license_photo" | "bus_photo" | "driver_photo" | "driver_license_photo";
const FILE_NAMES: readonly FileName[] = [
  "bus_license_photo",
  "bus_photo",
  "driver_photo",
  "driver_license_photo",
];

async function toUpload(file: File): Promise<UploadFile> {
  return {
    file_name: file.name,
    content_type: file.type,
    data_base64: await readFileAsBase64(file),
  };
}

/** Abu El Hol sends one agreed bus with its driver and their papers (no line). */
export function UnitDialog({
  request,
  replaces,
  onClose,
  onDone,
}: {
  request: FleetRequest;
  replaces: string | null;
  onClose: () => void;
  onDone: (next: FleetRequest) => void;
}) {
  const t = useTranslations("desk.fleet.unit");
  const tErrors = useTranslations("desk.planning.errors");
  const tAll = useTranslations();
  const toast = useToast();
  const open = request.units_needed.filter((n) => n.offered < n.count);
  const [busType, setBusType] = useState<BusType | "">(open[0]?.bus_type ?? "");
  const [plate, setPlate] = useState("");
  const [inspection, setInspection] = useState("");
  const [nameAr, setNameAr] = useState("");
  const [nameEn, setNameEn] = useState("");
  const [phone, setPhone] = useState("");
  const [nationalId, setNationalId] = useState("");
  const [licenseNumber, setLicenseNumber] = useState("");
  const [licenseEnds, setLicenseEnds] = useState("");
  const [files, setFiles] = useState<Partial<Record<FileName, File>>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const { submit, isSending, serverError } = useSubmit(ERRORS);

  async function send() {
    const found: Record<string, string> = {};
    const cleanPhone = toLatinDigits(phone).replace(/\s+/g, "");
    const cleanId = toLatinDigits(nationalId).replace(/\s+/g, "");
    if (!busType) found.busType = t("required");
    if (plate.trim().length < 2) found.plate = t("required");
    if (!inspection) found.inspection = t("required");
    if (nameAr.trim().length < 2) found.nameAr = t("required");
    if (!/^01[0125]\d{8}$/.test(cleanPhone)) found.phone = t("phoneInvalid");
    if (!/^\d{14}$/.test(cleanId)) found.nationalId = t("nationalIdInvalid");
    if (!licenseEnds) found.licenseEnds = t("required");
    for (const name of FILE_NAMES) {
      const file = files[name];
      if (!file) found[name] = t("required");
      else if (!PHOTO_TYPES.includes(file.type)) found[name] = t("fileType");
      else if (file.size > MAX_BYTES) found[name] = t("fileSize");
    }
    setErrors(found);
    if (Object.keys(found).length > 0 || !busType) return;
    const uploads = Object.fromEntries(
      await Promise.all(
        FILE_NAMES.map(async (name) => [name, await toUpload(files[name] as File)]),
      ),
    ) as Record<FileName, UploadFile>;
    const next = await submit(() =>
      submitFleetUnit(request.request_id, {
        bus_type: busType,
        plate: plate.trim(),
        inspection_expires_on: inspection,
        driver_name_ar: nameAr.trim(),
        ...(nameEn.trim() ? { driver_name_en: nameEn.trim() } : {}),
        driver_phone: cleanPhone,
        driver_national_id: cleanId,
        ...(licenseNumber.trim() ? { driver_license_number: licenseNumber.trim() } : {}),
        driver_license_expires_on: licenseEnds,
        ...uploads,
        ...(replaces ? { replaces_unit_id: replaces } : {}),
      }),
    );
    if (next) {
      toast.show({ title: t("sent"), tone: Tone.Success });
      onDone(next);
    }
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={replaces ? t("replaceTitle") : t("title")}
      description={t("lead")}
      footer={
        <Button iconStart={<Send />} isLoading={isSending} onClick={() => void send()}>
          {t("send")}
        </Button>
      }
    >
      <div className="flex flex-col gap-4">
        <SelectField
          label={t("busType")}
          required
          placeholder={t("chooseType")}
          value={busType}
          error={errors.busType}
          options={open.map((n) => ({
            value: n.bus_type,
            label: `${tAll(`student.busType.${n.bus_type}`)} (${String(n.count - n.offered)})`,
          }))}
          onChange={(e) => setBusType(e.target.value as BusType)}
        />
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <TextField
            label={t("plate")}
            required
            value={plate}
            error={errors.plate}
            onChange={(e) => setPlate(e.target.value)}
          />
          <DateField
            label={t("inspection")}
            required
            value={inspection}
            error={errors.inspection}
            onChange={setInspection}
          />
          <FileInput
            label={t("busLicensePhoto")}
            file={files.bus_license_photo}
            error={errors.bus_license_photo}
            onChange={(f) => setFiles((c) => ({ ...c, bus_license_photo: f }))}
          />
          <FileInput
            label={t("busPhoto")}
            file={files.bus_photo}
            error={errors.bus_photo}
            onChange={(f) => setFiles((c) => ({ ...c, bus_photo: f }))}
          />
          <TextField
            label={t("driverNameAr")}
            required
            lang="ar"
            value={nameAr}
            error={errors.nameAr}
            onChange={(e) => setNameAr(e.target.value)}
          />
          <TextField
            label={t("driverNameEn")}
            lang="en"
            dir="ltr"
            value={nameEn}
            onChange={(e) => setNameEn(e.target.value)}
          />
          <TextField
            label={t("driverPhone")}
            required
            type="tel"
            inputMode="tel"
            dir="ltr"
            value={phone}
            error={errors.phone}
            onChange={(e) => setPhone(e.target.value)}
          />
          <TextField
            label={t("nationalId")}
            required
            inputMode="numeric"
            dir="ltr"
            value={nationalId}
            error={errors.nationalId}
            onChange={(e) => setNationalId(e.target.value)}
          />
          <TextField
            label={t("licenseNumber")}
            dir="ltr"
            value={licenseNumber}
            onChange={(e) => setLicenseNumber(e.target.value)}
          />
          <DateField
            label={t("licenseEnds")}
            required
            value={licenseEnds}
            error={errors.licenseEnds}
            onChange={setLicenseEnds}
          />
          <FileInput
            label={t("driverPhoto")}
            file={files.driver_photo}
            error={errors.driver_photo}
            onChange={(f) => setFiles((c) => ({ ...c, driver_photo: f }))}
          />
          <FileInput
            label={t("driverLicensePhoto")}
            file={files.driver_license_photo}
            error={errors.driver_license_photo}
            onChange={(f) => setFiles((c) => ({ ...c, driver_license_photo: f }))}
          />
        </div>
        {serverError ? <Alert tone={Tone.Danger} title={tErrors(serverError)} /> : null}
      </div>
    </Dialog>
  );
}

function FileInput({
  label,
  file,
  error,
  onChange,
}: {
  label: string;
  file: File | undefined;
  error: string | undefined;
  onChange: (file: File | undefined) => void;
}) {
  return (
    <TextField
      label={label}
      required
      type="file"
      accept={PHOTO_TYPES.join(",")}
      error={error}
      hint={file?.name}
      onChange={(event) => onChange(event.target.files?.[0])}
    />
  );
}
