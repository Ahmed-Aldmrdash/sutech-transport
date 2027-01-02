"use client";

import { MapPin, MapPinned } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { TextField } from "@/components/ui/input";
import { Tone } from "@/components/ui/tone";
import { useToast } from "@/components/ui/toast";
import { useSubmit } from "@/lib/hooks/use-submit";
import { setStopLocation } from "../api";
import { mapLink, parseLatLng, type LatLng } from "../stop-location";

const ERRORS = ["LINE_NOT_FOUND", "STOP_NOT_FOUND"] as const;

/**
 * The stop's pin: a link to open it on the map and, for the Transportation office, a dialog
 * to set it by pasting a Google Maps link or "lat, lng".
 */
export function StopLocationCell({
  lineId,
  stop,
  canEdit,
  onSaved,
}: {
  lineId: string;
  stop: { stop_id?: string; name: string; location?: LatLng | null };
  canEdit: boolean;
  onSaved: () => void;
}) {
  const t = useTranslations("desk.ops.lines.location");
  const [open, setOpen] = useState(false);
  return (
    <span className="flex flex-wrap items-center gap-2">
      {stop.location ? (
        <a
          href={mapLink(stop.location)}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1 font-bold text-brand underline-offset-4 focus-ring hover:underline"
        >
          <MapPin aria-hidden="true" className="size-4" />
          {t("open")}
        </a>
      ) : (
        <span className="text-ink-muted">{t("none")}</span>
      )}
      {canEdit && stop.stop_id ? (
        <Button
          variant="ghost"
          size="sm"
          iconStart={<MapPinned />}
          aria-label={t("setFor", { stop: stop.name })}
          onClick={() => setOpen(true)}
        >
          {stop.location ? t("change") : t("set")}
        </Button>
      ) : null}
      {open && stop.stop_id ? (
        <StopLocationDialog
          lineId={lineId}
          stopId={stop.stop_id}
          stopName={stop.name}
          current={stop.location ?? null}
          onClose={() => setOpen(false)}
          onSaved={() => {
            setOpen(false);
            onSaved();
          }}
        />
      ) : null}
    </span>
  );
}

function StopLocationDialog({
  lineId,
  stopId,
  stopName,
  current,
  onClose,
  onSaved,
}: {
  lineId: string;
  stopId: string;
  stopName: string;
  current: LatLng | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("desk.ops.lines.location");
  const toast = useToast();
  const [text, setText] = useState(current ? `${current.lat}, ${current.lng}` : "");
  const [touched, setTouched] = useState(false);
  const { submit, isSending, serverError } = useSubmit(ERRORS);
  const point = parseLatLng(text);

  async function save() {
    setTouched(true);
    if (!point) return;
    const saved = await submit(() => setStopLocation(lineId, stopId, point));
    if (saved) {
      toast.show({ title: t("saved", { stop: stopName }), tone: Tone.Success });
      onSaved();
    }
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={t("title", { stop: stopName })}
      description={t("lead")}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {t("cancel")}
          </Button>
          <Button isLoading={isSending} onClick={() => void save()}>
            {t("save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <TextField
          label={t("input")}
          hint={t("hint")}
          dir="ltr"
          value={text}
          error={touched && !point ? t("invalid") : undefined}
          onChange={(event) => setText(event.target.value)}
          onBlur={() => setTouched(true)}
        />
        {point ? (
          <p className="text-body text-ink">
            {t("found")}{" "}
            <bdi dir="ltr" className="font-mono">
              {point.lat.toFixed(6)}, {point.lng.toFixed(6)}
            </bdi>{" "}
            <a
              href={mapLink(point)}
              target="_blank"
              rel="noreferrer"
              className="font-bold text-brand underline underline-offset-4 focus-ring"
            >
              {t("check")}
            </a>
          </p>
        ) : null}
        {serverError ? <Alert tone={Tone.Danger} title={t(`errors.${serverError}`)} /> : null}
      </div>
    </Dialog>
  );
}
