import { useEffect, useState } from "react";
import { ApiError, del, describeError, get, patch, post } from "../../api/client";
import type { Route } from "../../api/types";
import { formatDistance, lineLength } from "../../map/geo";
import { focusLine, useApp } from "../../state/store";
import { ConfirmButton, Empty, Field, Modal, Section, Swatch, timeAgo } from "../../components/ui";
import { ImportButton } from "./ImportNetwork";

const PALETTE = ["#2563eb", "#db2777", "#059669", "#d97706", "#7c3aed", "#0891b2", "#dc2626", "#4d7c0f"];

export default function RoutesPanel() {
  const draft = useApp((s) => s.routeDraft);
  return draft ? <DraftEditor /> : <RouteList />;
}

function RouteList() {
  const { routes, selectedRouteId, set } = useApp();
  const selected = routes.find((r) => r.id === selectedRouteId);
  const start = async () => {
    set({ routeDraft: { routeId: null, coords: [] }, tool: "draw-route", selectedRouteId: null });
  };
  return (
    <>
      <Section title={`Routes (${routes.length})`} actions={<button className="primary" onClick={start}>+ Draw route</button>}>
        <p className="hint">Each route is one corridor drawn from its start terminus to its end terminus. Buses run it
          outbound, then reverse and run it back inbound.</p>
        {routes.length === 0 && (
          <Empty>No routes yet. Press <b>Draw route</b> and click along a road on the map, or load a network file
            someone exported.<div className="btn-row center"><ImportButton label="Import network file…" /></div></Empty>
        )}
        <ul className="list">
          {routes.map((r) => (
            <li key={r.id} className={r.id === selectedRouteId ? "selected" : ""} data-route={r.code}
              onClick={() => {
                set({ selectedRouteId: r.id === selectedRouteId ? null : r.id });
                if (r.id !== selectedRouteId) focusLine(r.coordinates);
              }}>
              <Swatch color={r.color} />
              <div className="grow">
                <div className="row-title"><b>{r.code}</b> {r.name}</div>
                <div className="row-sub">{formatDistance(r.lengthM)} · {r.stops.length} stops · {r.busCount} buses
                  {r.updatedBy && <> · {r.updatedBy} {timeAgo(r.updatedAt)}</>}</div>
              </div>
            </li>
          ))}
        </ul>
      </Section>
      {selected && <RouteDetail key={selected.id} route={selected} />}
    </>
  );
}

