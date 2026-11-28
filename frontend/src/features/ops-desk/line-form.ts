import { BusType } from "@/features/lines/schema";
import { LINE_STOPS_MAX, LINE_STOPS_MIN, egyptMobileSchema, type CreateLineBody } from "./schema";

/** The new-line form as typed, before it becomes a request body. */
export interface StopRow {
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
  stops: StopRow[];
}

export type LineFormField = Exclude<keyof LineFormValues, "stops" | "busType"> | "stopsList";
export type LineFormError =
  | "required"
  | "codeInvalid"
  | "phoneInvalid"
  | "stopsTooFew"
  | "stopsIncomplete"
  | "stopsNotInOrder";

let stopKey = 0;
export function emptyStop(): StopRow {
  stopKey += 1;
  return { key: `stop-${stopKey}`, time: "", nameAr: "", nameEn: "" };
}

export function emptyLineForm(): LineFormValues {
  return {
    code: "",
    nameAr: "",
    nameEn: "",
    busType: BusType.Coaster,
    plate: "",
    driverAr: "",
    driverEn: "",
    phone: "",
    stops: [emptyStop(), emptyStop()],
  };
}

const REQUIRED: readonly Exclude<LineFormField, "stopsList">[] = [
  "code",
  "nameAr",
  "nameEn",
  "plate",
  "driverAr",
  "driverEn",
  "phone",
];

/** The form's problems by field, empty when it can be sent. */
export function validateLineForm(
  values: LineFormValues,
): Partial<Record<LineFormField, LineFormError>> {
  const errors: Partial<Record<LineFormField, LineFormError>> = {};
  for (const field of REQUIRED) if (!values[field].trim()) errors[field] = "required";
  if (values.code.trim() && !/^[0-9A-Za-z-]{1,10}$/.test(values.code.trim())) {
    errors.code = "codeInvalid";
  }
  if (values.phone.trim() && !egyptMobileSchema.safeParse(values.phone.trim()).success) {
    errors.phone = "phoneInvalid";
  }
  const stops = values.stops;
  if (stops.length < LINE_STOPS_MIN) errors.stopsList = "stopsTooFew";
  else if (stops.some((stop) => !stop.time || !stop.nameAr.trim() || !stop.nameEn.trim())) {
    errors.stopsList = "stopsIncomplete";
  } else if (
    stops.some((stop, index) => index > 0 && stop.time <= (stops[index - 1]?.time ?? ""))
  ) {
    errors.stopsList = "stopsNotInOrder";
  }
  return errors;
}

export const canAddStop = (values: LineFormValues) => values.stops.length < LINE_STOPS_MAX;

export function toCreateLineBody(values: LineFormValues): CreateLineBody {
  return {
    code: values.code.trim(),
    name_ar: values.nameAr.trim(),
    name_en: values.nameEn.trim(),
    bus_type: values.busType,
    plate: values.plate.trim(),
    driver: {
      name_ar: values.driverAr.trim(),
      name_en: values.driverEn.trim(),
      phone: values.phone.trim(),
    },
    stops: values.stops.map((stop) => ({
      pickup_time: stop.time,
      name_ar: stop.nameAr.trim(),
      name_en: stop.nameEn.trim(),
    })),
  };
}
