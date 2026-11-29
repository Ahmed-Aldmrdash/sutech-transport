"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { TextAreaField, TextField } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { SessionStatus } from "@/features/auth/session/session-store";
import { useSession } from "@/features/auth/session/use-session";
import { toLatinDigits } from "@/lib/format";
import { useSubmit } from "@/lib/hooks/use-submit";
import { registerForEvent } from "../../registration-api";
import {
  REGISTRATION_NOTE_MAX_LENGTH,
  RegistrationErrorCode,
  registerBodySchema,
  type StudentEvent,
} from "../../registration-schema";

const ERRORS = Object.values(RegistrationErrorCode);

/** A mobile the office can reach (the student's own, ready filled) and an optional note. */
export function RegisterDialog({
  event,
  onClose,
  onDone,
}: {
  event: StudentEvent;
  onClose: () => void;
  onDone: () => void;
}) {
  const t = useTranslations("eventRegistration.student");
  const tErrors = useTranslations("eventRegistration.errors");
  const tCommon = useTranslations("common");
  const toast = useToast();
  const session = useSession();
  const ownPhone =
    session.status === SessionStatus.SignedIn ? (session.session.user.phone ?? "") : "";
  const [phone, setPhone] = useState(ownPhone);
  const [note, setNote] = useState("");
  const [phoneError, setPhoneError] = useState<string>();
  const { submit, isSending, serverError } = useSubmit(ERRORS);

  async function save() {
    const body = registerBodySchema.safeParse({
      phone: toLatinDigits(phone).replace(/\D/g, ""),
      note: note.trim() || null,
    });
    if (!body.success) {
      setPhoneError(t("dialog.phoneInvalid"));
      return;
    }
    const done = await submit((idempotencyKey) =>
      registerForEvent(event.event_id, body.data, { idempotencyKey }),
    );
    if (!done) return;
    toast.show({ title: t("done"), tone: Tone.Success });
    onDone();
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={t("dialog.title", { title: event.title })}
      description={t("dialog.body")}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={isSending}>
            {tCommon("cancel")}
          </Button>
          <Button isLoading={isSending} onClick={() => void save()}>
            {t("dialog.confirm")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <TextField
          type="tel"
          inputMode="tel"
          dir="ltr"
          autoComplete="tel"
          label={t("dialog.phoneLabel")}
          required
          value={phone}
          error={phoneError}
          onChange={(change) => {
            setPhone(change.target.value);
            setPhoneError(undefined);
          }}
        />
        <TextAreaField
          label={t("dialog.noteLabel")}
          hint={t("dialog.noteHint")}
          rows={2}
          maxLength={REGISTRATION_NOTE_MAX_LENGTH}
          value={note}
          onChange={(change) => setNote(change.target.value)}
        />
        {serverError ? <Alert tone={Tone.Danger} title={tErrors(serverError, { max: 0 })} /> : null}
      </div>
    </Dialog>
  );
}