function RouteDetail({ route }: { route: Route }) {
  const { set, toast, refreshNetwork } = useApp();
  const [name, setName] = useState(route.name);
  const [color, setColor] = useState(route.color);
  const save = async () => {
    try {
      await patch(`/routes/${route.id}`, { name, color, version: route.version });
      toast("ok", `Saved ${route.code}`);
      await refreshNetwork();
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  const remove = async () => {
    try {
      await del(`/routes/${route.id}`);
      set({ selectedRouteId: null });
      toast("ok", `Deleted ${route.code}`);
      await refreshNetwork();
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  return (
    <Section title={`${route.code} details`}>
      <div className="grid2">
        <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Colour">
          <div className="palette">
            {PALETTE.map((c) => (
              <button key={c} className={`dot ${c === color ? "on" : ""}`} style={{ background: c }} aria-label={c} onClick={() => setColor(c)} />
            ))}
          </div>
        </Field>
      </div>
      <div className="btn-row">
        <button className="primary" onClick={save} disabled={name === route.name && color === route.color}>Save</button>
        <button onClick={() => set({ routeDraft: { routeId: route.id, coords: route.coordinates.map((c) => [c[0], c[1]]) }, tool: "draw-route" })}>
          Edit path
        </button>
        <span className="spacer" />
        <ConfirmButton label="Delete" confirm={route.busCount ? `Delete with ${route.busCount} buses?` : "Delete route?"} onConfirm={remove} />
      </div>
      <h4>Stops in order</h4>
      <ol className="stops-order">
        {route.stops.map((s) => (
          <li key={s.stopId}>
            <span className={`stop-dot ${s.isTerminus ? "term" : ""}`} />
            <span className="grow">{s.name}</span>
            <span className="muted">{formatDistance(s.distanceM)}</span>
          </li>
        ))}
      </ol>
      {route.segments.length > 0 && <p className="hint">{route.segments.length} congestion segment(s). See the Congestion tab.</p>}
    </Section>
  );
}

function DraftEditor() {
  const { routeDraft: d, routes, set, toast, refreshNetwork } = useApp();
  const editing = d?.routeId ? routes.find((r) => r.id === d.routeId) : null;
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [startName, setStartName] = useState("");
  const [endName, setEndName] = useState("");
  const [color, setColor] = useState(PALETTE[routes.length % PALETTE.length]);
  const [dup, setDup] = useState<{ code: string; distance: number } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!editing) get<{ code: string }>("/routes/next-code").then((r) => setCode(r.code)).catch(() => undefined);
  }, [editing]);
  if (!d) return null;
  const cancel = () => set({ routeDraft: null, tool: "none" });
  const length = d.coords.length > 1 ? lineLength(d.coords) : 0;
  const save = async (force = false) => {
    setBusy(true);
    try {
      if (!force) {
        // ask first, so a near-duplicate is a question rather than a failed request
        const chk = await post<{ duplicateOf: { code: string; meanDistanceM: number } | null }>("/routes/check",
          { coordinates: d.coords, excludeRoute: editing?.id ?? null });
        if (chk.duplicateOf) {
          setDup({ code: chk.duplicateOf.code, distance: chk.duplicateOf.meanDistanceM ?? 0 });
          return;
        }
      }
      if (editing) {
        await patch(`/routes/${editing.id}`, { coordinates: d.coords, attachStops: "auto", force, version: editing.version });
        toast("ok", `Updated path of ${editing.code}`);
      } else {
        const r = await post<Route>("/routes", {
          coordinates: d.coords, code: code || null, name: name || null, color,
          startName: startName || null, endName: endName || null, force,
        });
        toast("ok", `Created ${r.code} (${formatDistance(r.lengthM)}, ${r.stops.length} stops)`);
        set({ selectedRouteId: r.id });
      }
      set({ routeDraft: null, tool: "none" });
      setDup(null);
      await refreshNetwork();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.body?.duplicateOf) {
        setDup({ code: e.body.duplicateOf.code ?? e.body.duplicateOf, distance: e.body.duplicateOf.meanDistanceM ?? 0 });
      } else toast("error", describeError(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Section title={editing ? `Edit path of ${editing.code}` : "New route"}>
      <div className="instructions">
        <b>Click the map</b> to add points from the start terminus to the end terminus. <b>Drag</b> a point to move it,
        <b> right-click</b> a point to remove it.
      </div>
      <div className="draft-stats">
        <span><b>{d.coords.length}</b> points</span>
        <span><b>{formatDistance(length)}</b></span>
      </div>
      {!editing && (
        <>
          <div className="grid2">
            <Field label="Code"><input value={code} onChange={(e) => setCode(e.target.value)} placeholder="R1" /></Field>
            <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} placeholder="Mexico – Meskel" /></Field>
            <Field label="Start terminus" hint="Reuses a stop already there"><input value={startName} onChange={(e) => setStartName(e.target.value)} placeholder="Mexico" /></Field>
            <Field label="End terminus"><input value={endName} onChange={(e) => setEndName(e.target.value)} placeholder="Meskel Square" /></Field>
          </div>
          <Field label="Colour">
            <div className="palette">
              {PALETTE.map((c) => (
                <button key={c} className={`dot ${c === color ? "on" : ""}`} style={{ background: c }} aria-label={c} onClick={() => setColor(c)} />
              ))}
            </div>
          </Field>
        </>
      )}
      <div className="btn-row">
        <button className="primary" disabled={d.coords.length < 2 || busy} onClick={() => save(false)} data-testid="save-route">
          {editing ? "Save path" : "Save route"}
        </button>
        <button disabled={!d.coords.length} onClick={() => set({ routeDraft: { ...d, coords: d.coords.slice(0, -1) } })}>Undo</button>
        <button disabled={!d.coords.length} onClick={() => set({ routeDraft: { ...d, coords: [] } })}>Clear</button>
        <span className="spacer" />
        <button className="ghost" onClick={cancel}>Cancel</button>
      </div>
      {dup && (
        <Modal title="This looks like an existing route" onClose={() => setDup(null)}>
          <p>The path you drew is almost the same as route <b>{dup.code}</b>
            {dup.distance ? <> (on average {Math.round(dup.distance)} m apart)</> : null}. Someone may already have added it.</p>
          <div className="btn-row">
            <button onClick={() => setDup(null)}>Go back</button>
            <span className="spacer" />
            <button className="primary" onClick={() => save(true)}>Save anyway</button>
          </div>
        </Modal>
      )}
    </Section>
  );
}
