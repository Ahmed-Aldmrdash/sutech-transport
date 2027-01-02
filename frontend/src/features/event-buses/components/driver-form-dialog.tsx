"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { TextField } from "@/components/ui/input";
import { DateField } from "@/components/ui/date-field";
import { Tone } from "@/components/ui/tone";
import { useSubmit } from "@/lib/hooks/use-submit";
import { addDriver, updateDriver } from "../api";
import {
  DRIVER_NAME_MAX_LENGTH,
  DriverErrorCode,
  LICENSE_NUMBER_MAX_LENGTH,
  driverBodySchema,
  type DriverBody,
  type FleetDriver,
} from "../schema";

const ERRORS = Object.values(DriverErrorCode);
type Field = keyof DriverBody;

const EMPTY: DriverBody = {
  name_ar: "",
  name_en: "",
  phone: "",
  license_number: "",
  license_expires_on: "",
};

function valuesOf(driver: FleetDriver | null): DriverBody {
  if (!driver) return EMPTY;
  const { name_ar, name_en, phone, license_number, license_expires_on } = driver;
  return {
    name_ar,
    name_en,
    phone,
    license_number: license_number ?? "",
    license_expires_on: license_expires_on ?? "",
  };
}

/**
 * Abu El Hol edits a driver (`driver` set) or adds a spare one (`driver` null). Mount it with a
 * `key` per driver so the form starts from their details.
 */
export function DriverFormDialog({
  open,
  driver,
  onClose,
  onSaved,
}: {
  open: boolean;
  driver: FleetDriver | null;
  onClose: () => void;
  onSaved: (saved: FleetDriver) => void;
}) {
  const t = useTranslations("desk.company.drivers");
  const [values, setValues] = useState<DriverBody>(() => valuesOf(driver));
  const [invalid, setInvalid] = useState<Partial<Record<Field, true>>>({});
  const { submit, isSending, serverError } = useSubmit(ERRORS);

  function update(field: Field, value: string) {
    setValues((current) => ({ ...current, [field]: value }));
    setInvalid((current) => ({ ...current, [field]: undefined }));
  }

  async function save() {
    const parsed = driverBodySchema.safeParse(values);
    if (!parsed.success) {
      const bad: Partial<Record<Field, true>> = {};
      for (const issue of parsed.error.issues) bad[issue.path[0] as Field] = true;
      setInvalid(bad);
      return;
    }
    const saved = await submit((idempotencyKey) =>
      driver
        ? updateDriver(driver.driver_id, parsed.data, { idempotencyKey })
        : addDriver(parsed.data, { idempotencyKey }),
    );
    if (saved) onSaved(saved);
  }

  const errorOf = (field: Field) =>
    invalid[field] ? t(field === "phone" ? "errors.phone" : "errors.required") : undefined;

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={driver ? t("editTitle", { name: driver.name }) : t("addTitle")}
      description={driver ? t("editLead") : t("addLead")}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={isSending}>
            {t("cancel")}
          </Button>
          <Button onClick={() => void save()} isLoading={isSending}>
            {t("save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <TextField
          label={t("nameAr")}
          required
          dir="rtl"
          maxLength={DRIVER_NAME_MAX_LENGTH}
          value={values.name_ar}
          error={errorOf("name_ar")}
          onChange={(event) => update("name_ar", event.target.value)}
        />
        <TextField
          label={t("nameEn")}
          required
          dir="ltr"
          maxLength={DRIVER_NAME_MAX_LENGTH}
          value={values.name_en}
          error={errorOf("name_en")}
          onChange={(event) => update("name_en", event.target.value)}
        />
        <TextField
          label={t("phone")}
          hint={t("phoneHint")}
          required
          type="tel"
          inputMode="numeric"
          dir="ltr"
          maxLength={11}
          value={values.phone}
          error={errorOf("phone")}
          onChange={(event) => update("phone", event.target.value)}
        />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <TextField
            label={t("licenseNumber")}
            required
            dir="ltr"
            maxLength={LICENSE_NUMBER_MAX_LENGTH}
            value={values.license_number}
            error={errorOf("license_number")}
            onChange={(event) => update("license_number", event.target.value)}
          />
          <DateField
            label={t("licenseExpiresOn")}
            required
            value={values.license_expires_on}
            error={errorOf("license_expires_on")}
            onChange={(value) => update("license_expires_on", value)}
          />
        </div>
        {serverError ? <Alert tone={Tone.Danger} title={t(`errors.${serverError}`)} /> : null}
      </div>
    </Dialog>
  );
}
