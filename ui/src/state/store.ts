import { create } from "zustand";
import { get as apiGet } from "../api/client";
import type {
  AuditEntry, Bus, BusView, LonLat, Meta, PublisherStatus, Route, SegmentView, SimEvent, SimState, Stop,
} from "../api/types";

export type Mode = "curate" | "live";
export type CurateTab = "routes" | "stops" | "congestion" | "buses" | "network" | "history";
export type LiveTab = "buses" | "offline" | "roads" | "events" | "config";
export type Tool = "none" | "draw-route" | "add-stop" | "pick-segment";

export interface RouteDraft {
  routeId: string | null; // null = new route
  coords: LonLat[];
}

export interface SegmentDraft {
  routeId: string;
  fromPos: number | null;
  toPos: number | null;
}

export interface Toast {
  id: number;
  kind: "ok" | "error" | "info";
  text: string;
}

interface LiveFrame {
  at: number; // performance.now() when received
  buses: Record<string, BusView>;
}

interface AppState {
  mode: Mode;
  curateTab: CurateTab;
  liveTab: LiveTab;
  tool: Tool;
  meta: Meta | null;
  routes: Route[];
  stops: Stop[];
  buses: Bus[];
  audit: AuditEntry[];
  routeDraft: RouteDraft | null;
  pendingStop: LonLat | null;
  segmentDraft: SegmentDraft | null;
  selectedRouteId: string | null;
  selectedBusId: string | null;
  focus: { lon: number; lat: number; zoom?: number; bounds?: [LonLat, LonLat] } | null;
  sim: SimState | null;
  publisher: PublisherStatus | null;
  prevFrame: LiveFrame | null;
  frame: LiveFrame | null;
  segments: Record<string, SegmentView>;
  events: SimEvent[];
  connected: boolean;
  networkNotice: string | null;
  toasts: Toast[];
  set: (p: Partial<AppState>) => void;
  toast: (kind: Toast["kind"], text: string) => void;
  refreshNetwork: () => Promise<void>;
}

let toastId = 1;

export const useApp = create<AppState>((set, getState) => ({
  mode: (localStorage.getItem("vsim.mode") as Mode) || "curate",
  curateTab: "routes",
  liveTab: "buses",
  tool: "none",
  meta: null,
  routes: [],
  stops: [],
  buses: [],
  audit: [],
  routeDraft: null,
  pendingStop: null,
  segmentDraft: null,
  selectedRouteId: null,
  selectedBusId: null,
  focus: null,
  sim: null,
  publisher: null,
  prevFrame: null,
  frame: null,
  segments: {},
  events: [],
  connected: false,
  networkNotice: null,
  toasts: [],
  set: (p) => {
    if (p.mode) localStorage.setItem("vsim.mode", p.mode);
    set(p);
  },
  toast: (kind, text) => {
    const id = toastId++;
    set({ toasts: [...getState().toasts, { id, kind, text }] });
    setTimeout(() => set({ toasts: getState().toasts.filter((t) => t.id !== id) }), kind === "error" ? 7000 : 3500);
  },
  refreshNetwork: async () => {
    const [routes, stops, buses, audit] = await Promise.all([
      apiGet<Route[]>("/routes"),
      apiGet<Stop[]>("/stops"),
      apiGet<Bus[]>("/buses"),
      apiGet<AuditEntry[]>("/network/audit?limit=60"),
    ]);
    set({ routes, stops, buses, audit });
  },
}));

export const routeById = (id: string | null) => useApp.getState().routes.find((r) => r.id === id) ?? null;
export const routeByCode = (code: string) => useApp.getState().routes.find((r) => r.code === code) ?? null;

/** Ask the map to show a whole line (route, segment). */
export function focusLine(coords: LonLat[]) {
  if (!coords.length) return;
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const [x, y] of coords) {
    minX = Math.min(minX, x); minY = Math.min(minY, y); maxX = Math.max(maxX, x); maxY = Math.max(maxY, y);
  }
  useApp.getState().set({ focus: { lon: (minX + maxX) / 2, lat: (minY + maxY) / 2, bounds: [[minX, minY], [maxX, maxY]] } });
}
