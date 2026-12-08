// End-to-end check of the simulator UI in a real browser.
//
// Draws Addis Ababa corridors by clicking on the map, adds stops, a congestion segment and buses through the
// forms, publishes the network, then runs the simulation and checks queueing, reversing, congestion, dwell,
// occupancy, GPS noise and offline handling. Screenshots go to e2e/test-results/.
//
//   SIM_URL=http://127.0.0.1:8099 CHROME=/usr/bin/google-chrome node scenario.mjs
//
// Start the simulator on an empty database first. Positions are only sent when ingest is enabled in the config.
import { chromium } from "playwright-core";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";

const BASE = process.env.SIM_URL ?? "http://127.0.0.1:8099";
const API = `${BASE}/api/v1`;
const OUT = new URL("./test-results/", import.meta.url).pathname;
const AUTHOR = process.env.AUTHOR ?? "abdissa";
mkdirSync(OUT, { recursive: true });
const { corridors } = JSON.parse(readFileSync(new URL("./fixtures/addis-corridors.json", import.meta.url)));

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  (${detail})` : ""}`);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function api(method, path, body, author = AUTHOR) {
  const res = await fetch(`${API}${path}`, {
    method, headers: { "Content-Type": "application/json", "X-Author": author }, body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  return text ? JSON.parse(text) : null;
}
const haversine = (a, b) => {
  const r = (d) => (d * Math.PI) / 180;
  const h = Math.sin(r(b[1] - a[1]) / 2) ** 2 + Math.cos(r(a[1])) * Math.cos(r(b[1])) * Math.sin(r(b[0] - a[0]) / 2) ** 2;
  return 2 * 6371008.8 * Math.asin(Math.sqrt(h));
};
function along(coords, f) {
  const cum = [0];
  for (let i = 1; i < coords.length; i++) cum.push(cum[i - 1] + haversine(coords[i - 1], coords[i]));
  const target = cum.at(-1) * f;
  for (let i = 1; i < coords.length; i++) {
    if (cum[i] >= target) {
      const t = (target - cum[i - 1]) / (cum[i] - cum[i - 1] || 1);
      return [coords[i - 1][0] + (coords[i][0] - coords[i - 1][0]) * t, coords[i - 1][1] + (coords[i][1] - coords[i - 1][1]) * t];
    }
  }
  return coords.at(-1);
}

const browser = await chromium.launch({
  executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
  args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"],
});
const page = await browser.newPage({ viewport: { width: 1600, height: 960 }, deviceScaleFactor: 1 });
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("console", (m) => (m.type() === "error" || m.type() === "warning") && errors.push(`${m.type()}: ${m.text()}`));
await page.addInitScript((a) => {
  if (!localStorage.getItem("vsim.author")) localStorage.setItem("vsim.author", a);
  localStorage.setItem("vsim.mode", "curate");
}, AUTHOR);

const shot = async (name) => {
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${OUT}${name}.png` });
  console.log(`      screenshot ${name}.png`);
};
const mapIdle = () => page.evaluate(() => new Promise((res) => {
  const m = window.__vsimMap;
  if (m.loaded() && m.areTilesLoaded()) res(true); else m.once("idle", () => res(true));
  setTimeout(() => res(false), 8000);
}));
const fit = async (coords, maxZoom = 16) => {
  await page.evaluate(([c, z]) => {
    const xs = c.map((p) => p[0]), ys = c.map((p) => p[1]);
    window.__vsimMap.fitBounds([[Math.min(...xs), Math.min(...ys)], [Math.max(...xs), Math.max(...ys)]], { padding: 70, duration: 0, maxZoom: z });
  }, [coords, maxZoom]);
  await mapIdle();
};
const screen = (ll) => page.evaluate((p) => {
  const m = window.__vsimMap, q = m.project(p), r = m.getCanvas().getBoundingClientRect();
  return [q.x + r.left, q.y + r.top];
}, ll);
const clickAt = async (ll, opts) => {
  const [x, y] = await screen(ll);
  await page.mouse.click(x, y, opts);
  await page.waitForTimeout(60);
};
const tab = (name) => page.click(`.subtabs [data-tab="${name}"]`);

// -------------------------------------------------------------------------------------------- curation
if (process.env.FRESH !== "0") {
  // start from an empty network (the scenario is meant for a scratch database)
  for (const b of await api("GET", "/buses")) await api("DELETE", `/buses/${b.id}`);
  for (const r of await api("GET", "/routes")) await api("DELETE", `/routes/${r.id}`);
  for (const s of await api("GET", "/stops")) await api("DELETE", `/stops/${s.id}`);
}
await page.goto(BASE);
await page.waitForFunction(() => window.__vsimMap && window.__vsimMap.isStyleLoaded());
await mapIdle();
check("map renders Addis Ababa basemap", await page.evaluate(() => {
  const c = window.__vsimMap.getCenter();
  return Math.abs(c.lat - 9.01) < 0.05 && Math.abs(c.lng - 38.76) < 0.05;
}));

await shot("00-empty-network");
for (const c of corridors) {
  // keep click points at least 35 m apart so a click never lands on the previous vertex
  const clicks = [c.clicks[0]];
  for (const p of c.clicks.slice(1)) if (haversine(clicks.at(-1), p) > 35 || p === c.clicks.at(-1)) clicks.push(p);
  await tab("routes");
  await page.click("text=+ Draw route");
  await fit(clicks);
  await page.getByPlaceholder("Mexico – Meskel").fill(c.name);
  await page.getByPlaceholder("Mexico", { exact: true }).fill(c.startName);
  await page.getByPlaceholder("Meskel Square").fill(c.endName);
  for (const p of clicks) await clickAt(p);
  const n = await page.evaluate(() => document.querySelector(".draft-stats b")?.textContent);
  check(`draw ${c.code} by clicking (${clicks.length} points)`, Number(n) === clicks.length, `draft has ${n}`);
  if (c.code === "R1") await shot("01-drawing-route");
  await page.click('[data-testid="save-route"]');
  await page.waitForSelector(`li[data-route="${c.code}"]`, { timeout: 5000 }).catch(() => undefined);
  c.saved = clicks;
}
let routes = await api("GET", "/routes");
check("4 routes saved", routes.length === 4, routes.map((r) => `${r.code} ${Math.round(r.lengthM)}m`).join(", "));
const meskelIds = routes.filter((r) => r.code !== "R1").map((r) => r.stops[0]?.stopId);
check("R2, R3, R4 share the Meskel Square start stop", new Set(meskelIds).size === 1, meskelIds.join(","));
check("R1 ends at that same Meskel stop", routes.find((r) => r.code === "R1").stops.at(-1).stopId === meskelIds[0]);

// duplicate path -> warning dialog
await tab("routes");
await page.click("text=+ Draw route");
const r1 = corridors[0].saved;
await fit(r1);
for (const p of r1) await clickAt(p);
await page.click('[data-testid="save-route"]');
const dup = await page.waitForSelector(".modal", { timeout: 4000 }).then(() => true).catch(() => false);
check("re-drawing R1 shows the duplicate-route dialog", dup);
if (dup) await page.click(".modal >> text=Go back");
await page.click("text=Cancel");

// intermediate stops by clicking on the map
const STOPS = { R1: [["Sengatera", 0.35], ["Legehar", 0.7]], R2: [["Stadium", 0.25], ["Churchill Avenue", 0.55], ["Tewodros Square", 0.8]],
  R3: [["Wollo Sefer", 0.3], ["Atlas", 0.55], ["Olympia", 0.8]], R4: [["Hilton", 0.4], ["Kazanchis Junction", 0.75]] };
await tab("stops");
await page.click("text=+ Add stops");
for (const r of routes) {
  await fit(r.coordinates);
  for (const [name, f] of STOPS[r.code]) {
    await clickAt(along(r.coordinates, f));
    await page.getByPlaceholder("e.g. Stadium").fill(name);
    await page.click('[data-testid="save-stop"]');
    await page.waitForTimeout(250);
  }
}
await page.click("text=Done adding");
routes = await api("GET", "/routes");
const missing = routes.flatMap((r) => STOPS[r.code].filter(([n]) => !r.stops.some((s) => s.name === n)).map(([n]) => `${r.code}:${n}`));
check("clicked stops attached to their routes", missing.length === 0,
  missing.length ? `missing ${missing}` : routes.map((r) => `${r.code} ${r.stops.length} stops`).join(", "));

// congestion segments on R3 and R2, picked on the map
await tab("congestion");
for (const [code, a, b, p, note] of [["R3", 0.35, 0.6, "0.5", "Bole Road traffic"], ["R2", 0.4, 0.62, "0.35", "Churchill junction"]]) {
  const r = routes.find((x) => x.code === code);
  await page.selectOption(".section select", { label: `${r.code} ${r.name}` });
  await page.click("text=Pick on map");
  await fit(r.coordinates);
  await clickAt(along(r.coordinates, a));
  await clickAt(along(r.coordinates, b));
  await page.locator(".field", { hasText: "Likelihood" }).locator("input").fill(p);
  await page.getByPlaceholder("e.g. Meskel roundabout").fill(note);
  await page.click('[data-testid="save-segment"]');
  await page.waitForTimeout(300);
}
routes = await api("GET", "/routes");
check("2 congestion segments saved", routes.reduce((n, r) => n + r.segments.length, 0) === 2);

// buses through the form
await tab("buses");
const FLEET = { R1: 8, R2: 10, R3: 10, R4: 8 };
for (const r of routes) {
  await page.selectOption('[data-testid="bus-route"]', { label: `${r.code} ${r.name}` });
  await page.fill('[data-testid="bus-count"]', String(FLEET[r.code]));
  await page.click('[data-testid="add-buses"]');
  await page.waitForTimeout(400);
}
const buses = await api("GET", "/buses");
check("36 buses created from the form", buses.length === 36, `${buses.length}`);
check("bus codes follow PREFIX-NN", buses.some((b) => b.code === "R2-10") && buses.some((b) => b.code === "R1-01"));

if (process.env.SAVE_NETWORK) {
  // keep the curated network (with congestion and colours) as a file that import-network can load
  writeFileSync(process.env.SAVE_NETWORK, JSON.stringify(await api("GET", "/network/export?includeConditions=true"), null, 2) + "\n");
  console.log(`      saved network to ${process.env.SAVE_NETWORK}`);
}

// a second person adds something through the API: shows up as a contributor and as a change notice
await api("POST", "/stops", { lat: 9.0125, lon: 38.7555, name: "Ras Mekonen Bridge" }, "meron");
await page.waitForTimeout(800);
check("change by another author shows a notice", (await page.locator(".notice").count()) === 1);

await tab("routes");
await page.click('li[data-route="R3"]');
await page.waitForTimeout(900);
await fit(routes.flatMap((r) => r.coordinates), 15);
await mapIdle();
await shot("02-curation-routes");
await tab("history");
await page.waitForTimeout(500);
check("history lists both contributors", (await page.locator(".person").count()) >= 2);
await shot("03-curation-history");

await tab("network");
await page.click("text=Publish…");
await page.click('[data-testid="confirm-publish"]');
await page.waitForTimeout(1200);
const plog = await api("GET", "/network/publish-log");
check("publish to Spring succeeded", plog[0]?.status === "ok", JSON.stringify(plog[0]?.counts));

// --------------------------------------------------------------------------------------------- live
await api("POST", "/sim/reset", { seed: 7 });
await page.click('[data-testid="mode-live"]');
await fit(routes.flatMap((r) => r.coordinates), 15);
await page.waitForTimeout(2500);
const st0 = await api("GET", "/sim/buses");
const queued = st0.filter((b) => b.state === "QUEUED");
check("buses wait in the start gate queue", queued.length >= 30, `${queued.length} queued, ${st0.length - queued.length} released`);
await page.evaluate(() => window.__vsimMap.jumpTo({ center: [38.7613, 9.0105], zoom: 16.3 }));
await mapIdle();
await shot("04-live-start-gate-queue");

// real time for a few seconds so the position feed reaches the mock receiver
await sleep(6000);
const ing = await api("GET", "/ingest/status");
check("positions are sent to the receiver at 1x", ing.state === "ok" && ing.sent > 0, `${ing.sent} batches, last ${ing.lastStatus}`);

// run fast and watch
await page.click('.speed >> text="20×"');
const seen = { DWELLING: 0, LAYOVER: 0, congested: 0, blocked: 0, occ: new Set(), inbound: 0 };
for (let i = 0; i < 40; i++) {
  await sleep(1000);
  for (const b of await api("GET", "/sim/buses")) {
    if (b.state === "DWELLING") seen.DWELLING++;
    if (b.state === "LAYOVER") seen.LAYOVER++;
    if (b.congested) seen.congested++;
    if (b.blockedBy) seen.blocked++;
    if (b.direction === "inbound") seen.inbound++;
    seen.occ.add(b.occupancy);
  }
}
const ingFast = await api("GET", "/ingest/status");
check("feed pauses itself when faster than real time", ingFast.state === "paused", ingFast.state);
check("buses dwell at stops", seen.DWELLING > 0, `${seen.DWELLING} samples`);
check("buses run inbound after reversing", seen.inbound > 0, `${seen.inbound} samples`);
check("buses take a layover at the terminus", seen.LAYOVER > 0, `${seen.LAYOVER} samples`);
check("congestion slows buses", seen.congested > 0, `${seen.congested} samples`);
check("occupancy varies", seen.occ.size >= 2, [...seen.occ].join(","));

const allEvents = await api("GET", "/sim/events?limit=2000");
const lastReset = allEvents.map((e) => e.kind).lastIndexOf("sim_reset");
const events = allEvents.slice(lastReset + 1);
const kinds = events.reduce((m, e) => ((m[e.kind] = (m[e.kind] ?? 0) + 1), m), {});
check("reverse events at the end of routes", (kinds.reversed ?? 0) > 0, JSON.stringify(kinds));
// headway: releases from the same gate are at least minHeadwaySeconds apart
const cfg = (await api("GET", "/config")).effective;
const minGap = cfg.queueing.minHeadwaySeconds / cfg.simulation.tickSeconds;
const byGate = {};
for (const e of events.filter((x) => x.kind === "gate_release")) {
  const key = e.message.match(/(outbound|inbound)/)?.[1] ?? "";
  (byGate[`${e.routeCode}:${key}`] ??= []).push(e.tick);
}
let worst = Infinity;
for (const ticks of Object.values(byGate)) for (let i = 1; i < ticks.length; i++) worst = Math.min(worst, ticks[i] - ticks[i - 1]);
check("gate releases respect the headway", worst >= minGap, `min gap ${worst} ticks, need ${minGap}`);

await fit(routes.flatMap((r) => r.coordinates), 15);
await page.waitForTimeout(1500);
await shot("05-live-many-buses");

// select a running bus on the map, inspect, force it offline
const running = (await api("GET", "/sim/buses")).find((b) => b.state === "RUNNING" && b.queuePosition === null);
await page.click('.speed >> text="1×"');
await page.click('[data-testid="play"]'); // pause so it stays put
await page.waitForTimeout(500);
await page.evaluate(([lon, lat]) => window.__vsimMap.jumpTo({ center: [lon, lat], zoom: 16 }), [running.lon, running.lat]);
await mapIdle();
const b1 = (await api("GET", "/sim/buses")).find((b) => b.busId === running.busId);
await clickAt([b1.lon, b1.lat]);
await page.waitForTimeout(600);
check("clicking a bus opens the inspector", (await page.locator(".section h3", { hasText: running.busId }).count()) === 1);
await shot("08-live-inspector");
await page.click("text=Force offline");
await page.waitForTimeout(600);
const offView = (await api("GET", "/sim/buses")).find((b) => b.busId === running.busId);
check("forced bus is OFFLINE", offView.state === "OFFLINE" && offView.operationalStatus === "OFFLINE");
const drawn = await page.evaluate(() => window.__vsimMap.querySourceFeatures("buses").map((f) => f.properties.id));
check("offline bus is not drawn on the map", !drawn.includes(running.busId), `${drawn.length} drawn`);

// random breakdowns with manual recovery, set from the Config tab
await tab("config");
const setCfg = async (label, value) => {
  const row = page.locator(".config-row", { hasText: label });
  const sel = row.locator("select");
  if (await sel.count()) await sel.selectOption(value);
  else { await row.locator("input").fill(value); await row.locator("input").press("Enter"); }
  await page.waitForTimeout(300);
};
await setCfg("Breakdowns per bus-hour", "6");
await setCfg("Recovery", "manual");
await setCfg("GPS noise (m)", "8");
await page.click('[data-testid="play"]');
await page.click('.speed >> text="20×"');
await sleep(12000);
const st2 = await api("GET", "/sim/buses");
const offline = st2.filter((b) => b.state === "OFFLINE");
check("random breakdowns take buses offline", offline.length >= 3, `${offline.length} offline`);
const noisy = st2.filter((b) => b.state === "RUNNING" && (b.lat !== b.trueLat || b.lon !== b.trueLon));
const meanNoise = noisy.reduce((s, b) => s + haversine([b.lon, b.lat], [b.trueLon, b.trueLat]), 0) / (noisy.length || 1);
check("GPS noise moves the published position only", noisy.length > 0 && meanNoise > 2 && meanNoise < 30, `mean ${meanNoise.toFixed(1)} m`);
await setCfg("Breakdowns per bus-hour", "0");
await page.click('.speed >> text="1×"');
await page.click('[data-testid="play"]');
await page.waitForTimeout(500);
await tab("offline");
await page.waitForTimeout(600);
const listed = await page.locator('[data-testid="offline-list"] li').count();
const offNow = (await api("GET", "/sim/buses")).filter((b) => b.state === "OFFLINE");
check("offline list shows every offline bus", listed === offNow.length, `${listed} listed / ${offNow.length}`);
await fit(routes.flatMap((r) => r.coordinates), 15);
await shot("06-live-offline-list");
const back = offNow[0].busId;
await page.click(`[data-testid="online-${back}"]`);
await page.waitForTimeout(600);
const backView = (await api("GET", "/sim/buses")).find((b) => b.busId === back);
check("bring online re-enters through the start gate", backView.state === "QUEUED" && backView.queuePosition !== null,
  `${backView.state} at #${backView.queuePosition}`);

await tab("events");
await page.waitForTimeout(400);
await shot("07-live-events");
await tab("config");
await setCfg("GPS noise (m)", "0");
await page.click("text=Discard");
await page.waitForTimeout(400);
check("config discard clears runtime changes", !(await api("GET", "/config")).unsaved);
await page.click('[data-testid="play"]');

// ---- route change: ask a running R4 bus to switch to R3 at its terminus (shared Meskel Square end)
await tab("buses");
await page.waitForTimeout(500);
const mover = (await api("GET", "/sim/buses")).find((b) => b.routeCode === "R4" && b.state === "RUNNING");
await page.locator(".bus-table tr", { hasText: mover.busId }).first().click();
await page.waitForTimeout(500);
await page.selectOption(".section select", { label: "R3 Meskel Square – Bole" });
await page.click("text=Apply");
await page.waitForTimeout(600);
const pend = (await api("GET", "/sim/buses")).find((b) => b.busId === mover.busId);
check("route change is accepted and shown as pending", pend.pendingRouteCode === "R3", `${pend.routeCode} -> ${pend.pendingRouteCode}`);
await page.click('.speed >> text="20×"');
let switched = null;
for (let i = 0; i < 90 && !switched; i++) {
  await sleep(1000);
  const b = (await api("GET", "/sim/buses")).find((x) => x.busId === mover.busId);
  if (b.routeCode === "R3") switched = b;
}
check("bus switches to R3 at the terminus and queues at its gate", !!switched, switched ? `${switched.state} ${switched.direction}` : "never switched");
const rcEvents = (await api("GET", "/sim/events?limit=2000")).filter((e) => e.kind === "route_changed" && e.busId === mover.busId);
check("route_changed event was logged", rcEvents.length > 0);
await page.click('.speed >> text="1×"');

// ---- drag a stop on the map (curate mode)
await page.click("text=Curate network");
await tab("stops");
const r2 = (await api("GET", "/routes")).find((r) => r.code === "R2");
const stadium = (await api("GET", "/stops")).find((x) => x.name === "Stadium");
await fit(r2.coordinates);
const [sx, sy] = await screen([stadium.lon, stadium.lat]);
await page.mouse.move(sx, sy);
await page.mouse.down();
await page.mouse.move(sx + 3, sy + 3, { steps: 3 });
await page.mouse.move(sx + 7, sy + 5, { steps: 3 });
await page.mouse.up();
await page.waitForTimeout(800);
const moved = (await api("GET", "/stops")).find((x) => x.id === stadium.id);
check("dragging a stop moves it and keeps it on its route", haversine([moved.lon, moved.lat], [stadium.lon, stadium.lat]) > 3 && moved.routes.includes("R2"),
  `${haversine([moved.lon, moved.lat], [stadium.lon, stadium.lat]).toFixed(1)} m, routes ${moved.routes}`);

// ---- edit a route path: drag one vertex, save, stops stay attached
await tab("routes");
const r1Before = (await api("GET", "/routes")).find((r) => r.code === "R1");
await page.click('li[data-route="R1"]');
await page.click("text=Edit path");
await fit(r1Before.coordinates);
const vIdx = Math.floor(r1Before.coordinates.length / 2);
const [vx, vy] = await screen(r1Before.coordinates[vIdx]);
await page.mouse.move(vx, vy);
await page.mouse.down();
await page.mouse.move(vx + 4, vy + 6, { steps: 4 });
await page.mouse.move(vx + 9, vy + 12, { steps: 4 });
await page.mouse.up();
const pointsNow = await page.evaluate(() => document.querySelector(".draft-stats b")?.textContent);
check("edit path keeps all points while dragging one", Number(pointsNow) === r1Before.coordinates.length, `${pointsNow} points`);
await page.click('[data-testid="save-route"]');
await page.waitForTimeout(900);
const r1After = (await api("GET", "/routes")).find((r) => r.code === "R1");
const shifted = haversine(r1Before.coordinates[vIdx], r1After.coordinates[vIdx]);
check("dragged vertex moved and the route was re-saved", shifted > 5 && r1After.version > r1Before.version && r1After.stops.length >= 2,
  `${shifted.toFixed(1)} m, version ${r1Before.version} -> ${r1After.version}, ${r1After.stops.length} stops`);

// ---- export / import round trip must not duplicate anything
const before = { stops: (await api("GET", "/stops")).length, routes: (await api("GET", "/routes")).length, buses: (await api("GET", "/buses")).length };
const pkg = await api("GET", "/network/export?includeConditions=true");
const imp = await api("POST", "/network/import", { package: pkg, mode: "merge" });
const after = { stops: (await api("GET", "/stops")).length, routes: (await api("GET", "/routes")).length, buses: (await api("GET", "/buses")).length };
check("export then merge-import changes nothing", JSON.stringify(before) === JSON.stringify(after), `${JSON.stringify(before)} vs ${JSON.stringify(after)} ${JSON.stringify(imp)}`);

// ---- same seed, same run
await api("POST", "/sim/pause");
const fingerprint = async () => (await api("GET", "/sim/buses")).map((b) => `${b.busId}|${b.routeCode}|${b.direction}|${b.state}|${b.measure}`).join(";");
await api("POST", "/sim/reset", { seed: 5 });
await api("POST", "/sim/step", { ticks: 300 });
const run1 = await fingerprint();
await api("POST", "/sim/reset", { seed: 5 });
await api("POST", "/sim/step", { ticks: 300 });
const run2 = await fingerprint();
await api("POST", "/sim/reset", { seed: 6 });
await api("POST", "/sim/step", { ticks: 300 });
const run3 = await fingerprint();
check("same seed gives an identical run, another seed differs", run1 === run2 && run1 !== run3);

// ---- deleting a route with buses while the sim runs
await api("POST", "/sim/resume");
const t0 = (await api("GET", "/sim/state")).tick;
const busesBefore = (await api("GET", "/sim/state")).buses;
const r4 = (await api("GET", "/routes")).find((r) => r.code === "R4");
await api("DELETE", `/routes/${r4.id}`);
await sleep(3500);
const stAfter = await api("GET", "/sim/state");
check("deleting a route removes its buses and the simulation keeps ticking",
  stAfter.routes === 3 && stAfter.buses < busesBefore && stAfter.tick > t0,
  `${stAfter.routes} routes, ${stAfter.buses} buses (was ${busesBefore}), tick ${t0} -> ${stAfter.tick}`);

// ---- basemap switch keeps routes, stops and buses
for (const label of ["Streets", "OSM", "Light"]) {
  await page.click(`.basemap-switch >> text="${label}"`);
  await page.waitForFunction(() => window.__vsimMap.isStyleLoaded() && window.__vsimMap.getLayer("route-line"), null, { timeout: 15000 }).catch(() => undefined);
  await mapIdle();
  const ok = await page.evaluate(() => !!window.__vsimMap.getLayer("route-line") && !!window.__vsimMap.getLayer("stops-circle") && !!window.__vsimMap.getLayer("buses-circle"));
  check(`basemap ${label} keeps the overlay layers`, ok);
}

// ---- import a network file through the UI: a broken file is refused with reasons, a good one replaces R4's loss
await page.click(".mode-switch >> text=Curate network");
await tab("network");
const bad = structuredClone(pkg);
bad.buses[0].routeCode = "R99";
bad.routes[0].geometry.coordinates = [bad.routes[0].geometry.coordinates[0]];
writeFileSync(`${OUT}bad-network.json`, JSON.stringify(bad));
await page.setInputFiles('[data-testid="import-file"]', `${OUT}bad-network.json`);
const problems = await page.waitForSelector('[data-testid="import-problems"]', { timeout: 5000 }).then((el) => el.innerText()).catch(() => "");
check("importing a broken file lists each problem and changes nothing",
  /routes\[0\]\.geometry/.test(problems) && /buses\[0\]\.routeCode/.test(problems) && (await api("GET", "/routes")).length === 3, problems.replace(/\n/g, " | "));
await page.click(".modal >> text=Cancel");
writeFileSync(`${OUT}network-for-import.json`, JSON.stringify(pkg));
await page.setInputFiles('[data-testid="import-file"]', `${OUT}network-for-import.json`);
const summary = await page.waitForSelector('[data-testid="import-summary"]', { timeout: 5000 }).then((el) => el.innerText()).catch(() => "");
await shot("09-import-preview");
await page.click(".modal >> text=Replace");
await page.waitForTimeout(500);
await page.click('[data-testid="confirm-import"]');
await page.waitForTimeout(2500);
const reimported = await api("GET", "/routes");
check("the UI import previews the file and replaces the network",
  /4 routes/.test(summary.replace(/\s+/g, " ")) && reimported.length === 4 && reimported.reduce((n, r) => n + r.busCount, 0) === pkg.buses.length,
  `${summary.replace(/\s+/g, " ")} -> ${reimported.length} routes`);

check("no console errors or warnings", errors.length === 0, errors.slice(0, 3).join(" | "));
await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length ? 1 : 0);
