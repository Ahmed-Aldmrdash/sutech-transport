"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { TextField } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { cairoLocalToIso } from "@/lib/cairo-time";
import { useSubmit } from "@/lib/hooks/use-submit";
import { openEventRegistration } from "../../registration-api";
import { RegistrationErrorCode, type OfficeRegistration } from "../../registration-schema";

const ERRORS = Object.values(RegistrationErrorCode);

/** A deadline and a number of places; every student hears about it once it opens. */
export function OpenRegistrationDialog({
  eventId,
  placesMax,
  onClose,
  onOpened,
}: {
  eventId: string;
  placesMax: number;
  onClose: () => void;
  onOpened: (registration: OfficeRegistration) => void;
}) {
  const t = useTranslations("eventRegistration.office");
  const tErrors = useTranslations("eventRegistration.errors");
  const tCommon = useTranslations("common");
  const toast = useToast();
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  const [closesAt, setClosesAt] = useState("");
  const [places, setPlaces] = useState(String(placesMax));
  const [closesError, setClosesError] = useState<string>();
  const [placesError, setPlacesError] = useState<string>();

  async function save() {
    const closes = cairoLocalToIso(closesAt);
    const count = Number(places);
    const placesOk = Number.isInteger(count) && count >= 1 && count <= placesMax;
    setClosesError(closes ? undefined : tErrors("CLOSES_AT_INVALID"));
    setPlacesError(placesOk ? undefined : tErrors("PLACES_INVALID", { max: placesMax }));
    if (!closes || !placesOk) return;
    const opened = await submit((idempotencyKey) =>
      openEventRegistration(eventId, { closes_at: closes, places: count }, { idempotencyKey }),
    );
    if (!opened) return;
    toast.show({ title: t("opened"), tone: Tone.Success });
    onOpened(opened);
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={t("dialog.title")}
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
          type="datetime-local"
          label={t("dialog.closesLabel")}
          hint={t("dialog.closesHint")}
          required
          value={closesAt}
          error={closesError}
          onChange={(change) => {
            setClosesAt(change.target.value);
            setClosesError(undefined);
          }}
        />
        <TextField
          type="number"
          inputMode="numeric"
          min={1}
          max={placesMax}
          label={t("dialog.placesLabel")}
          hint={t("dialog.placesHint", { max: placesMax })}
          required
          value={places}
          error={placesError}
          onChange={(change) => {
            setPlaces(change.target.value);
            setPlacesError(undefined);
          }}
        />
        {serverError ? (
          <Alert tone={Tone.Danger} title={tErrors(serverError, { max: placesMax })} />
        ) : null}
      </div>
    </Dialog>
  );
}
