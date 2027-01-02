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

test("the office adds a line and moves a stop into it", async ({ page }) => {
  const errors = watchForErrors(page);
  await page.goto("/en/admin/lines");
  await page.getByRole("link", { name: "New line" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "New line" })).toBeVisible();
  // Saving an empty form points at what's missing.
  await page.getByRole("button", { name: "Save line" }).click();
  await expect(page.getByText("Fill this in.").first()).toBeVisible();
  const fields: [RegExp, string][] = [
    [/^Line code/, "99"],
    [/^Line name \(Arabic\)/, "خط تجريبي"],
    [/^Line name \(English\)/, "Trial line"],
    [/^Line seats/, "60"],
  ];
  for (const [label, value] of fields) await page.getByLabel(label).fill(value);
  for (const [number, time] of [
    [1, "06:40"],
    [2, "07:05"],
  ] as const) {
    const stop = page.getByRole("group", { name: `Stop ${number}` });
    await stop.getByLabel(/^Pick-up time/).fill(time);
    await stop.getByLabel(/^Stop name \(Arabic\)/).fill(`محطة ${number}`);
    await stop.getByLabel(/^Stop name \(English\)/).fill(`Trial stop ${number}`);
  }
  await expectNoSidewaysScroll(page);
  await page.getByRole("button", { name: "Save line" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Line 99 · Trial line" })).toBeVisible();
  // Its buses are picked later, from the bookings.
  await expect(page.getByRole("heading", { name: "Line buses (0)" })).toBeVisible();

  // A line with subscribers isn't deleted: the dialog offers to merge it instead.
  await page.goto("/en/admin/lines/ln_07");
  await page.getByRole("button", { name: "Delete line" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/Type the line code/).fill("7");
  await dialog.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(dialog.getByText("This line has subscribers.")).toBeVisible();
  await dialog.getByRole("link", { name: "Merge it" }).click();

  await expect(page.getByRole("heading", { level: 1, name: "Merge two lines" })).toBeVisible();
  await expect(page.getByLabel(/^Move from/)).toHaveValue("ln_07");
  const into = page.getByLabel(/^Into/);
  const added = await into.locator("option", { hasText: "Line 99" }).getAttribute("value");
  await into.selectOption(added ?? "");
  await page.getByLabel("Some stops only").check();
  await page.getByRole("checkbox").first().check();
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByText("Students moving", { exact: true })).toBeVisible();
  await expectNoSidewaysScroll(page);
  await page.getByRole("button", { name: "Merge", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Merge", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Line 99 · Trial line" })).toBeVisible();
  await expectNoSidewaysScroll(page);
  expect(errors).toEqual([]);
});

test("bookings decide the buses: the plan, a line's buses and a request to Abu El Hol", async ({
  page,
}) => {
  const errors = watchForErrors(page);
  await page.goto("/en/admin/planning");
  await expect(page.getByRole("heading", { level: 1, name: "Bus planning" })).toBeVisible();
  await expect(page.getByRole("heading", { name: /settings$/ })).toBeVisible();
  await expectNoSidewaysScroll(page);

  await page.goto("/en/admin/lines/ln_07");
  await expect(page.getByRole("heading", { name: "Line seats and times" })).toBeVisible();
  await page.getByLabel(/^Line seats/).fill("1");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText(/Seats can't go below/)).toBeVisible();
  await expect(page.getByRole("heading", { name: /^Line buses/ })).toBeVisible();
  await expectNoSidewaysScroll(page);

  await page.goto("/en/admin/fleet-requests");
  await page.getByRole("button", { name: "New request" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/^Large bus/).fill("2");
  await dialog.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("heading", { level: 1, name: /^Request FLT-/ })).toBeVisible();
  await expect(page.getByText("Waiting for Abu El Hol").first()).toBeVisible();
  await expectNoSidewaysScroll(page);
  expect(errors).toEqual([]);
});
