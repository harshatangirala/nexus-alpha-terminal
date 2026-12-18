// Capture a screenshot of a running NEXUS instance with the locally installed Edge.
// Usage: node scripts/screenshot.mjs <url> <out.png> [width] [height] [waitMs]
import { chromium } from "@playwright/test";

const [url = "http://127.0.0.1:8730", out = "shot.png", w = "1440", h = "900", wait = "2500"] = process.argv.slice(2);
const browser = await chromium.launch({ channel: "msedge" });
const page = await browser.newPage({ viewport: { width: Number(w), height: Number(h) }, colorScheme: "dark" });
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
await page.goto(url);
await page.waitForTimeout(Number(wait));
await page.screenshot({ path: out });
await browser.close();
console.log(`saved ${out}${errors.length ? `\nconsole errors:\n- ${errors.join("\n- ")}` : "\nno console errors"}`);
