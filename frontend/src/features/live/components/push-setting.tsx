"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Tone } from "@/components/ui/tone";
import { useToast } from "@/components/ui/toast";
import { sendTestPush } from "../api";
import { PushState, currentPushState, turnPushOff, turnPushOn } from "../push";

/** Phone notifications on this browser: on, off, and a test. */
export function PushSetting() {
  const t = useTranslations("settings.push");
  const toast = useToast();
  const [state, setState] = useState<PushState | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    void currentPushState().then((value) => {
      if (live) setState(value);
    });
    return () => {
      live = false;
    };
  }, []);

  async function run(action: () => Promise<PushState>) {
    setBusy(true);
    try {
      const next = await action();
      setState(next);
      if (next === PushState.On) toast.show({ title: t("turnedOn"), tone: Tone.Success });
    } catch {
      toast.show({ title: t("failed"), tone: Tone.Danger });
    } finally {
      setBusy(false);
    }
  }

  async function test() {
    setBusy(true);
    try {
      await sendTestPush();
      toast.show({ title: t("testSent"), tone: Tone.Success });
    } catch {
      toast.show({ title: t("failed"), tone: Tone.Danger });
    } finally {
      setBusy(false);
    }
  }

  if (state === null) return null;
  if (state === PushState.Unsupported) return <Alert tone={Tone.Info} title={t("unsupported")} />;
  if (state === PushState.Blocked) return <Alert tone={Tone.Warning} title={t("blocked")} />;
  return (
    <div className="flex flex-wrap gap-2">
      {state === PushState.On ? (
        <>
          <Button variant="secondary" isLoading={busy} onClick={() => void test()}>
            {t("test")}
          </Button>
          <Button variant="ghost" disabled={busy} onClick={() => void run(turnPushOff)}>
            {t("turnOff")}
          </Button>
        </>
      ) : (
        <Button isLoading={busy} onClick={() => void run(turnPushOn)}>
          {t("turnOn")}
        </Button>
      )}
    </div>
  );
}
