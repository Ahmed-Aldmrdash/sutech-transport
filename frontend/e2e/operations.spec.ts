import { expect, test } from "@playwright/test";
import { expectNoSidewaysScroll, isPhone, signIn, unfoldMenu, watchForErrors } from "./helpers";

/** Phase 8: the Transportation office's operations pages. */

test.beforeEach(async ({ page }) => {
  await signIn(page, "TRN-1001");
  await page.waitForURL(/\/en\/admin$/);
});

test("the overview shows what waits for the office", async ({ page }) => {
  const errors = watchForErrors(page);
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Waiting for you" })).toBeVisible();
  await page.getByRole("link", { name: /New requests/ }).click();
  await page.waitForURL(/\/en\/admin\/requests$/);
  await expectNoSidewaysScroll(page);
  expect(errors).toEqual([]);
});

test("a line opens its students, and a student their guardian", async ({ page }) => {
  const errors = watchForErrors(page);
  if (isPhone(page)) await page.getByRole("button", { name: "Open menu" }).click();
  await unfoldMenu(page);
  await page
    .getByRole("link", { name: /^Lines$/ })
    .filter({ visible: true })
    .click();
  await expect(page.getByRole("heading", { level: 1, name: "Lines" })).toBeVisible();
  await page.getByRole("link", { name: "Line 7 · El Shorouk" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Line 7 · El Shorouk" })).toBeVisible();
  await page.getByLabel(/Find a student/).fill("240100102");
  await page.getByRole("link", { name: "Seif Hossam Lotfy" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Seif Hossam Lotfy" })).toBeVisible();
  await expect(page.getByText("Uses the app")).toBeVisible();
  await expect(page.getByRole("link", { name: /Call Hossam Lotfy/ })).toBeVisible();
  await expectNoSidewaysScroll(page);
  expect(errors).toEqual([]);
});

test("students are found by university ID", async ({ page }) => {
  await page.goto("/en/admin/students");
  await page.getByLabel("Search").fill("240100101");
  await expect(page.getByRole("link", { name: "Ziad Tamer Nour" })).toBeVisible();
  await expect(page.getByText("No seat")).toBeVisible();
  await expectNoSidewaysScroll(page);
});

test("attendance, the live map and the buses open", async ({ page }) => {
  const errors = watchForErrors(page);
  // From the menu (no line in the address) it opens on the first line, not on an error.
  await page.goto("/en/admin/attendance");
  await expect(page.getByLabel("Line", { exact: true })).toHaveValue("ln_01_1");
  await expect(
    page.getByText("No buses this day").or(page.locator("main tbody tr, main li").first()),
  ).toBeVisible();
  await expect(page.getByText("Something went wrong")).toHaveCount(0);
  await page.goto("/en/admin/attendance?line=ln_07");
  await expect(page.getByRole("heading", { level: 1, name: "Attendance" })).toBeVisible();
  await expect(page.getByLabel("Line", { exact: true })).toHaveValue("ln_07");
  await page.goto("/en/admin/tracking");
  await expect(page.getByRole("region", { name: "Map of every bus on the road" })).toBeVisible();
  await expect(page.getByRole("button", { name: /Line 7 · El Shorouk/ })).toBeVisible();
  await page.getByRole("button", { name: /Line 7 · El Shorouk/ }).click();
  await expect(page.getByRole("link", { name: "Who rode" })).toBeVisible();
  await page.goto("/en/admin/buses");
  await expect(page.getByRole("heading", { level: 1, name: "Buses & drivers" })).toBeVisible();
  await expectNoSidewaysScroll(page);
  expect(errors).toEqual([]);
});

test("the office adds a line and merges part of another into it", async ({ page }) => {
  const errors = watchForErrors(page);
  await page.goto("/en/admin/lines");
  await page.getByRole("link", { name: "New line" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "New line" })).toBeVisible();
  await page.getByLabel("Line number").fill("90");
  await page.getByLabel("Bus type").selectOption("large_bus");
  await page.getByLabel("Name in Arabic", { exact: true }).first().fill("خط تجربة");
  await page.getByLabel("Name in English", { exact: true }).first().fill("Test line");
  await page.getByLabel("Plate").fill("ت ج ر 1234");
  await page.getByLabel("Driver's name in Arabic").fill("سواق تجربة");
  await page.getByLabel("Driver's name in English").fill("Test Driver");
  await page.getByLabel("Driver's mobile").fill("01000009001");
  const times = ["07:40", "07:55"];
  for (const [index, time] of times.entries()) {
    await page.getByLabel(`Stop ${index + 1}: pick-up`).fill(time);
  }
  const arabic = page.getByRole("list").getByLabel("Name in Arabic");
  const english = page.getByRole("list").getByLabel("Name in English");
  await arabic.nth(0).fill("محطة أ");
  await english.nth(0).fill("Stop A");
  await arabic.nth(1).fill("محطة ب");
  await english.nth(1).fill("Stop B");
  await page.getByRole("button", { name: "Save the line" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Line 90 · Test line" })).toBeVisible();

  await page.goto("/en/admin/lines/merge?from=ln_07");
  await page.getByLabel("Into").selectOption({ label: "Line 90 · Test line" });
  await page.getByText("Some stops").click();
  await page.getByText(/^2\. El Shams Square/).click();
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByText(/Everyone fits/)).toBeVisible();
  await expectNoSidewaysScroll(page);
  await page.getByRole("button", { name: "Merge", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Merge", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Line 90 · Test line" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "El Shams Square" }).first()).toBeVisible();
  expect(errors).toEqual([]);
});
