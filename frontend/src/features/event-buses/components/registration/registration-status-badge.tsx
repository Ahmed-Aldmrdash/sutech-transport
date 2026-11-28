"use client";

import { useTranslations } from "next-intl";
import { Badge } from "@/components/ui/badge";
import { Tone } from "@/components/ui/tone";
import { RegistrationStatus } from "../../registration-schema";

const STATUS_TONE: Record<RegistrationStatus, Tone> = {
  [RegistrationStatus.Open]: Tone.Success,
  [RegistrationStatus.Full]: Tone.Warning,
  [RegistrationStatus.Closed]: Tone.Neutral,
};

export function RegistrationStatusBadge({ status }: { status: RegistrationStatus }) {
  const t = useTranslations("eventRegistration.status");
  return <Badge tone={STATUS_TONE[status]}>{t(status)}</Badge>;
}
