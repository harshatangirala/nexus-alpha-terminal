import { expect, test } from "@playwright/test";
import { command, openTerminal } from "./helpers";

test("macro lab, economic calendar and fixed income (simulated in DEMO)", async ({ page }) => {
  await openTerminal(page);

  await command(page, "MACROLAB");
  const lab = page.getByTestId("macrolab-panel");
  await expect(lab.getByTestId("macro-latest")).toContainText("%", { timeout: 15_000 });       // DGS10 in percent
  await expect(lab.locator("[data-status]").first()).toHaveAttribute("data-status", "SIMULATED");
  const dgs10 = await lab.getByTestId("macro-latest").textContent();
  await lab.getByRole("button", { name: "US CPI, all urban consumers (SA)" }).click();
  await expect(lab.getByRole("radio", { name: "YoY %" })).toHaveAttribute("aria-checked", "true");   // CPI defaults to YoY
  await expect(lab.getByTestId("macro-latest")).not.toHaveText(dgs10 ?? "", { timeout: 10_000 });  // CPI series loaded
  await expect(lab.getByTestId("macro-latest")).toContainText("%");
  const before = await lab.getByTestId("macro-latest").textContent();
  await lab.getByLabel("Vintage date").fill("2026-06-01");
  await expect(lab.locator(".opt-summary")).not.toContainText(before ?? "never", { timeout: 10_000 });  // older vintage, older latest
  await lab.getByRole("button", { name: "Latest data" }).click();
  await expect(lab.getByTestId("macro-latest")).toHaveText(before ?? "");

  await command(page, "CALENDAR");
  const cal = page.getByTestId("calendar-panel");
  await expect(cal).toContainText("Employment Situation");
  await expect(cal.locator(".cal-day.today, .cal-day:not(.past)").first()).toBeVisible();

  await command(page, "CURVE");
  const fi = page.getByTestId("curve-panel");
  await expect(fi.locator(".curve-table .tr:not(.thead)")).toHaveCount(11);
  await expect(fi).toContainText("2s10s");
  await expect(fi.getByRole("img", { name: /yield curve/ })).toBeVisible();
  await page.waitForTimeout(400);
  await page.screenshot({ path: "../../docs/screenshots/macro-fixed-income-1920x1080.png" });
});
