import { setRequestLocale } from "next-intl/server";
import { FleetRequestsPage } from "@/features/bus-planning/components/fleet-requests-page";
import type { Locale } from "@/i18n/routing";
import { pageTitle } from "@/i18n/page-title";

export const generateMetadata = pageTitle("desk.fleet.title");

export default async function Page({ params }: PageProps<"/[locale]/admin/fleet-requests">) {
  const { locale } = await params;
  setRequestLocale(locale as Locale);
  return <FleetRequestsPage />;
}
