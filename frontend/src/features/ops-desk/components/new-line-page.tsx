"use client";

import { Plus, Save, Trash2 } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useRef, useState, type FormEvent } from "react";
import { Alert } from "@/components/ui/alert";
import { BackLink } from "@/components/ui/back-link";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { IconButton } from "@/components/ui/icon-button";
import { TextField } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import { SelectField } from "@/components/ui/select-field";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { BusType, SEATS_BY_BUS_TYPE } from "@/features/lines/schema";
import { useRouter } from "@/i18n/navigation";
import type { Locale } from "@/i18n/routing";
import { focusFirstError } from "@/lib/forms/focus-first-error";
import { formatNumber } from "@/lib/format";
import { useSubmit } from "@/lib/hooks/use-submit";
import { createLine } from "../api";
import {
  canAddStop,
  emptyLineForm,
  emptyStop,
  toCreateLineBody,
  validateLineForm,
  type LineFormError,
  type LineFormField,
  type LineFormValues,
  type StopRow,
} from "../line-form";
import {
  LINE_CODE_MAX_LENGTH,
  LINE_NAME_MAX_LENGTH,
  LINE_STOPS_MIN,
  LineAdminErrorCode,
  STOP_NAME_MAX_LENGTH,
} from "../schema";

const ERRORS = [LineAdminErrorCode.LineCodeTaken, LineAdminErrorCode.StopsNotInOrder] as const;
const BUS_TYPES = [BusType.LargeBus, BusType.Midibus, BusType.Coaster, BusType.Minibus] as const;

