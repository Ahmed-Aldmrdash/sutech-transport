"use client";

import { useLocale, useTranslations } from "next-intl";
import { Badge } from "@/components/ui/badge";
import { Tone } from "@/components/ui/tone";
import type { Locale } from "@/i18n/routing";
import { formatCalendarDate, formatDateTime } from "@/lib/format";
import { LicenseState, type FleetDriver } from "../schema";

/** Licence about to end or ended, and "edited by Abu El Hol" for the Transportation office. */
export function DriverBadges({ driver }: { driver: FleetDriver }) {
  const t = useTranslations("desk.company.drivers");
  const locale = useLocale() as Locale;
  const expires = driver.license_expires_on
    ? formatCalendarDate(driver.license_expires_on, locale)
    : t("licenseUnknown");
  return (
    <span className="flex flex-wrap gap-1">
      {driver.license_state === LicenseState.Missing ? (
        <Badge tone={Tone.Warning}>{t("licenseMissing")}</Badge>
      ) : driver.license_state === LicenseState.Expired ? (
        <Badge tone={Tone.Danger}>{t("licenseExpired", { date: expires })}</Badge>
      ) : driver.license_state === LicenseState.Expiring ? (
        <Badge tone={Tone.Warning}>{t("licenseExpiring", { date: expires })}</Badge>
      ) : null}
      {driver.updated_by_company_at ? (
        <Badge tone={Tone.Brand}>
          {t("editedByCompany", { at: formatDateTime(driver.updated_by_company_at, locale) })}
        </Badge>
      ) : null}
    </span>
  );
}
