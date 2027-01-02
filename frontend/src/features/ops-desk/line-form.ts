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
  /** Seats opened for booking on the whole line. */
  seats: string;
  morningTime: string;
  returnTime: string;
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
  seats: "",
  morningTime: "",
  returnTime: "16:30",
  stops: [emptyStop("stop-1"), emptyStop("stop-2")],
};

/** Message keys under `desk.ops.lineForm`. */
export type LineFormError =
  "required" | "seatsInvalid" | "timeOrder" | "timeLate" | "morningLate" | "returnRange";

/** A field's error, by its name ("code") or its stop row and name ("stop-2.time"). */
export type LineFormErrors = Record<string, LineFormError | undefined>;

const REQUIRED = ["code", "nameAr", "nameEn"] as const;
const MAX_SEATS = 5000;
const RETURN_EARLIEST = "12:00";
const RETURN_LATEST = "20:00";

const seatsOf = (text: string) => Number(toLatinDigits(text.trim()));

/** The same checks the server makes, so most mistakes are caught before sending. */
export function validateLineForm(values: LineFormValues): LineFormErrors {
  const errors: LineFormErrors = {};
  for (const field of REQUIRED) {
    if (!values[field].trim()) errors[field] = "required";
  }
  const seats = seatsOf(values.seats);
  if (!values.seats.trim()) errors.seats = "required";
  else if (!Number.isInteger(seats) || seats < 1 || seats > MAX_SEATS)
    errors.seats = "seatsInvalid";
  const first = values.stops[0]?.time ?? "";
  if (values.morningTime && first && values.morningTime > first) errors.morningTime = "morningLate";
  if (!values.returnTime) errors.returnTime = "required";
  else if (values.returnTime < RETURN_EARLIEST || values.returnTime > RETURN_LATEST) {
    errors.returnTime = "returnRange";
  }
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
    total_seats: seatsOf(values.seats),
    ...(values.morningTime ? { morning_departure_time: values.morningTime } : {}),
    return_departure_time: values.returnTime,
    stops: values.stops.map((stop) => ({
      pickup_time: stop.time,
      name_ar: stop.nameAr.trim(),
      name_en: stop.nameEn.trim(),
    })),
  };
}
