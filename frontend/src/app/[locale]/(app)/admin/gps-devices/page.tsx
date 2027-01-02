import { setRequestLocale } from "next-intl/server";
import { GpsDevicesPage } from "@/features/gps-devices/components/gps-devices-page";
import type { Locale } from "@/i18n/routing";
import { pageTitle } from "@/i18n/page-title";

export const generateMetadata = pageTitle("desk.gps.title");

export default async function Page({ params }: PageProps<"/[locale]/admin/gps-devices">) {
  const { locale } = await params;
  setRequestLocale(locale as Locale);
  return <GpsDevicesPage />;
}
