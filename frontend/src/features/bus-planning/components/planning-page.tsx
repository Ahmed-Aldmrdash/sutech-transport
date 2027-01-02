"use client";

import { Armchair, Bus, Pencil, Send, UsersRound } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { TextField } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import { StatTile } from "@/components/ui/stat-tile";
import { DataTable } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import { SEATS_BY_BUS_TYPE } from "@/features/lines/schema";
import { Link, useRouter } from "@/i18n/navigation";
import type { Locale } from "@/i18n/routing";
import { Role } from "@/lib/auth/roles";
import { formatNumber, toLatinDigits } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { useSubmit } from "@/lib/hooks/use-submit";
import { createFleetRequest, getPlanning, setBusPlan } from "../api";
import { PLAN_TYPES, mixSeats } from "../mix";
import { PlanningErrorCode, type BusCount, type Planning, type PlanningLine } from "../schema";
import { TermSettingsCard } from "./term-settings-card";
import { TermsCard } from "./terms-card";
import { useMixText, useViewerRole } from "./shared";

const ERRORS = Object.values(PlanningErrorCode);

/**
 * How many buses of which type: each line's bookings, the mix with the fewest empty seats, the
 * office's own mix and what it leaves empty, and the totals to ask Abu El Hol for.
 */
export function PlanningPage() {
  const t = useTranslations("desk.planning");
  const state = useAsync((signal) => getPlanning({ signal }), []);
  const [termRound, setTermRound] = useState(0);
  return (
    <div className="flex flex-col gap-6">
      <PageHeader title={t("title")} description={t("lead")} />
      <TermSettingsCard key={termRound} />
      <TermsCard
        onStarted={() => {
          setTermRound((round) => round + 1);
          state.refresh();
        }}
      />
      <DeskListState state={state}>
        {(planning: Planning) => <PlanningBody planning={planning} onChanged={state.refresh} />}
      </DeskListState>
    </div>
  );
}

function PlanningBody({ planning, onChanged }: { planning: Planning; onChanged: () => void }) {
  const t = useTranslations("desk.planning");
  const locale = useLocale() as Locale;
  const number = (value: number) => formatNumber(value, locale);
  const mix = useMixText();
  const canAct = useViewerRole() === Role.Transport;
  const [editing, setEditing] = useState<PlanningLine | null>(null);
  const [asking, setAsking] = useState(false);
  const { totals } = planning;
  return (
    <>
      <div className="grid grid-cols-2 gap-3 desktop:grid-cols-4">
        <StatTile label={t("booked")} value={number(totals.booked)} icon={<UsersRound />} />
        <StatTile label={t("lineSeats")} value={number(totals.seats)} icon={<Armchair />} />
        <StatTile label={t("busSeats")} value={number(totals.bus_seats)} icon={<Armchair />} />
        <StatTile label={t("busesNeeded")} value={mix(totals.by_type)} icon={<Bus />} />
      </div>
      {canAct && totals.by_type.length > 0 ? (
        <div>
          <Button iconStart={<Send />} onClick={() => setAsking(true)}>
            {t("askAbuElHol")}
          </Button>
        </div>
      ) : null}
      <DataTable
        caption={t("tableCaption")}
        rows={planning.lines}
        getRowKey={(row) => row.line.line_id}
        columns={[
          {
            key: "line",
            header: t("lineHeader"),
            cell: (row) => (
              <Link
                href={`/admin/lines/${encodeURIComponent(row.line.line_id)}`}
                className="font-bold text-brand underline-offset-4 focus-ring hover:underline"
              >
                {t("lineValue", { code: row.line.code, name: row.line.name })}
              </Link>
            ),
          },
          {
            key: "booked",
            header: t("bookedOfSeats"),
            align: "end",
            cell: (row) =>
              t("bookedValue", { booked: number(row.booked), seats: number(row.seats) }),
          },
          { key: "suggested", header: t("suggested"), cell: (row) => mix(row.suggested) },
          {
            key: "plan",
            header: t("plan"),
            cell: (row) => (
              <span className="flex flex-wrap items-center gap-2">
                <span>{row.plan ? mix(row.plan) : t("planIsSuggestion")}</span>
                {canAct ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    iconStart={<Pencil />}
                    onClick={() => setEditing(row)}
                  >
                    {t("editPlan")}
                  </Button>
                ) : null}
              </span>
            ),
          },
          {
            key: "leftover",
            header: t("leftover"),
            align: "end",
            cell: (row) =>
              row.leftover_seats < 0
                ? t("short", { count: number(-row.leftover_seats) })
                : number(row.leftover_seats),
          },
          {
            key: "now",
            header: t("busesNow"),
            align: "end",
            cell: (row) => number(row.buses_now),
          },
        ]}
      />
      {editing ? (
        <PlanDialog
          line={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            onChanged();
          }}
        />
      ) : null}
      {asking ? <AskDialog totals={totals.by_type} onClose={() => setAsking(false)} /> : null}
    </>
  );
}

