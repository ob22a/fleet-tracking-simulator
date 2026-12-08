# Contracts

| File | What it describes | Who implements it |
|---|---|---|
| `simulator-api.openapi.json` | The simulator's own REST API (curation, control, config). Generated from the code by `velocity-sim openapi`; a test fails if it drifts. | Simulator |
| `asyncapi.yaml` | The `WS /ws/live` stream used by the live debug UI. | Simulator |
| `spring-integration.openapi.yaml` | The two internal Spring endpoints the simulator calls (live positions, network import). | Spring backend |
| `schemas/*.schema.json` | JSON Schemas shared by the files above. The simulator's tests validate every payload it sends against them. | Both |
| `examples/` | Example payloads that validate against the schemas. | — |

Conventions:

- Times are UTC RFC 3339 strings.
- Coordinates are `lat`/`lon` (WGS 84) except in GeoJSON geometry (`[lon, lat]`).
- `measure` is a 0..1 fraction of the route length in the direction of travel. Meters = `measure * lengthM`.
- Errors are RFC 9457 `application/problem+json`, with `violations[]` for validation problems.
- Each physical route is drawn once in the simulator and published as two Spring route records: `outbound` (drawing order) and `inbound` (reversed geometry, stop order and measures).
