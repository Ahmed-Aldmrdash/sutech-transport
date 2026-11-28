"use client";

import { Forward, Inbox } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { FilterChips } from "@/components/ui/filter-chips";
import { PageHeader } from "@/components/ui/page-header";
import { Tone } from "@/components/ui/tone";
import { DeskListState } from "@/features/desk-kit/components/desk-list-state";
import { DeskRow } from "@/features/desk-kit/components/desk-row";
import { useRequestTitle } from "@/features/requests/components/request-list";
import type { Locale } from "@/i18n/routing";
import { formatDateTime, formatNumber } from "@/lib/format";
import { useAsync } from "@/lib/hooks/use-async";
import { listForwardedComplaints } from "../api";
import type { ForwardedComplaint, ForwardedComplaintList } from "../forwarded-schema";

const Filter = { Waiting: "waiting", Replied: "replied", All: "all" } as const;
type Filter = (typeof Filter)[keyof typeof Filter];

function forwardedHref(forwardId: string): string {
  return `/admin/forwarded-complaints/${encodeURIComponent(forwardId)}`;
}

/**
 * HSE's and Registration's inbox (meeting 2026-11-22): complaints the Transportation office
 * forwarded to them. One page for both offices; each sees only its own.
 */
export function ForwardedComplaintsPage() {
  const t = useTranslations("desk.forwarded");
  const locale = useLocale() as Locale;
  const [filter, setFilter] = useState<Filter>(Filter.Waiting);
  const state = useAsync((signal) => listForwardedComplaints({ signal }), []);
  const items = state.data?.items ?? [];
  const count = (value: Filter) =>
    items.filter((item) =>
      value === Filter.All ? true : (item.reply === null) === (value === Filter.Waiting),
    ).length;
  const label = (value: Filter) =>
    state.data
      ? `${t(`filters.${value}`)} (${formatNumber(count(value), locale)})`
      : t(`filters.${value}`);

  return (
    <div className="flex flex-col gap-6">
      <PageHeader title={t("title")} description={t("lead")} />
      <FilterChips
        label={t("filters.label")}
        value={filter}
        onChange={setFilter}
        options={[Filter.Waiting, Filter.Replied, Filter.All].map((value) => ({
          value,
          label: label(value),
        }))}
      />
      <DeskListState state={state}>
        {(data: ForwardedComplaintList) => {
          const shown = data.items.filter((item) =>
            filter === Filter.All ? true : (item.reply === null) === (filter === Filter.Waiting),
          );
          return shown.length === 0 ? (
            <EmptyState icon={<Inbox />} title={t(`empty.${filter}`)} />
          ) : (
            <ul className="flex flex-col gap-3">
              {shown.map((item) => (
                <li key={item.forward_id}>
                  <ForwardedRow item={item} />
                </li>
              ))}
            </ul>
          );
        }}
      </DeskListState>
    </div>
  );
}

function ForwardedRow({ item }: { item: ForwardedComplaint }) {
  const t = useTranslations("desk.forwarded");
  const locale = useLocale() as Locale;
  const titleOf = useRequestTitle();
  const waiting = item.reply === null;
  return (
    <DeskRow
      href={forwardedHref(item.forward_id)}
      icon={<Forward />}
      title={titleOf(item.request)}
      badge={
        <Badge tone={waiting ? Tone.Warning : Tone.Success}>
          {waiting ? t("badge.waiting") : t("badge.replied")}
        </Badge>
      }
      highlight={waiting}
      muted={!waiting}
      lines={[
        <>
          {item.student.name} · <bdi>{item.student.identifier}</bdi>
        </>,
        [
          item.request.reference,
          t("row.forwarded", { time: formatDateTime(item.forwarded_at, locale) }),
          t(`targets.${item.to}`),
        ].join(" · "),
      ]}
    />
  );
}
