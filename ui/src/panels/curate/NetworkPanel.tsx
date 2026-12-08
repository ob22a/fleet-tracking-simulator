import { useEffect, useRef, useState } from "react";
import { describeError, get, post } from "../../api/client";
import type { Violation } from "../../api/types";
import { useApp } from "../../state/store";
import { Chip, Empty, Modal, Section, timeAgo } from "../../components/ui";

interface PublishEntry { id: number; at: string; author: string; target: string; revision: number; status: string;
  httpStatus: number | null; counts: Record<string, number>; error: string | null }

export default function NetworkPanel() {
  const { routes, stops, buses, toast, refreshNetwork } = useApp();
  const [violations, setViolations] = useState<Violation[] | null>(null);
  const [log, setLog] = useState<PublishEntry[]>([]);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const [importUrl, setImportUrl] = useState<string | null>(null);
  const [mode, setMode] = useState<"merge" | "replace">("merge");
  const loadLog = () => get<PublishEntry[]>("/network/publish-log").then(setLog).catch(() => undefined);
  const validate = () => get<{ ok: boolean; violations: Violation[] }>("/network/validate").then((r) => setViolations(r.violations));
  useEffect(() => {
    get<{ effective: { ingest: { enabled: boolean; baseUrl: string; networkImportPath: string } } }>("/config").then((c) => {
      const i = c.effective.ingest;
      setImportUrl(i.baseUrl.replace(/\/$/, "") + i.networkImportPath);
    }).catch(() => undefined);
    loadLog();
    validate();
  }, [routes, stops, buses]);
  const exportPkg = async (withConditions: boolean) => {
    const pkg = await get(`/network/export?includeConditions=${withConditions}`);
    const blob = new Blob([JSON.stringify(pkg, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${pkg.package?.fixtureSet ?? "network"}-r${pkg.package?.revision ?? 0}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  };
  const importPkg = async (f: File) => {
    try {
      const pkg = JSON.parse(await f.text());
      const r = await post<{ imported: Record<string, number> }>("/network/import", { package: pkg, mode });
      toast("ok", `Imported ${Object.entries(r.imported).map(([k, v]) => `${v} ${k}`).join(", ")}`);
      await refreshNetwork();
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  const publish = async () => {
    setBusy(true);
    try {
      const r = await post<{ ok: boolean; httpStatus: number | null; error: string | null; sent: Record<string, number> }>("/network/publish");
      if (r.ok) toast("ok", `Published ${r.sent.routes} routes, ${r.sent.stops} stops, ${r.sent.buses} buses`);
      else toast("error", `Publish failed: ${r.error ?? `HTTP ${r.httpStatus}`}`);
    } catch (e) {
      toast("error", describeError(e));
    } finally {
      setBusy(false);
      setConfirm(false);
      loadLog();
    }
  };
  const errors = violations?.filter((v) => v.severity === "error") ?? [];
  const warnings = violations?.filter((v) => v.severity === "warning") ?? [];
  return (
    <>
      <Section title="Check" actions={<button onClick={validate}>Re-check</button>}>
        <div className="stat-row">
          <div className="stat"><b>{routes.length}</b><span>routes</span></div>
          <div className="stat"><b>{stops.length}</b><span>stops</span></div>
          <div className="stat"><b>{buses.length}</b><span>buses</span></div>
          <div className="stat"><b>{routes.reduce((n, r) => n + r.segments.length, 0)}</b><span>segments</span></div>
        </div>
        {violations && errors.length === 0 && warnings.length === 0 && <div className="ok-box">Everything looks good.</div>}
        <ul className="violations">
          {errors.map((v, i) => <li key={`e${i}`} className="error">{v.message}</li>)}
          {warnings.map((v, i) => <li key={`w${i}`} className="warning">{v.message}</li>)}
        </ul>
      </Section>
      <Section title="Publish to Spring">
        <p className="hint">Sends the stops, routes (outbound and inbound) and buses to the backend's network import.
          Target: <code>{importUrl ?? "…"}</code></p>
        <div className="btn-row">
          <button className="primary" disabled={errors.length > 0 || busy} onClick={() => setConfirm(true)}>Publish…</button>
        </div>
        {log.length === 0 ? <Empty>Not published yet.</Empty> : (
          <ul className="list compact">
            {log.slice(0, 8).map((p) => (
              <li key={p.id}>
                <Chip color={p.status === "ok" ? "#16a34a" : "#dc2626"}>{p.status}</Chip>
                <div className="grow">
                  <div className="row-title">rev {p.revision} by {p.author}</div>
                  <div className="row-sub">{timeAgo(p.at)} · {p.counts?.routes ?? 0} routes, {p.counts?.buses ?? 0} buses
                    {p.error && <span className="warn"> · {p.error.slice(0, 80)}</span>}</div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Section>
      <Section title="Export / import">
        <div className="btn-row">
          <button onClick={() => exportPkg(false)}>Export network</button>
          <button onClick={() => exportPkg(true)}>Export with congestion</button>
        </div>
        <div className="btn-row">
          <select value={mode} onChange={(e) => setMode(e.target.value as "merge" | "replace")}>
            <option value="merge">Merge into current</option>
            <option value="replace">Replace everything</option>
          </select>
          <button onClick={() => file.current?.click()}>Import file…</button>
          <input ref={file} type="file" accept="application/json,.json" hidden onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) importPkg(f);
            e.target.value = "";
          }} />
        </div>
      </Section>
      {confirm && (
        <Modal title="Publish the network?" onClose={() => setConfirm(false)}>
          <p>This sends {routes.length} routes ({routes.length * 2} directed records), {stops.length} stops and {buses.length} buses
            to <code>{importUrl ?? "the backend"}</code>. Spring replaces what this simulator published before.</p>
          <div className="btn-row">
            <button onClick={() => setConfirm(false)}>Cancel</button>
            <span className="spacer" />
            <button className="primary" disabled={busy} onClick={publish} data-testid="confirm-publish">Publish</button>
          </div>
        </Modal>
      )}
    </>
  );
}
