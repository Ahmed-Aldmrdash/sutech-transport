"use client";

import { Ticket } from "lucide-react";
import { useTranslations } from "next-intl";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { AsyncStatus, useAsync } from "@/lib/hooks/use-async";
import { listStudentEvents } from "../../registration-api";
import { StudentEventCard } from "./student-event-card";

/** Events whose buses take students: register while it's open, see where you're registered. */
export function StudentEventsPage() {
  const t = useTranslations("eventRegistration.student");
  const state = useAsync((signal) => listStudentEvents({ signal }), []);

  return (
    <div className="flex flex-col gap-6">
      <PageHeader title={t("title")} description={t("lead")} />
      {state.status === AsyncStatus.Loading ? <Skeleton className="h-64 w-full" /> : null}
      {state.status === AsyncStatus.Error ? (
        <ErrorState error={state.error} onRetry={state.reload} />
      ) : null}
      {state.status === AsyncStatus.Success && state.data.items.length === 0 ? (
        <EmptyState icon={<Ticket />} title={t("emptyTitle")} description={t("emptyBody")} />
      ) : null}
      {state.status === AsyncStatus.Success && state.data.items.length > 0 ? (
        <div className="grid grid-cols-1 gap-5 desktop:grid-cols-2">
          {state.data.items.map((event) => (
            <StudentEventCard key={event.event_id} event={event} onChanged={state.refresh} />
          ))}
        </div>
      ) : null}
    </div>
  );
}
