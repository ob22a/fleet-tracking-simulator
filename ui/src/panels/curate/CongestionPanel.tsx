import { useState } from "react";
import { del, describeError, post } from "../../api/client";
import { formatDistance, slice } from "../../map/geo";
import { focusLine, useApp } from "../../state/store";
import { ConfirmButton, Empty, Field, Section, Swatch, num } from "../../components/ui";

export default function CongestionPanel() {
  const { routes, segmentDraft: d, set, toast, refreshNetwork } = useApp();
  const [routeId, setRouteId] = useState(routes[0]?.id ?? "");
  const [likelihood, setLikelihood] = useState("0.3");
  const [factor, setFactor] = useState("0.4");
  const [holdMin, setHoldMin] = useState("");
  const [holdMax, setHoldMax] = useState("");
  const [notes, setNotes] = useState("");
  const route = routes.find((r) => r.id === (d?.routeId ?? routeId));
  const pick = () => {
    if (!route) return;
    set({ segmentDraft: { routeId: route.id, fromPos: null, toPos: null }, tool: "pick-segment", selectedRouteId: null });
    focusLine(route.coordinates);
  };
  const cancel = () => set({ segmentDraft: null, tool: "none" });
  const save = async () => {
    if (!d || d.fromPos === null || d.toPos === null) return;
    try {
      await post("/segments", {
        routeId: d.routeId, fromPos: d.fromPos, toPos: d.toPos, congestionLikelihood: num(likelihood),
        speedFactorWhenCongested: num(factor), holdTicksMin: num(holdMin), holdTicksMax: num(holdMax), notes,
      });
      toast("ok", "Congestion segment saved");
      cancel();
      setNotes("");
      await refreshNetwork();
    } catch (e) {
      toast("error", describeError(e));
    }
  };
  const all = routes.flatMap((r) => r.segments.map((s) => ({ s, r })));
  return (
    <>
      <Section title="Mark a congested stretch">
        <p className="hint">A segment is a stretch of one route where traffic sometimes slows buses down (junctions,
          traffic lights, markets). Likelihood is the share of time it is congested.</p>
        {routes.length === 0 ? <Empty>Draw a route first.</Empty> : !d ? (
          <div className="btn-row">
            <select value={routeId} onChange={(e) => setRouteId(e.target.value)}>
              {routes.map((r) => <option key={r.id} value={r.id}>{r.code} {r.name}</option>)}
            </select>
            <button className="primary" onClick={pick}>Pick on map</button>
          </div>
        ) : (
          <div className="card">
            <div className="instructions">
              {d.fromPos === null ? <>Click the <b>start</b> of the stretch on {route?.code}.</> :
                d.toPos === null ? <>Now click the <b>end</b> of the stretch.</> :
                  <>Stretch of <b>{formatDistance(((d.toPos - d.fromPos) * (route?.lengthM ?? 0)))}</b> selected. Click again to restart.</>}
            </div>
            <div className="grid2">
              <Field label="Likelihood (0–1)"><input value={likelihood} onChange={(e) => setLikelihood(e.target.value)} /></Field>
              <Field label="Speed when congested" hint="0.4 = 40% of normal"><input value={factor} onChange={(e) => setFactor(e.target.value)} /></Field>
              <Field label="Hold ticks min" hint="blank = default"><input value={holdMin} onChange={(e) => setHoldMin(e.target.value)} /></Field>
              <Field label="Hold ticks max"><input value={holdMax} onChange={(e) => setHoldMax(e.target.value)} /></Field>
            </div>
            <Field label="Notes"><input value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="e.g. Meskel roundabout" /></Field>
            <div className="btn-row">
              <button className="primary" disabled={d.toPos === null} onClick={save} data-testid="save-segment">Save segment</button>
              <span className="spacer" />
              <button className="ghost" onClick={cancel}>Cancel</button>
            </div>
          </div>
        )}
      </Section>
      <Section title={`Segments (${all.length})`}>
        {all.length === 0 && <Empty>No congestion segments yet.</Empty>}
        <ul className="list compact">
          {all.map(({ s, r }) => (
            <li key={s.id} onClick={() => focusLine(slice(r.coordinates, s.fromPos, s.toPos))}>
              <Swatch color={r.color} />
              <div className="grow">
                <div className="row-title"><b>{r.code}</b> {formatDistance(s.fromPos * r.lengthM)} → {formatDistance(s.toPos * r.lengthM)}
                  {s.notes && <span className="muted"> · {s.notes}</span>}</div>
                <div className="row-sub">likelihood {s.congestionLikelihood ?? "default"} · speed ×{s.speedFactorWhenCongested ?? "default"}</div>
              </div>
              <ConfirmButton className="small danger" label="Delete" confirm="Delete?" onConfirm={async () => {
                try {
                  await del(`/segments/${s.id}`);
                  await refreshNetwork();
                } catch (e) {
                  toast("error", describeError(e));
                }
              }} />
            </li>
          ))}
        </ul>
      </Section>
    </>
  );
}
