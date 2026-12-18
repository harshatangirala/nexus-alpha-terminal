import { expect, test } from "@playwright/test";
import { command, openTerminal } from "./helpers";

test("paper trading with journal, signal rules and the opt-in analyst", async ({ page }) => {
  test.setTimeout(90_000);
  await openTerminal(page);
  await command(page, "PAPER");
  const pp = page.getByTestId("paper-panel");
  await expect(pp).toContainText("PAPER");
  await pp.getByLabel("Paper quantity").fill("2");
  await pp.getByRole("button", { name: "Place paper order" }).click();
  await expect(pp.locator(".paper-orders .tr").first()).toContainText("FILLED", { timeout: 15_000 });
  await expect(pp.locator(".pf-table .tr:not(.thead)").first()).toContainText("2");
  await pp.getByLabel("Journal entry").fill("Testing the paper flow");
  await pp.getByRole("button", { name: "Add note" }).click();
  await expect(pp.locator(".notes")).toContainText("Testing the paper flow");

  await command(page, "SIGNALS");
  const sg = page.getByTestId("signals-panel");
  await sg.getByLabel("Signal kind").selectOption("rsi_below");
  await sg.getByLabel("Signal level").fill("99");
  await sg.getByRole("button", { name: "Add rule" }).click();
  await expect(sg.locator(".sig-table .tr")).toHaveCount(1);
  await sg.getByRole("button", { name: "Evaluate now" }).click();
  await expect(sg.locator(".sig-table .tr").first()).toContainText(/condition true|fired/, { timeout: 15_000 });
  await expect(sg).toContainText("not configured");

  await command(page, "ANALYST");
  await expect(page.getByTestId("analyst-panel")).toContainText("ANTHROPIC_API_KEY");
  await page.screenshot({ path: "../../docs/screenshots/paper-signals-1920x1080.png" });
});
