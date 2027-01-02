"use client";

import { CalendarPlus } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { DateField } from "@/components/ui/date-field";
import { Dialog } from "@/components/ui/dialog";
import { TextField } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select-field";
import { DataTable } from "@/components/ui/table";
import { Tone } from "@/components/ui/tone";
import { useToast } from "@/components/ui/toast";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import type { Locale } from "@/i18n/routing";
import { Role } from "@/lib/auth/roles";
import { formatCalendarDate, formatMoney, formatNumber, toLatinDigits } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { useSubmit } from "@/lib/hooks/use-submit";
import { listTerms, startTerm } from "../api";
import { TermErrorCode, TermSeason, type TermItem, type Terms } from "../schema";
import { useViewerRole } from "./shared";

const PIASTERS_PER_POUND = 100;
const NEXT_SEASON: Record<TermSeason, TermSeason> = {
  [TermSeason.Fall]: TermSeason.Spring,
  [TermSeason.Spring]: TermSeason.Summer,
  [TermSeason.Summer]: TermSeason.Fall,
};

/** The terms, and the button that ends this one and starts the next (the renewal season). */
export function TermsCard({ onStarted }: { onStarted?: () => void }) {
  const state = useAsync((signal) => listTerms({ signal }), []);
  return (
    <DeskListState state={state}>
      {(terms: Terms) => (
        <TermsList
          terms={terms}
          onStarted={() => {
            state.refresh();
            onStarted?.();
          }}
        />
      )}
    </DeskListState>
  );
}

function TermsList({ terms, onStarted }: { terms: Terms; onStarted: () => void }) {
  const t = useTranslations("desk.planning.terms");
  const locale = useLocale() as Locale;
  const canAct = useViewerRole() === Role.Transport;
  const [starting, setStarting] = useState(false);
  const current = terms.items.find((item) => item.is_current) ?? null;
  const day = (value: string) => formatCalendarDate(value, locale);
  return (
    <Card>
      <CardHeader
        title={t("title")}
        description={t("lead")}
        actions={
          canAct ? (
            <Button
              variant="secondary"
              iconStart={<CalendarPlus />}
              onClick={() => setStarting(true)}
            >
              {t("start")}
            </Button>
          ) : null
        }
      />
      <CardBody>
        <DataTable
          caption={t("title")}
          rows={terms.items}
          getRowKey={(item) => item.term_id}
          empty={t("empty")}
          columns={[
            {
              key: "name",
              header: t("name"),
              cell: (item) => (
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-bold">{item.label}</span>
                  {item.is_current ? <Badge tone={Tone.Brand}>{t("current")}</Badge> : null}
                </span>
              ),
            },
            {
              key: "dates",
              header: t("dates"),
              cell: (item) => t("range", { from: day(item.starts_on), to: day(item.ends_on) }),
            },
            {
              key: "fee",
              header: t("fee"),
              cell: (item) =>
                item.fee_piasters === null ? "—" : formatMoney(item.fee_piasters, locale),
            },
            {
              key: "riders",
              header: t("riders"),
              align: "end",
              cell: (item) =>
                t("ridersValue", {
                  active: formatNumber(item.active_riders, locale),
                  total: formatNumber(item.riders, locale),
                }),
            },
          ]}
        />
      </CardBody>
      {starting ? (
        <StartTermDialog
          current={current}
          onClose={() => setStarting(false)}
          onStarted={() => {
            setStarting(false);
            onStarted();
          }}
        />
      ) : null}
    </Card>
  );
}

function seasonOf(name: string | undefined): TermSeason | null {
  const word = name?.split(" ")[0]?.toLowerCase();
  return Object.values(TermSeason).find((season) => season === word) ?? null;
}

function StartTermDialog({
  current,
  onClose,
  onStarted,
}: {
  current: TermItem | null;
  onClose: () => void;
  onStarted: () => void;
}) {
  const t = useTranslations("desk.planning.terms");
  const locale = useLocale() as Locale;
  const toast = useToast();
  const last = seasonOf(current?.name);
  const lastYear = Number(current?.name.split(" ")[1]) || new Date().getFullYear();
  const season0 = last ? NEXT_SEASON[last] : TermSeason.Spring;
  const [season, setSeason] = useState<TermSeason>(season0);
  // Fall 2026 is followed by Spring 2027; Spring and Summer of a year by the next season of it.
  const [year, setYear] = useState(String(last === TermSeason.Fall ? lastYear + 1 : lastYear));
  const [startsOn, setStartsOn] = useState("");
  const [endsOn, setEndsOn] = useState("");
  const [fee, setFee] = useState(
    current?.fee_piasters === null || current?.fee_piasters === undefined
      ? ""
      : String(current.fee_piasters / PIASTERS_PER_POUND),
  );
  const [errors, setErrors] = useState<Record<string, string>>({});
  const { submit, isSending, serverError } = useSubmit(Object.values(TermErrorCode));

  async function send() {
    const found: Record<string, string> = {};
    const yearNumber = Number(toLatinDigits(year.trim()));
    const pounds = fee.trim() === "" ? null : Number(toLatinDigits(fee.trim()));
    if (!Number.isInteger(yearNumber) || yearNumber < 2024 || yearNumber > 2100) {
      found.year = t("yearInvalid");
    }
    if (!startsOn) found.startsOn = t("required");
    if (!endsOn) found.endsOn = t("required");
    if (startsOn && endsOn && endsOn <= startsOn) found.endsOn = t("endBeforeStart");
    if (startsOn && current && startsOn <= current.starts_on)
      found.startsOn = t("startBeforeCurrent");
    if (pounds !== null && (!Number.isFinite(pounds) || pounds < 0)) found.fee = t("feeInvalid");
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    const started = await submit(() =>
      startTerm({
        season,
        year: yearNumber,
        starts_on: startsOn,
        ends_on: endsOn,
        ...(pounds === null ? {} : { fee_piasters: Math.round(pounds * PIASTERS_PER_POUND) }),
      }),
    );
    if (started) {
      toast.show({
        title: t("started", {
          name: started.label,
          closed: formatNumber(started.closed_bookings, locale),
        }),
        tone: Tone.Success,
      });
      onStarted();
    }
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={t("startTitle")}
      description={t("startLead")}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {t("cancel")}
          </Button>
          <Button isLoading={isSending} onClick={() => void send()}>
            {t("startConfirm")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <Alert tone={Tone.Warning} title={t("warningTitle")}>
          {t("warning", { name: current?.label ?? "—" })}
        </Alert>
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField
            label={t("season")}
            required
            value={season}
            onChange={(event) => setSeason(event.target.value as TermSeason)}
            options={Object.values(TermSeason).map((value) => ({
              value,
              label: t(`seasons.${value}`),
            }))}
          />
          <TextField
            label={t("year")}
            required
            inputMode="numeric"
            dir="ltr"
            value={year}
            error={errors.year}
            onChange={(event) => setYear(event.target.value)}
          />
          <DateField
            label={t("startsOn")}
            required
            value={startsOn}
            error={errors.startsOn}
            onChange={setStartsOn}
          />
          <DateField
            label={t("endsOn")}
            required
            value={endsOn}
            min={startsOn || undefined}
            error={errors.endsOn}
            onChange={setEndsOn}
          />
          <TextField
            label={t("feeLabel")}
            hint={t("feeHint")}
            inputMode="decimal"
            dir="ltr"
            value={fee}
            error={errors.fee}
            onChange={(event) => setFee(event.target.value)}
          />
        </div>
        {serverError ? <Alert tone={Tone.Danger} title={t(`errors.${serverError}`)} /> : null}
      </div>
    </Dialog>
  );
}
