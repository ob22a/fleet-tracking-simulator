// Layout stability check in a real browser at several window sizes.
//
// Fails when the page layout moves on its own (a panel, the map or the page getting wider and narrower while
// nobody touches anything), when the page itself grows scrollbars, or on ANY console error or warning.
// Scrollbars are left visible (Playwright hides them by default), because a scrollbar that appears and
// disappears is the classic cause of a layout that keeps jumping.
//
//   SIM_URL=http://127.0.0.1:8099 node layout.mjs
//
// Needs a running simulator with at least one route (run scenario.mjs first, or import a network file).
import { chromium } from "playwright-core";

const BASE = process.env.SIM_URL ?? "http://127.0.0.1:8099";
const VIEWPORTS = (process.env.VIEWPORTS ?? "1024x700,1280x720,1366x768,900x800,800x600,1600x960").split(",")
  .map((v) => v.split("x").map(Number));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  (${detail})` : ""}`);
};
const browser = await chromium.launch({
  executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
  ignoreDefaultArgs: ["--hide-scrollbars"],
  args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"],
});

/** Watch the size of the main parts of the layout; returns what changed after `since`. */
const WATCH = ["body", ".app", ".topbar", ".sidebar", ".tab-body", ".main", ".maplibregl-canvas"];
async function stable(page, label, ms = 2500) {
  const t0 = await page.evaluate(() => performance.now());
  await page.waitForTimeout(ms);
  const r = await page.evaluate(([t0, sels]) => {
    const changes = window.__sizes.filter((x) => x[0] > t0 + 500); // settle time after the action
    const d = document.documentElement;
    const missing = sels.filter((s) => !document.querySelector(s));
    return { changes, overflow: [d.scrollWidth - d.clientWidth, d.scrollHeight - d.clientHeight], missing };
  }, [t0, WATCH]);
  const moved = [...new Set(r.changes.map((c) => `${c[1]} ${c[2]}x${c[3]}`))];
  check(`${label}: layout holds still`, moved.length === 0, moved.slice(0, 4).join(", "));
  check(`${label}: page has no scrollbars`, r.overflow[0] <= 0 && r.overflow[1] <= 0, `overflow ${r.overflow}`);
}

for (const [w, h] of VIEWPORTS) {
  const tag = `${w}x${h}`;
  const page = await browser.newPage({ viewport: { width: w, height: h } });
  const messages = [];
  page.on("pageerror", (e) => messages.push(`pageerror: ${e}`));
  page.on("console", (m) => (m.type() === "error" || m.type() === "warning") && messages.push(`${m.type()}: ${m.text().slice(0, 200)}`));
  await page.addInitScript((sels) => {
    localStorage.setItem("vsim.mode", "curate");
    localStorage.setItem("vsim.author", "layout-check");
    window.__sizes = [];
    const ro = new ResizeObserver((es) => {
      for (const e of es) window.__sizes.push([performance.now(), e.target.className || e.target.tagName,
        Math.round(e.contentRect.width), Math.round(e.contentRect.height)]);
    });
    const seen = new WeakSet();
    new MutationObserver(() => {
      for (const s of sels) for (const n of document.querySelectorAll(s)) if (!seen.has(n)) { seen.add(n); ro.observe(n); }
    }).observe(document, { childList: true, subtree: true });
  }, WATCH);
  await page.goto(BASE);
  await page.waitForFunction(() => window.__vsimMap && window.__vsimMap.getLayer("route-line"), null, { timeout: 30000 });
  await page.waitForTimeout(1500);
  await stable(page, `${tag} first load`);

  // drawing a route is where the jumping was reported
  await page.click(".subtabs [data-tab=routes]");
  await page.click("text=+ Draw route");
  const box = await page.locator(".main").boundingBox();
  for (let i = 0; i < 5; i++) {
    await page.mouse.click(box.x + box.width * (0.25 + i * 0.12), box.y + box.height * (0.55 - i * 0.05));
    await page.waitForTimeout(120);
  }
  const pts = await page.evaluate(() => document.querySelector(".draft-stats b")?.textContent);
  check(`${tag} map clicks add points while drawing`, pts === "5", `${pts} points`);
  await stable(page, `${tag} drawing a route`);
  await page.getByPlaceholder("Mexico – Meskel").fill("A rather long route name that should not push anything around");
  await page.click("text=Undo");
  await stable(page, `${tag} after undo`, 1500);
  await page.click("text=Cancel");
  for (const t of ["stops", "congestion", "buses", "network", "history", "routes"]) {
    await page.click(`.subtabs [data-tab=${t}]`);
    await stable(page, `${tag} curate ${t}`, 1500);
  }
  await page.click('[data-testid="mode-live"]');
  await stable(page, `${tag} live view`);
  for (const t of ["offline", "roads", "events", "config", "buses"]) {
    await page.click(`.sidebar .subtabs [data-tab=${t}]`);
    await stable(page, `${tag} live ${t}`, 1500);
  }
  // resize the window mid-session, as when a window is dragged or snapped to half the screen
  for (const [rw, rh] of [[Math.round(w * 0.75), h], [Math.max(640, w - 333), h - 60], [w, h]]) {
    await page.setViewportSize({ width: rw, height: rh });
    await stable(page, `${tag} resized to ${rw}x${rh}`, 2000);
  }
  await page.click(".mode-switch >> text=Curate network");
  check(`${tag} no console errors or warnings`, messages.length === 0, [...new Set(messages)].slice(0, 3).join(" | "));
  await page.close();
}
await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} layout checks passed`);
process.exit(failed.length ? 1 : 0);