/** The Transportation office adds a line: its number and name, bus, driver and stops. */
export function NewLinePage() {
  const t = useTranslations("desk.ops.lines.form");
  const tAll = useTranslations();
  const locale = useLocale() as Locale;
  const router = useRouter();
  const toast = useToast();
  const [values, setValues] = useState<LineFormValues>(emptyLineForm);
  const [errors, setErrors] = useState<Partial<Record<LineFormField, LineFormError>>>({});
  const formRef = useRef<HTMLFormElement>(null);
  const { submit, isSending, serverError } = useSubmit(ERRORS);

  function update<K extends keyof LineFormValues>(key: K, value: LineFormValues[K]) {
    setValues((current) => ({ ...current, [key]: value }));
    setErrors((current) => ({ ...current, [key]: undefined }));
  }

  function updateStop(key: string, change: Partial<StopRow>) {
    setValues((current) => ({
      ...current,
      stops: current.stops.map((stop) => (stop.key === key ? { ...stop, ...change } : stop)),
    }));
    setErrors((current) => ({ ...current, stopsList: undefined }));
  }

  const errorOf = (field: LineFormField) => {
    const error = errors[field];
    return error ? t(`errors.${error}`, { min: formatNumber(LINE_STOPS_MIN, locale) }) : undefined;
  };

  async function send(event: FormEvent) {
    event.preventDefault();
    const next = validateLineForm(values);
    setErrors(next);
    if (Object.keys(next).length > 0) {
      focusFirstError(formRef.current);
      return;
    }
    const created = await submit((idempotencyKey) =>
      createLine(toCreateLineBody(values), { idempotencyKey }),
    );
    if (!created) return;
    toast.show({
      title: t("saved", { code: created.line.code }),
      tone: Tone.Success,
    });
    router.replace(`/admin/lines/${encodeURIComponent(created.line.line_id)}`);
  }

  const stopsError = errorOf("stopsList");

  return (
    <div className="flex flex-col gap-6">
      <BackLink href="/admin/lines">{tAll("desk.ops.lines.back")}</BackLink>
      <PageHeader title={t("title")} description={t("lead")} />
      <form
        ref={formRef}
        noValidate
        onSubmit={(event) => void send(event)}
        className="flex flex-col gap-5"
      >
        <Card elevation="raised">
          <CardHeader title={t("lineTitle")} />
          <CardBody className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <TextField
              label={t("code")}
              hint={t("codeHint")}
              required
              dir="ltr"
              maxLength={LINE_CODE_MAX_LENGTH}
              value={values.code}
              error={errorOf("code")}
              onChange={(event) => update("code", event.target.value)}
            />
            <SelectField
              label={t("busType")}
              required
              value={values.busType}
              options={BUS_TYPES.map((type) => ({
                value: type,
                label: tAll("desk.events.typeSeats", {
                  type: tAll(`student.busType.${type}`),
                  seats: formatNumber(SEATS_BY_BUS_TYPE[type], locale),
                }),
              }))}
              onChange={(event) => update("busType", event.target.value as BusType)}
            />
            <TextField
              label={t("nameAr")}
              required
              dir="rtl"
              maxLength={LINE_NAME_MAX_LENGTH}
              value={values.nameAr}
              error={errorOf("nameAr")}
              onChange={(event) => update("nameAr", event.target.value)}
            />
            <TextField
              label={t("nameEn")}
              required
              dir="ltr"
              maxLength={LINE_NAME_MAX_LENGTH}
              value={values.nameEn}
              error={errorOf("nameEn")}
              onChange={(event) => update("nameEn", event.target.value)}
            />
            <TextField
              label={t("plate")}
              hint={t("plateHint")}
              required
              maxLength={20}
              value={values.plate}
              error={errorOf("plate")}
              onChange={(event) => update("plate", event.target.value)}
            />
          </CardBody>
        </Card>

        <Card elevation="raised">
          <CardHeader title={t("driverTitle")} />
          <CardBody className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <TextField
              label={t("driverAr")}
              required
              dir="rtl"
              maxLength={LINE_NAME_MAX_LENGTH}
              value={values.driverAr}
              error={errorOf("driverAr")}
              onChange={(event) => update("driverAr", event.target.value)}
            />
            <TextField
              label={t("driverEn")}
              required
              dir="ltr"
              maxLength={LINE_NAME_MAX_LENGTH}
              value={values.driverEn}
              error={errorOf("driverEn")}
              onChange={(event) => update("driverEn", event.target.value)}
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
          </CardBody>
        </Card>

        <Card elevation="raised">
          <CardHeader title={t("stopsTitle")} description={t("stopsLead")} />
          <CardBody className="flex flex-col gap-4">
            <ol className="flex flex-col gap-4">
              {values.stops.map((stop, index) => (
                <li
                  key={stop.key}
                  className="grid grid-cols-[auto_minmax(0,1fr)] gap-3 border-b border-line pb-4 last:border-b-0 last:pb-0"
                >
                  <span
                    aria-hidden="true"
                    className="mt-8 flex size-7 items-center justify-center rounded-full bg-brand-soft text-caption font-bold text-brand"
                  >
                    {formatNumber(index + 1, locale)}
                  </span>
                  <div className="grid grid-cols-1 items-start gap-3 sm:grid-cols-[8rem_minmax(0,1fr)_minmax(0,1fr)_auto]">
                    <TextField
                      type="time"
                      label={t("stopTime", { number: formatNumber(index + 1, locale) })}
                      required
                      value={stop.time}
                      onChange={(event) => updateStop(stop.key, { time: event.target.value })}
                    />
                    <TextField
                      label={t("stopAr")}
                      required
                      dir="rtl"
                      maxLength={STOP_NAME_MAX_LENGTH}
                      value={stop.nameAr}
                      onChange={(event) => updateStop(stop.key, { nameAr: event.target.value })}
                    />
                    <TextField
                      label={t("stopEn")}
                      required
                      dir="ltr"
                      maxLength={STOP_NAME_MAX_LENGTH}
                      value={stop.nameEn}
                      onChange={(event) => updateStop(stop.key, { nameEn: event.target.value })}
                    />
                    <IconButton
                      className="sm:mt-7"
                      label={t("removeStop", { number: formatNumber(index + 1, locale) })}
                      icon={<Trash2 />}
                      disabled={values.stops.length <= LINE_STOPS_MIN}
                      onClick={() =>
                        update(
                          "stops",
                          values.stops.filter((item) => item.key !== stop.key),
                        )
                      }
                    />
                  </div>
                </li>
              ))}
            </ol>
            {stopsError ? <Alert tone={Tone.Danger} title={stopsError} /> : null}
            <div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                iconStart={<Plus />}
                disabled={!canAddStop(values)}
                onClick={() => update("stops", [...values.stops, emptyStop()])}
              >
                {t("addStop")}
              </Button>
            </div>
          </CardBody>
        </Card>

        {serverError ? (
          <Alert tone={Tone.Danger} title={tAll(`desk.ops.lines.errors.${serverError}`)} />
        ) : null}
        <div>
          <Button type="submit" iconStart={<Save />} isLoading={isSending}>
            {t("save")}
          </Button>
        </div>
      </form>
    </div>
  );
}
