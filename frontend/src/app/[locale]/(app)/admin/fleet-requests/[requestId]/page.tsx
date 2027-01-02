import { setRequestLocale } from "next-intl/server";
import { FleetRequestPage } from "@/features/bus-planning/components/fleet-request-page";
import type { Locale } from "@/i18n/routing";
import { pageTitle } from "@/i18n/page-title";

export const generateMetadata = pageTitle("desk.fleet.title");

export default async function Page({
  params,
}: PageProps<"/[locale]/admin/fleet-requests/[requestId]">) {
  const { locale, requestId } = await params;
  setRequestLocale(locale as Locale);
  return <FleetRequestPage requestId={decodeURIComponent(requestId)} />;
}
