// Types mirroring contracts/simulator-api.openapi.json and contracts/schemas/live-message.schema.json.

export type LonLat = [number, number];

export interface Stop {
  id: string;
  code: string;
  name: string;
  lat: number;
  lon: number;
  isTerminus: boolean;
  provenance: string;
  routes: string[];
  createdBy: string | null;
  updatedBy: string | null;
  updatedAt: string | null;
  version: number;
}

export interface RouteStop {
  stopId: string;
  code: string;
  name: string;
  pos: number;
  distanceM: number;
  snapDistanceM: number;
  isTerminus: boolean;
}

export interface Segment {
  id: string;
  routeId: string;
  routeCode: string;
  fromPos: number;
  toPos: number;
  congestionLikelihood: number | null;
  speedFactorWhenCongested: number | null;
  holdTicksMin: number | null;
  holdTicksMax: number | null;
  notes: string;
  updatedBy: string | null;
  version: number;
}

export interface Route {
  id: string;
  code: string;
  name: string;
  color: string;
  coordinates: LonLat[];
  lengthM: number;
  provenance: string;
  stops: RouteStop[];
  segments: Segment[];
  busCount: number;
  createdBy: string | null;
  updatedBy: string | null;
  updatedAt: string | null;
  version: number;
}

export interface Bus {
  id: string;
  code: string;
  routeId: string;
  routeCode: string;
  queueOrder: number;
  overrides: Record<string, number | string>;
  active: boolean;
  updatedBy: string | null;
  version: number;
}

export type BusState = "QUEUED" | "RUNNING" | "DWELLING" | "LAYOVER" | "OFFLINE" | "HELD";

export interface BusView {
  busId: string;
  routeCode: string;
  direction: "outbound" | "inbound";
  measure: number;
  distanceM: number;
  lat: number;
  lon: number;
  trueLat: number;
  trueLon: number;
  bearing: number;
  speedMps: number;
  baseSpeedMps: number;
  state: BusState;
  operationalStatus: "IN_SERVICE" | "AT_TERMINUS" | "OFFLINE";
  congested: boolean;
  segmentId: string | null;
  speedFactor: number;
  blockedBy: string | null;
  occupancy: "LOW" | "MEDIUM" | "HIGH" | "UNKNOWN";
  queuePosition: number | null;
  gateReleaseInSeconds: number | null;
  dwellRemainingSeconds: number;
  offlineRemainingSeconds: number | null;
  nextStop: string | null;
  laps: number;
  pendingRouteCode: string | null;
}

export interface SegmentView {
  id: string;
  routeCode: string;
  congested: boolean;
  remainingTicks: number;
}

export interface SimEvent {
  type: "event";
  tick: number;
  simTime: string | null;
  kind: string;
  busId: string | null;
  routeCode: string | null;
  segmentId: string | null;
  message: string;
}

export interface SimState {
  status: "running" | "paused";
  tick: number;
  simTime: string;
  seed: number;
  tickSeconds: number;
  timeScale: number;
  buses: number;
  routes: number;
  networkRevision: number;
  deterministic: boolean;
  profile: string | null;
}

export interface PublisherStatus {
  state: "disabled" | "ok" | "retrying" | "error" | "rejected" | "paused";
  sent: number;
  failed: number;
  dropped: number;
  retries: number;
  lastBatchId: string | null;
  lastStatus: number | null;
  lastError: string | null;
  lastSentAt: string | null;
  queueDepth: number;
  target: string | null;
}

export interface Meta {
  version: string;
  instance: string;
  map: { basemap: "light" | "osm" | "liberty"; center: { lat: number; lon: number }; zoom: number };
  author: string;
  store: string;
  snapMaxM: number;
  adminTokenRequired: boolean;
  networkRevision: number;
}

export interface Violation {
  code: string;
  message: string;
  entity?: string;
  entityId?: string;
  severity: "error" | "warning";
}

export interface AuditEntry {
  revision: number;
  at: string;
  author: string;
  action: string;
  entity: string;
  entityCode: string | null;
  summary: string;
}

export interface ConfigView {
  effective: Record<string, any>;
  origins: Record<string, string>;
  runtime: Record<string, any>;
  path: string | null;
  unsaved: boolean;
}
