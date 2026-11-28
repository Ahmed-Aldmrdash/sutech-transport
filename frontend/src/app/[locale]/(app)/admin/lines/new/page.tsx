import { setRequestLocale } from "next-intl/server";
import { NewLinePage } from "@/features/ops-desk/components/new-line-page";
import type { Locale } from "@/i18n/routing";
import { pageTitle } from "@/i18n/page-title";

export const generateMetadata = pageTitle("desk.ops.lines.form.title");

export default async function Page({ params }: PageProps<"/[locale]/admin/lines/new">) {
  const { locale } = await params;
  setRequestLocale(locale as Locale);
  return <NewLinePage />;
}
