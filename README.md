# Velocity Bus simulator

A standalone simulator for Velocity Bus. It has two jobs:

1. **Curate the network.** A map UI on a real Addis Ababa basemap where the team draws route
   corridors, adds stops and termini, marks congested stretches and creates buses.
2. **Run synthetic buses.** A seeded, config-driven engine moves the buses along those routes, with
   start-gate queueing, congestion, breakdowns, dwell, occupancy and GPS noise. It sends live
   positions to the Spring backend and can publish the curated network to it.

Flutter never talks to the simulator. Passengers only read the Spring API.

![Live debug view with 118 buses](docs/images/live-debug.png)

![Curating routes on the Addis Ababa map](docs/images/curation.png)

## Quick start

Requirements: Python 3.11+ and Node 20+.

```bash
make setup         # backend/.venv + ui/node_modules
make build-ui      # builds ui/dist, which the simulator serves
make serve         # http://127.0.0.1:8099
```

Without `make`:

```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -e ".[dev]" && cd ..
cd ui && npm install && npm run build && cd ..
backend/.venv/bin/velocity-sim --config config/simulator.config.yaml serve
```

Open <http://127.0.0.1:8099>, type your name in the top bar, then:

1. **Curate network → Routes → Draw route.** Click along a road from the start terminus to the end
   terminus, name the two termini, **Save route**.
2. **Stops → Add stops.** Click where buses stop. Stops within 40 m of a route attach automatically.
3. **Congestion** (optional). Pick a route, click the start and the end of a slow stretch.
4. **Buses.** Pick a route and how many buses. They line up at the start gate.
5. **Live debug.** Watch them run. Use 5×–20× to speed things up.

`velocity-sim demo-seed` loads three illustrative Addis routes if you want something to look at
right away.

### Import a network file

Instead of drawing everything, load a network file: stops, routes (with optional congestion
segments and colours) and optionally buses. Any file from **Network → Export network** works, and so
does a hand-written one in the same shape (see [`contracts/schemas/network-package.schema.json`](contracts/schemas/network-package.schema.json)).

- **In the UI:** **Curate network → Network → Import network file…** (or the button on the empty
  Routes tab). The file is checked first; you see what it holds and choose **Merge** (add and update by
  code) or **Replace** (start over). A file with problems is refused whole, with a list of what is wrong
  and where (`routes[2].geometry: is only 12 m long…`).
- **From the command line** (writes straight into the configured database; a running simulator picks
  the change up within a second or two):

```bash
backend/.venv/bin/velocity-sim import-network samples/addis-test-network.json --dry-run   # check only
backend/.venv/bin/velocity-sim import-network samples/addis-test-network.json             # merge
backend/.venv/bin/velocity-sim import-network my-network.json --mode replace --author meron
backend/.venv/bin/velocity-sim export-network --out my-network.json                        # the reverse
```

Use `--store <url>` to target another database and `--config` for another config file. The HTTP
equivalent is `POST /api/v1/network/import` with `{"package": {...}, "mode": "merge", "dryRun": true}`.

`samples/` is git-ignored: put your own network files there. The delivered copy of this repo ships
`samples/addis-test-network.json`, the Addis corridors used while testing.

### Developing the UI

```bash
make serve     # terminal 1: API on :8099
make ui-dev    # terminal 2: Vite on http://127.0.0.1:5173 with hot reload, proxies /api and /ws
```

### Docker

```bash
docker build -t velocity-bus-simulator .
docker run -p 8099:8099 -v velocity-sim-data:/app/data velocity-bus-simulator
```

`docker/compose.example.yml` runs the simulator with a PostgreSQL database.

## Configuration

Everything is in one annotated file, [`config/simulator.config.yaml`](config/simulator.config.yaml).
Every key is optional; [`docs/config-reference.md`](docs/config-reference.md) lists them all with
defaults (generated from the code, like the JSON Schema in `config/simulator.config.schema.json`).

Layers, later wins:

| Layer | Where | Example |
|---|---|---|
| Built-in defaults | the code | `baseSpeedMps: 8` |
| Main file | `config/simulator.config.yaml` | `queueing.minHeadwaySeconds: 60` |
| Profile overlay | `config/profiles/<profile>.yaml`, chosen by `profile:` | `chaos` turns on breakdowns |
| Environment | `VSIM__SECTION__KEY` (snake case becomes camelCase) | `VSIM__INGEST__BASE_URL=http://spring:8080` |
| Live changes | **Live debug → Config** or `PATCH /api/v1/config` | GPS noise 8 m |

Live changes apply on the next tick and are kept in memory until **Save to file** (comments in the
YAML are preserved) or **Discard**. Check a file without starting anything:

```bash
backend/.venv/bin/velocity-sim --config config/simulator.config.yaml config-check
```

Profiles: `demo` (default: gentle randomness), `deterministic` (no randomness at all, for tests
and demos that must repeat exactly) and `chaos` (frequent breakdowns, jams and crowding).

Useful knobs:

