import { expect, test } from "@playwright/test";
import { command, openTerminal } from "./helpers";

test("closing auction monitor: simulated IEP, imbalance, depth and indicative index closes", async ({ page }) => {
  await openTerminal(page);
  await command(page, "AUCTION");
  const p = page.getByTestId("auction-panel");
  await expect(p).toContainText("IEP", { timeout: 15_000 });
  await expect(p.locator("[data-status]").first()).toHaveAttribute("data-status", "SIMULATED");
  await expect(p.locator(".lad-row")).toHaveCount(6);                       // header + 5 levels
  await expect(p).toContainText("NIFTY 50");
  await expect(p.getByRole("img", { name: /Indicative equilibrium price/ })).toBeVisible();
  await expect(p.locator(".panel-foot")).toContainText("Simulated closing auction");
  await page.waitForTimeout(400);
  await page.screenshot({ path: "../../docs/screenshots/closing-auction-1920x1080.png" });
});
