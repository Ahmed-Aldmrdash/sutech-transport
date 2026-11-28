"use client";

import { ArrowDown, ArrowUp, Plus, Save, Trash2 } from "lucide-react";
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
import { useCanManageLines } from "@/features/emergencies/components/use-office-role";
import { BusType } from "@/features/lines/schema";
import { useRouter } from "@/i18n/navigation";
import type { Locale } from "@/i18n/routing";
import { focusFirstError } from "@/lib/forms/focus-first-error";
import { formatNumber } from "@/lib/format";
import { useSubmit } from "@/lib/hooks/use-submit";
import { createLine } from "../api";
import {
  EMPTY_LINE_FORM,
  emptyStop,
  toCreateLineBody,
  validateLineForm,
  type LineFormErrors,
  type LineFormValues,
  type LineStopValues,
} from "../line-form";
import { MIN_LINE_STOPS, OpsErrorCode } from "../schema";

const ERRORS = Object.values(OpsErrorCode);
const BUS_TYPES = [BusType.LargeBus, BusType.Midibus, BusType.Coaster, BusType.Minibus] as const;

type TextName = Exclude<keyof LineFormValues, "stops" | "busType">;

/** Add a line: its code and name, its bus and driver, and its stops in order. */
export function NewLinePage() {
  const t = useTranslations("desk.ops.lineForm");
  const tAll = useTranslations();
  const canManage = useCanManageLines();
  return (
    <div className="flex flex-col gap-6">
      <BackLink href="/admin/lines">{tAll("desk.ops.lines.back")}</BackLink>
      <PageHeader title={t("title")} description={t("lead")} />
      {canManage ? <NewLineForm /> : <Alert title={tAll("desk.ops.lineAdmin.viewOnly")} />}
    </div>
  );
}

