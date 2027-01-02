"use client";

import { ArrowRight, Eye, Merge } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { BackLink } from "@/components/ui/back-link";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Checkbox, Radio } from "@/components/ui/choice";
import { ConfirmDialog } from "@/components/ui/dialog";
import { PageHeader } from "@/components/ui/page-header";
import { SelectField } from "@/components/ui/select-field";
import { StatTile } from "@/components/ui/stat-tile";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import { useCanManageLines } from "@/features/emergencies/components/use-office-role";
import { useRouter } from "@/i18n/navigation";
import type { Locale } from "@/i18n/routing";
import { formatClockTime, formatNumber } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { useSubmit } from "@/lib/hooks/use-submit";
import { getOpsLine, listOpsLines, mergeLines, previewMergeLines } from "../api";
import {
  MergeMode,
  OpsErrorCode,
  type MergeLinesBody,
  type MergePreview,
  type OpsLineDetail,
  type OpsLines,
} from "../schema";

const ERRORS = Object.values(OpsErrorCode);

/** Merge two lines: pick them, all of the first or some stops, check the preview, merge. */
export function MergeLinesPage() {
  const t = useTranslations("desk.ops.merge");
  const tAll = useTranslations();
  const canManage = useCanManageLines();
  const state = useAsync((signal) => listOpsLines({ signal }), []);
  return (
    <div className="flex flex-col gap-6">
      <BackLink href="/admin/lines">{tAll("desk.ops.lines.back")}</BackLink>
      <PageHeader title={t("title")} description={t("lead")} />
      {canManage ? (
        <DeskListState state={state}>
          {(lines: OpsLines) => <MergeSteps lines={lines} />}
        </DeskListState>
      ) : (
        <Alert title={tAll("desk.ops.lineAdmin.viewOnly")} />
      )}
    </div>
  );
}

function MergeSteps({ lines }: { lines: OpsLines }) {
  const t = useTranslations("desk.ops.merge");
  const tAll = useTranslations();
  const tErrors = useTranslations("desk.ops.lineAdmin.errors");
  const locale = useLocale() as Locale;
  const router = useRouter();
  const toast = useToast();
  const asked = useSearchParams().get("from");
  const [fromId, setFromId] = useState(() =>
    lines.items.some((item) => item.line.line_id === asked) ? (asked ?? "") : "",
  );
  const [intoId, setIntoId] = useState("");
  const [mode, setMode] = useState<MergeMode>(MergeMode.Full);
  const [chosen, setChosen] = useState<number[]>([]);
  /** The preview on screen, with exactly what it was asked for. */
  const [preview, setPreview] = useState<{ body: MergeLinesBody; result: MergePreview } | null>(
    null,
  );
  const [confirming, setConfirming] = useState(false);
  const previewing = useSubmit(ERRORS);
  const merging = useSubmit(ERRORS);

  const options = lines.items.map((item) => ({
    value: item.line.line_id,
    label: `${tAll("desk.ops.lines.lineValue", { code: item.line.code, name: item.line.name })} · ${t(
      "ridersOfSeats",
      {
        riders: formatNumber(item.subscribers, locale),
        seats: formatNumber(item.seats ?? item.bus?.seats ?? 0, locale),
      },
    )}`,
  }));
  const codeOf = (id: string) => lines.items.find((item) => item.line.line_id === id)?.line.code;
  const ready =
    fromId !== "" &&
    intoId !== "" &&
    fromId !== intoId &&
    (mode === MergeMode.Full || chosen.length > 0);

  /** A changed choice makes the preview stale. */
  function reset() {
    setPreview(null);
    previewing.clearServerError();
    merging.clearServerError();
  }

  async function check() {
    const body: MergeLinesBody = {
      from_line_id: fromId,
      into_line_id: intoId,
      mode,
      stop_orders: mode === MergeMode.Partial ? chosen : undefined,
    };
    const result = await previewing.submit(() => previewMergeLines(body));
    if (result) setPreview({ body, result });
  }

  async function merge() {
    if (!preview) return;
    const done = await merging.submit((idempotencyKey) =>
      mergeLines(preview.body, { idempotencyKey }),
    );
    setConfirming(false);
    if (!done) return;
    toast.show({
      title: t("done", { count: formatNumber(done.moved_students, locale) }),
      tone: Tone.Success,
    });
    router.replace(`/admin/lines/${encodeURIComponent(done.into_line.line.line_id)}`);
  }

  const error = merging.serverError ?? previewing.serverError;
  return (
    <>
      <Card elevation="raised">
        <CardHeader title={t("stepLines")} headingLevel={2} />
        <CardBody className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <SelectField
            label={t("from")}
            hint={t("fromHint")}
            required
            placeholder={t("choose")}
            value={fromId}
            options={options.filter((option) => option.value !== intoId)}
            onChange={(event) => {
              setFromId(event.target.value);
              setChosen([]);
              reset();
            }}
          />
          <SelectField
            label={t("into")}
            hint={t("intoHint")}
            required
            placeholder={t("choose")}
            value={intoId}
            options={options.filter((option) => option.value !== fromId)}
            onChange={(event) => {
              setIntoId(event.target.value);
              reset();
            }}
          />
        </CardBody>
      </Card>
      <Card>
        <CardHeader title={t("stepStops")} headingLevel={2} />
        <CardBody className="flex flex-col gap-4">
          <fieldset className="flex flex-col gap-1">
            <legend className="sr-only">{t("stepStops")}</legend>
            {[MergeMode.Full, MergeMode.Partial].map((value) => (
              <Radio
                key={value}
                name="merge-mode"
                label={t(`modes.${value}`)}
                description={t(`modeHints.${value}`)}
                checked={mode === value}
                onChange={() => {
                  setMode(value);
                  reset();
                }}
              />
            ))}
          </fieldset>
          {mode === MergeMode.Partial ? (
            fromId ? (
              <StopChoices
                key={fromId}
                lineId={fromId}
                chosen={chosen}
                onChange={(next) => {
                  setChosen(next);
                  reset();
                }}
              />
            ) : (
              <p className="text-body-sm text-ink-muted">{t("pickFromFirst")}</p>
            )
          ) : null}
          <div>
            <Button
              type="button"
              iconStart={<Eye />}
              disabled={!ready}
              isLoading={previewing.isSending}
              onClick={() => void check()}
            >
              {t("preview")}
            </Button>
          </div>
        </CardBody>
      </Card>
      {error ? <Alert tone={Tone.Danger} title={tErrors(error)} /> : null}
      {preview ? (
        <>
          <PreviewCard preview={preview.result} onMerge={() => setConfirming(true)} />
          <ConfirmDialog
            open={confirming}
            onClose={() => setConfirming(false)}
            onConfirm={() => void merge()}
            title={t("confirmTitle", { from: codeOf(fromId) ?? "", into: codeOf(intoId) ?? "" })}
            description={t("confirmText", {
              count: formatNumber(preview.result.moving_students, locale),
            })}
            confirmLabel={t("merge")}
            destructive
            isConfirming={merging.isSending}
          />
        </>
      ) : null}
    </>
  );
}

