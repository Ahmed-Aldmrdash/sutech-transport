"use client";

import { Download, FileSpreadsheet, RotateCcw, Upload } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useRef, useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/dialog";
import { FilterChips } from "@/components/ui/filter-chips";
import { StatTile } from "@/components/ui/stat-tile";
import { DataTable } from "@/components/ui/table";
import { Tone } from "@/components/ui/tone";
import { useToast } from "@/components/ui/toast";
import { readFileAsBase64 } from "@/features/payments/receipt-validation";
import type { Locale } from "@/i18n/routing";
import { formatNumber } from "@/lib/format";
import { useSubmit } from "@/lib/hooks/use-submit";
import { downloadTemplate, importSheet, type SheetKind } from "../api";
import {
  ImportAction,
  MAX_SHEET_BYTES,
  SHEET_ACCEPT,
  SheetErrorCode,
  type ImportResult,
  type ImportRow,
} from "../schema";

const SHEET_ERRORS = Object.values(SheetErrorCode);

const ACTION_TONE: Record<ImportAction, Tone> = {
  [ImportAction.Create]: Tone.Success,
  [ImportAction.Update]: Tone.Info,
  [ImportAction.Unchanged]: Tone.Neutral,
  [ImportAction.Error]: Tone.Danger,
};

type RowFilter = "all" | "error" | "ok";

interface Picked {
  file: File;
  base64: string;
}

/**
 * Upload an Excel sheet in two steps: the server checks every row first and the screen shows
 * what will happen to each; only then does the person import the good rows. The same panel
 * serves Registration's students sheet and Abu El Hol's drivers sheet.
 */
export function SheetImport({ kind, onImported }: { kind: SheetKind; onImported?: () => void }) {
  const t = useTranslations("imports");
  const locale = useLocale() as Locale;
  const toast = useToast();
  const inputRef = useRef<HTMLInputElement>(null);
  const [picked, setPicked] = useState<Picked | null>(null);
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const [done, setDone] = useState<ImportResult | null>(null);
  const [fileError, setFileError] = useState<"size" | "type" | null>(null);
  const [filter, setFilter] = useState<RowFilter>("all");
  const [confirming, setConfirming] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const check = useSubmit(SHEET_ERRORS);
  const write = useSubmit(SHEET_ERRORS);
  const n = (value: number) => formatNumber(value, locale);

  function reset() {
    setPicked(null);
    setPreview(null);
    setFileError(null);
    setFilter("all");
    check.clearServerError();
    write.clearServerError();
    if (inputRef.current) inputRef.current.value = "";
  }

  async function choose(file: File | undefined) {
    reset();
    setDone(null);
    if (!file) return;
    const lower = file.name.toLowerCase();
    if (!lower.endsWith(".xlsx") && !lower.endsWith(".csv")) {
      setFileError("type");
      return;
    }
    if (file.size > MAX_SHEET_BYTES) {
      setFileError("size");
      return;
    }
    const base64 = await readFileAsBase64(file);
    setPicked({ file, base64 });
    const result = await check.submit(() =>
      importSheet(kind, {
        file_name: file.name,
        content_type: file.type,
        data_base64: base64,
        dry_run: true,
      }),
    );
    if (result) setPreview(result);
  }

  async function runImport() {
    if (!picked) return;
    const result = await write.submit(() =>
      importSheet(kind, {
        file_name: picked.file.name,
        content_type: picked.file.type,
        data_base64: picked.base64,
        dry_run: false,
      }),
    );
    setConfirming(false);
    if (!result) return;
    reset();
    setDone(result);
    toast.show({ title: t("done.toast"), tone: Tone.Success });
    onImported?.();
  }

  async function template() {
    setDownloading(true);
    try {
      await downloadTemplate(kind);
    } catch {
      toast.show({ title: t("templateFailed"), tone: Tone.Danger });
    } finally {
      setDownloading(false);
    }
  }

  const toWrite = preview ? preview.summary.create + preview.summary.update : 0;
  const serverError = check.serverError ?? write.serverError;

  return (
    <Card>
      <CardHeader
        title={t(`${kind}.title`)}
        description={t(`${kind}.lead`)}
        actions={
          <Button
            variant="secondary"
            iconStart={<Download />}
            isLoading={downloading}
            onClick={() => void template()}
          >
            {t("template")}
          </Button>
        }
      />
      <CardBody className="flex flex-col gap-5">
        <ol className="grid gap-2 text-body text-ink-muted sm:grid-cols-3">
          {(["one", "two", "three"] as const).map((step, index) => (
            <li key={step} className="flex gap-2 rounded-card bg-surface-alt p-3">
              <span className="font-bold text-brand">{n(index + 1)}.</span>
              <span>{t(`${kind}.steps.${step}`)}</span>
            </li>
          ))}
        </ol>

        <div className="flex flex-wrap items-center gap-3">
          <input
            ref={inputRef}
            id={`sheet-${kind}`}
            type="file"
            accept={SHEET_ACCEPT}
            className="sr-only"
            onChange={(event) => void choose(event.target.files?.[0])}
          />
          <Button
            iconStart={<Upload />}
            isLoading={check.isSending}
            onClick={() => inputRef.current?.click()}
          >
            {picked ? t("another") : t("choose")}
          </Button>
          {picked ? (
            <span className="inline-flex items-center gap-2 text-body text-ink">
              <FileSpreadsheet aria-hidden="true" className="size-5 text-teal" />
              <bdi className="font-bold">{picked.file.name}</bdi>
            </span>
          ) : (
            <span className="text-caption text-ink-muted">{t("accepts")}</span>
          )}
        </div>

        {fileError ? <Alert tone={Tone.Danger} title={t(`fileErrors.${fileError}`)} /> : null}
        {serverError ? <Alert tone={Tone.Danger} title={t(`serverErrors.${serverError}`)} /> : null}

        {done ? <DoneNote result={done} kind={kind} /> : null}

        {preview ? (
          <div className="flex flex-col gap-4">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
              <StatTile label={t("summary.total")} value={n(preview.summary.total)} />
              <StatTile label={t("summary.create")} value={n(preview.summary.create)} />
              <StatTile label={t("summary.update")} value={n(preview.summary.update)} />
              <StatTile label={t("summary.unchanged")} value={n(preview.summary.unchanged)} />
              <StatTile label={t("summary.error")} value={n(preview.summary.error)} />
            </div>
            {preview.summary.error > 0 ? (
              <Alert tone={Tone.Warning} title={t("errorsNote", { count: preview.summary.error })}>
                {t("errorsHint")}
              </Alert>
            ) : (
              <Alert tone={Tone.Success} title={t("allGood")} />
            )}
            <FilterChips
              label={t("filter.label")}
              value={filter}
              onChange={setFilter}
              options={[
                { value: "all", label: t("filter.all") },
                { value: "error", label: t("filter.error") },
                { value: "ok", label: t("filter.ok") },
              ]}
            />
            <PreviewTable
              kind={kind}
              rows={preview.rows.filter((row) =>
                filter === "all"
                  ? true
                  : filter === "error"
                    ? row.action === ImportAction.Error
                    : row.action !== ImportAction.Error,
              )}
            />
            <div className="flex flex-wrap gap-3">
              <Button
                iconStart={<Upload />}
                disabled={toWrite === 0}
                onClick={() => setConfirming(true)}
              >
                {t("import", { count: toWrite })}
              </Button>
              <Button variant="ghost" iconStart={<RotateCcw />} onClick={reset}>
                {t("cancel")}
              </Button>
            </div>
          </div>
        ) : null}
      </CardBody>
      <ConfirmDialog
        open={confirming}
        onClose={() => setConfirming(false)}
        onConfirm={() => void runImport()}
        isConfirming={write.isSending}
        title={t("confirm.title")}
        description={t(`${kind}.confirm`, {
          create: preview?.summary.create ?? 0,
          update: preview?.summary.update ?? 0,
          error: preview?.summary.error ?? 0,
        })}
        confirmLabel={t("confirm.yes")}
      />
    </Card>
  );
}

