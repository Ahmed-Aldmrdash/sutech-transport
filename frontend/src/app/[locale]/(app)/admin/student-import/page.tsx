import { setRequestLocale } from "next-intl/server";
import { StudentImportPage } from "@/features/imports/components/student-import-page";
import type { Locale } from "@/i18n/routing";
import { pageTitle } from "@/i18n/page-title";

export const generateMetadata = pageTitle("imports.students.pageTitle");

export default async function Page({ params }: PageProps<"/[locale]/admin/student-import">) {
  const { locale } = await params;
  setRequestLocale(locale as Locale);
  return <StudentImportPage />;
}
