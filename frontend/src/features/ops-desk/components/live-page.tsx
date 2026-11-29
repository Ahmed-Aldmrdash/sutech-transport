"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useMemo, useState } from "react";
import { Alert } from "@/components/ui/alert";
import { FilterChips } from "@/components/ui/filter-chips";
import { Tone } from "@/components/ui/tone";
import { TestDayButton } from "@/features/crew/components/test-day-button";
import { PageHeader } from "@/components/ui/page-header";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import { GpsState, gpsStateOf } from "@/features/tracking/gps-state";
import type { Locale } from "@/i18n/routing";
import { formatNumber, formatTime } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { useNow } from "@/lib/hooks/use-now";
import { getLiveBuses } from "../api";
import { LiveBusStatus, type LiveBus, type LiveBuses } from "../schema";
import { FleetMap, type FleetMapBus } from "./fleet-map";
import { LiveBusCard } from "./live-bus-card";
import { LiveBusList } from "./live-bus-list";

/** Positions move every few seconds; the WebSocket replaces this once the server has it. */
const REFRESH_MS = 10_000;
/** How often the age of each GPS fix moves on between readings. */
const GPS_TICK_MS = 15_000;

const Filter = {
  All: "all",
  Road: "road",
  Late: "late",
  Alerts: "alerts",
  Gps: "gps",
} as const;
type Filter = (typeof Filter)[keyof typeof Filter];

/** A bus on the road whose GPS device hasn't reported for over 5 minutes. */
function isGpsOffline(bus: LiveBus, now: number): boolean {
  return (
    bus.status === LiveBusStatus.OnTheRoad &&
    bus.position !== null &&
    gpsStateOf(bus.position.recorded_at, now) === GpsState.Offline
  );
}

/** A bus on the road whose last GPS fix is 2 to 5 minutes old. */
function isGpsStale(bus: LiveBus, now: number): boolean {
  return (
    bus.status === LiveBusStatus.OnTheRoad &&
    bus.position !== null &&
    gpsStateOf(bus.position.recorded_at, now) === GpsState.Stale
  );
}

function keepFor(filter: Filter, now: number): (bus: LiveBus) => boolean {
  switch (filter) {
    case Filter.Road:
      return (bus) => bus.status === LiveBusStatus.OnTheRoad;
    case Filter.Late:
      return (bus) => bus.delay_minutes !== null;
    case Filter.Alerts:
      return (bus) => bus.sos_open;
    case Filter.Gps:
      return (bus) => isGpsOffline(bus, now);
    default:
      return () => true;
  }
}

/** Every bus on one map, for the Transportation office. */
export function LivePage() {
  const t = useTranslations("desk.ops.live");
  const locale = useLocale() as Locale;
  const state = useAsync((signal) => getLiveBuses({ signal }), []);
  const { refresh } = state;
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>(Filter.All);

  useEffect(() => {
    const timer = window.setInterval(refresh, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  // Fetch the map library while the buses load, not after: the map is the page's main content.
  useEffect(() => {
    void import("leaflet");
  }, []);

  return (
    <div className="flex flex-col gap-6">
      <PageHeader title={t("title")} description={t("lead")} />
      <DeskListState state={state}>
        {(live: LiveBuses) => (
          <LiveView
            live={live}
            filter={filter}
            onFilter={setFilter}
            selectedId={selectedId}
            onSelect={setSelectedId}
            updatedAt={formatTime(live.generated_at, locale)}
            onChanged={refresh}
          />
        )}
      </DeskListState>
    </div>
  );
}

function LiveView({
  live,
  filter,
  onFilter,
  selectedId,
  onSelect,
  updatedAt,
  onChanged,
}: {
  live: LiveBuses;
  filter: Filter;
  onFilter: (filter: Filter) => void;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  updatedAt: string;
  onChanged: () => void;
}) {
  const t = useTranslations("desk.ops.live");
  const locale = useLocale() as Locale;
  const number = (value: number) => formatNumber(value, locale);
  // The current time, so a silent device shows even if the readings stop arriving. Never
  // earlier than the server's reading, so a slow phone clock can't hide it.
  const clock = useNow(GPS_TICK_MS);
  const now = Math.max(clock, Date.parse(live.generated_at));
  const shown = live.items.filter(keepFor(filter, now));
  const selected = live.items.find((bus) => bus.line.line_id === selectedId) ?? null;
  const pins = useMemo<FleetMapBus[]>(
    () =>
      shown.flatMap((bus) =>
        bus.position
          ? [
              {
                id: bus.line.line_id,
                code: bus.line.code,
                label: t("pinLabel", { code: bus.line.code, plate: bus.bus.plate }),
                position: bus.position,
                alert: bus.sos_open
                  ? "sos"
                  : isGpsOffline(bus, now)
                    ? "offline"
                    : bus.delay_minutes
                      ? "late"
                      : isGpsStale(bus, now)
                        ? "stale"
                        : null,
              },
            ]
          : [],
      ),
    [shown, t, now],
  );
  const allIdle = live.items.every((bus) => bus.status === LiveBusStatus.NoService);
  const counts = {
    road: live.items.filter(keepFor(Filter.Road, now)).length,
    late: live.items.filter(keepFor(Filter.Late, now)).length,
    alerts: live.items.filter(keepFor(Filter.Alerts, now)).length,
    gps: live.items.filter(keepFor(Filter.Gps, now)).length,
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <FilterChips
          label={t("filters.label")}
          value={filter}
          onChange={onFilter}
          options={[
            { value: Filter.All, label: t("filters.all", { count: number(live.items.length) }) },
            { value: Filter.Road, label: t("filters.road", { count: number(counts.road) }) },
            { value: Filter.Late, label: t("filters.late", { count: number(counts.late) }) },
            { value: Filter.Alerts, label: t("filters.alerts", { count: number(counts.alerts) }) },
            ...(counts.gps > 0
              ? [{ value: Filter.Gps, label: t("filters.gps", { count: number(counts.gps) }) }]
              : []),
          ]}
        />
        <p className="text-caption text-ink-muted" aria-live="polite">
          {t("updatedAt", { time: updatedAt })}
        </p>
      </div>
      {counts.gps > 0 ? (
        <Alert tone={Tone.Warning} title={t("offlineWarning", { count: counts.gps })}>
          {t("offlineWarningBody")}
        </Alert>
      ) : null}
      {counts.road === 0 ? (
        <Alert
          tone={Tone.Info}
          title={allIdle ? t("noServiceTitle") : t("noneOnRoadTitle")}
          action={allIdle ? <TestDayButton onStarted={onChanged} /> : undefined}
        >
          {allIdle ? t("noServiceBody") : t("noneOnRoadBody")}
        </Alert>
      ) : null}
      <div className="grid grid-cols-1 items-start gap-4 desktop:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="flex flex-col gap-4">
          <FleetMap
            buses={pins}
            campus={live.campus_location}
            selectedId={selectedId}
            onSelect={onSelect}
          />
          {selected ? (
            <LiveBusCard
              bus={selected}
              now={now}
              onClose={() => onSelect(null)}
              onChanged={onChanged}
            />
          ) : null}
        </div>
        <LiveBusList buses={shown} now={now} selectedId={selectedId} onSelect={onSelect} />
      </div>
    </div>
  );
}