function NewLineForm() {
  const t = useTranslations("desk.ops.lineForm");
  const tAll = useTranslations();
  const tErrors = useTranslations("desk.ops.lineAdmin.errors");
  const locale = useLocale() as Locale;
  const router = useRouter();
  const toast = useToast();
  const [values, setValues] = useState<LineFormValues>(EMPTY_LINE_FORM);
  const [errors, setErrors] = useState<LineFormErrors>({});
  const nextStop = useRef(EMPTY_LINE_FORM.stops.length);
  const formRef = useRef<HTMLFormElement>(null);
  const { submit, isSending, serverError, clearServerError } = useSubmit(ERRORS);
  const codeTaken = serverError === OpsErrorCode.LineCodeTaken;

  const errorOf = (name: string) => {
    const key = errors[name];
    return key ? t(`errors.${key}`) : undefined;
  };

  function update(name: TextName, value: string) {
    setValues((current) => ({ ...current, [name]: value }));
    setErrors((current) => ({ ...current, [name]: undefined }));
    if (name === "code") clearServerError();
  }

  function setStops(change: (stops: LineStopValues[]) => LineStopValues[]) {
    setValues((current) => ({ ...current, stops: change(current.stops) }));
  }

  function updateStop(key: string, name: "time" | "nameAr" | "nameEn", value: string) {
    setStops((stops) =>
      stops.map((stop) => (stop.key === key ? { ...stop, [name]: value } : stop)),
    );
    setErrors((current) => ({ ...current, [`${key}.${name}`]: undefined }));
  }

  function addStop() {
    nextStop.current += 1;
    const key = `stop-${String(nextStop.current)}`;
    setStops((stops) => [...stops, emptyStop(key)]);
  }

  /** Swaps a stop with its neighbour; the time errors are checked again on save. */
  function move(index: number, step: -1 | 1) {
    setStops((stops) => {
      const next = [...stops];
      const [stop] = next.splice(index, 1);
      if (stop) next.splice(index + step, 0, stop);
      return next;
    });
    setErrors({});
  }

  async function save(event: FormEvent) {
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
    if (!created) {
      focusFirstError(formRef.current);
      return;
    }
    toast.show({ title: t("saved", { code: created.line.code }), tone: Tone.Success });
    router.replace(`/admin/lines/${encodeURIComponent(created.line.line_id)}`);
  }

  const field = (name: TextName, ltr = false) => ({
    label: t(name),
    required: true,
    value: values[name],
    error: errorOf(name),
    dir: ltr ? ("ltr" as const) : undefined,
    onChange: (event: { target: { value: string } }) => update(name, event.target.value),
  });

  return (
    <form
      ref={formRef}
      noValidate
      onSubmit={(event) => void save(event)}
      className="flex flex-col gap-5"
    >
      <Card elevation="raised">
        <CardBody className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <TextField
            {...field("code", true)}
            error={codeTaken ? tErrors(OpsErrorCode.LineCodeTaken) : errorOf("code")}
          />
          <SelectField
            label={t("busType")}
            required
            value={values.busType}
            options={BUS_TYPES.map((type) => ({
              value: type,
              label: tAll(`student.busType.${type}`),
            }))}
            onChange={(event) =>
              setValues((current) => ({ ...current, busType: event.target.value as BusType }))
            }
          />
          <TextField {...field("nameAr")} lang="ar" />
          <TextField {...field("nameEn", true)} lang="en" />
          <TextField {...field("plate")} />
          <TextField {...field("phone", true)} type="tel" inputMode="tel" />
          <TextField {...field("driverAr")} lang="ar" />
          <TextField {...field("driverEn", true)} lang="en" />
        </CardBody>
      </Card>
      <Card>
        <CardHeader title={t("stopsTitle")} description={t("stopsHint")} headingLevel={2} />
        <CardBody className="flex flex-col gap-4">
          <ol className="flex flex-col gap-4">
            {values.stops.map((stop, index) => {
              const number = formatNumber(index + 1, locale);
              return (
                <li key={stop.key}>
                  <fieldset className="flex flex-col gap-3 rounded-md border border-line p-3">
                    <legend className="px-1 text-label text-ink-strong">
                      {t("stopNumber", { number })}
                    </legend>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                      <TextField
                        type="time"
                        label={t("time")}
                        required
                        value={stop.time}
                        error={errorOf(`${stop.key}.time`)}
                        onChange={(event) => updateStop(stop.key, "time", event.target.value)}
                      />
                      <TextField
                        label={t("stopNameAr")}
                        required
                        lang="ar"
                        value={stop.nameAr}
                        error={errorOf(`${stop.key}.nameAr`)}
                        onChange={(event) => updateStop(stop.key, "nameAr", event.target.value)}
                      />
                      <TextField
                        label={t("stopNameEn")}
                        required
                        lang="en"
                        dir="ltr"
                        value={stop.nameEn}
                        error={errorOf(`${stop.key}.nameEn`)}
                        onChange={(event) => updateStop(stop.key, "nameEn", event.target.value)}
                      />
                    </div>
                    <div className="flex justify-end gap-2">
                      <IconButton
                        type="button"
                        label={t("moveUp", { number })}
                        icon={<ArrowUp />}
                        size="sm"
                        disabled={index === 0}
                        onClick={() => move(index, -1)}
                      />
                      <IconButton
                        type="button"
                        label={t("moveDown", { number })}
                        icon={<ArrowDown />}
                        size="sm"
                        disabled={index === values.stops.length - 1}
                        onClick={() => move(index, 1)}
                      />
                      <IconButton
                        type="button"
                        label={t("removeStop", { number })}
                        icon={<Trash2 />}
                        size="sm"
                        disabled={values.stops.length <= MIN_LINE_STOPS}
                        onClick={() =>
                          setStops((stops) => stops.filter((item) => item.key !== stop.key))
                        }
                      />
                    </div>
                  </fieldset>
                </li>
              );
            })}
          </ol>
          <div>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              iconStart={<Plus />}
              onClick={addStop}
            >
              {t("addStop")}
            </Button>
          </div>
        </CardBody>
      </Card>
      {serverError ? <Alert tone={Tone.Danger} title={tErrors(serverError)} /> : null}
      <div>
        <Button type="submit" iconStart={<Save />} isLoading={isSending}>
          {t("save")}
        </Button>
      </div>
    </form>
  );
}
