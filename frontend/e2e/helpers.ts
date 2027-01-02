import { expect, type Page } from "@playwright/test";

/** Map tiles come from the internet; one that fails to load is not an app error. */
const TILE_HOST = "tile.openstreetmap.org";

/** Fails the test on any uncaught error or console error on the page. */
export function watchForErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error" && !message.location().url.includes(TILE_HOST)) {
      errors.push(message.text());
    }
  });
  return errors;
}

export async function expectNoSidewaysScroll(page: Page) {
  // On a phone a too-wide page widens the layout viewport (innerWidth grows with it), so
  // compare with the device's own width, not innerWidth.
  const width = page.viewportSize()?.width ?? 0;
  const overflow = await page.evaluate(
    (deviceWidth) =>
      document.documentElement.scrollWidth - Math.min(deviceWidth, window.innerWidth),
    width,
  );
  expect(overflow, "the page must never scroll sideways").toBeLessThanOrEqual(0);
}

export function isPhone(page: Page): boolean {
  return (page.viewportSize()?.width ?? 0) < 1024;
}

/** Mock mode shows each new code on the code step, in place of the SMS. */
export async function shownCode(page: Page): Promise<string> {
  const text = await page.getByText(/(Demo code|رمز التجربة): \d+/).textContent();
  return /\d{4,6}/.exec(text ?? "")?.[0] ?? "";
}

/** A code that is certainly not the right one. */
export function wrongCodeFor(code: string, salt: number): string {
  return code.replace(/^\d/, (digit) => String((Number(digit) + salt) % 10));
}

export async function requestCode(page: Page, identifier: string) {
  await page.getByLabel("University ID, staff ID or phone").fill(identifier);
  await page.getByRole("button", { name: "Send code" }).click();
}

/** Signs in through the real screens: ID → code (auto-submits when complete). */
export async function signIn(page: Page, identifier: string, path = "/en/login") {
  await page.goto(path);
  await requestCode(page, identifier);
  await expect(page.getByRole("heading", { name: "Enter the code" })).toBeVisible();
  await page.getByLabel("One-time code").fill(await shownCode(page));
}

/** The mock keeps its data in this browser, so the next role signs in on the same page. */
export async function switchTo(page: Page, identifier: string) {
  // A /me check still in flight would save the session again after it is removed.
  await page.waitForLoadState("networkidle").catch(() => undefined);
  await page.evaluate(() => localStorage.removeItem("sut.session"));
  await page.context().clearCookies();
  await signIn(page, identifier);
}

/** Opens every folded group of the main menu (an office's long menu folds its groups). */
export async function unfoldMenu(page: Page) {
  const menu = page.getByRole("navigation", { name: "Main navigation" }).filter({ visible: true });
  const folded = menu.locator('button[aria-expanded="false"]');
  while ((await folded.count()) > 0) await folded.first().click();
}

/**
 * Sunday 15 Nov 2026, 07:30 in Cairo: a school morning with line 7 about to leave. The mock
 * server runs in the page, so pinning the page's clock makes the crew's trips the same at
 * whatever hour the tests run (the return trip takes over in the afternoon).
 */
export async function atSchoolMorning(page: Page) {
  await page.clock.setSystemTime(new Date("2026-11-15T05:30:00Z"));
}

/** Picks a day ("YYYY-MM-DD") in the app's own date picker. */
export async function pickDate(page: Page, label: string, day: string) {
  await page.getByRole("button", { name: label, exact: true }).click();
  const picker = page.getByRole("dialog", { name: label });
  await picker.getByRole("combobox", { name: "Year" }).selectOption(day.slice(0, 4));
  await picker
    .getByRole("combobox", { name: "Month" })
    .selectOption(String(Number(day.slice(5, 7))));
  await picker.locator(`[data-day="${day}"]`).click();
}
