"""Typed configuration model.

Every key has a safe default, so an empty file is a valid configuration.
Field descriptions are the source of truth for the generated JSON Schema
and the config reference in ``docs/config-reference.md``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(p.title() for p in rest)


class _Model(BaseModel):
    model_config = ConfigDict(alias_generator=_camel, populate_by_name=True, extra="forbid")


class IntRange(_Model):
    min: int = Field(1, ge=0, description="Inclusive lower bound.")
    max: int = Field(1, ge=0, description="Inclusive upper bound.")

    @model_validator(mode="after")
    def _ordered(self) -> IntRange:
        if self.max < self.min:
            raise ValueError("max must be >= min")
        return self


class SimulationConfig(_Model):
    seed: int = Field(42, description="Master seed. Same seed + same network + same config => identical run.")
    tick_seconds: float = Field(2.0, gt=0, le=60, description="Simulated seconds advanced per tick.")
    time_scale: float = Field(
        1.0, gt=0, le=100, description="1 = real time; 10 = ten simulated seconds per wall second."
    )
    auto_start: bool = Field(True, description="Start ticking as soon as the server starts.")
    deterministic: bool = Field(
        False, description="Ignore every probability (segments and buses included). Queueing still applies."
    )
    start_time: str | None = Field(
        None, description="RFC 3339 UTC start of the simulated clock. Empty = wall clock at start/reset."
    )


class SegmentDefaults(_Model):
    congestion_likelihood: float = Field(
        0.0, ge=0, lt=1, description="Long-run fraction of time a segment is congested (0 = never)."
    )
    speed_factor_when_congested: float = Field(
        0.5, gt=0, le=1, description="Speed multiplier while congested (traffic lights/junctions included)."
    )
    congestion_hold_ticks_min: int = Field(3, ge=1, description="Shortest congestion episode, in ticks.")
    congestion_hold_ticks_max: int = Field(12, ge=1, description="Longest congestion episode, in ticks.")


class BusKnobs(_Model):
    """Per-bus behaviour knobs. Used for ``defaults`` and for per-bus overrides."""

    base_speed_mps: float | None = Field(None, gt=0, le=40, description="Cruising speed in m/s.")
    speed_jitter_pct: float | None = Field(
        None, ge=0, le=50, description="Per-tick random speed variation, percent of base speed."
    )
    gps_noise_meters_std: float | None = Field(
        None, ge=0, le=200, description="Std-dev of jitter added to the published lat/lon only."
    )
    dwell_seconds_mean: float | None = Field(None, ge=0, le=600, description="Mean dwell at each stop.")
    dwell_seconds_std: float | None = Field(None, ge=0, le=600, description="Std-dev of dwell time.")
    offline_probability_per_hour: float | None = Field(
        None, ge=0, le=60, description="Rate of random breakdowns (expected events per bus-hour)."
    )
    offline_duration_ticks: IntRange | None = Field(None, description="How long an automatic outage lasts.")
    occupancy_spike_probability_per_tick: float | None = Field(
        None, ge=0, le=1, description="Chance per tick that occupancy jumps to HIGH."
    )
    occupancy_spike_ticks: IntRange | None = Field(None, description="How long a spike stays HIGH.")
    occupancy_drift_probability_per_tick: float | None = Field(
        None, ge=0, le=1, description="Chance per tick that occupancy moves one level up/down."
    )
    route_change_probability: float | None = Field(
        None, ge=0, le=1, description="Chance, at each terminus, of switching to another route that starts nearby."
    )


class DefaultsConfig(BusKnobs):
    base_speed_mps: float = 8.0
    speed_jitter_pct: float = 5.0
    gps_noise_meters_std: float = 0.0
    dwell_seconds_mean: float = 12.0
    dwell_seconds_std: float = 4.0
    offline_probability_per_hour: float = 0.0
    offline_duration_ticks: IntRange = IntRange(min=30, max=90)
    occupancy_spike_probability_per_tick: float = 0.0
    occupancy_spike_ticks: IntRange = IntRange(min=10, max=40)
    occupancy_drift_probability_per_tick: float = 0.02
    route_change_probability: float = 0.0
    offline_recovery: Literal["auto", "manual"] = Field(
        "auto",
        description="auto = bus comes back after its outage; manual = stays offline until brought back in the UI.",
    )
    segment: SegmentDefaults = SegmentDefaults()


class QueueingConfig(_Model):
    enabled: bool | None = Field(None, description="Hold buses at the start terminus and release them in order.")
    min_headway_seconds: float | None = Field(None, ge=0, description="Minimum time between two releases.")
    start_clear_measure: float | None = Field(
        None, ge=0, le=0.5, description="Leader must be at least this far along (fraction) before the next leaves."
    )
    min_spacing_measures: float | None = Field(
        None, ge=0, le=0.5, description="Minimum gap (fraction) kept behind the bus ahead mid-route."
    )
    allow_overtake: bool | None = Field(None, description="Allow a faster bus to pass the bus ahead.")
    layover_seconds: float | None = Field(None, ge=0, description="Minimum rest at a terminus before re-queueing out.")


class QueueingDefaults(QueueingConfig):
    enabled: bool = True
    min_headway_seconds: float = 60.0
    start_clear_measure: float = 0.03
    min_spacing_measures: float = 0.01
    allow_overtake: bool = False
    layover_seconds: float = 20.0


EndPolicy = Literal["reverse", "loop", "hold"]


class RouteOverride(_Model):
    route_code: str = Field(..., description="Route code as saved in the curation UI, e.g. R1.")
    end_policy: EndPolicy | None = Field(None, description="What a bus does at the end of the route.")
    queueing: QueueingConfig | None = None


class BusOverride(BusKnobs):
    bus_id: str = Field(..., description="Bus code, e.g. SYN-12.")


class RouteChangeConfig(_Model):
    max_terminus_distance_m: float = Field(
        400.0, ge=0, description="A bus may only switch to a route whose terminus is within this distance."
    )


class RetryConfig(_Model):
    max_attempts: int = Field(5, ge=1, le=20)
    backoff_seconds: float = Field(1.0, ge=0)
    max_backoff_seconds: float = Field(30.0, ge=0)


class IngestConfig(_Model):
    enabled: bool = Field(False, description="Send live positions to the Spring backend.")
    base_url: str = Field("http://localhost:8080", description="Spring backend base URL.")
    positions_path: str = "/internal/v1/ingest/positions"
    network_import_path: str = "/internal/v1/network/import"
    token_header: str = "X-Ingest-Token"
    token: str = Field("dev-only-secret", description="Shared secret. Prefer ${INGEST_TOKEN} in the file.")
    every_ticks: int = Field(1, ge=1, description="Send one batch every N ticks.")
    offline_reporting: Literal["status", "omit"] = Field(
        "status", description="status = send OFFLINE buses with operationalStatus OFFLINE; omit = leave them out."
    )
    retry: RetryConfig = RetryConfig()
    timeout_seconds: float = Field(5.0, gt=0)
    simulator_instance: str = "local-dev-1"
    allow_fast_clock: bool = Field(False, description="Allow sending while timeScale > 1 (observedAt runs ahead).")
    max_queue_batches: int = Field(50, ge=1, description="Batches kept while the backend is unreachable.")


class ServerConfig(_Model):
    host: str = "127.0.0.1"
    port: int = Field(8099, ge=1, le=65535)
    admin_token: str | None = Field(None, description="If set, write calls need header X-Admin-Token.")
    event_buffer: int = Field(500, ge=10, description="Events kept for the UI log.")


class LatLon(_Model):
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)


class MapConfig(_Model):
    basemap: Literal["light", "osm", "liberty"] = Field(
        "light", description="light = OpenFreeMap Positron, liberty = OpenFreeMap streets, osm = OpenStreetMap raster. No API keys needed."
    )
    center: LatLon = LatLon(lat=9.0108, lon=38.7578)
    zoom: float = Field(13.0, ge=1, le=20)


class CurationConfig(_Model):
    author: str = Field("ob22a", description="Default author recorded on every change (the UI can override).")
    dedup_mean_distance_meters: float = Field(25.0, ge=0, description="Paths closer than this count as duplicates.")
    stop_snap_max_meters: float = Field(40.0, ge=1, description="A stop must be this close to a route to be served.")
    fixture_set: str = Field("addis-curated-v1", description="Network set label sent with the publish package.")


class StoreConfig(_Model):
    url: str = Field(
        "sqlite:///data/velocity-sim.db",
        description="SQLAlchemy URL. Shared team DB: postgresql+psycopg://user:pass@host:5432/velocity_sim",
    )

    @field_validator("url")
    @classmethod
    def _supported(cls, v: str) -> str:
        if not v.startswith(("sqlite:", "postgresql:", "postgresql+")):
            raise ValueError("use sqlite:///path/to/file.db or postgresql+psycopg://user:pass@host:5432/db")
        return v


class SimConfig(_Model):
    profile: str | None = Field(None, description="Overlay from config/profiles/<name>.yaml (deterministic, demo, chaos).")
    simulation: SimulationConfig = SimulationConfig()
    defaults: DefaultsConfig = DefaultsConfig()
    queueing: QueueingDefaults = QueueingDefaults()
    routes: list[RouteOverride] = Field(default_factory=list)
    buses: list[BusOverride] = Field(default_factory=list)
    default_end_policy: EndPolicy = Field("reverse", description="reverse = turn back at the end (default).")
    route_change: RouteChangeConfig = RouteChangeConfig()
    ingest: IngestConfig = IngestConfig()
    server: ServerConfig = ServerConfig()
    map: MapConfig = MapConfig()
    curation: CurationConfig = CurationConfig()
    store: StoreConfig = StoreConfig()

    # ---- resolution helpers -------------------------------------------------
    def route_override(self, code: str) -> RouteOverride | None:
        return next((r for r in self.routes if r.route_code == code), None)

    def queueing_for(self, code: str) -> QueueingDefaults:
        base = self.queueing.model_dump()
        ov = self.route_override(code)
        if ov and ov.queueing:
            base.update({k: v for k, v in ov.queueing.model_dump().items() if v is not None})
        return QueueingDefaults(**base)

    def end_policy_for(self, code: str) -> EndPolicy:
        ov = self.route_override(code)
        return ov.end_policy if ov and ov.end_policy else self.default_end_policy

    def knobs_for(self, bus_id: str, store_overrides: dict | None = None) -> DefaultsConfig:
        """Precedence: defaults < config ``buses`` entry < per-bus overrides saved in the store."""
        merged = self.defaults.model_dump()
        ov = next((b for b in self.buses if b.bus_id == bus_id), None)
        if ov:
            merged.update({k: v for k, v in ov.model_dump(exclude={"bus_id"}).items() if v is not None})
        if store_overrides:
            clean = BusKnobs.model_validate(store_overrides).model_dump()
            merged.update({k: v for k, v in clean.items() if v is not None})
        return DefaultsConfig(**merged)
