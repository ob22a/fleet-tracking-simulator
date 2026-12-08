import { useEffect, useState } from "react";
import { getAuthor, setAuthor } from "./api/client";
import MapView from "./map/MapView";
import BusesPanel from "./panels/curate/BusesPanel";
import CongestionPanel from "./panels/curate/CongestionPanel";
import HistoryPanel from "./panels/curate/HistoryPanel";
import NetworkPanel from "./panels/curate/NetworkPanel";
import RoutesPanel from "./panels/curate/RoutesPanel";
import StopsPanel from "./panels/curate/StopsPanel";
import LivePanel from "./panels/live/LivePanel";
import { CurateTab, useApp } from "./state/store";

const CURATE_TABS: [CurateTab, string][] = [
  ["routes", "Routes"], ["stops", "Stops"], ["congestion", "Congestion"], ["buses", "Buses"], ["network", "Network"], ["history", "History"],
];

const FEED_COLORS: Record<string, string> = { ok: "#16a34a", retrying: "#d97706", error: "#dc2626", rejected: "#dc2626", paused: "#64748b", disabled: "#94a3b8" };

export default function App() {
  const { mode, curateTab, set, meta, sim, publisher, connected, networkNotice, toasts } = useApp();
  const changeTab = (t: CurateTab) => set({ curateTab: t, tool: "none", routeDraft: null, pendingStop: null, segmentDraft: null });
  return (
    <div className={`app mode-${mode}`}>
      <header className="topbar">
        <div className="brand"><span className="logo">V</span> Velocity <span className="muted">bus simulator</span></div>
        <div className="mode-switch" role="tablist">
          <button role="tab" className={mode === "curate" ? "on" : ""} onClick={() => { set({ mode: "curate" }); }}>Curate network</button>
          <button role="tab" className={mode === "live" ? "on" : ""} data-testid="mode-live"
            onClick={() => set({ mode: "live", tool: "none", routeDraft: null, pendingStop: null, segmentDraft: null })}>Live debug</button>
        </div>
        <span className="spacer" />
        {networkNotice && (
          <button className="notice" onClick={() => set({ networkNotice: null })} title="Dismiss">{networkNotice} ✕</button>
        )}
        <div className="status">
          <span className={`dot ${connected ? "ok" : "bad"}`} title={connected ? "Live stream connected" : "Reconnecting"} />
          {sim && <span>{sim.status === "running" ? "Running" : "Paused"} · {sim.buses} buses · {sim.timeScale}×</span>}
        </div>
        {publisher && (
          <span className="feed" style={{ borderColor: FEED_COLORS[publisher.state], color: FEED_COLORS[publisher.state] }}
            title={publisher.lastError ?? publisher.target ?? ""}>
            Spring feed: {publisher.state}{publisher.state === "ok" ? ` · ${publisher.sent} sent` : ""}
          </span>
        )}
        <AuthorBox fallback={meta?.author ?? ""} />
      </header>
      <aside className="sidebar">
        {mode === "curate" ? (
          <>
            <nav className="subtabs">
              {CURATE_TABS.map(([k, label]) => (
                <button key={k} className={curateTab === k ? "on" : ""} onClick={() => changeTab(k)} data-tab={k}>{label}</button>
              ))}
            </nav>
            <div className="tab-body">
              {curateTab === "routes" && <RoutesPanel />}
              {curateTab === "stops" && <StopsPanel />}
              {curateTab === "congestion" && <CongestionPanel />}
              {curateTab === "buses" && <BusesPanel />}
              {curateTab === "network" && <NetworkPanel />}
              {curateTab === "history" && <HistoryPanel />}
            </div>
          </>
        ) : <LivePanel />}
      </aside>
      <main className="main"><MapView /></main>
      <div className="toasts">
        {toasts.map((t) => <div key={t.id} className={`toast ${t.kind}`}>{t.text}</div>)}
      </div>
    </div>
  );
}

function AuthorBox({ fallback }: { fallback: string }) {
  const [name, setName] = useState(getAuthor());
  useEffect(() => {
    if (!getAuthor() && fallback) {
      setAuthor(fallback);
      setName(fallback);
    }
  }, [fallback]);
  return (
    <label className="author" title="Your name is recorded on every change you make">
      <span>You</span>
      <input value={name} onChange={(e) => setName(e.target.value)} onBlur={() => setAuthor(name.trim())} placeholder="your name"
        data-testid="author" />
    </label>
  );
}
