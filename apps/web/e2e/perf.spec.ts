// Soak test: 500 streaming symbols in the watchlist, measured in the real browser (Edge, via CDP).
// Runs only when asked, on its own data dir: $env:NEXUS_PERF="1"; npx playwright test  (or scripts\perf.ps1)
import { expect, test } from "@playwright/test";

const SECONDS = 30;
const N = 500;

test(`soak: ${N} streaming symbols for ${SECONDS} s`, async ({ page, request }) => {
  test.setTimeout(240_000);
  // Instrument masters load on a background thread after startup; wait until that has finished.
  await expect.poll(async () => (await (await request.get("/api/v1/providers/health")).json()).catalog.status,
    { timeout: 60_000 }).not.toBe("curated");
  const wl = (await (await request.get("/api/v1/watchlists")).json())[0];
  const keys = new Set<string>(wl.keys);
  for (const q of "ABCDEFGHIJKLMNOPRSTUVW".split("")) {
    if (keys.size >= N) break;
    const res = await (await request.get(`/api/v1/instruments/search?q=${q}%20NSE&limit=50`)).json();
    for (const i of res) if (keys.size < N) keys.add(i.key);
  }
  test.skip(keys.size < N, "needs the full instrument master in data/cache (scripts/fetch_instrument_masters.ps1)");
  for (const k of keys) if (!wl.keys.includes(k)) await request.post(`/api/v1/watchlists/${wl.id}/items`, { data: { instrument_key: k }, headers: { "X-Nexus-Client": "web" } });

  let wsFrames = 0, wsBytes = 0;
  page.on("websocket", (ws) => {
    if (!ws.url().endsWith("/ws/market")) return;
    ws.on("framereceived", (f) => { wsFrames++; wsBytes += typeof f.payload === "string" ? f.payload.length : f.payload.byteLength; });
  });
  await page.setViewportSize({ width: 1920, height: 1080 });
  const t0 = Date.now();
  await page.goto("/");
  await expect(page.getByTestId("watchlist-panel")).toContainText(`${N} symbols`, { timeout: 30_000 });
  const grid = page.getByTestId("watchlist-panel").getByRole("grid");
  await expect(grid.locator(".tr[role=row] .tag").first()).toBeVisible({ timeout: 30_000 });
  const firstQuotesMs = Date.now() - t0;
  await page.waitForTimeout(3000);                                  // warm-up

  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Performance.enable");
  const metrics = async () => Object.fromEntries((await cdp.send("Performance.getMetrics")).metrics.map((x) => [x.name, x.value]));
  const heapAfterGc = async () => { await cdp.send("HeapProfiler.collectGarbage"); return (await cdp.send("Runtime.getHeapUsage")).usedSize / 1048576; };
  const heap0 = await heapAfterGc();
  const before = await metrics();
  const framesBefore = wsFrames, bytesBefore = wsBytes;
  const m = await page.evaluate(async (seconds) => {
    const long: number[] = [];
    const obs = new PerformanceObserver((list) => list.getEntries().forEach((e) => long.push(e.duration)));
    obs.observe({ type: "longtask", buffered: false });
    let frames = 0, worst = 0, last = performance.now();
    const start = last;
    await new Promise<void>((resolve) => {
      const tick = (now: number) => {
        frames++; worst = Math.max(worst, now - last); last = now;
        if (now - start < seconds * 1000) requestAnimationFrame(tick); else resolve();
      };
      requestAnimationFrame(tick);
    });
    obs.disconnect();
    const panel = "[data-testid=watchlist-panel]";
    return { fps: frames / seconds, worstFrameMs: worst, longTasks: long.length, longTaskMs: long.reduce((a, b) => a + b, 0),
      rowCount: Number(document.querySelector(`${panel} [role=grid]`)?.getAttribute("aria-rowcount")),
      domRows: document.querySelectorAll(`${panel} .tr[role=row]`).length,
      priced: document.querySelectorAll(`${panel} .tr[role=row] .tag`).length };
  }, SECONDS);
  const after = await metrics();
  const heap1 = await heapAfterGc();
  const busy = (k: string) => Math.round(((after[k] - before[k]) / SECONDS) * 1000);   // ms of main thread per second
  const result = { ...m, firstQuotesMs, heapMB: [Number(heap0.toFixed(1)), Number(heap1.toFixed(1))],
    wsFramesPerSec: (wsFrames - framesBefore) / SECONDS, wsKiBPerSec: Math.round((wsBytes - bytesBefore) / SECONDS / 1024),
    msPerSec: { task: busy("TaskDuration"), script: busy("ScriptDuration"), layout: busy("LayoutDuration") } };
  console.log(`[perf] ${JSON.stringify(result)}`);

  expect(m.rowCount).toBe(N);
  expect(m.domRows).toBeLessThan(100);                               // windowed: only rows in view are in the DOM
  expect(m.priced).toBe(m.domRows);                                  // every rendered row has a quote status
  expect(result.wsFramesPerSec).toBeGreaterThan(0.8);                // DEMO polls once a second -> one coalesced batch/s
  // fps is reported, not asserted: Edge caps animation frames at 30 fps on battery saver. Hitches are what matter.
  expect(m.worstFrameMs).toBeLessThan(100);
  expect(m.longTaskMs / (SECONDS * 1000)).toBeLessThan(0.1);         // <10% of the window in long tasks
  expect(result.msPerSec.task).toBeLessThan(300);                    // main thread mostly idle
  expect(heap1 - heap0).toBeLessThan(2);                             // MB after GC; observed 0.6-1.0 incl. warm-up, then flattening

  // Scrolling to the end renders the last rows, with the right ARIA index.
  await grid.evaluate((el) => { el.scrollTop = el.scrollHeight; });
  await expect(grid.locator(".tr[role=row]").last()).toHaveAttribute("aria-rowindex", String(N));
});
