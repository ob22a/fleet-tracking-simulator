# Architecture

```
            browser (curation + live debug UI, React + MapLibre)
              │  REST /api/v1/*            ▲  WS /ws/live (ticks, events, status)
              ▼                            │
 ┌──────────────────────── velocity-sim serve (one process) ────────────────────────┐
 │  FastAPI app ── Store (SQLAlchemy) ── SQLite file or shared PostgreSQL            │
 │      │              │ network revision watched every 1 s                          │
 │      ▼              ▼                                                             │
 │  SimRunner ── Engine (pure, seeded) ── behaviours (plugins)                       │
 │      │                                                                            │
 │      └── Publisher ── POST /internal/v1/ingest/positions ──► Spring backend       │
 │  Publish button ───── POST /internal/v1/network/import ───► Spring backend        │
 └───────────────────────────────────────────────────────────────────────────────────┘
```

## Modules (`backend/src/velocity_sim`)

| Module | Role |
|---|---|
| `config/` | Pydantic models for every key, the layered loader (defaults < file < profile < env < runtime), comment-preserving save, JSON Schema and reference generation. |
| `geo.py` | Small pure-Python geometry: haversine, polylines with cumulative length, `point_at(fraction)`, projection of a point onto a line, mean distance between lines (duplicate detection). |
| `engine/network.py` | Runtime network: routes with stops at fractions, segments, buses with their per-bus knobs. |
| `engine/core.py` | The engine: tick loop, start gates, spacing, termini, end policies, events, bus views. No I/O, no clock, no globals, so it is fully testable. |
| `engine/behaviors.py`, `congestion.py`, `availability.py`, `realism.py` | Behaviour plugins (below). |
| `engine/rng.py` | `RngBank`: one independent random stream per (entity, purpose). |
| `store/` | SQLAlchemy models and repository: CRUD, attaching stops to routes, duplicate detection, audit log, validation, export/import of the network package. |
| `publisher.py` | Builds ingest batches, sends them with retries and a bounded queue. |
| `runner.py` | Owns the engine in the server: the timer, hot reload of network and config, the WebSocket hub. |
| `api/` | FastAPI routes, problem+json errors, static UI. |
| `cli.py` | `serve`, `run` (headless), `config-check`, `config-schema`, `config-docs`, `openapi`, `demo-seed`. |

## Motion model

Each route is one drawn polyline, travelled in two directions. A bus has a `direction` and a
`measure` in 0..1 along the route *in its direction of travel* (inbound measure = 1 − position along
the drawing). Each tick:

```
v_eff   = baseSpeed × (1 ± jitter) × congestion factor        (0 while dwelling / queued / offline)
measure = min(measure + v_eff × dt / length, leader.measure − minSpacing)   (no overtaking)
```

Lat/lon are derived from the measure; GPS noise is added only to the published lat/lon, never to the
measure, so Spring's ETA logic sees an exact measure. Meters are `measure × lengthM`.

### Start gates and termini

There is one gate per (route, direction). Buses wait there in `queueOrder`. A bus is released when
**both** `minHeadwaySeconds` have passed since the previous release **and** the bus ahead has
reached `startClearMeasure`; at most one bus leaves a gate per tick. Several routes can share a
terminus stop; each still has its own gate.

At the far end a bus is `LAYOVER` for `layoverSeconds`, then, depending on `defaultEndPolicy`:

- `reverse` (default): it joins the opposite direction's gate and runs back.
- `loop`: it joins the same direction's gate again.
- `hold`: it stays at the end (`HELD`).

If a route change is pending at that terminus, it joins the other route's gate instead (only to
routes whose terminus is within `routeChange.maxTerminusDistanceM`).

### Behaviours

Behaviours are plugins with hooks (`reset`, `on_tick_start`, `speed_factor`, `dwell_seconds`,
`choose_route_change`, `on_tick_end`, `published_lonlat`) defined in `engine/core.py`. The default list has all six. Setting a behaviour's probability to 0 turns it off
(`simulation.deterministic: true` turns all randomness off); code can pass its own list to `Engine(behaviors=...)`.

| Behaviour | What it does |
|---|---|
| Congestion | A segment flips congested with probability q = p / ((1 − p) · H) per tick, where p is its likelihood and H the mean hold, so the long-run share of time congested equals p. While congested, buses on it run at `speedFactorWhenCongested`. Traffic lights are folded into this. |
| Breakdowns | Poisson breakdowns at `offlineProbabilityPerHour`. Offline buses stop, report `OFFLINE`, and are hidden on the map. Recovery is automatic after a random duration or manual (**Bring online**). A recovered bus re-enters through its route's start gate, so it starts late. |
| Route changes | At a terminus, with `routeChangeProbability`, switch to a nearby route. |
| Dwell | A normal-distributed stop at every stop (`dwellSecondsMean/Std`). |
| Occupancy | Drifts LOW/MEDIUM/HIGH slowly; random or forced crowding spikes. |
| GPS noise | Gaussian noise of `gpsNoiseMetersStd` on the published position. |

### Determinism

All randomness comes from `RngBank`, which derives a separate stream for each (entity, purpose)
from the seed with SHA-256. Adding a bus or a segment does not change the draws of the others.
`simulation.deterministic: true` turns every probability off. A golden replay test pins a full run.

## Store

Tables: `stops`, `routes`, `route_stops`, `segments`, `buses`, `audit_log`, `publish_log`, `meta`.
Every edit runs in one transaction with its audit row; the highest audit id is the **network
revision**. The runner polls the revision every second, so edits from any machine sharing the
database reach the running simulation within a second. See [shared-database.md](shared-database.md).

When a route is saved, terminus stops are created (or reused when one is within
`stopSnapMaxMeters`) and every stop within that distance is attached at its projected fraction. A
new path whose mean distance to an existing route is below `dedupMeanDistanceMeters` is refused with
`409` and `duplicateOf` unless sent with `force`.

## Publisher

One batch per `everyTicks` ticks with `batchId = {instance}-{runId}-{tick:06d}`. 5xx and timeouts are
retried with exponential backoff under the same `batchId`; 4xx are not retried (they are reported as
`rejected`). The queue is bounded, so a dead backend cannot grow memory: the oldest batches are
dropped and counted. While `timeScale > 1` the feed pauses unless `allowFastClock` is set.

`observedAt` is the simulated clock, which starts at the wall clock and advances by `tickSeconds` per tick.
When real time resumes (back to 1× after a fast run, or *Run* after a pause) the clock is re-anchored to the
wall clock, so a feed never carries timestamps from the future and Spring's "newer wins" rule keeps working.
A large manual step burst can also run the clock ahead (a burst publishes only its last tick); the publisher skips batches more than 5 s ahead of real
time and the loop re-anchors the clock on its next real-time tick. A clock that is only a few seconds ahead is kept, never moved backwards, so Spring does not see older positions
as stale. A fixed `simulation.startTime` is never re-anchored.

## UI (`ui/`)

React 18 + TypeScript, zustand for state, MapLibre GL for the map (OpenFreeMap Positron by default,
no API key). The live view interpolates bus positions between two ticks for smooth motion, draws
queued buses in lanes behind their gate, colours buses by state and hides offline ones.

## Performance

`tests/test_performance.py` steps 300 buses with every behaviour on; one tick takes a few
milliseconds, far below the 100 ms a 2 s tick leaves at 20×.