function StopChoices({
  lineId,
  chosen,
  onChange,
}: {
  lineId: string;
  chosen: number[];
  onChange: (next: number[]) => void;
}) {
  const t = useTranslations("desk.ops.merge");
  const locale = useLocale() as Locale;
  const state = useAsync((signal) => getOpsLine(lineId, { signal }), [lineId]);
  return (
    <DeskListState state={state}>
      {(line: OpsLineDetail) => (
        <fieldset className="flex flex-col gap-1">
          <legend className="mb-1 text-label text-ink-strong">{t("stopsToMove")}</legend>
          {line.stops_list.map((stop) => (
            <Checkbox
              key={stop.order}
              label={
                stop.pickup_time
                  ? t("stopChoice", {
                      name: stop.name,
                      time: formatClockTime(stop.pickup_time, locale),
                    })
                  : stop.name
              }
              description={t("stopRiders", { count: formatNumber(stop.subscribers, locale) })}
              checked={chosen.includes(stop.order)}
              onChange={(event) =>
                onChange(
                  event.target.checked
                    ? [...chosen, stop.order]
                    : chosen.filter((order) => order !== stop.order),
                )
              }
            />
          ))}
        </fieldset>
      )}
    </DeskListState>
  );
}

function PreviewCard({ preview, onMerge }: { preview: MergePreview; onMerge: () => void }) {
  const t = useTranslations("desk.ops.merge");
  const locale = useLocale() as Locale;
  const number = (value: number) => formatNumber(value, locale);
  return (
    <Card elevation="raised">
      <CardHeader title={t("stepPreview")} headingLevel={2} />
      <CardBody className="flex flex-col gap-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <StatTile
            label={t("moving")}
            value={number(preview.moving_students)}
            icon={<ArrowRight className="rtl:rotate-180" />}
          />
          <StatTile label={t("intoSeats")} value={number(preview.into_seats)} />
          <StatTile label={t("intoAfter")} value={number(preview.into_subscribers_after)} />
        </div>
        <ul className="flex flex-col gap-1 text-body-sm text-ink">
          {preview.stops_moving.map((stop) => (
            <li key={stop.order}>
              {t("movingStop", {
                name: stop.name,
                time: stop.pickup_time ? formatClockTime(stop.pickup_time, locale) : "—",
                count: number(stop.students),
              })}
            </li>
          ))}
        </ul>
        <p className="text-caption text-ink-muted">{t("countsNote")}</p>
        {preview.fits ? null : <Alert tone={Tone.Danger} title={t("noRoom")} />}
        <div>
          <Button
            type="button"
            variant="danger"
            iconStart={<Merge />}
            disabled={!preview.fits}
            onClick={onMerge}
          >
            {t("merge")}
          </Button>
        </div>
      </CardBody>
    </Card>
  );
}
