import { useEffect, useMemo, useState } from "react";
import { ApiError, describeError, get, patch, post } from "../../api/client";
import type { BusView, ConfigView, SimEvent } from "../../api/types";
import { STATE_COLORS, busColorKey } from "../../map/MapView";
import { formatDistance, slice } from "../../map/geo";
import { LiveTab, focusLine, useApp } from "../../state/store";
import { Chip, Empty, Section } from "../../components/ui";

const STATE_LABEL: Record<string, string> = {
  RUNNING: "Running", CONGESTED: "Congested", BLOCKED: "Held behind", DWELLING: "At stop", QUEUED: "Queued",
  LAYOVER: "Layover", HELD: "Held", OFFLINE: "Offline",
};

export function StateChip({ b }: { b: BusView }) {
  const k = busColorKey(b);
  return <Chip color={STATE_COLORS[k]}>{STATE_LABEL[k]}</Chip>;
}

const kmh = (mps: number) => `${Math.round(mps * 3.6)} km/h`;

export default function LivePanel() {
  const { liveTab, set, frame } = useApp();
  const buses = useMemo(() => Object.values(frame?.buses ?? {}), [frame]);
  const offline = buses.filter((b) => b.state === "OFFLINE").length;
  const tabs: [LiveTab, string][] = [["buses", "Buses"], ["offline", `Offline${offline ? ` (${offline})` : ""}`],
    ["roads", "Roads"], ["events", "Events"], ["config", "Config"]];
  return (
    <>
      <Controls />
      <Stats buses={buses} />
      <nav className="subtabs">
        {tabs.map(([k, label]) => (
          <button key={k} className={`${liveTab === k ? "on" : ""} ${k === "offline" && offline ? "alert" : ""}`}
            onClick={() => set({ liveTab: k })} data-tab={k}>{label}</button>
        ))}
      </nav>
      <div className="tab-body">
        {liveTab === "buses" && <BusesTab buses={buses} />}
        {liveTab === "offline" && <OfflineTab buses={buses} />}
        {liveTab === "roads" && <RoadsTab />}
        {liveTab === "events" && <EventsTab />}
        {liveTab === "config" && <ConfigTab />}
      </div>
    </>
  );
}

