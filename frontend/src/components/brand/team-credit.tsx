import { useTranslations } from "next-intl";
import { TEAM_NAME } from "@/lib/credits";
import { cn } from "@/lib/cn";

/** "Created by Team Movento": the team's credit, shown at the bottom of every page. */
export function TeamCredit({ className }: { className?: string }) {
  const t = useTranslations("app");
  return (
    <p className={cn("text-center text-caption text-ink-muted", className)} data-team-credit="">
      {t.rich("credit", {
        team: () => <bdi className="font-bold tracking-wide text-brand">{TEAM_NAME}</bdi>,
      })}
    </p>
  );
}
