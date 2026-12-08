import { useEffect, useRef, useState } from "react";
import maplibregl, { GeoJSONSource, Map as MlMap, MapMouseEvent } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { patch } from "../api/client";
import type { BusView, LonLat } from "../api/types";
import { useApp } from "../state/store";
import { BASEMAPS, BasemapKey, loadBasemap } from "./basemaps";
import { gateLanes, project, queueSpot, slice } from "./geo";

type FC = GeoJSON.FeatureCollection;
const empty = (): FC => ({ type: "FeatureCollection", features: [] });

export const STATE_COLORS: Record<string, string> = {
  RUNNING: "#16a34a",
  CONGESTED: "#ea580c",
  BLOCKED: "#ca8a04",
  DWELLING: "#0284c7",
  QUEUED: "#7c3aed",
  LAYOVER: "#94a3b8",
  HELD: "#64748b",
  OFFLINE: "#dc2626",
};

export function busColorKey(b: BusView): string {
  if (b.state === "RUNNING" && b.congested) return "CONGESTED";
  if (b.state === "RUNNING" && b.blockedBy) return "BLOCKED";
  return b.state;
}

const FONT = ["Noto Sans Regular"];
const FONT_BOLD = ["Noto Sans Bold"];

function addLayers(map: MlMap) {
  for (const id of ["routes", "segments", "stops", "draft", "draft-vertices", "buses", "ghost", "gates", "pending"]) {
    if (!map.getSource(id)) map.addSource(id, { type: "geojson", data: empty() });
  }
  const add = (layer: maplibregl.LayerSpecification) => {
    if (!map.getLayer(layer.id)) map.addLayer(layer);
  };
  add({ id: "route-casing", type: "line", source: "routes", layout: { "line-join": "round", "line-cap": "round" },
    paint: { "line-color": "#ffffff", "line-width": ["case", ["boolean", ["get", "selected"], false], 11, 8], "line-opacity": 0.9 } });
  add({ id: "route-line", type: "line", source: "routes", layout: { "line-join": "round", "line-cap": "round" },
    paint: { "line-color": ["get", "color"], "line-width": ["case", ["boolean", ["get", "selected"], false], 6, 4],
      "line-opacity": ["case", ["boolean", ["get", "dim"], false], 0.35, 0.95] } });
  add({ id: "route-arrows", type: "symbol", source: "routes",
    layout: { "symbol-placement": "line", "symbol-spacing": 90, "text-field": "›", "text-font": FONT_BOLD,
      "text-size": 18, "text-keep-upright": false, "text-allow-overlap": true },
    paint: { "text-color": "#ffffff", "text-halo-color": ["get", "color"], "text-halo-width": 0.5 } });
  add({ id: "segment-band", type: "line", source: "segments", layout: { "line-cap": "round" },
    paint: { "line-color": ["case", ["boolean", ["get", "congested"], false], "#dc2626", "#f59e0b"],
      "line-width": ["case", ["boolean", ["get", "congested"], false], 14, 12],
      "line-opacity": ["case", ["boolean", ["get", "congested"], false], 0.55, 0.28] } }, );
  add({ id: "route-label", type: "symbol", source: "routes",
    layout: { "symbol-placement": "line-center", "text-field": ["get", "code"], "text-font": FONT_BOLD, "text-size": 12 },
    paint: { "text-color": ["get", "color"], "text-halo-color": "#ffffff", "text-halo-width": 2 } });
  add({ id: "stops-circle", type: "circle", source: "stops",
    paint: { "circle-radius": ["case", ["boolean", ["get", "terminus"], false], 7, 5], "circle-color": "#ffffff",
      "circle-stroke-color": ["case", ["boolean", ["get", "unused"], false], "#94a3b8", "#0f172a"],
      "circle-stroke-width": ["case", ["boolean", ["get", "terminus"], false], 3, 2] } });
  add({ id: "stops-label", type: "symbol", source: "stops", minzoom: 13.5,
    layout: { "text-field": ["get", "name"], "text-font": FONT, "text-size": 11, "text-offset": [0, 1.1],
      "text-anchor": "top", "text-optional": true },
    paint: { "text-color": "#334155", "text-halo-color": "#ffffff", "text-halo-width": 1.5 } });
  add({ id: "draft-line", type: "line", source: "draft", layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": "#4f46e5", "line-width": 4, "line-dasharray": [2, 1.2] } });
  add({ id: "draft-vertices", type: "circle", source: "draft-vertices",
    paint: { "circle-radius": ["case", ["boolean", ["get", "end"], false], 7, 5], "circle-color": "#ffffff",
      "circle-stroke-color": "#4f46e5", "circle-stroke-width": 2.5 } });
  add({ id: "pending-line", type: "line", source: "pending", filter: ["==", ["geometry-type"], "LineString"],
    paint: { "line-color": "#dc2626", "line-width": 10, "line-opacity": 0.45 } });
  add({ id: "pending", type: "circle", source: "pending", filter: ["==", ["geometry-type"], "Point"],
    paint: { "circle-radius": 8, "circle-color": "#4f46e5", "circle-opacity": 0.85, "circle-stroke-color": "#fff",
      "circle-stroke-width": 2 } });
  add({ id: "gates-label", type: "symbol", source: "gates",
    layout: { "text-field": ["get", "label"], "text-font": FONT_BOLD, "text-size": 11, "text-offset": [0, 0], "text-anchor": "center", "text-rotation-alignment": "viewport",
      "text-allow-overlap": true },
    paint: { "text-color": "#5b21b6", "text-halo-color": "#ffffff", "text-halo-width": 2 } });
  add({ id: "ghost", type: "circle", source: "ghost",
    paint: { "circle-radius": 5, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": "#0f172a",
      "circle-stroke-width": 1.5, "circle-stroke-opacity": 0.7 } });
  add({ id: "buses-halo", type: "circle", source: "buses", filter: ["==", ["get", "selected"], true],
    paint: { "circle-radius": 15, "circle-color": "#4f46e5", "circle-opacity": 0.22 } });
  add({ id: "buses-circle", type: "circle", source: "buses",
    paint: { "circle-radius": ["interpolate", ["linear"], ["zoom"], 11, 4.5, 15, 8], "circle-color": ["get", "color"],
      "circle-stroke-color": "#ffffff", "circle-stroke-width": 2 } });
  add({ id: "buses-label", type: "symbol", source: "buses", minzoom: 14,
    layout: { "text-field": ["get", "code"], "text-font": FONT_BOLD, "text-size": 10, "text-offset": [0, 1.3],
      "text-anchor": "top", "text-allow-overlap": false },
    paint: { "text-color": "#0f172a", "text-halo-color": "#ffffff", "text-halo-width": 1.5 } });
}

function setData(map: MlMap, id: string, data: FC) {
  (map.getSource(id) as GeoJSONSource | undefined)?.setData(data);
}

function storedBasemap(): BasemapKey | null {
  const k = localStorage.getItem("vsim.basemap");
  return k && k in BASEMAPS ? (k as BasemapKey) : null; // ignore names from older versions
}

export default function MapView() {
  const el = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MlMap | null>(null);
  const [ready, setReady] = useState(0);
  // Only "is meta loaded" matters here: a fresh meta object (after a reconnect) must not rebuild the map.
  const hasMeta = useApp((s) => s.meta !== null);
  const [basemap, setBasemap] = useState<BasemapKey>(storedBasemap() ?? "light");
  const wantedBasemap = useRef<BasemapKey>(basemap);
  const dragRef = useRef<{ kind: "vertex" | "stop"; index?: number; stopId?: string } | null>(null);

  // ---- create the map once meta (center/zoom) is known
  useEffect(() => {
    const meta = useApp.getState().meta;
    if (!el.current || !meta || mapRef.current) return;
    const fromConfig = meta.map.basemap in BASEMAPS ? (meta.map.basemap as BasemapKey) : "light";
    const initial = storedBasemap() ?? fromConfig;
    setBasemap(initial);
    wantedBasemap.current = initial;
    let cancelled = false;
    let map: MlMap | null = null;
    loadBasemap(initial).then((style) => {
      if (cancelled || !el.current) return;
      map = new maplibregl.Map({
        container: el.current,
        style,
        center: [meta.map.center.lon, meta.map.center.lat],
        zoom: meta.map.zoom,
        attributionControl: { compact: false },
        doubleClickZoom: false,
      });
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
      map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
      const m = map;
      // The Streets style asks for a few icons its sprite does not have; draw nothing instead of warning per tile.
      m.on("styleimagemissing", (e: { id: string }) => {
        if (!m.hasImage(e.id)) m.addImage(e.id, { width: 1, height: 1, data: new Uint8Array(4) });
      });
      m.on("style.load", () => {
        addLayers(m);
        setReady((n) => n + 1);
      });
      mapRef.current = m;
      (window as any).__vsimMap = m; // used by the browser tests
    });
    return () => {
      cancelled = true;
      map?.remove();
      mapRef.current = null;
    };
  }, [hasMeta]);

  const switchBasemap = (key: BasemapKey) => {
    setBasemap(key);
    wantedBasemap.current = key;
    localStorage.setItem("vsim.basemap", key);
    loadBasemap(key).then((style) => {
      if (wantedBasemap.current === key) mapRef.current?.setStyle(style); // a quicker later click wins
    });
  };

  // ---- static layers: routes, stops, segments, drafts
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const sync = () => {
      const s = useApp.getState();
      const live = s.mode === "live";
      const selected = s.selectedRouteId ?? s.segmentDraft?.routeId ?? null;
      setData(map, "routes", {
        type: "FeatureCollection",
        features: s.routes
          .filter((r) => !(s.routeDraft && s.routeDraft.routeId === r.id))
          .map((r) => ({
            type: "Feature",
            properties: { id: r.id, code: r.code, color: r.color, selected: r.id === selected,
              dim: !!selected && r.id !== selected && !live },
            geometry: { type: "LineString", coordinates: r.coordinates },
          })),
      });
      const usedStops = new Set(s.routes.flatMap((r) => r.stops.map((x) => x.stopId)));
      setData(map, "stops", {
        type: "FeatureCollection",
        features: s.stops.map((st) => ({
          type: "Feature",
          properties: { id: st.id, name: st.name, terminus: st.isTerminus, unused: !usedStops.has(st.id) },
          geometry: { type: "Point", coordinates: [st.lon, st.lat] },
        })),
      });
      setData(map, "segments", {
        type: "FeatureCollection",
        features: s.routes.flatMap((r) =>
          r.segments.map((sg) => ({
            type: "Feature" as const,
            properties: { id: sg.id, congested: live ? !!s.segments[sg.id]?.congested : false },
            geometry: { type: "LineString" as const, coordinates: slice(r.coordinates, sg.fromPos, sg.toPos) },
          })),
        ),
      });
      const d = s.routeDraft;
      setData(map, "draft", d && d.coords.length > 1
        ? { type: "FeatureCollection", features: [{ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: d.coords } }] }
        : empty());
      setData(map, "draft-vertices", {
        type: "FeatureCollection",
        features: (d?.coords ?? []).map((c, i) => ({
          type: "Feature", properties: { index: i, end: i === 0 || i === d!.coords.length - 1 },
          geometry: { type: "Point", coordinates: c },
        })),
      });
      const pend: GeoJSON.Feature[] = [];
      if (s.pendingStop) pend.push({ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: s.pendingStop } });
      const sd = s.segmentDraft;
      const sr = sd ? s.routes.find((r) => r.id === sd.routeId) : null;
      if (sd && sr) {
        for (const p of [sd.fromPos, sd.toPos]) {
          if (p !== null) {
            const c = slice(sr.coordinates, p, p)[0];
            pend.push({ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: c } });
          }
        }
        if (sd.fromPos !== null && sd.toPos !== null) {
          pend.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: slice(sr.coordinates, sd.fromPos, sd.toPos) } });
        }
      }
      setData(map, "pending", { type: "FeatureCollection", features: pend });
      const busVis = live ? "visible" : "none";
      for (const id of ["buses-circle", "buses-label", "buses-halo", "ghost", "gates-label"]) {
        if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", busVis);
      }
    };
    sync();
    return useApp.subscribe((s, p) => {
      if (s.routes !== p.routes || s.stops !== p.stops || s.routeDraft !== p.routeDraft || s.pendingStop !== p.pendingStop ||
        s.segmentDraft !== p.segmentDraft || s.selectedRouteId !== p.selectedRouteId || s.mode !== p.mode ||
        (s.mode === "live" && s.segments !== p.segments)) sync();
    });
  }, [ready]);

  // ---- buses: interpolate between the last two ticks for smooth motion
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    let raf = 0;
    let last = 0;
    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      const s = useApp.getState();
      if (s.mode !== "live" || !s.frame || now - last < 33) return;
      last = now;
      const interval = s.sim ? (s.sim.tickSeconds / Math.max(0.01, s.sim.timeScale)) * 1000 : 2000;
      const t = s.sim?.status === "paused" ? 1 : Math.min(1, (now - s.frame.at) / interval);
      const routes = new Map(s.routes.map((r) => [r.code, r]));
      const feats: GeoJSON.Feature[] = [];
      const lanes = gateLanes(s.routes.flatMap((r) => [
        { key: `${r.code}:outbound`, start: r.coordinates[0] },
        { key: `${r.code}:inbound`, start: r.coordinates[r.coordinates.length - 1] },
      ]));
      const gates = new Map<string, { coords: LonLat[]; dir: "outbound" | "inbound"; n: number; route: string; lane: number }>();
      let ghost: GeoJSON.Feature | null = null;
      for (const b of Object.values(s.frame.buses)) {
        if (b.state === "OFFLINE") continue; // offline buses are listed in the side panel, not drawn
        const r = routes.get(b.routeCode);
        let pos: LonLat = [b.lon, b.lat];
        if (r && b.queuePosition !== null) {
          const key = `${b.routeCode}:${b.direction}`;
          pos = queueSpot(r.coordinates, b.direction, b.queuePosition, 28, lanes[key] ?? 0);
          const g = gates.get(key) ?? { coords: r.coordinates, dir: b.direction, n: 0, route: b.routeCode, lane: lanes[key] ?? 0 };
          g.n += 1;
          gates.set(key, g);
        } else {
          const p = s.prevFrame?.buses[b.busId];
          if (p && p.state !== "OFFLINE" && p.queuePosition === null && p.routeCode === b.routeCode &&
            p.direction === b.direction && b.measure >= p.measure) {
            pos = [p.lon + (b.lon - p.lon) * t, p.lat + (b.lat - p.lat) * t];
          }
        }
        const selected = b.busId === s.selectedBusId;
        feats.push({ type: "Feature", properties: { id: b.busId, code: b.busId, color: STATE_COLORS[busColorKey(b)], selected },
          geometry: { type: "Point", coordinates: pos } });
        if (selected && (b.trueLat !== b.lat || b.trueLon !== b.lon) && b.queuePosition === null) {
          ghost = { type: "Feature", properties: {}, geometry: { type: "Point", coordinates: [b.trueLon, b.trueLat] } };
        }
      }
      setData(map, "buses", { type: "FeatureCollection", features: feats });
      setData(map, "ghost", { type: "FeatureCollection", features: ghost ? [ghost] : [] });
      setData(map, "gates", {
        type: "FeatureCollection",
        features: [...gates.values()].map((g) => ({ type: "Feature", properties: { label: `${g.route} ${g.n} waiting` },
          geometry: { type: "Point", coordinates: queueSpot(g.coords, g.dir, g.n + 1.4, 28, g.lane) } })), // label sits at the tail of the queue
      });
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [ready]);

  // ---- interactions
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const onClick = (e: MapMouseEvent) => {
      const s = useApp.getState();
      const ll: LonLat = [e.lngLat.lng, e.lngLat.lat];
      if (s.tool === "draw-route" && s.routeDraft) {
        const hit = map.queryRenderedFeatures(e.point, { layers: ["draft-vertices"] });
        if (hit.length) return;
        s.set({ routeDraft: { ...s.routeDraft, coords: [...s.routeDraft.coords, ll] } });
        return;
      }
      if (s.tool === "add-stop") {
        const hit = map.queryRenderedFeatures(e.point, { layers: ["stops-circle"] });
        if (hit.length) return;
        s.set({ pendingStop: ll });
        return;
      }
      if (s.tool === "pick-segment" && s.segmentDraft) {
        const r = s.routes.find((x) => x.id === s.segmentDraft!.routeId);
        if (!r) return;
        const [pos, dist] = project(r.coordinates, ll);
        if (dist > 80) {
          s.toast("info", `Click on route ${r.code} itself (that click was ${Math.round(dist)} m away).`);
          return;
        }
        const d = s.segmentDraft;
        if (d.fromPos === null || d.toPos !== null) s.set({ segmentDraft: { ...d, fromPos: pos, toPos: null } });
        else s.set({ segmentDraft: { ...d, fromPos: Math.min(d.fromPos, pos), toPos: Math.max(d.fromPos, pos) } });
        return;
      }
      if (s.mode === "live") {
        const hit = map.queryRenderedFeatures([[e.point.x - 6, e.point.y - 6], [e.point.x + 6, e.point.y + 6]], { layers: ["buses-circle"] });
        s.set({ selectedBusId: hit.length ? String(hit[0].properties!.id) : null, liveTab: hit.length ? "buses" : s.liveTab });
        return;
      }
      const hit = map.queryRenderedFeatures([[e.point.x - 5, e.point.y - 5], [e.point.x + 5, e.point.y + 5]], { layers: ["route-line"] });
      if (hit.length && s.curateTab === "routes") s.set({ selectedRouteId: String(hit[0].properties!.id) });
    };
    const onContext = (e: MapMouseEvent) => {
      const s = useApp.getState();
      if (s.tool !== "draw-route" || !s.routeDraft) return;
      const hit = map.queryRenderedFeatures(e.point, { layers: ["draft-vertices"] });
      if (!hit.length) return;
      const idx = Number(hit[0].properties!.index);
      s.set({ routeDraft: { ...s.routeDraft, coords: s.routeDraft.coords.filter((_, i) => i !== idx) } });
    };
    const onDown = (e: MapMouseEvent) => {
      const s = useApp.getState();
      if (s.tool === "draw-route") {
        const hit = map.queryRenderedFeatures(e.point, { layers: ["draft-vertices"] });
        if (hit.length) {
          e.preventDefault();
          dragRef.current = { kind: "vertex", index: Number(hit[0].properties!.index) };
          map.dragPan.disable();
        }
      } else if (s.mode === "curate" && s.curateTab === "stops") {
        const hit = map.queryRenderedFeatures(e.point, { layers: ["stops-circle"] });
        if (hit.length) {
          e.preventDefault();
          dragRef.current = { kind: "stop", stopId: String(hit[0].properties!.id) };
          map.dragPan.disable();
        }
      }
    };
    const onMove = (e: MapMouseEvent) => {
      const d = dragRef.current;
      if (!d) return;
      const s = useApp.getState();
      const ll: LonLat = [e.lngLat.lng, e.lngLat.lat];
      if (d.kind === "vertex" && s.routeDraft) {
        const coords = s.routeDraft.coords.slice();
        coords[d.index!] = ll;
        s.set({ routeDraft: { ...s.routeDraft, coords } });
      } else if (d.kind === "stop") {
        s.set({ stops: s.stops.map((st) => (st.id === d.stopId ? { ...st, lon: ll[0], lat: ll[1] } : st)) });
      }
    };
    const onUp = async () => {
      const d = dragRef.current;
      dragRef.current = null;
      map.dragPan.enable();
      if (d?.kind === "stop") {
        const s = useApp.getState();
        const st = s.stops.find((x) => x.id === d.stopId);
        if (!st) return;
        try {
          await patch(`/stops/${st.id}`, { lat: st.lat, lon: st.lon });
          s.toast("ok", `Moved ${st.name}`);
        } catch (err) {
          s.toast("error", String((err as Error).message));
        }
        await s.refreshNetwork();
      }
    };
    map.on("click", onClick);
    map.on("contextmenu", onContext);
    map.on("mousedown", onDown);
    map.on("mousemove", onMove);
    map.on("mouseup", onUp);
    return () => {
      map.off("click", onClick);
      map.off("contextmenu", onContext);
      map.off("mousedown", onDown);
      map.off("mousemove", onMove);
      map.off("mouseup", onUp);
    };
  }, [ready]);

  // ---- fly to a requested place
  useEffect(() => useApp.subscribe((s, p) => {
    if (s.focus && s.focus !== p.focus && mapRef.current) {
      if (s.focus.bounds) {
        mapRef.current.fitBounds(s.focus.bounds, { padding: { top: 80, bottom: 80, left: 80, right: 80 }, maxZoom: 16, duration: 700 });
        return;
      }
      mapRef.current.flyTo({ center: [s.focus.lon, s.focus.lat], zoom: s.focus.zoom ?? Math.max(mapRef.current.getZoom(), 14.5), speed: 1.6 });
    }
  }), []);

  const tool = useApp((s) => s.tool);
  return (
    <div className="map-wrap">
      <div ref={el} className={`map tool-${tool}`} data-testid="map" />
      <div className="basemap-switch" role="group" aria-label="Basemap">
        {(Object.keys(BASEMAPS) as BasemapKey[]).map((k) => (
          <button key={k} className={k === basemap ? "on" : ""} onClick={() => switchBasemap(k)}>{BASEMAPS[k].label}</button>
        ))}
      </div>
      <Legend />
    </div>
  );
}

function Legend() {
  const mode = useApp((s) => s.mode);
  if (mode !== "live") return null;
  const items: [string, string][] = [
    ["RUNNING", "Moving"], ["CONGESTED", "In congestion"], ["BLOCKED", "Held behind bus"], ["DWELLING", "At a stop"],
    ["QUEUED", "Waiting at gate"], ["LAYOVER", "Layover"],
  ];
  return (
    <div className="legend">
      {items.map(([k, label]) => (
        <span key={k}><i style={{ background: STATE_COLORS[k] }} />{label}</span>
      ))}
      <span><i className="band" />Congested road</span>
    </div>
  );
}
