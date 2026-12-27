"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { SelectField } from "@/components/ui/select-field";
import { Tone } from "@/components/ui/tone";
import { formatPhone } from "@/lib/format";
import { useSubmit } from "@/lib/hooks/use-submit";
import { changeBusDriver } from "../api";
import { DriverErrorCode, type Fleet, type FleetBus, type FleetDriver } from "../schema";

const ERRORS = Object.values(DriverErrorCode);

/** Abu El Hol puts a spare driver on a bus; the bus's driver becomes a spare. */
export function ChangeDriverDialog({
  open,
  bus,
  spares,
  onClose,
  onChanged,
}: {
  open: boolean;
  bus: FleetBus;
  spares: FleetDriver[];
  onClose: () => void;
  onChanged: (fleet: Fleet) => void;
}) {
  const t = useTranslations("desk.company.drivers");
  const [driverId, setDriverId] = useState("");
  const { submit, isSending, serverError } = useSubmit(ERRORS);

  async function change() {
    if (!driverId) return;
    const fleet = await submit((idempotencyKey) =>
      changeBusDriver(bus.bus_id, { driver_id: driverId }, { idempotencyKey }),
    );
    if (fleet) onChanged(fleet);
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t("changeTitle", { plate: bus.plate })}
      description={
        bus.driver ? t("changeLead", { name: bus.driver.name }) : t("changeLeadNoDriver")
      }
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={isSending}>
            {t("cancel")}
          </Button>
          <Button onClick={() => void change()} disabled={!driverId} isLoading={isSending}>
            {t("changeConfirm")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {spares.length === 0 ? (
          <Alert tone={Tone.Info} title={t("noSpares")} />
        ) : (
          <SelectField
            label={t("newDriver")}
            required
            placeholder={t("pickDriver")}
            value={driverId}
            options={spares.map((driver) => ({
              value: driver.driver_id,
              label: `${driver.name} · ${formatPhone(driver.phone)}`,
            }))}
            onChange={(event) => setDriverId(event.target.value)}
          />
        )}
        {serverError ? <Alert tone={Tone.Danger} title={t(`errors.${serverError}`)} /> : null}
      </div>
    </Dialog>
  );
}