function useCounts(start: readonly BusCount[]) {
  const [counts, setCounts] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      PLAN_TYPES.map((type) => [type, String(start.find((i) => i.bus_type === type)?.count ?? 0)]),
    ),
  );
  const items: BusCount[] = PLAN_TYPES.map((type) => ({
    bus_type: type,
    count: Math.max(0, Math.floor(Number(toLatinDigits(counts[type] ?? "0")) || 0)),
  })).filter((item) => item.count > 0);
  return { counts, setCounts, items };
}

function CountFields({
  counts,
  setCounts,
}: {
  counts: Record<string, string>;
  setCounts: (change: (current: Record<string, string>) => Record<string, string>) => void;
}) {
  const t = useTranslations("desk.planning");
  const tAll = useTranslations();
  const locale = useLocale() as Locale;
  return (
    <div className="grid grid-cols-2 gap-3">
      {PLAN_TYPES.map((type) => (
        <TextField
          key={type}
          label={t("typeSeats", {
            type: tAll(`student.busType.${type}`),
            seats: formatNumber(SEATS_BY_BUS_TYPE[type], locale),
          })}
          inputMode="numeric"
          value={counts[type] ?? ""}
          onChange={(event) => {
            const value = event.target.value;
            setCounts((current) => ({ ...current, [type]: value }));
          }}
        />
      ))}
    </div>
  );
}

function PlanDialog({
  line,
  onClose,
  onSaved,
}: {
  line: PlanningLine;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("desk.planning");
  const locale = useLocale() as Locale;
  const { counts, setCounts, items } = useCounts(line.plan ?? line.suggested);
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  const seats = mixSeats(items);
  const left = seats - line.booked;
  async function save(useSuggestion: boolean) {
    const done = await submit(() =>
      setBusPlan(line.line.line_id, { items: useSuggestion ? null : items }),
    );
    if (done) onSaved();
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("planTitle", { code: line.line.code })}
      description={t("planLead", { booked: formatNumber(line.booked, locale) })}
      footer={
        <>
          <Button variant="ghost" onClick={() => void save(true)} isLoading={isSending}>
            {t("useSuggestion")}
          </Button>
          <Button onClick={() => void save(false)} isLoading={isSending}>
            {t("savePlan")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <CountFields counts={counts} setCounts={setCounts} />
        <Alert
          tone={left < 0 ? Tone.Danger : Tone.Info}
          title={
            left < 0
              ? t("planShort", { count: formatNumber(-left, locale) })
              : t("planLeftover", {
                  seats: formatNumber(seats, locale),
                  count: formatNumber(left, locale),
                })
          }
        />
        {serverError ? <Alert tone={Tone.Danger} title={t(`errors.${serverError}`)} /> : null}
      </div>
    </Dialog>
  );
}

function AskDialog({ totals, onClose }: { totals: readonly BusCount[]; onClose: () => void }) {
  const t = useTranslations("desk.planning");
  const router = useRouter();
  const toast = useToast();
  const { counts, setCounts, items } = useCounts(totals);
  const [note, setNote] = useState("");
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  async function send() {
    const sent = await submit(() =>
      createFleetRequest({ items, ...(note.trim() ? { note: note.trim() } : {}) }),
    );
    if (!sent) return;
    toast.show({ title: t("askSent", { reference: sent.reference }), tone: Tone.Success });
    router.push(`/admin/fleet-requests/${encodeURIComponent(sent.request_id)}`);
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("askTitle")}
      description={t("askLead")}
      footer={
        <Button
          iconStart={<Send />}
          onClick={() => void send()}
          isLoading={isSending}
          disabled={items.length === 0}
        >
          {t("askSend")}
        </Button>
      }
    >
      <div className="flex flex-col gap-4">
        <CountFields counts={counts} setCounts={setCounts} />
        <TextField
          label={t("note")}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
        {serverError ? <Alert tone={Tone.Danger} title={t(`errors.${serverError}`)} /> : null}
      </div>
    </Dialog>
  );
}
