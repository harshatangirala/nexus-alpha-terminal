import { expect, test, type Page } from "@playwright/test";

async function command(page: Page, cmd: string) {
  await page.keyboard.press("Control+k");
  await page.keyboard.type(cmd);
  await expect(page.getByTestId("palette").locator("li.on")).toContainText(cmd);
  await page.keyboard.press("Enter");
}

test("screener filters/saves; technicals and company follow the selection", async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto("/");
  await expect(page.getByTestId("mode-badge")).toHaveText(/DEMO/);

  await command(page, "SCREENER");
  const sc = page.getByTestId("screener-panel");
  await expect(sc.locator(".tr[role=row]")).toHaveCount(50, { timeout: 30_000 });
  await expect(sc.locator(".panel-foot")).toContainText("coverage 50/50");

  await sc.getByLabel("RSI 14 min").fill("55");
  const filtered = await sc.locator(".tr[role=row]").count();
  expect(filtered).toBeLessThan(50);
  for (const txt of await sc.locator(".tr[role=row] .td:nth-child(8)").allTextContents()) expect(Number(txt)).toBeGreaterThanOrEqual(55);

  await sc.getByLabel("Screen name").fill("rsi-55");
  await sc.getByRole("button", { name: "Save" }).click();
  await expect(sc.getByLabel("Saved screens").locator("option", { hasText: "rsi-55" })).toHaveCount(1);
  await sc.getByRole("button", { name: "Reset" }).click();
  await expect(sc.locator(".tr[role=row]")).toHaveCount(50);

  const first = sc.locator(".tr[role=row]").first();
  const symbol = (await first.locator("b").textContent())!.trim();
  await first.click();

  await command(page, "TECHNICALS");
  const tech = page.getByTestId("technicals-panel");
  await expect(tech.locator(".sym")).toHaveText(symbol);
  await expect(tech).toContainText("RSI (14, Wilder)");
  await expect(tech).toContainText("LIVE mode only");

  await command(page, "COMPANY");
  const co = page.getByTestId("company-panel");
  await expect(co.locator(".sym")).toHaveText(symbol);
  await expect(co).toContainText("SIMULATED FUNDAMENTALS");
  await expect(co.locator(".shp > div")).toHaveCount(4);
  await page.waitForTimeout(600);
  await page.screenshot({ path: "../../docs/screenshots/screener-research-1920x1080.png" });
});
