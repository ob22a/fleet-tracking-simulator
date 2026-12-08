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
