"use client";

import { CalendarDays, ChevronLeft, ChevronRight, X } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { Locale } from "@/i18n/routing";
import { cn } from "@/lib/cn";
import { INTL_LOCALE, addCalendarDays, todayInCairo } from "@/lib/format";
import { Field, controlStyles } from "./field";
import { type FieldOwnProps } from "./input";

const DAYS_IN_WEEK = 7;
const GRID_CELLS = 42;
/** Years offered in the quick year list around the shown month. */
const YEARS_AROUND = 5;

interface DateFieldProps extends FieldOwnProps {
  /** "YYYY-MM-DD" or "" when empty. */
  value: string;
  onChange: (value: string) => void;
  min?: string;
  max?: string;
  /** Friday and Saturday cannot be picked (student requests). */
  noWeekends?: boolean;
  containerClassName?: string;
}

function isWeekendDay(day: string): boolean {
  const weekday = new Date(`${day}T12:00:00Z`).getUTCDay();
  return weekday === 5 || weekday === 6;
}

function monthOf(day: string): string {
  return `${day.slice(0, 7)}-01`;
}

function addMonths(firstOfMonth: string, months: number): string {
  const date = new Date(`${firstOfMonth}T12:00:00Z`);
  date.setUTCMonth(date.getUTCMonth() + months, 1);
  return date.toISOString().slice(0, 10);
}

/** 6 weeks starting on Sunday, the first working day of the Egyptian university week. */
function gridOf(firstOfMonth: string): string[] {
  const start = addCalendarDays(firstOfMonth, -new Date(`${firstOfMonth}T12:00:00Z`).getUTCDay());
  return Array.from({ length: GRID_CELLS }, (_, i) => addCalendarDays(start, i));
}

function clampMonth(month: string, min?: string, max?: string): string {
  if (min && month < monthOf(min)) return monthOf(min);
  if (max && month > monthOf(max)) return monthOf(max);
  return month;
}

/**
 * A calendar in the app's own look, the same in every browser: Arabic or English names, Latin
 * digits, quick month and year lists, and days that cannot be picked shown greyed out.
 */
