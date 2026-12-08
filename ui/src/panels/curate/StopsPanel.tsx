import { useState } from "react";
import { del, describeError, patch, post } from "../../api/client";
import type { Stop } from "../../api/types";
import { useApp } from "../../state/store";
import { ConfirmButton, Empty, Field, Section } from "../../components/ui";

export default function StopsPanel() {
  const { stops, tool, pendingStop, set, toast, refreshNetwork } = useApp();
  const [name, setName] = useState("");
  const [terminus, setTerminus] = useState(false);
  const [filter, setFilter] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const adding = tool === "add-stop";
  const save = async () => {
    if (!pendingStop) return;
    try {
      const s = await post<Stop>("/stops", { lon: pendingStop[0], lat: pendingStop[1], name: name || null, isTerminus: terminus });
      toast("ok", `Added ${s.name}${s.routes.length ? ` on ${s.routes.join(", ")}` : " (not on any route yet)"}`);
      setName("");
      setTerminus(false);
      set({ pendingStop: null });
      await refreshNetwork();
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  const shown = stops.filter((s) => !filter || `${s.name} ${s.code} ${s.routes.join(" ")}`.toLowerCase().includes(filter.toLowerCase()));
  return (
    <>
      <Section title="Add stops" actions={
        <button className={adding ? "primary on" : "primary"} onClick={() => set({ tool: adding ? "none" : "add-stop", pendingStop: null })}>
          {adding ? "Done adding" : "+ Add stops"}
        </button>}>
        {adding && !pendingStop && <div className="instructions"><b>Click the map</b> where buses stop. Stops within 40 m of a route are attached to it automatically.</div>}
        {!adding && <p className="hint">Drag any stop on the map to move it. Moving a stop re-attaches it to nearby routes.</p>}
        {pendingStop && (
          <div className="card">
            <Field label="Stop name"><input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Stadium"
              onKeyDown={(e) => e.key === "Enter" && save()} /></Field>
            <label className="check"><input type="checkbox" checked={terminus} onChange={(e) => setTerminus(e.target.checked)} /> Terminus</label>
            <div className="btn-row">
              <button className="primary" onClick={save} data-testid="save-stop">Save stop</button>
              <button className="ghost" onClick={() => set({ pendingStop: null })}>Discard</button>
            </div>
          </div>
        )}
      </Section>
      <Section title={`Stops (${stops.length})`}>
        <input className="search" placeholder="Filter stops" value={filter} onChange={(e) => setFilter(e.target.value)} />
        {stops.length === 0 && <Empty>No stops yet. Route termini are created when you save a route.</Empty>}
        <ul className="list compact">
          {shown.map((s) => (
            <li key={s.id} onClick={() => set({ focus: { lon: s.lon, lat: s.lat, zoom: 16 } })}>
              <span className={`stop-dot ${s.isTerminus ? "term" : ""}`} />
              {editing === s.id ? <StopEdit stop={s} done={() => setEditing(null)} /> : (
                <>
                  <div className="grow">
                    <div className="row-title">{s.name}</div>
                    <div className="row-sub">{s.routes.length ? s.routes.join(", ") : <span className="warn">not on a route</span>}
                      {s.isTerminus && " · terminus"}</div>
                  </div>
                  <button className="small ghost" onClick={(e) => { e.stopPropagation(); setEditing(s.id); }}>Edit</button>
                  <ConfirmButton className="small danger" label="Delete"
                    confirm={s.routes.length ? `Also leaves ${s.routes.length > 3 ? `${s.routes.length} routes` : s.routes.join(", ")}. Delete?` : "Delete?"}
                    onConfirm={async () => {
                    try {
                      await del(`/stops/${s.id}`);
                      await refreshNetwork();
                    } catch (e) {
                      toast("error", describeError(e));
                    }
                  }} />
                </>
              )}
            </li>
          ))}
        </ul>
      </Section>
    </>
  );
}

function StopEdit({ stop, done }: { stop: Stop; done: () => void }) {
  const { toast, refreshNetwork } = useApp();
  const [name, setName] = useState(stop.name);
  const [terminus, setTerminus] = useState(stop.isTerminus);
  const save = async () => {
    try {
      await patch(`/stops/${stop.id}`, { name, isTerminus: terminus, version: stop.version });
      await refreshNetwork();
      done();
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  return (
    <div className="grow inline-edit" onClick={(e) => e.stopPropagation()}>
      <input value={name} autoFocus onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && save()} />
      <label className="check"><input type="checkbox" checked={terminus} onChange={(e) => setTerminus(e.target.checked)} /> Terminus</label>
      <button className="small primary" onClick={save}>Save</button>
      <button className="small ghost" onClick={done}>Cancel</button>
    </div>
  );
}
