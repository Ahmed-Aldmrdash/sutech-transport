"use client";

import { RefreshCw } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Tone } from "@/components/ui/tone";
import { useToast } from "@/components/ui/toast";
import { useIsEmployee } from "@/features/auth/session/use-is-employee";
import { createSubscription } from "@/features/subscriptions/api";
import type { Renewal } from "@/features/subscriptions/schema";
import { useRouter } from "@/i18n/navigation";
import { useSubmit } from "@/lib/hooks/use-submit";
import { BOOKING_ERROR_CODES } from "./booking-panel";

/**
 * Renewal: last term's line and stop, booked again in one step while the booking window is
 * open. The seat is held like any new booking (24 hours until the receipt).
 */
export function RenewalNotice({ renewal, canBook }: { renewal: Renewal; canBook: boolean }) {
  const t = useTranslations("student");
  const toast = useToast();
  const router = useRouter();
  const isEmployee = useIsEmployee();
  const [confirming, setConfirming] = useState(false);
  const { submit, isSending, serverError } = useSubmit(BOOKING_ERROR_CODES);

  async function renew() {
    const booked = await submit(() => createSubscription(renewal.line_id, renewal.stop_id));
    setConfirming(false);
    if (!booked) return;
    toast.show({
      title: t("line.booked"),
      description: t(isEmployee ? "line.bookedBodyStaff" : "line.bookedBody"),
      tone: Tone.Success,
    });
    router.push(isEmployee ? "/student" : "/student/payment");
  }

  return (
    <>
      <Alert
        tone={Tone.Info}
        title={t("renewal.title", { term: renewal.previous_term })}
        action={
          canBook ? (
            <Button size="sm" iconStart={<RefreshCw />} onClick={() => setConfirming(true)}>
              {t("renewal.button")}
            </Button>
          ) : null
        }
      >
        {t(canBook ? "renewal.body" : "renewal.waiting", {
          line: renewal.line_name,
          code: renewal.line_code,
          stop: renewal.stop_name,
        })}
      </Alert>
      {serverError ? <Alert tone={Tone.Danger} title={t(`line.errors.${serverError}`)} /> : null}
      <ConfirmDialog
        open={confirming}
        onClose={() => setConfirming(false)}
        onConfirm={() => void renew()}
        isConfirming={isSending}
        title={t("renewal.confirmTitle")}
        description={t("renewal.confirmBody", { line: renewal.line_name, stop: renewal.stop_name })}
        confirmLabel={t("renewal.button")}
      />
    </>
  );
}
