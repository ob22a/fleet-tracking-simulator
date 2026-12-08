// Adversarial browser checks: things a user does by accident or in a hurry.
//
// Starts its own simulator on a scratch database (port 8097 by default), then: empty network at tiny and huge
// windows, double clicks / undo past empty / leaving mid-draw, very long Amharic names, play-step-reset spam,
// offline toggling, deleting the bus being inspected, a second tab editing, and a backend restart while the
// page is open. Any console error or warning fails the run, except connection errors while the server is down.
//
//   CHROME=/usr/bin/google-chrome node adversarial.mjs
import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const PORT = Number(process.env.SIM_PORT ?? 8097);
const BASE = `http://127.0.0.1:${PORT}`;
const API = `${BASE}/api/v1`;
const ROOT = new URL("../", import.meta.url).pathname;
const PY = process.env.PYTHON ?? join(ROOT, "backend/.venv/bin/python");
const OUT = new URL("./test-results/", import.meta.url).pathname;
const work = mkdtempSync(join(tmpdir(), "vsim-adv-"));
const cfg = join(work, "sim.yaml");
writeFileSync(cfg, `simulation:\n  seed: 7\n  tickSeconds: 2\n  timeScale: 1\n  autoStart: true\ningest:\n  enabled: false\n` +
  `server:\n  host: 127.0.0.1\n  port: ${PORT}\nstore:\n  url: sqlite:///${work}/adv.db\n`);
const { corridors } = JSON.parse(readFileSync(new URL("./fixtures/addis-corridors.json", import.meta.url)));

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  (${detail})` : ""}`);
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function api(method, path, body, author = "tester") {
  const res = await fetch(`${API}${path}`, { method, headers: { "Content-Type": "application/json", "X-Author": author },
    body: body ? JSON.stringify(body) : undefined });
  const text = await res.text();
  return { status: res.status, json: text ? JSON.parse(text) : null };
}

let server;
async function startServer() {
  server = spawn(PY, ["-m", "velocity_sim", "--config", cfg, "serve", "--log-level", "warning"], { cwd: ROOT, stdio: ["ignore", "inherit", "inherit"] });
  for (let i = 0; i < 80; i++) {
    try { if ((await fetch(`${API}/health`)).ok) return; } catch { /* not up yet */ }
    await sleep(250);
  }
  throw new Error("simulator did not start");
}
async function stopServer() {
  const done = new Promise((r) => server.once("exit", r));
  server.kill("SIGTERM");
  await done;
}

let outage = false;
const errors = [];
const watch = (page, label) => {
  page.on("pageerror", (e) => errors.push(`${label} pageerror: ${e.stack ?? e}`));
  page.on("console", (m) => {
    if (m.type() !== "error" && m.type() !== "warning") return;
    // While the server is deliberately down the browser itself reports refused connections.
    if (outage && /ERR_CONNECTION_REFUSED|WebSocket|Failed to load resource/.test(m.text())) return;
    errors.push(`${label} ${m.type()}: ${m.text()}`);
  });
};
const overflow = (page) => page.evaluate(() => {
  const d = document.documentElement, side = document.querySelector(".sidebar .tab-body") ?? document.querySelector(".sidebar");
  return { page: d.scrollWidth > innerWidth + 1 || d.scrollHeight > innerHeight + 1, side: side ? side.scrollWidth > side.clientWidth + 1 : false };
});

