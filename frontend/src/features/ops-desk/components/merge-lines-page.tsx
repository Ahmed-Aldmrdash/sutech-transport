"use client";

import { Combine, Eye } from "lucide-react";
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
import { SkeletonLines } from "@/components/ui/skeleton";
import { StatTile } from "@/components/ui/stat-tile";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import { useRouter } from "@/i18n/navigation";
import type { Locale } from "@/i18n/routing";
import { formatClockTime, formatNumber } from "@/lib/format";
import { AsyncStatus, useAsync } from "@/lib/hooks/use-async";
import { useSubmit } from "@/lib/hooks/use-submit";
import { getOpsLine, listOpsLines, mergeLines, previewMerge } from "../api";
import {
  LineAdminErrorCode,
  MergeMode,
  type MergeLinesBody,
  type MergePreview,
  type OpsLines,
} from "../schema";

const ERRORS = Object.values(LineAdminErrorCode);

/**
 * Merges one line into another: all of it (the first line is then deleted) or only some of its
 * stops with their students. A preview shows who moves and whether the bus has the seats
 * before anything changes.
 */
export function MergeLinesPage() {
  const t = useTranslations("desk.ops.lines");
  const lines = useAsync((signal) => listOpsLines({ signal }), []);
  return (
    <div className="flex flex-col gap-6">
      <BackLink href="/admin/lines">{t("back")}</BackLink>
      <PageHeader title={t("merge.title")} description={t("merge.lead")} />
      <DeskListState state={lines}>{(list: OpsLines) => <MergeForm lines={list} />}</DeskListState>
    </div>
  );
}

function MergeForm({ lines }: { lines: OpsLines }) {
  const t = useTranslations("desk.ops.lines.merge");
  const tAll = useTranslations();
  const locale = useLocale() as Locale;
  const router = useRouter();
  const toast = useToast();
  const searchParams = useSearchParams();
  const [fromId, setFromId] = useState(searchParams.get("from") ?? "");
  const [intoId, setIntoId] = useState("");
  const [mode, setMode] = useState<MergeMode>(MergeMode.Full);
  const [chosen, setChosen] = useState<number[]>([]);
  const [preview, setPreview] = useState<MergePreview | null>(null);
  const [confirming, setConfirming] = useState(false);
  const previewing = useSubmit(ERRORS);
  const merging = useSubmit(ERRORS);

  const fromLine = useAsync(
    (signal) => (fromId ? getOpsLine(fromId, { signal }) : Promise.resolve(null)),
    [fromId],
  );

  const options = lines.items.map((item) => ({
    value: item.line.line_id,
    label: tAll("desk.ops.lines.lineValue", { code: item.line.code, name: item.line.name }),
  }));
  const body: MergeLinesBody = {
    from_line_id: fromId,
    into_line_id: intoId,
    mode,
    ...(mode === MergeMode.Partial ? { stop_orders: chosen } : {}),
  };
  const ready = fromId !== "" && intoId !== "" && (mode === MergeMode.Full || chosen.length > 0);
  const serverError = merging.serverError ?? previewing.serverError;

  /** Any change makes the shown preview stale. */
  function changed() {
    setPreview(null);
    previewing.clearServerError();
    merging.clearServerError();
  }

  async function showPreview() {
    const result = await previewing.submit(() => previewMerge(body));
    if (result) setPreview(result);
  }

  async function merge() {
    const result = await merging.submit((idempotencyKey) => mergeLines(body, { idempotencyKey }));
    setConfirming(false);
    if (!result) return;
    toast.show({
      title: t("done", {
        count: formatNumber(result.moved_students, locale),
        code: result.into_line.code,
      }),
      tone: Tone.Success,
    });
    router.replace(`/admin/lines/${encodeURIComponent(result.into_line.line_id)}`);
  }

  const number = (value: number) => formatNumber(value, locale);

  return (
    <div className="flex flex-col gap-5">
      <Card elevation="raised">
        <CardHeader title={t("stepLines")} />
        <CardBody className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <SelectField
            label={t("from")}
            hint={t("fromHint")}
            required
            placeholder={t("pickLine")}
            value={fromId}
            options={options}
            onChange={(event) => {
              setFromId(event.target.value);
              setChosen([]);
              changed();
            }}
          />
          <SelectField
            label={t("into")}
            hint={t("intoHint")}
            required
            placeholder={t("pickLine")}
            value={intoId}
            options={options.map((option) => ({ ...option, disabled: option.value === fromId }))}
            onChange={(event) => {
              setIntoId(event.target.value);
              changed();
            }}
          />
        </CardBody>
      </Card>

      <Card elevation="raised">
        <CardHeader title={t("stepMode")} />
        <CardBody className="flex flex-col gap-2">
          <fieldset className="flex flex-col gap-1">
            <legend className="sr-only">{t("stepMode")}</legend>
            <Radio
              name="merge-mode"
              label={t("full")}
              description={t("fullHint")}
              checked={mode === MergeMode.Full}
              onChange={() => {
                setMode(MergeMode.Full);
                changed();
              }}
            />
            <Radio
              name="merge-mode"
              label={t("partial")}
              description={t("partialHint")}
              checked={mode === MergeMode.Partial}
              onChange={() => {
                setMode(MergeMode.Partial);
                changed();
              }}
            />
          </fieldset>
          {mode === MergeMode.Partial ? (
            <fieldset className="mt-2 flex flex-col gap-1 border-t border-line pt-4">
              <legend className="mb-2 text-body-sm font-bold text-ink-strong">
                {t("pickStops")}
              </legend>
              {!fromId ? (
                <p className="text-body-sm text-ink-muted">{t("pickFromFirst")}</p>
              ) : fromLine.status === AsyncStatus.Success && fromLine.data ? (
                fromLine.data.stops_list.map((stop) => (
                  <Checkbox
                    key={stop.order}
                    label={`${number(stop.order)}. ${stop.name}`}
                    description={t("stopFacts", {
                      time: stop.pickup_time ? formatClockTime(stop.pickup_time, locale) : "—",
                      count: number(stop.subscribers),
                    })}
                    checked={chosen.includes(stop.order)}
                    onChange={(event) => {
                      const on = event.target.checked;
                      setChosen((current) =>
                        on
                          ? [...current, stop.order]
                          : current.filter((order) => order !== stop.order),
                      );
                      changed();
                    }}
                  />
                ))
              ) : (
                <SkeletonLines lines={3} />
              )}
            </fieldset>
          ) : null}
        </CardBody>
      </Card>

      {serverError ? (
        <Alert tone={Tone.Danger} title={tAll(`desk.ops.lines.errors.${serverError}`)} />
      ) : null}

      {preview ? (
        <PreviewCard preview={preview} />
      ) : (
        <div>
          <Button
            variant="secondary"
            iconStart={<Eye />}
            disabled={!ready}
            isLoading={previewing.isSending}
            onClick={() => void showPreview()}
          >
            {t("preview")}
          </Button>
        </div>
      )}

      {preview ? (
        <div>
          <Button
            iconStart={<Combine />}
            disabled={!preview.fits}
            onClick={() => setConfirming(true)}
          >
            {t("mergeButton")}
          </Button>
        </div>
      ) : null}

      {preview ? (
        <ConfirmDialog
          open={confirming}
          onClose={() => setConfirming(false)}
          onConfirm={() => void merge()}
          isConfirming={merging.isSending}
          destructive={preview.deletes_from_line}
          title={t("confirmTitle", {
            from: preview.from_line.code,
            into: preview.into_line.code,
          })}
          description={
            preview.deletes_from_line
              ? t("confirmBodyFull", {
                  count: number(preview.moving_students),
                  from: preview.from_line.code,
                })
              : t("confirmBody", { count: number(preview.moving_students) })
          }
          confirmLabel={t("mergeButton")}
        />
      ) : null}
    </div>
  );
}

