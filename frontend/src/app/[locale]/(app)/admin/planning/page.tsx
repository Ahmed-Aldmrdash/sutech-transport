import { setRequestLocale } from "next-intl/server";
import { PlanningPage } from "@/features/bus-planning/components/planning-page";
import type { Locale } from "@/i18n/routing";
import { pageTitle } from "@/i18n/page-title";

export const generateMetadata = pageTitle("desk.planning.title");

export default async function Page({ params }: PageProps<"/[locale]/admin/planning">) {
  const { locale } = await params;
  setRequestLocale(locale as Locale);
  return <PlanningPage />;
}
