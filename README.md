# Velocity Bus simulator

A standalone simulator for Velocity Bus. It has two jobs:

1. **Curate the network.** A map UI on a real Addis Ababa basemap where the team adds stops,
   termini and route paths, marks congested stretches, and creates buses.
2. **Run synthetic buses.** A seeded, config-driven engine moves buses along those routes, with
   congestion, breakdowns, dwell, occupancy and GPS noise. It sends live positions to the Spring
   backend and can publish the curated network to it.

Flutter never talks to the simulator. Passengers only read the Spring API.

> Work in progress. See the sections below as milestones land.

## Layout

| Path | What |
|---|---|
| `config/` | The one annotated config file, profiles and the generated JSON Schema |
| `contracts/` | OpenAPI/AsyncAPI contracts and JSON Schemas |
| `backend/` | Python package `velocity_sim` (engine, store, API) |
| `docs/` | Architecture, user guide, config reference |
