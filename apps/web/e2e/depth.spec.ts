import { expect, test } from "@playwright/test";

test("market depth: ladder, metrics, 200 levels, slippage, heatmap", async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto("/");
  await expect(page.getByTestId("mode-badge")).toHaveText(/DEMO/);
  await page.keyboard.press("Control+k");
  await page.keyboard.type("DEPTH");
  await page.keyboard.press("Enter");

  const panel = page.getByTestId("depth-panel");
  await expect(panel.locator(".lad-row:not(.lad-head)")).toHaveCount(20, { timeout: 15_000 });
  await expect(panel.locator(".opt-summary")).toContainText("bps");
  await expect(panel).toContainText("Displayed depth only");
  await expect(panel.locator(".slip-form")).toContainText("VWAP");

  await panel.getByRole("radio", { name: "200 (Pro)" }).click();
  await expect(panel.locator(".lad-row:not(.lad-head)")).toHaveCount(200, { timeout: 10_000 });
  await page.waitForTimeout(3000);                       // let the local heatmap history accumulate
  await expect(panel.locator("canvas[aria-label^='Liquidity heatmap']")).toBeVisible();
  await page.screenshot({ path: "../../docs/screenshots/market-depth-1920x1080.png" });
});
