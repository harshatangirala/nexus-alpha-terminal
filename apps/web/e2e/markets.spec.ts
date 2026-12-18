import { expect, test } from "@playwright/test";
import { command, openTerminal } from "./helpers";

test("market pages, futures board, holdings and tick replay", async ({ page }) => {
  test.setTimeout(90_000);
  await openTerminal(page);
  await command(page, "INDIA");
  const inn = page.getByTestId("market-IN");
  await expect(inn).toContainText("NIFTY 50");
  await expect(inn.getByRole("img", { name: /advancing/ })).toBeVisible();
  await expect(inn.locator(".two-col .tr[role=row]")).toHaveCount(10);

  await command(page, "FUTURES");
  const fut = page.getByTestId("futures-panel");
  await expect(fut.locator(".fut-table .tr[role=row]")).toHaveCount(3);
  await fut.getByRole("radio", { name: "BANKNIFTY" }).click();
  await expect(fut).toContainText(/Contracts: (Dhan instrument master|calendar rule)/);

  await command(page, "FLOWS");
  await expect(page.getByTestId("flows-panel")).toContainText("not daily FII/DII flows");

  await command(page, "REPLAY");
  const rp = page.getByTestId("replay-panel");
  await rp.getByRole("button", { name: "Start recording watchlist" }).click();
  await expect(rp.getByRole("button", { name: /Recording watchlist/ })).toBeVisible();
  await expect(rp.locator(".panel-foot")).toContainText(/[1-9][0-9,]* ticks stored/, { timeout: 40_000 });
  await page.screenshot({ path: "../../docs/screenshots/markets-futures-1920x1080.png" });
});
