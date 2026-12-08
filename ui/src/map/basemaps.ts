import type { StyleSpecification } from "maplibre-gl";

// Free basemaps that need no API key. OpenFreeMap serves vector tiles built from OpenStreetMap data.
const OSM_ATTRIBUTION = '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

function raster(tiles: string[], attribution: string, maxzoom = 19): StyleSpecification {
  return {
    version: 8,
    glyphs: "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
    sources: { base: { type: "raster", tiles, tileSize: 256, attribution, maxzoom } },
    layers: [{ id: "base", type: "raster", source: "base" }],
  };
}

export const BASEMAPS = {
  light: { label: "Light", style: "https://tiles.openfreemap.org/styles/positron" as string | StyleSpecification },
  liberty: { label: "Streets", style: "https://tiles.openfreemap.org/styles/liberty" as string | StyleSpecification },
  osm: { label: "OSM", style: raster(["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], OSM_ATTRIBUTION) as string | StyleSpecification },
} as const;

export type BasemapKey = keyof typeof BASEMAPS;

const ORDER_OPS = new Set(["<", "<=", ">", ">="]);
const isGet = (x: unknown): x is ["get", string] => Array.isArray(x) && x[0] === "get" && x.length === 2 && typeof x[1] === "string";

/**
 * Make "a feature without this number" a plain false instead of a type error.
 *
 * The OpenFreeMap styles filter labels with expressions such as [">=", ["get", "rank"], 3]. Features without a
 * rank make MapLibre log "Expected value to be of type number, but found null instead." for every tile. Guarding
 * those comparisons with a typeof check keeps exactly the same features and silences the warning.
 */
export function guardNumberComparisons(expr: unknown, underNot = false): unknown {
  if (!Array.isArray(expr)) return expr;
  const [op, a, b] = expr;
  if (!underNot && typeof op === "string" && ORDER_OPS.has(op) && expr.length === 3) {
    const get = isGet(a) && typeof b === "number" ? a : isGet(b) && typeof a === "number" ? b : null;
    if (get) return ["all", ["==", ["typeof", get], "number"], expr];
  }
  const not = underNot || op === "!";
  return expr.map((x, i) => (i === 0 ? x : guardNumberComparisons(x, not)));
}

export function patchStyle(style: StyleSpecification): StyleSpecification {
  return {
    ...style,
    layers: style.layers.map((l) => {
      const out: any = { ...l };
      if ("filter" in l && l.filter) out.filter = guardNumberComparisons(l.filter);
      for (const part of ["layout", "paint"] as const) {
        const props = (l as any)[part];
        if (props) out[part] = Object.fromEntries(Object.entries(props).map(([k, v]) => [k, guardNumberComparisons(v)]));
      }
      return out;
    }),
  };
}

const cache = new Map<BasemapKey, Promise<string | StyleSpecification>>();

/** The basemap style, fetched and patched once; falls back to the plain URL if the fetch fails. */
export function loadBasemap(key: BasemapKey): Promise<string | StyleSpecification> {
  const src = (BASEMAPS[key] ?? BASEMAPS.light).style;
  if (typeof src !== "string") return Promise.resolve(src);
  if (!cache.has(key)) {
    cache.set(key, fetch(src).then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    }).then((s: StyleSpecification) => patchStyle(s)).catch(() => {
      cache.delete(key);
      return src;
    }));
  }
  return cache.get(key)!;
}