function PreviewTable({ kind, rows }: { kind: SheetKind; rows: readonly ImportRow[] }) {
  const t = useTranslations("imports");
  const locale = useLocale() as Locale;
  const rowText = useRowText(kind);
  return (
    <DataTable
      caption={t("preview")}
      rows={rows}
      getRowKey={(row) => String(row.row)}
      empty={t("noRows")}
      columns={[
        { key: "row", header: t("columns.row"), cell: (row) => formatNumber(row.row, locale) },
        {
          key: "key",
          header: t(`${kind}.key`),
          cell: (row) => <bdi className="font-mono">{row.key || "—"}</bdi>,
        },
        { key: "name", header: t("columns.name"), cell: (row) => <bdi>{row.name || "—"}</bdi> },
        {
          key: "action",
          header: t("columns.action"),
          cell: (row) => <Badge tone={ACTION_TONE[row.action]}>{t(`actions.${row.action}`)}</Badge>,
        },
        {
          key: "details",
          header: t("columns.details"),
          cell: (row) => rowText(row),
        },
      ]}
    />
  );
}

/** A code from the server, looked up in the messages (unknown ones show as they are). */
type Key = Parameters<ReturnType<typeof useTranslations<"imports">>>[0];

/** The row's problems, or what changes on it, in words. */
function useRowText(kind: SheetKind) {
  const t = useTranslations("imports");
  const locale = useLocale() as Locale;
  return function rowText(row: ImportRow) {
    if (row.errors.length > 0) {
      return (
        <ul className="flex flex-col gap-1 text-danger-text">
          {row.errors.map((code) => (
            <li key={code}>
              {t.has(`rowErrors.${code}` as Key) ? t(`rowErrors.${code}` as Key) : code}
            </li>
          ))}
        </ul>
      );
    }
    if (row.action === ImportAction.Create) {
      const extra = row.changes.includes("guardian_created")
        ? ` · ${t("changes.guardian_created")}`
        : "";
      return `${t(`${kind}.newRecord`)}${extra}`;
    }
    if (row.changes.length === 0) return t("nothingChanges");
    return row.changes
      .map((field) => (t.has(`changes.${field}` as Key) ? t(`changes.${field}` as Key) : field))
      .join(locale === "ar" ? "، " : ", ");
  };
}

function DoneNote({ result, kind }: { result: ImportResult; kind: SheetKind }) {
  const t = useTranslations("imports");
  const { create, update, error } = result.summary;
  return (
    <Alert tone={Tone.Success} title={t("done.title")}>
      {t(`${kind}.doneText`, { create, update, error, guardians: result.guardians_created })}
    </Alert>
  );
}
