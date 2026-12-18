import { expect, test, type Page } from "@playwright/test";

const SHOTS = "../../docs/screenshots";

async function ready(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("mode-badge")).toHaveText(/DEMO/);
  await expect(page.getByTestId("watchlist-panel").locator(".tr.sel")).toBeVisible();
  await expect(page.getByTestId("chart-panel").locator("canvas").first()).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    if (!sessionStorage.getItem("e2e-init")) {
      localStorage.clear();
      sessionStorage.setItem("e2e-init", "1");
    }
  });
});

test("home desk loads with honest labels, the ticker and the new tiles", async ({ page }) => {
  await ready(page);
  await expect(page.getByTestId("ribbon")).toContainText("NIFTY 50");
  await expect(page.getByTestId("ribbon")).toContainText("SIM");
  await expect(page.getByTestId("chart-symbol")).toHaveText("RELIANCE");
  await expect(page.getByTestId("news-panel")).toContainText("DEMO FEED");
  await expect(page.getByTestId("movers-panel").locator(".tr[role=row]").first()).toBeVisible();
  await expect(page.getByTestId("strategies-mini")).toContainText("Today");
  await expect(page.getByTestId("live-alerts-mini")).toBeVisible();
  await expect(page.getByTestId("tile-desk").locator(".tile-box")).toHaveCount(6);
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${SHOTS}/home-desk-1440x900.png` });
});

test("every page opens from the navigation bar", async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await ready(page);
  const pages: [string, string][] = [["equities", "chart-panel"], ["options", "options-panel"], ["futures", "commodities-panel"],
    ["strategies", "strategies-panel"], ["alerts", "live-alerts-panel"], ["lab", "lab-panel"], ["economy", "economy-panel"],
    ["portfolio", "paper-panel"], ["data", "health-panel"]];
  for (const [id, testid] of pages) {
    await page.getByTestId(`nav-${id}`).click();
    await expect(page.getByTestId(testid).first()).toBeVisible({ timeout: 15_000 });
    await page.waitForTimeout(id === "strategies" || id === "economy" || id === "options" ? 2500 : 600);
    await page.screenshot({ path: `${SHOTS}/page-${id}-1920x1080.png` });
  }
  await expect(page.getByTestId("strategies-panel")).toHaveCount(0);
  await page.getByTestId("nav-strategies").click();
  await expect(page.getByTestId("strategies-panel").locator(".strat-table .tr[role=row]")).toHaveCount(13);
  await expect(page.getByTestId("strategies-panel")).toContainText("Paper trading only");
});

test("command palette selects an instrument into the linked chart", async ({ page }) => {
  await ready(page);
  await page.keyboard.press("Control+k");
  await expect(page.getByTestId("palette")).toBeVisible();
  await page.keyboard.type("TCS NSE");
  await expect(page.getByTestId("palette").locator("li.on")).toContainText("TCS");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("chart-symbol")).toHaveText("TCS");
  await expect(page.getByTestId("watchlist-panel").locator(".tr.sel")).toContainText("TCS");

  // Each opening starts empty (no stale query to prepend to fast typing); an exact command name ranks first.
  await page.keyboard.press("Control+k");
  await page.keyboard.type("NEWS");
  await page.keyboard.press("Escape");
  await page.keyboard.press("Control+k");
  await expect(page.getByLabel("Command or instrument")).toHaveValue("");
  await page.keyboard.type("CHART");
  await expect(page.getByTestId("palette").locator("li").first()).toHaveClass(/on/);
  await expect(page.getByTestId("palette").locator("li").first()).toContainText("Focus the chart");
  await page.keyboard.press("Escape");
});

test("order commands are refused - the terminal is read-only", async ({ page }) => {
  await ready(page);
  await page.keyboard.press("Control+k");
  await page.keyboard.type("BUY RELIANCE 10");
  await expect(page.getByTestId("palette")).toContainText("Order entry is not available");
  const res = await page.request.post("/api/v1/orders", { data: {}, headers: { "X-Nexus-Client": "web" } });
  expect([404, 405]).toContain(res.status());
});

test("chart timeframe switch requests the new interval", async ({ page }) => {
  await ready(page);
  const req = page.waitForRequest((r) => r.url().includes("/api/v1/candles") && r.url().includes("interval=60"));
  await page.getByTestId("chart-panel").getByRole("radio", { name: "1h" }).click();
  await req;
  await expect(page.getByTestId("chart-panel").getByRole("radio", { name: "1h" })).toHaveAttribute("aria-checked", "true");
});

test("price alert fires on simulated data, is labelled, and can be acknowledged", async ({ page }) => {
  await ready(page);
  await page.getByTestId("nav-alerts").click();
  const alerts = page.getByTestId("alerts-panel");
  await alerts.getByRole("radio", { name: "+ New" }).click();
  const form = page.getByTestId("alert-form");
  await form.locator("select").selectOption("price_above");
  await form.getByLabel("Threshold").fill("1");
  await form.getByRole("button", { name: "Create alert" }).click();
  await expect(page.locator(".toast.alert")).toContainText("[SIMULATED] Alert: RELIANCE", { timeout: 15_000 });
  await alerts.getByRole("radio", { name: /Inbox/ }).click();
  await expect(alerts.locator(".event").first()).toContainText("RELIANCE above 1");
  await alerts.getByRole("button", { name: "Acknowledge" }).first().click();
  await expect(alerts.locator(".event.acked").first()).toBeVisible();
});

test("home tiles: add, remove, collapse, maximise, max six, persist and reset", async ({ page }) => {
  await ready(page);
  const desk = page.getByTestId("tile-desk");
  await expect(desk.locator(".tile-box")).toHaveCount(6);
  await expect(page.getByTestId("add-tile")).toBeDisabled();                      // six is the maximum
  await page.getByRole("button", { name: "Remove News" }).click();
  await expect(page.getByTestId("news-panel")).toHaveCount(0);
  await page.getByTestId("add-tile").selectOption({ label: "Sector heatmap" });
  await expect(page.getByTestId("heatmap-panel").locator(".tile").first()).toBeVisible();
  await page.getByRole("button", { name: "Collapse Top movers" }).click();
  await expect(page.getByTestId("movers-panel")).toHaveCount(0);
  await expect(page.locator(".tray")).toContainText("Top movers");
  await page.getByRole("button", { name: "Maximise Chart" }).click();
  await expect(desk.locator(".tile-box")).toHaveCount(1);
  await page.getByRole("button", { name: "Restore Chart" }).click();
  const saved = await page.evaluate(() => localStorage.getItem("nexus.home.v1"));
  expect(saved).toContain('"type":"heatmap"');
  await page.reload();
  await expect(page.getByTestId("heatmap-panel")).toBeVisible();
  await page.getByRole("button", { name: "Reset layout" }).click();
  await expect(page.getByTestId("news-panel")).toBeVisible();
  await expect(desk.locator(".tile-box")).toHaveCount(6);
});

for (const [w, h] of [[1920, 1080], [2560, 1080]] as const) {
  test(`renders without overflow at ${w}x${h}`, async ({ page }) => {
    await page.setViewportSize({ width: w, height: h });
    await ready(page);
    await page.waitForTimeout(1500);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth || document.documentElement.scrollHeight > window.innerHeight);
    expect(overflow).toBe(false);
    await page.screenshot({ path: `${SHOTS}/command-centre-${w}x${h}.png` });
  });
}
