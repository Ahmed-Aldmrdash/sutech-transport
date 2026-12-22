import { useTranslations } from "next-intl";
import { TEAM_NAME } from "@/lib/credits";
import { cn } from "@/lib/cn";

/** "Created by Team SUWay": the team's credit, shown at the bottom of every page. */
export function TeamCredit({ className }: { className?: string }) {
  const t = useTranslations("app");
  return (
    <p className={cn("text-center text-caption text-ink-muted", className)} data-team-credit="">
      {t.rich("credit", {
        // Same colours as the team logo: "SU" teal, "Way" coral.
        team: () => (
          <bdi className="font-bold tracking-wide" aria-label={TEAM_NAME}>
            <span className="text-teal-text">{TEAM_NAME.slice(0, 2)}</span>
            <span className="text-coral-text">{TEAM_NAME.slice(2)}</span>
          </bdi>
        ),
      })}
    </p>
  );
}