export function DateField({
  label,
  hint,
  error,
  required,
  optionalText,
  value,
  onChange,
  min,
  max,
  noWeekends,
  containerClassName,
}: DateFieldProps) {
  const t = useTranslations("datePicker");
  const locale = useLocale() as Locale;
  const intl = INTL_LOCALE[locale];
  const today = todayInCairo();
  const [open, setOpen] = useState(false);
  const [month, setMonth] = useState(() => clampMonth(monthOf(value || today), min, max));
  const [focused, setFocused] = useState(value || today);
  const rootRef = useRef<HTMLDivElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);

  const isDisabled = (day: string) =>
    Boolean((min && day < min) || (max && day > max) || (noWeekends && isWeekendDay(day)));

  const formats = useMemo(
    () => ({
      value: new Intl.DateTimeFormat(intl, {
        weekday: "long",
        day: "numeric",
        month: "long",
        year: "numeric",
        timeZone: "UTC",
      }),
      monthName: new Intl.DateTimeFormat(intl, { month: "long", timeZone: "UTC" }),
      weekday: new Intl.DateTimeFormat(intl, {
        weekday: locale === "ar" ? "narrow" : "short",
        timeZone: "UTC",
      }),
      dayLabel: new Intl.DateTimeFormat(intl, {
        weekday: "long",
        day: "numeric",
        month: "long",
        year: "numeric",
        timeZone: "UTC",
      }),
    }),
    [intl, locale],
  );
  const asDate = (day: string) => new Date(`${day}T12:00:00Z`);

  const openPicker = () => {
    const start = value || (isDisabled(today) ? (min ?? today) : today);
    setMonth(clampMonth(monthOf(start), min, max));
    setFocused(start);
    setOpen(true);
  };

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    return () => document.removeEventListener("pointerdown", onPointer);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    gridRef.current?.querySelector<HTMLButtonElement>(`[data-day="${focused}"]`)?.focus();
  }, [open, focused, month]);

  const choose = (day: string) => {
    if (isDisabled(day)) return;
    onChange(day);
    setOpen(false);
  };

  const moveFocus = (days: number) => {
    const next = addCalendarDays(focused, days);
    if ((min && next < min) || (max && next > max)) return;
    setFocused(next);
    if (monthOf(next) !== month) setMonth(monthOf(next));
  };

  const onGridKey = (event: KeyboardEvent) => {
    const rtl = locale === "ar";
    const moves: Record<string, number> = {
      ArrowRight: rtl ? -1 : 1,
      ArrowLeft: rtl ? 1 : -1,
      ArrowDown: DAYS_IN_WEEK,
      ArrowUp: -DAYS_IN_WEEK,
    };
    if (event.key in moves) {
      event.preventDefault();
      moveFocus(moves[event.key] ?? 0);
    } else if (event.key === "Escape") {
      event.preventDefault();
      setOpen(false);
    }
  };

  const canPrev = !min || addMonths(month, -1) >= monthOf(min);
  const canNext = !max || addMonths(month, 1) <= monthOf(max);
  const year = Number(month.slice(0, 4));
  const minYear = min ? Number(min.slice(0, 4)) : year - YEARS_AROUND;
  const maxYear = max ? Number(max.slice(0, 4)) : year + YEARS_AROUND;
  const years = Array.from({ length: maxYear - minYear + 1 }, (_, i) => minYear + i);
  const days = gridOf(month);
  const PrevIcon = locale === "ar" ? ChevronRight : ChevronLeft;
  const NextIcon = locale === "ar" ? ChevronLeft : ChevronRight;
  const todayAllowed = !isDisabled(today);
  const selectStyles =
    "h-10 rounded-md border border-line bg-surface-raised px-2 text-body-sm font-bold text-ink-strong focus-ring";

  return (
    <Field
      label={label}
      hint={hint}
      error={error}
      required={required}
      optionalText={optionalText}
      className={containerClassName}
    >
      {(control) => (
        <div ref={rootRef} className="relative">
          <button
            type="button"
            {...control}
            aria-haspopup="dialog"
            aria-expanded={open}
            onClick={() => (open ? setOpen(false) : openPicker())}
            className={cn(
              controlStyles,
              "flex h-12 items-center gap-2 px-3 text-start",
              !value && "text-ink-muted",
            )}
          >
            <CalendarDays aria-hidden="true" className="size-5 shrink-0 text-ink-muted" />
            <span className="truncate">
              {value ? formats.value.format(asDate(value)) : t("choose")}
            </span>
          </button>

          {open ? (
            <div
              role="dialog"
              aria-label={label}
              className="absolute start-0 top-full z-40 mt-2 w-[20.5rem] max-w-[calc(100vw-2rem)] rounded-lg border border-line bg-surface-raised p-3 shadow-lg"
            >
              <div className="mb-3 flex items-center gap-2">
                <button
                  type="button"
                  aria-label={t("previousMonth")}
                  disabled={!canPrev}
                  onClick={() => setMonth(addMonths(month, -1))}
                  className="inline-flex size-10 items-center justify-center rounded-md text-ink focus-ring hover:bg-brand-soft disabled:opacity-40"
                >
                  <PrevIcon aria-hidden="true" className="size-5" />
                </button>
                <select
                  aria-label={t("month")}
                  value={Number(month.slice(5, 7))}
                  onChange={(event) =>
                    setMonth(
                      clampMonth(
                        `${year}-${String(event.target.value).padStart(2, "0")}-01`,
                        min,
                        max,
                      ),
                    )
                  }
                  className={cn(selectStyles, "flex-1")}
                >
                  {Array.from({ length: 12 }, (_, i) => {
                    const first = `${year}-${String(i + 1).padStart(2, "0")}-01`;
                    const outside = (min && addMonths(first, 1) <= min) || (max && first > max);
                    return (
                      <option key={i} value={i + 1} disabled={Boolean(outside)}>
                        {formats.monthName.format(asDate(first))}
                      </option>
                    );
                  })}
                </select>
                <select
                  aria-label={t("year")}
                  value={year}
                  onChange={(event) =>
                    setMonth(clampMonth(`${event.target.value}${month.slice(4)}`, min, max))
                  }
                  className={selectStyles}
                >
                  {years.map((y) => (
                    <option key={y} value={y}>
                      {y}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  aria-label={t("nextMonth")}
                  disabled={!canNext}
                  onClick={() => setMonth(addMonths(month, 1))}
                  className="inline-flex size-10 items-center justify-center rounded-md text-ink focus-ring hover:bg-brand-soft disabled:opacity-40"
                >
                  <NextIcon aria-hidden="true" className="size-5" />
                </button>
              </div>

              <div className="grid grid-cols-7 gap-1 text-center" aria-hidden="true">
                {days.slice(0, DAYS_IN_WEEK).map((day) => (
                  <span
                    key={day}
                    className={cn(
                      "py-1 text-caption font-bold",
                      noWeekends && isWeekendDay(day) ? "text-ink-muted/60" : "text-ink-muted",
                    )}
                  >
                    {formats.weekday.format(asDate(day))}
                  </span>
                ))}
              </div>
              <div
                ref={gridRef}
                role="grid"
                aria-label={`${formats.monthName.format(asDate(month))} ${year}`}
                onKeyDown={onGridKey}
                className="grid grid-cols-7 gap-1"
              >
                {days.map((day) => {
                  const inMonth = monthOf(day) === month;
                  const disabled = isDisabled(day);
                  const selected = day === value;
                  const isToday = day === today;
                  return (
                    <button
                      key={day}
                      type="button"
                      role="gridcell"
                      data-day={day}
                      tabIndex={day === focused ? 0 : -1}
                      disabled={disabled}
                      aria-selected={selected}
                      aria-current={isToday ? "date" : undefined}
                      aria-label={formats.dayLabel.format(asDate(day))}
                      onClick={() => choose(day)}
                      className={cn(
                        "flex h-10 items-center justify-center rounded-md text-body-sm tabular-nums focus-ring transition-colors",
                        !inMonth && "opacity-40",
                        disabled
                          ? "cursor-not-allowed text-ink-muted line-through decoration-ink-muted/50"
                          : "text-ink-strong hover:bg-brand-soft",
                        isToday && !selected && "font-bold ring-1 ring-brand ring-inset",
                        selected && "bg-brand font-bold text-on-brand hover:bg-brand",
                      )}
                    >
                      {Number(day.slice(8))}
                    </button>
                  );
                })}
              </div>

              <div className="mt-3 flex items-center justify-between gap-2 border-t border-line pt-3">
                {noWeekends ? (
                  <span className="text-caption text-ink-muted">{t("weekendsOff")}</span>
                ) : (
                  <span />
                )}
                <div className="flex gap-2">
                  {!required && value ? (
                    <button
                      type="button"
                      onClick={() => {
                        onChange("");
                        setOpen(false);
                      }}
                      className="inline-flex h-9 items-center gap-1 rounded-md px-3 text-body-sm font-bold text-ink focus-ring hover:bg-surface-alt"
                    >
                      <X aria-hidden="true" className="size-4" />
                      {t("clear")}
                    </button>
                  ) : null}
                  {todayAllowed ? (
                    <button
                      type="button"
                      onClick={() => choose(today)}
                      className="inline-flex h-9 items-center rounded-md px-3 text-body-sm font-bold text-brand focus-ring hover:bg-brand-soft"
                    >
                      {t("today")}
                    </button>
                  ) : null}
                </div>
              </div>
            </div>
          ) : null}
        </div>
      )}
    </Field>
  );
}
