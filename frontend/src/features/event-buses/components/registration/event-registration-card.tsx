"use client";

import { UserPlus } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { AsyncStatus, useAsync } from "@/lib/hooks/use-async";
import { getEventRegistration } from "../../registration-api";
import type { BusEvent } from "../../schema";
import { OpenRegistrationDialog } from "./open-registration-dialog";
import { OpenedRegistration } from "./opened-registration";
import { RegistrationStatusBadge } from "./registration-status-badge";

/** Opening registration for the event's buses, who registered, and the list as Excel. */
export function EventRegistrationCard({ event }: { event: BusEvent }) {
  const t = useTranslations("eventRegistration.office");
  const state = useAsync(
    (signal) => getEventRegistration(event.event_id, { signal }),
    [event.event_id, event.status],
  );
  const [opening, setOpening] = useState(false);

  let body;
  if (state.status === AsyncStatus.Loading) body = <Skeleton className="h-32 w-full" />;
  else if (state.status === AsyncStatus.Error) {
    body = <ErrorState error={state.error} onRetry={state.reload} />;
  } else if (!state.data.registration) {
    body = (
      <div className="flex flex-col gap-4">
        <p className="text-body-sm text-ink">
          {state.data.can_open ? t("notOpened") : t("cantOpen")}
        </p>
        {state.data.can_open && state.data.can_manage ? (
          <div>
            <Button iconStart={<UserPlus />} onClick={() => setOpening(true)}>
              {t("open")}
            </Button>
          </div>
        ) : null}
      </div>
    );
  } else {
    body = <OpenedRegistration event={event} data={state.data} onChanged={state.refresh} />;
  }

  return (
    <Card>
      <CardHeader
        title={t("title")}
        headingLevel={2}
        actions={
          state.status === AsyncStatus.Success && state.data.registration ? (
            <RegistrationStatusBadge status={state.data.registration.status} />
          ) : null
        }
      />
      <CardBody>{body}</CardBody>
      {opening && state.status === AsyncStatus.Success ? (
        <OpenRegistrationDialog
          eventId={event.event_id}
          placesMax={state.data.places_max}
          onClose={() => setOpening(false)}
          onOpened={() => {
            setOpening(false);
            state.refresh();
          }}
        />
      ) : null}
    </Card>
  );
}