function PreviewCard({ preview }: { preview: MergePreview }) {
  const t = useTranslations("desk.ops.lines.merge");
  const locale = useLocale() as Locale;
  const number = (value: number) => formatNumber(value, locale);
  return (
    <Card elevation="raised">
      <CardHeader
        title={t("previewTitle", { from: preview.from_line.code, into: preview.into_line.code })}
      />
      <CardBody className="flex flex-col gap-4">
        <div className="grid grid-cols-2 gap-3 desktop:grid-cols-4">
          <StatTile label={t("moving")} value={number(preview.moving_students)} />
          <StatTile label={t("seats")} value={number(preview.into_seats)} />
          <StatTile label={t("before")} value={number(preview.into_subscribers_before)} />
          <StatTile label={t("after")} value={number(preview.into_subscribers_after)} />
        </div>
        {preview.fits ? (
          <Alert
            tone={Tone.Success}
            title={t("fits", {
              free: number(preview.into_seats - preview.into_subscribers_after),
            })}
          />
        ) : (
          <Alert
            tone={Tone.Danger}
            title={t("noFit", {
              over: number(preview.into_subscribers_after - preview.into_seats),
            })}
          >
            {t("noFitBody")}
          </Alert>
        )}
        {preview.deletes_from_line ? (
          <Alert tone={Tone.Warning} title={t("deletes", { code: preview.from_line.code })} />
        ) : null}
        <div>
          <h3 className="mb-2 text-body-sm font-bold text-ink-strong">{t("stopsMoving")}</h3>
          <ul className="flex flex-col divide-y divide-line">
            {preview.stops_moving.map((stop) => (
              <li key={stop.order} className="flex justify-between gap-3 py-2 text-body-sm">
                <span className="text-ink-strong">
                  {t("newOrder", { order: number(stop.order) })} · {stop.name}
                </span>
                <span className="text-ink-muted tabular-nums">
                  {formatClockTime(stop.pickup_time, locale)}
                </span>
              </li>
            ))}
          </ul>
        </div>
      </CardBody>
    </Card>
  );
}
