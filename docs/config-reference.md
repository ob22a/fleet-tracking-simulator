# Configuration reference

Generated from the config model (`velocity-sim config-docs`). Do not edit by hand.

| Key | Type | Default | Description |
|---|---|---|---|
| `profile` | string | `—` | Overlay from config/profiles/<name>.yaml (deterministic, demo, chaos). |
| `simulation.seed` | integer | `42` | Master seed. Same seed + same network + same config => identical run. |
| `simulation.tickSeconds` | number | `2.0` | Simulated seconds advanced per tick. |
| `simulation.timeScale` | number | `1.0` | 1 = real time; 10 = ten simulated seconds per wall second. |
| `simulation.autoStart` | boolean | `true` | Start ticking as soon as the server starts. |
| `simulation.deterministic` | boolean | `false` | Ignore every probability (segments and buses included). Queueing still applies. |
| `simulation.startTime` | string | `—` | RFC 3339 UTC start of the simulated clock. Empty = wall clock at start/reset. |
| `defaults.baseSpeedMps` | number | `8.0` | Cruising speed in m/s. |
| `defaults.speedJitterPct` | number | `5.0` | Per-tick random speed variation, percent of base speed. |
| `defaults.gpsNoiseMetersStd` | number | `0.0` | Std-dev of jitter added to the published lat/lon only. |
| `defaults.dwellSecondsMean` | number | `12.0` | Mean dwell at each stop. |
| `defaults.dwellSecondsStd` | number | `4.0` | Std-dev of dwell time. |
| `defaults.offlineProbabilityPerHour` | number | `0.0` | Rate of random breakdowns (expected events per bus-hour). |
| `defaults.offlineDurationTicks` | object | | How long an automatic outage lasts. |
| `defaults.offlineDurationTicks.min` | integer | `30` | Inclusive lower bound. |
| `defaults.offlineDurationTicks.max` | integer | `90` | Inclusive upper bound. |
| `defaults.occupancySpikeProbabilityPerTick` | number | `0.0` | Chance per tick that occupancy jumps to HIGH. |
| `defaults.occupancySpikeTicks` | object | | How long a spike stays HIGH. |
| `defaults.occupancySpikeTicks.min` | integer | `10` | Inclusive lower bound. |
| `defaults.occupancySpikeTicks.max` | integer | `40` | Inclusive upper bound. |
| `defaults.occupancyDriftProbabilityPerTick` | number | `0.02` | Chance per tick that occupancy moves one level up/down. |
| `defaults.routeChangeProbability` | number | `0.0` | Chance, at each terminus, of switching to another route that starts nearby. |
| `defaults.offlineRecovery` | auto \| manual | `"auto"` | auto = bus comes back after its outage; manual = stays offline until brought back in the UI. |
| `defaults.segment.congestionLikelihood` | number | `0.0` | Long-run fraction of time a segment is congested (0 = never). |
| `defaults.segment.speedFactorWhenCongested` | number | `0.5` | Speed multiplier while congested (traffic lights/junctions included). |
| `defaults.segment.congestionHoldTicksMin` | integer | `3` | Shortest congestion episode, in ticks. |
| `defaults.segment.congestionHoldTicksMax` | integer | `12` | Longest congestion episode, in ticks. |
| `queueing.enabled` | boolean | `true` |  |
| `queueing.minHeadwaySeconds` | number | `60.0` |  |
| `queueing.startClearMeasure` | number | `0.03` |  |
| `queueing.minSpacingMeasures` | number | `0.01` |  |
| `queueing.allowOvertake` | boolean | `false` |  |
| `queueing.layoverSeconds` | number | `20.0` |  |
| `routes` | array | `[]` |  |
| `buses` | array | `[]` |  |
| `defaultEndPolicy` | reverse \| loop \| hold | `"reverse"` | reverse = turn back at the end (default). |
| `routeChange.maxTerminusDistanceM` | number | `400.0` | A bus may only switch to a route whose terminus is within this distance. |
| `ingest.enabled` | boolean | `false` | Send live positions to the Spring backend. |
| `ingest.baseUrl` | string | `"http://localhost:8080"` | Spring backend base URL. |
| `ingest.positionsPath` | string | `"/internal/v1/ingest/positions"` |  |
| `ingest.networkImportPath` | string | `"/internal/v1/network/import"` |  |
| `ingest.tokenHeader` | string | `"X-Ingest-Token"` |  |
| `ingest.token` | string | `"dev-only-secret"` | Shared secret. Prefer ${INGEST_TOKEN} in the file. |
| `ingest.everyTicks` | integer | `1` | Send one batch every N ticks. |
| `ingest.offlineReporting` | status \| omit | `"status"` | status = send OFFLINE buses with operationalStatus OFFLINE; omit = leave them out. |
| `ingest.retry.maxAttempts` | integer | `5` |  |
| `ingest.retry.backoffSeconds` | number | `1.0` |  |
| `ingest.retry.maxBackoffSeconds` | number | `30.0` |  |
| `ingest.timeoutSeconds` | number | `5.0` |  |
| `ingest.simulatorInstance` | string | `"local-dev-1"` |  |
| `ingest.allowFastClock` | boolean | `false` | Allow sending while timeScale > 1 (observedAt runs ahead). |
| `ingest.maxQueueBatches` | integer | `50` | Batches kept while the backend is unreachable. |
| `server.host` | string | `"127.0.0.1"` |  |
| `server.port` | integer | `8099` |  |
| `server.adminToken` | string | `—` | If set, write calls need header X-Admin-Token. |
| `server.eventBuffer` | integer | `500` | Events kept for the UI log. |
| `map.basemap` | light \| osm \| liberty | `"light"` | light = OpenFreeMap Positron, liberty = OpenFreeMap streets, osm = OpenStreetMap raster. No API keys needed. |
| `map.center.lat` | number | `9.0108` |  |
| `map.center.lon` | number | `38.7578` |  |
| `map.zoom` | number | `13.0` |  |
| `curation.author` | string | `"ob22a"` | Default author recorded on every change (the UI can override). |
| `curation.dedupMeanDistanceMeters` | number | `25.0` | Paths closer than this count as duplicates. |
| `curation.stopSnapMaxMeters` | number | `40.0` | A stop must be this close to a route to be served. |
| `curation.fixtureSet` | string | `"addis-curated-v1"` | Network set label sent with the publish package. |
| `store.url` | string | `"sqlite:///data/velocity-sim.db"` | SQLAlchemy URL. Shared team DB: postgresql+psycopg://user:pass@host:5432/velocity_sim |

List entries:

- **RouteOverride**: `routeCode`, `endPolicy`, `queueing`
- **BusOverride**: `baseSpeedMps`, `speedJitterPct`, `gpsNoiseMetersStd`, `dwellSecondsMean`, `dwellSecondsStd`, `offlineProbabilityPerHour`, `offlineDurationTicks`, `occupancySpikeProbabilityPerTick`, `occupancySpikeTicks`, `occupancyDriftProbabilityPerTick`, `routeChangeProbability`, `busId`
