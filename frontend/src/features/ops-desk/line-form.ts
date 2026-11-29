import { PHONE_PATTERN } from "@/features/admin-system/schema";
import { BusType } from "@/features/lines/schema";
import { toLatinDigits } from "@/lib/format";
import { CAMPUS_ARRIVAL_TIME, type CreateLineBody } from "./schema";

/** The new line form, as typed. */
export interface LineStopValues {
  /** Keeps a row's fields together while rows move. */
  key: string;
  time: string;
  nameAr: string;
  nameEn: string;
}

export interface LineFormValues {
  code: string;
  nameAr: string;
  nameEn: string;
  busType: BusType;
  plate: string;
  driverAr: string;
  driverEn: string;
  phone: string;
  stops: LineStopValues[];
}

export const emptyStop = (key: string): LineStopValues => ({
  key,
  time: "",
  nameAr: "",
  nameEn: "",
});

export const EMPTY_LINE_FORM: LineFormValues = {
  code: "",
  nameAr: "",
  nameEn: "",
  busType: BusType.Coaster,
  plate: "",
  driverAr: "",
  driverEn: "",
  phone: "",
  stops: [emptyStop("stop-1"), emptyStop("stop-2")],
};

/** Message keys under `desk.ops.lineForm`. */
export type LineFormError = "required" | "phoneInvalid" | "timeOrder" | "timeLate";

/** A field's error, by its name ("code") or its stop row and name ("stop-2.time"). */
export type LineFormErrors = Record<string, LineFormError | undefined>;

const phoneOf = (text: string) => toLatinDigits(text).replace(/\s+/g, "");

const REQUIRED = ["code", "nameAr", "nameEn", "plate", "driverAr", "driverEn"] as const;

/** The same checks the server makes, so most mistakes are caught before sending. */
export function validateLineForm(values: LineFormValues): LineFormErrors {
  const errors: LineFormErrors = {};
  for (const field of REQUIRED) {
    if (!values[field].trim()) errors[field] = "required";
  }
  if (!PHONE_PATTERN.test(phoneOf(values.phone))) errors.phone = "phoneInvalid";
  let before = "";
  for (const stop of values.stops) {
    if (!stop.nameAr.trim()) errors[`${stop.key}.nameAr`] = "required";
    if (!stop.nameEn.trim()) errors[`${stop.key}.nameEn`] = "required";
    if (!stop.time) errors[`${stop.key}.time`] = "required";
    else if (stop.time >= CAMPUS_ARRIVAL_TIME) errors[`${stop.key}.time`] = "timeLate";
    else if (stop.time <= before) errors[`${stop.key}.time`] = "timeOrder";
    before = stop.time || before;
  }
  return errors;
}

export function toCreateLineBody(values: LineFormValues): CreateLineBody {
  return {
    code: toLatinDigits(values.code.trim()),
    name_ar: values.nameAr.trim(),
    name_en: values.nameEn.trim(),
    bus_type: values.busType,
    plate: values.plate.trim(),
    driver: {
      name_ar: values.driverAr.trim(),
      name_en: values.driverEn.trim(),
      phone: phoneOf(values.phone),
    },
    stops: values.stops.map((stop) => ({
      pickup_time: stop.time,
      name_ar: stop.nameAr.trim(),
      name_en: stop.nameEn.trim(),
    })),
  };
}