await startServer();
const browser = await chromium.launch({
  executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
  ignoreDefaultArgs: ["--hide-scrollbars"],
  args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"],
});
try {
  // ---------------------------------------------------------------- empty network, tiny and huge windows
  for (const [w, h] of [[360, 640], [2560, 1440]]) {
    const page = await browser.newPage({ viewport: { width: w, height: h } });
    watch(page, `${w}x${h}`);
    await page.addInitScript(() => localStorage.setItem("vsim.author", "tester"));
    await page.goto(BASE);
    await page.waitForFunction(() => window.__vsimMap?.getLayer("route-line"), null, { timeout: 20000 });
    const seen = [];
    for (const t of ["routes", "stops", "congestion", "buses", "network", "history"]) {
      await page.click(`.subtabs [data-tab="${t}"]`);
      await page.waitForTimeout(150);
      const o = await overflow(page);
      if (o.page || o.side) seen.push(`${t}:${JSON.stringify(o)}`);
    }
    await page.click('[data-testid="mode-live"]');
    for (const t of ["buses", "offline", "roads", "events", "config"]) {
      await page.click(`.subtabs [data-tab="${t}"]`);
      await page.waitForTimeout(150);
      const o = await overflow(page);
      if (o.page || o.side) seen.push(`live-${t}:${JSON.stringify(o)}`);
    }
    check(`empty network at ${w}x${h}: every tab fits the window`, seen.length === 0, seen.join(" "));
    await page.close();
  }

  // ---------------------------------------------------------------- a network with long names in any script
  const longName = "መስቀል አደባባይ – ፒያሳ ".repeat(10).slice(0, 200);
  for (const c of corridors) {
    const r = await api("POST", "/routes", { coordinates: c.clicks, name: c.code === "R2" ? longName : c.name,
      startName: c.code === "R2" ? "ቅ".repeat(200) : c.startName, endName: c.endName, force: true });
    await api("POST", "/buses", { routeId: r.json.id, count: 6 });
  }
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  watch(page, "tab1");
  await page.addInitScript(() => { localStorage.setItem("vsim.author", "abdissa"); localStorage.setItem("vsim.mode", "curate"); });
  await page.goto(BASE);
  await page.waitForFunction(() => window.__vsimMap?.getLayer("route-line"), null, { timeout: 20000 });
  for (const t of ["routes", "stops", "buses", "network"]) {
    await page.click(`.subtabs [data-tab="${t}"]`);
    await page.waitForTimeout(200);
  }
  await page.click('.subtabs [data-tab="routes"]');
  const o1 = await overflow(page);
  check("200-character Amharic route and stop names do not widen the sidebar or the page", !o1.page && !o1.side, JSON.stringify(o1));

  // ---------------------------------------------------------------- drawing: double clicks, undo past empty, leave mid-draw
  await page.click("text=+ Draw route");
  const box = await page.locator('[data-testid="map"]').boundingBox();
  const at = (fx, fy) => [box.x + box.width * fx, box.y + box.height * fy];
  for (const [fx, fy] of [[0.3, 0.3], [0.5, 0.4], [0.6, 0.6]]) await page.mouse.dblclick(...at(fx, fy));
  const pts = await page.evaluate(() => Number(document.querySelector(".draft-stats b")?.textContent));
  check("double clicks while drawing add points, never NaN", Number.isFinite(pts) && pts >= 3 && pts <= 6, `${pts} points`);
  const undo = page.locator("button", { hasText: "Undo" });
  for (let i = 0; i < 10 && (await undo.isEnabled()); i++) await undo.click();
  check("undo stops at an empty draft", (await undo.isDisabled()) &&
    (await page.evaluate(() => Number(document.querySelector(".draft-stats b")?.textContent ?? 0))) === 0);
  await page.mouse.click(...at(0.4, 0.4));
  await page.mouse.click(...at(0.45, 0.5));
  await page.click('[data-testid="mode-live"]');
  await page.waitForTimeout(300);
  await page.click("text=Curate network");
  await page.click('.subtabs [data-tab="routes"]');
  const drafting = await page.locator('[data-testid="save-route"]').count();
  await page.mouse.click(...at(0.5, 0.5));
  const routesAfter = (await api("GET", "/routes")).json.length;
  check("leaving for Live mid-draw drops the draft; a later map click saves nothing", drafting === 0 && routesAfter === 4, `draft form ${drafting}, routes ${routesAfter}`);

  // ---------------------------------------------------------------- live controls spam
  await page.click('[data-testid="mode-live"]');
  await page.click('.subtabs [data-tab="buses"]');
  const play = page.locator('[data-testid="play"]');
  for (let i = 0; i < 15; i++) await play.click({ delay: 0 });
  const step = page.locator("button", { hasText: /^Step$/ });
  for (let i = 0; i < 12; i++) {
    // the button can turn on or off between the check and the click while status messages arrive
    if (await step.isEnabled()) await step.click({ timeout: 1000 }).catch(() => undefined); else await play.click();
  }
  for (const x of ["5×", "1×", "10×", "1×"]) await page.locator(".controls button", { hasText: x }).first().click().catch(() => undefined);
  for (let i = 0; i < 5; i++) await page.locator("button", { hasText: "Reset" }).first().click().catch(() => undefined);
  await page.waitForTimeout(800);
  const st = (await api("GET", "/sim/state")).json;
  check("play / step / speed / reset spam leaves a consistent state", ["running", "paused"].includes(st.status) && st.buses === 24, JSON.stringify(st));
  if (st.status !== "running") await api("POST", "/sim/resume");

  // ---------------------------------------------------------------- offline toggling and deleting the inspected bus
  await page.waitForTimeout(2500);
  const row = page.locator(".bus-table tbody tr").first();
  const busId = await row.locator("td b").textContent();
  await row.click();
  await page.locator("button", { hasText: "Force offline" }).click();
  await page.waitForTimeout(2500);
  await page.click('.subtabs [data-tab="offline"]');
  const back = page.locator(`[data-testid="online-${busId}"]`);
  await back.waitFor({ timeout: 6000 });
  await back.dblclick();
  await page.waitForTimeout(2500);
  const errToasts = await page.locator(".toast.error").count();
  const state = (await api("GET", `/sim/buses/${busId}`)).json?.state;
  check("double clicking Bring online brings the bus back once, without an error", state !== "OFFLINE" && errToasts === 0, `${busId} ${state}, ${errToasts} error toasts`);
  await page.click('.subtabs [data-tab="buses"]');
  await page.locator(".bus-table tbody tr").first().click();
  const sel = await page.locator(".bus-table tbody tr.selected td b").textContent();
  const busRec = (await api("GET", "/buses")).json.find((b) => b.code === sel);
  await api("DELETE", `/buses/${busRec.id}`, null, "someone-else");
  await page.waitForTimeout(5000);
  check("deleting the bus being inspected closes the inspector quietly", (await page.locator(".section", { hasText: "Force offline" }).count()) === 0);

  // ---------------------------------------------------------------- a second tab edits the network
  const page2 = await browser.newPage({ viewport: { width: 1024, height: 700 } });
  watch(page2, "tab2");
  await page2.addInitScript(() => { localStorage.setItem("vsim.author", "meron"); localStorage.setItem("vsim.mode", "curate"); });
  await page2.goto(BASE);
  await page2.waitForFunction(() => window.__vsimMap?.getLayer("route-line"), null, { timeout: 20000 });
  await page2.click('.subtabs [data-tab="buses"]');
  await page2.selectOption('[data-testid="bus-route"]', { index: 1 });
  await page2.fill('[data-testid="bus-count"]', "3");
  await page2.click('[data-testid="add-buses"]');
  await page.waitForTimeout(1500);
  const notice = await page.locator(".notice").textContent().catch(() => "");
  const r4 = (await api("GET", "/routes")).json.find((r) => r.code === "R4");
  await api("DELETE", `/routes/${r4.id}`, null, "meron");
  await page.waitForTimeout(2500);
  const liveRows = await page.locator(".bus-table tbody td b", { hasText: /^R4-/ }).count();
  check("a change in another tab shows up with who made it, and a deleted route's buses leave the map",
    /meron/.test(notice ?? "") && liveRows === 0, `notice "${notice}", R4 rows ${liveRows}`);
  await page2.close();

  // ---------------------------------------------------------------- backend restart while the page is open
  await page.evaluate(() => window.__vsimMap.jumpTo({ center: [38.79, 8.99], zoom: 15.5 }));
  outage = true;
  await stopServer();
  await page.waitForSelector(".topbar .dot.bad", { timeout: 10000 });
  await sleep(1500);
  await api("GET", "/health").catch(() => undefined);
  await startServer();
  await api("POST", "/routes", { coordinates: corridors[3].clicks, name: "Added while you were away", force: true }, "meron");
  await page.waitForSelector(".topbar .dot.ok", { timeout: 15000 });
  await page.waitForTimeout(1500);
  outage = false;
  await page.click("text=Curate network");
  await page.click('.subtabs [data-tab="routes"]');
  const has = await page.locator("text=Added while you were away").count();
  const view = await page.evaluate(() => {
    const m = window.__vsimMap, c = m.getCenter();
    return { lon: +c.lng.toFixed(3), lat: +c.lat.toFixed(3), zoom: +m.getZoom().toFixed(1) };
  });
  check("after a backend restart the page reconnects and reloads the network", has > 0);
  check("the reconnect keeps the map where the user left it", view.lon === 38.79 && view.lat === 8.99 && view.zoom === 15.5,
    JSON.stringify(view));
  await page.screenshot({ path: `${OUT}adv-after-restart.png` });
  await page.close();
} finally {
  await browser.close();
  await stopServer().catch(() => undefined);
}
check("no console errors or warnings", errors.length === 0, errors.slice(0, 6).join(" | "));
const failed = results.filter((r) => !r.ok).length;
console.log(`${results.length - failed}/${results.length} checks passed`);
process.exit(failed ? 1 : 0);
