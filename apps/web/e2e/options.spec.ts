import { expect, test } from "@playwright/test";

test("options lab: chain, click-to-leg, preset payoff", async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto("/");
  await expect(page.getByTestId("mode-badge")).toHaveText(/DEMO/);
  await page.keyboard.press("Control+k");
  await page.keyboard.type("OPTIONS");
  await page.keyboard.press("Enter");

  const chain = page.getByTestId("options-panel");
  await expect(chain.locator(".oc-row.atm")).toBeVisible({ timeout: 15_000 });
  await expect(chain).toContainText("PCR OI");
  await expect(chain.locator(".oc-row[data-strike]")).toHaveCount(31);          // ±15 strikes around ATM

  // Click the ATM call price -> a BUY leg appears in the analytics panel.
  await chain.locator(".oc-row.atm .ltp").first().click();
  const analytics = page.getByTestId("options-analytics-panel");
  await expect(analytics.getByTestId("strategy-legs").locator(".leg")).toHaveCount(1);
  await expect(analytics.locator(".side.buy")).toBeVisible();
  await expect(analytics).toContainText("Max profit");
  await expect(analytics).toContainText("Unlimited");                           // long call

  // Preset replaces the legs with a defined-risk iron condor.
  await analytics.getByRole("button", { name: "Iron condor" }).click();
  await expect(analytics.getByTestId("strategy-legs").locator(".leg")).toHaveCount(4);
  await expect(analytics.locator(".opt-summary")).toContainText("Net credit");
  await expect(analytics.locator(".opt-summary")).not.toContainText("Unlimited");
  await expect(analytics.locator("svg[aria-label='Strategy payoff chart']")).toBeVisible();
  await page.waitForTimeout(800);
  await page.screenshot({ path: "../../docs/screenshots/options-lab-1920x1080.png" });
});
