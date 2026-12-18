import { expect, type Page } from "@playwright/test";

/** Run a palette command and wait until it was the highlighted item. */
export async function command(page: Page, cmd: string): Promise<void> {
  await page.keyboard.press("Control+k");
  await expect(page.getByTestId("palette")).toBeVisible();
  await page.keyboard.type(cmd);
  await expect(page.getByTestId("palette").locator("li.on")).toContainText(cmd);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("palette")).toHaveCount(0);
}

export async function openTerminal(page: Page, width = 1920, height = 1080): Promise<void> {
  await page.setViewportSize({ width, height });
  await page.goto("/");
  await expect(page.getByTestId("mode-badge")).toHaveText(/DEMO/);
}
