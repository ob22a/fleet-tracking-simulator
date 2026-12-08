import { useState } from "react";
import { describeError, patch, post } from "../../api/client";
import type { Bus } from "../../api/types";
import { useApp } from "../../state/store";
import { ConfirmButton, Empty, Field, Section, Swatch, num } from "../../components/ui";

export default function BusesPanel() {
  const { routes, buses, toast, refreshNetwork } = useApp();
  const [routeId, setRouteId] = useState(routes[0]?.id ?? "");
  const [count, setCount] = useState("5");
  const [prefix, setPrefix] = useState("");
  const [speed, setSpeed] = useState("");
  const [offline, setOffline] = useState("");
  const [busy, setBusy] = useState(false);
  const rid = routeId || routes[0]?.id;
  const add = async () => {
    const overrides: Record<string, number> = {};
    if (num(speed) !== null) overrides.baseSpeedMps = num(speed)!;
    if (num(offline) !== null) overrides.offlineProbabilityPerHour = num(offline)!;
    setBusy(true);
    try {
      const made = await post<Bus[]>("/buses", { routeId: rid, count: Number(count) || 1, prefix: prefix || null,
        overrides: Object.keys(overrides).length ? overrides : null });
      toast("ok", `Added ${made.length} bus${made.length === 1 ? "" : "es"}: ${made[0].code}${made.length > 1 ? ` … ${made[made.length - 1].code}` : ""}`);
      await refreshNetwork();
    } catch (e) {
      toast("error", describeError(e));
    } finally {
      setBusy(false);
    }
  };
  const removeAll = async (list: Bus[]) => {
    try {
      await post("/buses/delete", { ids: list.map((b) => b.id) });
      await refreshNetwork();
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  return (
    <>
      <Section title="Add buses">
        {routes.length === 0 ? <Empty>Draw a route first.</Empty> : (
          <>
            <div className="grid2">
              <Field label="Route" wide>
                <select value={rid} onChange={(e) => setRouteId(e.target.value)} data-testid="bus-route">
                  {routes.map((r) => <option key={r.id} value={r.id}>{r.code} {r.name}</option>)}
                </select>
              </Field>
              <Field label="How many"><input type="number" min={1} max={200} value={count} onChange={(e) => setCount(e.target.value)} data-testid="bus-count" /></Field>
              <Field label="Code prefix" hint="Codes become PREFIX-01, -02 …"><input value={prefix} onChange={(e) => setPrefix(e.target.value)}
                placeholder={routes.find((r) => r.id === rid)?.code} /></Field>
              <Field label="Speed m/s" hint="blank = the config default"><input value={speed} onChange={(e) => setSpeed(e.target.value)} placeholder="default" /></Field>
              <Field label="Breakdowns / hour" hint="blank = default"><input value={offline} onChange={(e) => setOffline(e.target.value)} placeholder="default" /></Field>
            </div>
            <div className="btn-row"><button className="primary" disabled={busy} onClick={add} data-testid="add-buses">Add buses</button></div>
            <p className="hint">New buses join the start gate queue of their route and depart one by one.</p>
          </>
        )}
      </Section>
      <Section title={`Fleet (${buses.length})`}>
        {buses.length === 0 && <Empty>No buses yet.</Empty>}
        {routes.filter((r) => buses.some((b) => b.routeId === r.id)).map((r) => {
          const list = buses.filter((b) => b.routeId === r.id);
          return (
            <div key={r.id} className="fleet-group">
              <div className="fleet-head">
                <Swatch color={r.color} /> <b>{r.code}</b> <span className="muted">{list.length} buses</span>
                <span className="spacer" />
                <ConfirmButton className="small danger" label="Remove all" confirm={`Remove ${list.length}?`} onConfirm={() => removeAll(list)} />
              </div>
              <div className="bus-tags">
                {list.map((b) => (
                  <span key={b.id} className={`bus-tag ${b.active ? "" : "inactive"}`} title={Object.keys(b.overrides).length ? JSON.stringify(b.overrides) : "default knobs"}>
                    {b.code}
                    <button className="tag-btn" title={b.active ? "Take out of service" : "Put in service"} onClick={async () => {
                      await patch(`/buses/${b.id}`, { active: !b.active, version: b.version }).catch((e) => toast("error", describeError(e)));
                      await refreshNetwork();
                    }}>{b.active ? "on" : "off"}</button>
                    <button className="tag-btn x" title="Delete" onClick={() => removeAll([b])}>×</button>
                  </span>
                ))}
              </div>
            </div>
          );
        })}
      </Section>
    </>
  );
}
