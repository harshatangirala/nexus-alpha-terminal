import { expect, test } from "@playwright/test";
import { command, openTerminal } from "./helpers";

const H = { "X-Nexus-Client": "web" };

test("portfolio, risk, quant lab and backtest (simulated data)", async ({ page, request }) => {
  test.setTimeout(120_000);
  const name = `E2E ${Date.now()}`;
  const { id } = await (await request.post("/api/v1/portfolios", { data: { name }, headers: H })).json();
  for (const [key, qty, price] of [["dhan:NSE_EQ:2885", "10", "1300"], ["dhan:NSE_EQ:11536", "4", "3100"], ["dhan:INX_EQ:10000025", "2", "210"]]) {
    expect((await request.post(`/api/v1/portfolios/${id}/transactions`, { data: { date: "2026-06-01", key, kind: "BUY", qty, price, fees: "15" }, headers: H })).status()).toBe(201);
  }
  await openTerminal(page);
  await command(page, "PORTFOLIO");
  const pf = page.getByTestId("portfolio-panel");
  await pf.getByLabel("Portfolio", { exact: true }).selectOption({ label: `${name} (3)` });
  await expect(pf.getByTestId("pf-value")).toContainText("₹", { timeout: 20_000 });
  await expect(pf.locator(".pf-table .tr[role=row]")).toHaveCount(3);
  await expect(pf).toContainText("XIRR");
  await pf.getByRole("radio", { name: "Broker (read-only)" }).click();
  await expect(pf.getByTestId("broker-view")).toContainText("Read-only");

  await command(page, "RISK");
  const rk = page.getByTestId("risk-panel");
  await rk.getByLabel("Risk portfolio").selectOption({ label: name });
  await expect(rk).toContainText("Historical VaR", { timeout: 30_000 });
  await expect(rk).toContainText("Equities -10%");

  await command(page, "QUANT");
  const q = page.getByTestId("quant-panel");
  await q.getByRole("button", { name: "Run analysis" }).click();
  await expect(q.getByRole("table", { name: "Correlation matrix" })).toBeVisible({ timeout: 30_000 });
  await expect(q).toContainText("Benjamini-Hochberg");

  await command(page, "BACKTEST");
  const bt = page.getByTestId("backtest-panel");
  await bt.getByLabel("Walk-forward").check();
  await bt.getByRole("button", { name: "Run backtest" }).click();
  await expect(bt.locator(".bt-metrics")).toContainText("Walk-fwd OOS", { timeout: 30_000 });
  await expect(bt).toContainText("survivorship");
  await page.screenshot({ path: "../../docs/screenshots/backtest-quant-1920x1080.png" });
});
