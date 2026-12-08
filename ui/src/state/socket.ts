// Live stream client (contracts/asyncapi.yaml). Reconnects automatically.
import { useApp } from "./store";
import { get } from "../api/client";
import type { BusView, Meta, PublisherStatus, SegmentView, SimEvent, SimState } from "../api/types";

let ws: WebSocket | null = null;
let retry = 0;
let everConnected = false;

/** Load everything the UI shows from the REST API (at start and after the server comes back). */
export async function syncAll() {
  const st = useApp.getState();
  const [meta, sim, publisher] = await Promise.all([
    get<Meta>("/meta"), get<SimState>("/sim/state"), get<PublisherStatus>("/ingest/status"),
  ]);
  st.set({ meta, sim, publisher });
  await st.refreshNetwork();
}
let refreshTimer: number | undefined;

function scheduleRefresh() {
  window.clearTimeout(refreshTimer);
  refreshTimer = window.setTimeout(() => useApp.getState().refreshNetwork().catch(() => undefined), 150);
}

export function connectLive() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/live`);
  ws.onopen = () => {
    retry = 0;
    useApp.getState().set({ connected: true });
    // The server may have restarted with another network or config while we were away.
    if (everConnected) syncAll().catch(() => undefined);
    everConnected = true;
  };
  ws.onclose = () => {
    useApp.getState().set({ connected: false });
    retry = Math.min(retry + 1, 6);
    window.setTimeout(connectLive, 500 * retry);
  };
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    const st = useApp.getState();
    switch (msg.type) {
      case "tick": {
        const buses: Record<string, BusView> = {};
        for (const b of msg.buses as BusView[]) buses[b.busId] = b;
        const segments: Record<string, SegmentView> = {};
        for (const s of msg.segments as SegmentView[]) segments[s.id] = s;
        const sim = st.sim ? { ...st.sim, tick: msg.tick, simTime: msg.simTime } : st.sim;
        st.set({ prevFrame: st.frame, frame: { at: performance.now(), buses }, segments, sim });
        break;
      }
      case "event": {
        const events = [msg as SimEvent, ...st.events].slice(0, 400);
        st.set({ events });
        break;
      }
      case "status":
        st.set({ sim: msg.sim, publisher: msg.publisher });
        break;
      case "changed":
        if (msg.what === "network") {
          const me = localStorage.getItem("vsim.author") || st.meta?.author;
          if (msg.by && msg.by !== me) st.set({ networkNotice: `Network updated by ${msg.by}` });
          scheduleRefresh();
        }
        break;
      default:
        break;
    }
  };
}

export function sendPing() {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "ping" }));
}
