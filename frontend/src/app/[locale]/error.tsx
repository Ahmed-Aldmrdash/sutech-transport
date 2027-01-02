"use client";

import { useEffect } from "react";
import { TeamCredit } from "@/components/brand/team-credit";
import { ErrorState } from "@/components/ui/error-state";
import { reportPageError } from "@/features/live/report-error";

export default function RouteError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
    reportPageError(error);
  }, [error]);

  return (
    <main className="mx-auto flex min-h-[60dvh] max-w-xl flex-col justify-center gap-8 px-4 py-10">
      <ErrorState className="w-full" error={error} onRetry={reset} />
      <TeamCredit />
    </main>
  );
}