function Controls() {
  const { sim, toast, set } = useApp();
  const [seed, setSeed] = useState("");
  const call = async (path: string, body?: unknown, method: "post" | "patch" = "post") => {
    try {
      const st = method === "post" ? await post(path, body) : await patch(path, body);
      set({ sim: st });
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  if (!sim) return null;
  const running = sim.status === "running";
  return (
    <div className="controls">
      <div className="btn-row">
        <button className={`primary play ${running ? "on" : ""}`} onClick={() => call(running ? "/sim/pause" : "/sim/resume")} data-testid="play">
          {running ? "❚❚ Pause" : "▶ Run"}
        </button>
        <button onClick={() => call("/sim/step", { ticks: 1 })} disabled={running} title="Advance one tick">Step</button>
        <div className="speed" role="group" aria-label="Speed">
          {[1, 2, 5, 10, 20].map((x) => (
            <button key={x} className={sim.timeScale === x ? "on" : ""} onClick={() => call("/sim/speed", { timeScale: x }, "patch")}>{x}×</button>
          ))}
        </div>
      </div>
      <div className="btn-row">
        <span className="clock" title="Simulated time">{sim.simTime ? new Date(sim.simTime).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "--:--"}</span>
        <span className="muted">tick {sim.tick} · seed {sim.seed}{sim.deterministic ? " · deterministic" : ""}</span>
        <span className="spacer" />
        <input className="seed" placeholder="seed" value={seed} onChange={(e) => setSeed(e.target.value)} />
        <button className="ghost" title="Put every bus back in the start queue" onClick={() => {
          const t = seed.trim();
          if (t && !/^-?\d{1,15}$/.test(t)) {
            toast("error", "The seed must be a whole number (up to 15 digits), or empty for the configured one.");
            return;
          }
          call("/sim/reset", t ? { seed: Number(t) } : {});
        }}>Reset</button>
      </div>
    </div>
  );
}

function Stats({ buses }: { buses: BusView[] }) {
  const counts: Record<string, number> = {};
  for (const b of buses) counts[busColorKey(b)] = (counts[busColorKey(b)] ?? 0) + 1;
  const order = ["RUNNING", "CONGESTED", "BLOCKED", "DWELLING", "QUEUED", "LAYOVER", "OFFLINE"];
  return (
    <div className="state-bar">
      {order.map((k) => (
        <div key={k} className="state-cell" title={STATE_LABEL[k]}>
          <b style={{ color: STATE_COLORS[k] }}>{counts[k] ?? 0}</b>
          <span>{STATE_LABEL[k]}</span>
        </div>
      ))}
    </div>
  );
}

// Rendering thousands of rows every tick makes the page sluggish; the filter finds any bus.
const ROW_LIMIT = 200;

function BusesTab({ buses }: { buses: BusView[] }) {
  const { routes, selectedBusId, set } = useApp();
  const [routeFilter, setRoute] = useState("");
  const route = routes.some((r) => r.code === routeFilter) ? routeFilter : ""; // the route may have been deleted
  const [q, setQ] = useState("");
  const shown = buses
    .filter((b) => b.state !== "OFFLINE" && (!route || b.routeCode === route) && (!q || b.busId.toLowerCase().includes(q.toLowerCase())))
    .sort((a, b) => a.routeCode.localeCompare(b.routeCode) || a.busId.localeCompare(b.busId, undefined, { numeric: true }));
  const selected = selectedBusId ? buses.find((b) => b.busId === selectedBusId) : null;
  return (
    <>
      {selected && <Inspector bus={selected} />}
      <Section title={`On the road (${shown.length})`}>
        <div className="btn-row">
          <select value={route} onChange={(e) => setRoute(e.target.value)}>
            <option value="">All routes</option>
            {routes.map((r) => <option key={r.id} value={r.code}>{r.code} {r.name}</option>)}
          </select>
          <input className="search grow" placeholder="Find bus" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        {buses.length === 0 && <Empty>No buses running. Add buses in Curate → Buses.</Empty>}
        {buses.length > 0 && shown.length === 0 && <Empty>No bus on the road matches. Offline buses are in the Offline tab.</Empty>}
        {shown.length > 0 && <table className="bus-table">
          <thead><tr><th>Bus</th><th>State</th><th>Dir</th><th>Along</th><th>Speed</th></tr></thead>
          <tbody>
            {shown.slice(0, ROW_LIMIT).map((b) => (
              <tr key={b.busId} className={b.busId === selectedBusId ? "selected" : ""} onClick={() => {
                set({ selectedBusId: b.busId });
                if (b.queuePosition === null) set({ focus: { lon: b.lon, lat: b.lat } });
              }}>
                <td><b>{b.busId}</b></td>
                <td><StateChip b={b} />{b.queuePosition !== null && <span className="muted"> #{b.queuePosition + 1}</span>}</td>
                <td>{b.direction === "outbound" ? "→" : "←"}</td>
                <td><div className="progress"><i style={{ width: `${b.measure * 100}%` }} /></div></td>
                <td className="num">{b.state === "RUNNING" ? kmh(b.speedMps) : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>}
        {shown.length > ROW_LIMIT && (
          <Empty>Showing the first {ROW_LIMIT} of {shown.length}. Pick a route or type a bus code to see the others.</Empty>
        )}
      </Section>
    </>
  );
}

interface BusDetail extends BusView { knobs: Record<string, any>; events: SimEvent[] }

function Inspector({ bus }: { bus: BusView }) {
  const { routes, stops, set, toast, sim } = useApp();
  const [detail, setDetail] = useState<BusDetail | null>(null);
  const [target, setTarget] = useState("");
  useEffect(() => {
    let alive = true;
    let t = 0;
    const load = () => !useApp.getState().frame?.buses[bus.busId] ? undefined : get<BusDetail>(`/sim/buses/${bus.busId}`).then((d) => alive && setDetail(d)).catch((e) => {
      // The bus was deleted (404): stop asking for it and close the inspector.
      if (e instanceof ApiError && e.status === 404) {
        window.clearInterval(t);
        if (alive) set({ selectedBusId: null });
      }
    });
    load();
    t = window.setInterval(load, 2000);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [bus.busId, set]);
  const act = async (body: Record<string, unknown>, msg: string) => {
    try {
      await post(`/sim/buses/${bus.busId}/actions`, body);
      toast("ok", msg);
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  const route = routes.find((r) => r.code === bus.routeCode);
  const rows: [string, string][] = [
    ["Route", `${bus.routeCode} ${bus.direction}${bus.pendingRouteCode ? ` → switching to ${bus.pendingRouteCode}` : ""}`],
    ["Measure", `${bus.measure.toFixed(4)} (${formatDistance(bus.distanceM)} of ${formatDistance(route?.lengthM ?? 0)})`],
    ["Speed", `${kmh(bus.speedMps)} (base ${kmh(bus.baseSpeedMps)}, ×${bus.speedFactor.toFixed(2)})`],
    ["Occupancy", bus.occupancy],
    ["Next stop", stops.find((x) => x.code === bus.nextStop)?.name ?? bus.nextStop ?? "—"],
    ["Laps", String(bus.laps)],
  ];
  if (bus.queuePosition !== null) rows.splice(1, 0, ["Gate queue", `#${bus.queuePosition + 1}${bus.gateReleaseInSeconds !== null ? `, release in ≈${Math.ceil(bus.gateReleaseInSeconds)} s` : ""}`]);
  if (bus.state === "DWELLING") rows.push(["Dwell left", `${Math.ceil(bus.dwellRemainingSeconds)} s`]);
  if (bus.blockedBy) rows.push(["Held behind", bus.blockedBy]);
  if (bus.congested) rows.push(["Congestion", bus.segmentId ?? "yes"]);
  const noise = Math.round(Math.hypot((bus.lat - bus.trueLat) * 111320, (bus.lon - bus.trueLon) * 111320 * Math.cos(bus.lat * Math.PI / 180)));
  rows.push(["GPS noise", noise ? `${noise} m from true position (hollow ring)` : "off"]);
  return (
    <Section title={bus.busId} actions={<button className="ghost small" onClick={() => set({ selectedBusId: null })}>Close</button>}>
      <div className="inspector-head"><StateChip b={bus} /><span className="muted">tick {sim?.tick}</span></div>
      <dl className="kv">
        {rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
      </dl>
      <div className="btn-row wrap">
        <button className="danger" onClick={() => act({ action: "force_offline", ticks: 30 }, `${bus.busId} is offline`)}>Force offline</button>
        <button onClick={() => act({ action: "spike_occupancy", ticks: 20 }, `${bus.busId} is crowded`)}>Spike occupancy</button>
        <select value={target} onChange={(e) => setTarget(e.target.value)}>
          <option value="">Change route at terminus…</option>
          {routes.filter((r) => r.code !== bus.routeCode).map((r) => <option key={r.id} value={r.code}>{r.code} {r.name}</option>)}
        </select>
        <button disabled={!target} onClick={() => act({ action: "reassign_route", routeCode: target }, `${bus.busId} will switch to ${target} at the terminus`)}>Apply</button>
      </div>
      {detail && (
        <details>
          <summary>Knobs and recent events</summary>
          <dl className="kv small">
            {Object.entries(detail.knobs).filter(([, v]) => typeof v !== "object").map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{String(v)}</dd></div>)}
          </dl>
          <ul className="events">
            {detail.events.slice().reverse().map((e, i) => <li key={i}><span className="muted">#{e.tick}</span> {e.message}</li>)}
          </ul>
        </details>
      )}
    </Section>
  );
}

function OfflineTab({ buses }: { buses: BusView[] }) {
  const { toast } = useApp();
  const off = buses.filter((b) => b.state === "OFFLINE").sort((a, b) => a.busId.localeCompare(b.busId, undefined, { numeric: true }));
  const online = async (id: string) => {
    try {
      await post(`/sim/buses/${id}/actions`, { action: "bring_online" });
      toast("ok", `${id} is back. It re-enters through the start gate.`);
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  return (
    <Section title={`Offline buses (${off.length})`} actions={off.length > 1 ? <button className="small" onClick={() => off.forEach((b) => online(b.busId))}>Bring all online</button> : undefined}>
      <p className="hint">Offline buses are reported to Spring as <code>OFFLINE</code> and are not drawn on the map.
        Bringing one online puts it at the back of its route's start queue, so it starts late.</p>
      {off.length === 0 && <Empty>No buses are offline.</Empty>}
      <ul className="list compact" data-testid="offline-list">
        {off.map((b) => (
          <li key={b.busId}>
            <span className="off-dot" />
            <div className="grow">
              <div className="row-title"><b>{b.busId}</b> <span className="muted">{b.routeCode} {b.direction}</span></div>
              <div className="row-sub">stopped at {formatDistance(b.distanceM)} ·{" "}
                {b.offlineRemainingSeconds === null ? "waits for manual recovery" : `back by itself in ≈${Math.ceil(b.offlineRemainingSeconds)} s`}</div>
            </div>
            <button className="primary small" onClick={() => online(b.busId)} data-testid={`online-${b.busId}`}>Bring online</button>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function RoadsTab() {
  const { routes, segments, toast, sim } = useApp();
  const tickS = sim?.tickSeconds ?? 2;
  const all = routes.flatMap((r) => r.segments.map((s) => ({ s, r })));
  const act = async (id: string, action: string) => {
    try {
      await post(`/sim/segments/${id}/actions`, action === "force_congested" ? { action, ticks: 30 } : { action });
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  return (
    <Section title="Congestion segments">
      {all.length === 0 && <Empty>No segments. Draw them in Curate → Congestion.</Empty>}
      <ul className="list compact">
        {all.map(({ s, r }) => {
          const v = segments[s.id];
          return (
            <li key={s.id} onClick={() => focusLine(slice(r.coordinates, s.fromPos, s.toPos))}>
              <Chip color={v?.congested ? "#dc2626" : "#16a34a"}>{v?.congested ? `jam ${Math.round(v.remainingTicks * tickS)} s` : "clear"}</Chip>
              <div className="grow">
                <div className="row-title"><b>{r.code}</b> {s.notes || `${formatDistance(s.fromPos * r.lengthM)} → ${formatDistance(s.toPos * r.lengthM)}`}</div>
                <div className="row-sub">p={s.congestionLikelihood ?? "default"} · ×{s.speedFactorWhenCongested ?? "default"}</div>
              </div>
              {v?.congested
                ? <button className="small" onClick={(e) => { e.stopPropagation(); act(s.id, "clear"); }}>Clear</button>
                : <button className="small danger" onClick={(e) => { e.stopPropagation(); act(s.id, "force_congested"); }}>Jam it</button>}
            </li>
          );
        })}
      </ul>
    </Section>
  );
}

const KIND_COLORS: Record<string, string> = {
  gate_release: "#7c3aed", reversed: "#0284c7", arrived_terminus: "#64748b", released: "#0284c7", bus_offline: "#dc2626", bus_online: "#16a34a",
  congestion_started: "#ea580c", congestion_ended: "#65a30d", occupancy_spike: "#db2777", route_changed: "#0891b2",
};

function EventsTab() {
  const { events, set } = useApp();
  const [kind, setKind] = useState("");
  useEffect(() => {
    if (events.length === 0) get<SimEvent[]>("/sim/events?limit=200").then((e) => set({ events: e.reverse() })).catch(() => undefined);
  }, []);
  const kinds = [...new Set(events.map((e) => e.kind))].sort();
  const shown = events.filter((e) => !kind || e.kind === kind).slice(0, 200);
  return (
    <Section title="Events" actions={<select value={kind} onChange={(e) => setKind(e.target.value)}>
      <option value="">All kinds</option>{kinds.map((k) => <option key={k}>{k}</option>)}</select>}>
      {shown.length === 0 && <Empty>Nothing has happened yet.</Empty>}
      <ul className="events" data-testid="events">
        {shown.map((e, i) => (
          <li key={i} onClick={() => e.busId && set({ selectedBusId: e.busId, liveTab: "buses" })}>
            <span className="muted mono">#{e.tick}</span>
            <Chip color={KIND_COLORS[e.kind] ?? "#64748b"}>{e.kind.replace(/_/g, " ")}</Chip>
            <span>{e.message}</span>
          </li>
        ))}
      </ul>
    </Section>
  );
}

type Kind = "number" | "bool" | string[];
const CONFIG_FIELDS: [string, string, Kind][] = [
  ["simulation.tickSeconds", "Seconds per tick", "number"],
  ["simulation.deterministic", "Deterministic (no randomness)", "bool"],
  ["queueing.enabled", "Start gate queueing", "bool"],
  ["queueing.minHeadwaySeconds", "Min headway (s)", "number"],
  ["queueing.startClearMeasure", "Leader must clear (fraction)", "number"],
  ["queueing.minSpacingMeasures", "Min spacing (fraction)", "number"],
  ["queueing.allowOvertake", "Allow overtaking", "bool"],
  ["queueing.layoverSeconds", "Layover at terminus (s)", "number"],
  ["defaultEndPolicy", "At the end of a route", ["reverse", "loop", "hold"]],
  ["defaults.baseSpeedMps", "Cruising speed (m/s)", "number"],
  ["defaults.speedJitterPct", "Speed jitter (%)", "number"],
  ["defaults.dwellSecondsMean", "Dwell mean (s)", "number"],
  ["defaults.dwellSecondsStd", "Dwell spread (s)", "number"],
  ["defaults.gpsNoiseMetersStd", "GPS noise (m)", "number"],
  ["defaults.offlineProbabilityPerHour", "Breakdowns per bus-hour", "number"],
  ["defaults.offlineRecovery", "Recovery", ["auto", "manual"]],
  ["defaults.occupancySpikeProbabilityPerTick", "Crowding spikes per tick", "number"],
  ["defaults.occupancyDriftProbabilityPerTick", "Occupancy drift per tick", "number"],
  ["defaults.routeChangeProbability", "Route change chance at terminus", "number"],
  ["defaults.segment.congestionLikelihood", "Default congestion likelihood", "number"],
  ["defaults.segment.speedFactorWhenCongested", "Default congested speed factor", "number"],
  ["routeChange.maxTerminusDistanceM", "Route change max terminus gap (m)", "number"],
  ["ingest.enabled", "Send positions to Spring", "bool"],
  ["ingest.everyTicks", "Send every N ticks", "number"],
  ["ingest.offlineReporting", "Offline buses in the feed", ["status", "omit"]],
  ["ingest.allowFastClock", "Allow sending when faster than 1×", "bool"],
];

const getPath = (o: any, p: string) => p.split(".").reduce((a, k) => (a == null ? a : a[k]), o);
function nested(p: string, v: unknown): Record<string, unknown> {
  return p.split(".").reduceRight<any>((acc, k) => ({ [k]: acc }), v);
}

function ConfigTab() {
  const { toast } = useApp();
  const [cfg, setCfg] = useState<ConfigView | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const load = () => get<ConfigView>("/config").then(setCfg);
  useEffect(() => {
    load();
  }, []);
  const apply = async (path: string, value: unknown) => {
    try {
      setCfg(await patch<ConfigView>("/config", nested(path, value)));
      setDrafts((d) => {
        const n = { ...d };
        delete n[path];
        return n;
      });
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  const run = async (path: string, msg: string) => {
    try {
      setCfg(await post<ConfigView>(path));
      toast("ok", msg);
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  if (!cfg) return null;
  return (
    <Section title="Live config" actions={<span className="muted small">{cfg.path?.split("/").pop()}</span>}>
      <p className="hint">Changes apply on the next tick. They stay in memory until you save them to the YAML file
        (comments are kept).</p>
      <div className="btn-row">
        <button className="primary" disabled={!cfg.unsaved} onClick={() => run("/config/save", "Saved to the config file")}>Save to file</button>
        <button disabled={!cfg.unsaved} onClick={() => run("/config/discard", "Runtime changes discarded")}>Discard</button>
        <span className="spacer" />
        <button className="ghost" onClick={() => run("/config/reload", "Reloaded from the file")}>Reload file</button>
      </div>
      <div className="config-grid">
        {CONFIG_FIELDS.map(([path, label, kind]) => {
          const value = getPath(cfg.effective, path);
          const origin = cfg.origins[path] ?? "default";
          return (
            <div key={path} className="config-row" title={path}>
              <span className="config-label">{label}<span className={`origin o-${origin}`}>{origin}</span></span>
              {kind === "bool" ? (
                <input type="checkbox" checked={!!value} onChange={(e) => apply(path, e.target.checked)} />
              ) : Array.isArray(kind) ? (
                <select value={String(value)} onChange={(e) => apply(path, e.target.value)}>
                  {kind.map((k) => <option key={k}>{k}</option>)}
                </select>
              ) : (
                <input className="num-input" value={drafts[path] ?? String(value ?? "")}
                  onChange={(e) => setDrafts({ ...drafts, [path]: e.target.value })}
                  onBlur={() => drafts[path] !== undefined && drafts[path] !== String(value) && apply(path, Number(drafts[path]))}
                  onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
              )}
            </div>
          );
        })}
      </div>
    </Section>
  );
}
