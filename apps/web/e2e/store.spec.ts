import { expect, test } from "@playwright/test";
import { command, openTerminal } from "./helpers";

test("backfill job fills the local store and the full-catalog screener reads it", async ({ page }) => {
  await openTerminal(page);
  await command(page, "ADMIN");
  const store = page.getByTestId("store-section");
  await expect(store).toContainText("Daily-candle store");
  await store.getByRole("button", { name: "Backfill US curated (10)" }).click();
  await expect(store.locator(".jobs .tr:not(.thead)").first()).toContainText("done", { timeout: 60_000 });
  await expect(store.locator(".jobs .tr:not(.thead)").first()).toContainText("10/10");

  await command(page, "SCREENER");
  const sc = page.getByTestId("screener-panel");
  await sc.getByRole("radio", { name: "US all (store)" }).click();
  await expect(sc.locator(".tr[role=row]")).toHaveCount(10, { timeout: 15_000 });
  await expect(sc.locator(".panel-foot")).toContainText("stored");
  await expect(sc.locator(".panel-foot")).toContainText("End-of-day metrics from the local store");
});
