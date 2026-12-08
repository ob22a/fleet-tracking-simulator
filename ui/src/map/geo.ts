// Geometry helpers mirroring backend/src/velocity_sim/geo.py (lengths in meters, coords [lon, lat]).
import type { LonLat } from "../api/types";

const R = 6371008.8;
const rad = (d: number) => (d * Math.PI) / 180;

export function haversine(a: LonLat, b: LonLat): number {
  const dLat = rad(b[1] - a[1]);
  const dLon = rad(b[0] - a[0]);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a[1])) * Math.cos(rad(b[1])) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

export function lineLength(coords: LonLat[]): number {
  let s = 0;
  for (let i = 1; i < coords.length; i++) s += haversine(coords[i - 1], coords[i]);
  return s;
}

function cumulative(coords: LonLat[]): number[] {
  const cum = [0];
  for (let i = 1; i < coords.length; i++) cum.push(cum[i - 1] + haversine(coords[i - 1], coords[i]));
  return cum;
}

export function pointAt(coords: LonLat[], fraction: number): LonLat {
  const cum = cumulative(coords);
  const total = cum[cum.length - 1];
  const target = Math.min(1, Math.max(0, fraction)) * total;
  let i = 0;
  while (i < cum.length - 2 && cum[i + 1] < target) i++;
  const seg = cum[i + 1] - cum[i];
  const t = seg === 0 ? 0 : (target - cum[i]) / seg;
  const [x1, y1] = coords[i];
  const [x2, y2] = coords[i + 1];
  return [x1 + (x2 - x1) * t, y1 + (y2 - y1) * t];
}

/** Closest point on the line: [fraction along line, distance in meters]. */
export function project(coords: LonLat[], p: LonLat): [number, number] {
  const cum = cumulative(coords);
  const total = cum[cum.length - 1] || 1;
  const kx = rad(1) * R * Math.cos(rad(p[1]));
  const ky = rad(1) * R;
  let best = Infinity;
  let along = 0;
  for (let i = 0; i < coords.length - 1; i++) {
    const ax = (coords[i][0] - p[0]) * kx, ay = (coords[i][1] - p[1]) * ky;
    const bx = (coords[i + 1][0] - p[0]) * kx, by = (coords[i + 1][1] - p[1]) * ky;
    const dx = bx - ax, dy = by - ay;
    const seg2 = dx * dx + dy * dy;
    const t = seg2 === 0 ? 0 : Math.max(0, Math.min(1, -(ax * dx + ay * dy) / seg2));
    const d = Math.hypot(ax + dx * t, ay + dy * t);
    if (d < best) {
      best = d;
      along = cum[i] + (cum[i + 1] - cum[i]) * t;
    }
  }
  return [along / total, best];
}

/** Sub-line between two fractions (used to draw congestion bands). */
export function slice(coords: LonLat[], from: number, to: number): LonLat[] {
  const cum = cumulative(coords);
  const total = cum[cum.length - 1];
  const a = Math.min(from, to) * total, b = Math.max(from, to) * total;
  const out: LonLat[] = [pointAt(coords, from)];
  for (let i = 1; i < coords.length - 1; i++) if (cum[i] > a && cum[i] < b) out.push(coords[i]);
  out.push(pointAt(coords, to));
  return out;
}

export function offsetMeters(p: LonLat, east: number, north: number): LonLat {
  return [p[0] + (east / (R * Math.cos(rad(p[1])))) * (180 / Math.PI), p[1] + (north / R) * (180 / Math.PI)];
}

/** Bearing (degrees) from a to b. */
export function bearing(a: LonLat, b: LonLat): number {
  const y = Math.sin(rad(b[0] - a[0])) * Math.cos(rad(b[1]));
  const x = Math.cos(rad(a[1])) * Math.sin(rad(b[1])) - Math.sin(rad(a[1])) * Math.cos(rad(b[1])) * Math.cos(rad(b[0] - a[0]));
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

/** Where the n-th waiting bus stands: n * spacing meters behind the start, against the direction of travel. */
export function queueSpot(coords: LonLat[], direction: "outbound" | "inbound", n: number, spacing = 28, lane = 0): LonLat {
  const line = direction === "outbound" ? coords : [...coords].reverse();
  const start = line[0];
  const b = rad(bearing(line[0], line[1]) + 180);
  const side = rad(bearing(line[0], line[1]) + 90);
  const back = spacing * (n + (lane ? 0.6 : 0));
  return offsetMeters(start, Math.sin(b) * back + Math.sin(side) * 24 * lane, Math.cos(b) * back + Math.cos(side) * 24 * lane);
}

/** Lane index per gate so that queues of routes sharing one terminus do not draw on top of each other. */
export function gateLanes(gates: { key: string; start: LonLat }[]): Record<string, number> {
  const groups = new Map<string, string[]>();
  for (const g of gates) {
    const k = `${g.start[0].toFixed(4)},${g.start[1].toFixed(4)}`;
    groups.set(k, [...(groups.get(k) ?? []), g.key]);
  }
  const out: Record<string, number> = {};
  for (const keys of groups.values()) keys.sort().forEach((k, i) => (out[k] = i % 2 ? (i + 1) / 2 : -i / 2));
  return out;
}

export function formatDistance(m: number): string {
  return m >= 1000 ? `${(m / 1000).toFixed(2)} km` : `${Math.round(m)} m`;
}
