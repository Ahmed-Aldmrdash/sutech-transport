"use client";

import { Save } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { DateField } from "@/components/ui/date-field";
import { TextField } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import type { Locale } from "@/i18n/routing";
import { Role } from "@/lib/auth/roles";
import { formatCalendarDate, formatMoney, toLatinDigits } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { useSubmit } from "@/lib/hooks/use-submit";
import { getTermSettings, updateTermSettings } from "../api";
import { PlanningErrorCode, type TermSettings } from "../schema";
import { useViewerRole } from "./shared";

const PIASTERS_PER_POUND = 100;

/** The term's fee (one price for every line) and the day students first see their bus. */
export function TermSettingsCard() {
  const state = useAsync((signal) => getTermSettings({ signal }), []);
  return (
    <DeskListState state={state}>
      {(settings: TermSettings) => <SettingsForm settings={settings} onSaved={state.refresh} />}
    </DeskListState>
  );
}

function SettingsForm({ settings, onSaved }: { settings: TermSettings; onSaved: () => void }) {
  const t = useTranslations("desk.planning.term");
  const locale = useLocale() as Locale;
  const toast = useToast();
  const canAct = useViewerRole() === Role.Transport;
  const [fee, setFee] = useState(String(settings.fee_piasters / PIASTERS_PER_POUND));
  const [reveal, setReveal] = useState(settings.bus_details_from ?? "");
  const [feeError, setFeeError] = useState<string>();
  const { submit, isSending, serverError } = useSubmit(Object.values(PlanningErrorCode));

  async function save() {
    const pounds = Number(toLatinDigits(fee.trim()));
    if (!Number.isFinite(pounds) || pounds < 0) {
      setFeeError(t("feeInvalid"));
      return;
    }
    setFeeError(undefined);
    const done = await submit(() =>
      updateTermSettings({
        fee_piasters: Math.round(pounds * PIASTERS_PER_POUND),
        bus_details_from: reveal || null,
      }),
    );
    if (done) {
      toast.show({ title: t("saved"), tone: Tone.Success });
      onSaved();
    }
  }

  return (
    <Card>
      <CardHeader
        title={t("title", { term: settings.name })}
        description={t("lead")}
        headingLevel={2}
      />
      <CardBody className="flex flex-col gap-4">
        {canAct ? (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <TextField
              label={t("fee")}
              hint={t("feeHint")}
              inputMode="decimal"
              value={fee}
              error={feeError}
              onChange={(event) => setFee(event.target.value)}
            />
            <DateField
              label={t("reveal")}
              hint={t("revealHint")}
              value={reveal}
              onChange={setReveal}
            />
          </div>
        ) : (
          <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div>
              <dt className="text-label text-ink-muted">{t("fee")}</dt>
              <dd>{formatMoney(settings.fee_piasters, locale)}</dd>
            </div>
            <div>
              <dt className="text-label text-ink-muted">{t("reveal")}</dt>
              <dd>
                {settings.bus_details_from
                  ? formatCalendarDate(settings.bus_details_from, locale)
                  : t("revealNow")}
              </dd>
            </div>
          </dl>
        )}
        <p className="text-body-sm text-ink-muted">
          {settings.bus_details_visible ? t("visibleNow") : t("hiddenNow")}
        </p>
        {serverError ? <Alert tone={Tone.Danger} title={t("error")} /> : null}
        {canAct ? (
          <div>
            <Button iconStart={<Save />} onClick={() => void save()} isLoading={isSending}>
              {t("save")}
            </Button>
          </div>
        ) : null}
      </CardBody>
    </Card>
  );
}
