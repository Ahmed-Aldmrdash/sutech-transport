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
import { useRouter } from "@/i18n/navigation";
import { useSubmit } from "@/lib/hooks/use-submit";
import { deleteLine } from "../api";
import { LineAdminErrorCode, type OpsLineDetail } from "../schema";
import { useCanEditLines } from "./use-can-edit-lines";

const ERRORS = [LineAdminErrorCode.LineHasSubscribers] as const;

/**
 * Deletes a line with nobody on it. The office types the line's number to confirm; a line with
 * subscribers is refused with a way to merge them into another line first.
 */
export function DeleteLineButton({ line }: { line: OpsLineDetail }) {
  const t = useTranslations("desk.ops.lines.delete");
  const tErrors = useTranslations("desk.ops.lines.errors");
  const router = useRouter();
  const toast = useToast();
  const canEdit = useCanEditLines();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const { submit, isSending, serverError, clearServerError } = useSubmit(ERRORS);
  if (!canEdit) return null;

  const code = line.line.code;
  const matches = typed.trim().toLowerCase() === code.toLowerCase();

  async function confirm() {
    if (!matches) return;
    const done = await submit((idempotencyKey) =>
      deleteLine(line.line.line_id, { idempotencyKey }),
    );
    if (!done) return;
    setOpen(false);
    toast.show({ title: t("done", { code }), tone: Tone.Success });
    router.replace("/admin/lines");
  }

  return (
    <>
      <Button
        variant="danger"
        iconStart={<Trash2 />}
        onClick={() => {
          setTyped("");
          clearServerError();
          setOpen(true);
        }}
      >
        {t("button")}
      </Button>
      <ConfirmDialog
        open={open}
        onClose={() => setOpen(false)}
        onConfirm={() => void confirm()}
        isConfirming={isSending}
        destructive
        title={t("title", { code })}
        description={t("body")}
        confirmLabel={t("confirm")}
      >
        <div className="flex flex-col gap-4">
          <TextField
            label={t("typeCode", { code })}
            dir="ltr"
            autoComplete="off"
            value={typed}
            error={typed && !matches ? t("codeMismatch") : undefined}
            onChange={(event) => setTyped(event.target.value)}
          />
          {serverError === LineAdminErrorCode.LineHasSubscribers ? (
            <Alert
              tone={Tone.Danger}
              title={tErrors(serverError)}
              action={
                <ButtonLink
                  href={`/admin/lines/merge?from=${encodeURIComponent(line.line.line_id)}`}
                  variant="secondary"
                  size="sm"
                >
                  {t("mergeFirst")}
                </ButtonLink>
              }
            />
          ) : serverError ? (
            <Alert tone={Tone.Danger} title={tErrors(serverError)} />
          ) : null}
        </div>
      </ConfirmDialog>
    </>
  );
}
