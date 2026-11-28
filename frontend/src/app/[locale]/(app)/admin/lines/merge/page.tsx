import { setRequestLocale } from "next-intl/server";
import { Suspense } from "react";
import { MergeLinesPage } from "@/features/ops-desk/components/merge-lines-page";
import type { Locale } from "@/i18n/routing";
import { pageTitle } from "@/i18n/page-title";

export const generateMetadata = pageTitle("desk.ops.lines.merge.title");

export default async function Page({ params }: PageProps<"/[locale]/admin/lines/merge">) {
  const { locale } = await params;
  setRequestLocale(locale as Locale);
  return (
    <Suspense>
      <MergeLinesPage />
    </Suspense>
  );
}