| Key | Meaning |
|---|---|
| `simulation.seed` | Same seed + same network + same config = the same run. |
| `simulation.tickSeconds`, `timeScale` | Simulated seconds per tick; 1 = real time. |
| `queueing.minHeadwaySeconds`, `startClearMeasure` | A bus leaves the start gate only when both the headway has passed and the bus ahead is this far along. |
| `queueing.layoverSeconds` | Rest at the far terminus before turning back. |
| `defaultEndPolicy` | `reverse` (default), `loop` or `hold` at the end of a route. |
| `defaults.*` | Per-bus behaviour (speed, dwell, breakdowns, occupancy, GPS noise). Buses can override each one. |
| `ingest.*` | Where and how often to send positions to Spring. |
| `server.adminToken` | When set, every change through the API needs the `X-Admin-Token` header; the UI asks for it once. Set it whenever the simulator listens beyond localhost. |
| `store.url` | SQLite file by default; a PostgreSQL URL for a shared team database. |

## Talking to Spring

Two internal Spring endpoints, described in
[`contracts/spring-integration.openapi.yaml`](contracts/spring-integration.openapi.yaml):

- `POST /internal/v1/ingest/positions`: one batch per tick with every bus's position, `measure`
  (0–1 fraction of the route in the direction of travel), status (`IN_SERVICE`, `AT_TERMINUS`,
  `OFFLINE`) and occupancy. Batches carry a `batchId`; retries reuse it so Spring can de-duplicate.
- `POST /internal/v1/network/import`: the curated network (stops, routes as `outbound` and `inbound`
  records, buses), sent when someone presses **Publish**.

Both use the `X-Ingest-Token` header (`ingest.token`, read from `INGEST_TOKEN`). Ingest is off in
the default config; set `ingest.enabled: true` and `ingest.baseUrl` when Spring is running. The
feed pauses itself while `timeScale > 1` unless `ingest.allowFastClock` is on, so Spring never sees
time running fast.

Buses are created in the simulator UI and reach Spring in the published network, so the ingest
endpoint never meets an unknown bus. See [`docs/shared-database.md`](docs/shared-database.md) for
seeding from the Spring side instead.

## Contracts

| File | What |
|---|---|
| [`contracts/simulator-api.openapi.json`](contracts/simulator-api.openapi.json) | The simulator's own REST API, generated from the code (a test fails if it drifts). Also served live at `/docs`. |
| [`contracts/asyncapi.yaml`](contracts/asyncapi.yaml) | The `WS /ws/live` stream behind the live debug view. |
| [`contracts/spring-integration.openapi.yaml`](contracts/spring-integration.openapi.yaml) | The endpoints Spring implements. |
| [`contracts/schemas/`](contracts/schemas) | JSON Schemas for every payload; the tests validate against them. |
| [`contracts/examples/`](contracts/examples) | Example payloads. |

## Shared database and who changed what

One machine runs the simulation; the curated network can live in one shared PostgreSQL database
so everyone sees what the others added. Every change records its author, every row has
`created_by`/`updated_by`/`version`, and an append-only audit log feeds the **History** tab.
Details and next steps: [`docs/shared-database.md`](docs/shared-database.md).

## Tests

```bash
make lint            # ruff + tsc
make test            # pytest (engine, behaviours, store, API, publisher, contracts) + vitest
make e2e             # browser scenario, see below
```

`e2e/scenario.mjs` drives the real UI in headless Chrome against a running simulator on a scratch
database: it draws four Addis Ababa corridors by clicking on the map, adds stops, congestion and
36 buses through the forms, publishes, then runs the simulation and checks start-gate queueing and
headway, reversing, layover, dwell, congestion, occupancy, GPS noise, breakdowns, the offline list
and *Bring online*. It needs `playwright-core` (`cd e2e && npm install`) and a Chrome binary
(`CHROME=/path/to/chrome`). Screenshots land in `e2e/test-results/`.

```bash
backend/.venv/bin/velocity-sim --config config/my-scratch.local.yaml serve   # empty database
cd e2e && npm install && SIM_URL=http://127.0.0.1:8099 npm test
```

Two more browser checks fail on any console error or warning:

- `npm run layout` (`e2e/layout.mjs`, same running simulator) opens the UI at six window sizes with
  scrollbars visible, draws and cancels a route, visits every tab and resizes mid-session; it fails if
  the page overflows or any panel keeps changing size while nothing happens.
- `npm run adversarial` (`e2e/adversarial.mjs`) starts its own simulator on a scratch database (port
  8097) and does what hurried users do: an empty network at 360×640 and 2560×1440, 200-character
  Amharic names, double clicks and undo past empty while drawing, leaving for Live mid-draw,
  play/step/speed/reset spam, double-clicking *Bring online*, deleting the bus being inspected, a
  second tab editing, and a backend restart with the page open.

## Layout

| Path | What |
|---|---|
| `config/` | The annotated config file, profiles and the generated JSON Schema |
| `contracts/` | OpenAPI/AsyncAPI contracts, JSON Schemas, examples |
| `backend/` | Python package `velocity_sim`: engine, behaviours, store, publisher, API, CLI |
| `ui/` | React + TypeScript + MapLibre web UI (curation and live debug) |
| `e2e/` | Browser scenario and the Addis corridor fixture |
| `docs/` | [Architecture](docs/architecture.md), [user guide](docs/user-guide.md), [config reference](docs/config-reference.md), [shared database](docs/shared-database.md) |
| `docker/` | Compose example |

Map data © OpenStreetMap contributors. Basemaps by OpenFreeMap and OpenStreetMap; no API keys.
