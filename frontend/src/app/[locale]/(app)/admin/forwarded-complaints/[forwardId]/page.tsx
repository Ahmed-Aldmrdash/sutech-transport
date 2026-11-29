import { setRequestLocale } from "next-intl/server";
import { ForwardedComplaintPage } from "@/features/request-desk/components/forwarded-complaint-page";
import type { Locale } from "@/i18n/routing";
import { pageTitle } from "@/i18n/page-title";

export const generateMetadata = pageTitle("nav.items.forwardedComplaints");

export default async function Page({
  params,
}: PageProps<"/[locale]/admin/forwarded-complaints/[forwardId]">) {
  const { locale, forwardId } = await params;
  setRequestLocale(locale as Locale);
  return <ForwardedComplaintPage forwardId={decodeURIComponent(forwardId)} />;
}
