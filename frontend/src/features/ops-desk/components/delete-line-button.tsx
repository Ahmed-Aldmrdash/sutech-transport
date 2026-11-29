"use client";

import { Trash2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button, ButtonLink } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { TextField } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { Tone } from "@/components/ui/tone";
import { useCanManageLines } from "@/features/emergencies/components/use-office-role";
import { useRouter } from "@/i18n/navigation";
import { toLatinDigits } from "@/lib/format";
import { useSubmit } from "@/lib/hooks/use-submit";
import { deleteLine } from "../api";
import { OpsErrorCode, type OpsLineDetail } from "../schema";

const ERRORS = Object.values(OpsErrorCode);

/** Delete a line, after typing its code. A line with subscribers is merged first. */
export function DeleteLineButton({ line }: { line: OpsLineDetail }) {
  const t = useTranslations("desk.ops.lineAdmin");
  const toast = useToast();
  const router = useRouter();
  const canManage = useCanManageLines();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [mismatch, setMismatch] = useState(false);
  const { submit, isSending, serverError, clearServerError } = useSubmit(ERRORS);
  const { code, line_id: lineId } = line.line;
  if (!canManage) return null;

  function close() {
    setOpen(false);
    setTyped("");
    setMismatch(false);
    clearServerError();
  }

  async function confirm() {
    if (toLatinDigits(typed.trim()).toLowerCase() !== code.toLowerCase()) {
      setMismatch(true);
      return;
    }
    const done = await submit((idempotencyKey) => deleteLine(lineId, { idempotencyKey }));
    if (!done) return;
    toast.show({ title: t("deleted", { code }), tone: Tone.Success });
    router.replace("/admin/lines");
  }

  return (
    <>
      <Button variant="danger" iconStart={<Trash2 />} onClick={() => setOpen(true)}>
        {t("delete")}
      </Button>
      <ConfirmDialog
        open={open}
        onClose={close}
        onConfirm={() => void confirm()}
        title={t("deleteTitle", { code })}
        description={t("deleteText")}
        confirmLabel={t("deleteConfirm")}
        destructive
        isConfirming={isSending}
      >
        <div className="flex flex-col gap-3">
          <TextField
            label={t("typeCode", { code })}
            dir="ltr"
            autoComplete="off"
            value={typed}
            error={mismatch ? t("codeMismatch") : undefined}
            onChange={(event) => {
              setTyped(event.target.value);
              setMismatch(false);
            }}
          />
          {serverError ? (
            <Alert
              tone={Tone.Danger}
              title={t(`errors.${serverError}`)}
              action={
                serverError === OpsErrorCode.LineHasSubscribers ? (
                  <ButtonLink
                    href={`/admin/lines/merge?from=${encodeURIComponent(lineId)}`}
                    variant="secondary"
                    size="sm"
                  >
                    {t("goMerge")}
                  </ButtonLink>
                ) : undefined
              }
            />
          ) : null}
        </div>
      </ConfirmDialog>
    </>
  );
}
