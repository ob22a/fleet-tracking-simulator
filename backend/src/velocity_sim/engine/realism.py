"""Dwell at stops, occupancy, and GPS noise."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..geo import offset_m
from .core import OFFLINE, Behavior, BusSim

if TYPE_CHECKING:
    from .core import Engine

LEVELS = ["LOW", "MEDIUM", "HIGH"]


class Dwell(Behavior):
    """Pause at each stop for ~N(dwellSecondsMean, dwellSecondsStd), never negative."""

    name = "dwell"

    def dwell_seconds(self, engine: Engine, bus: BusSim, stop_code: str) -> float:
        k = bus.knobs
        rng = engine.rng.get("bus", bus.id, "dwell")
        g = rng.gauss(0.0, 1.0)
        if k.dwell_seconds_mean <= 0:
            return 0.0
        if engine.deterministic or k.dwell_seconds_std <= 0:
            return k.dwell_seconds_mean
        return max(0.0, k.dwell_seconds_mean + g * k.dwell_seconds_std)


class Occupancy(Behavior):
    """Coarse occupancy: slow random drift between LOW/MEDIUM/HIGH plus short HIGH spikes."""

    name = "occupancy"

    def __init__(self) -> None:
        self.level: dict[str, int] = {}
        self.spike_left: dict[str, int] = {}

    def reset(self, engine: Engine) -> None:
        self.level, self.spike_left = {}, {}
        for bus in engine.buses.values():
            self._init(engine, bus)

    def _init(self, engine: Engine, bus: BusSim) -> None:
        rng = engine.rng.get("bus", bus.id, "occupancy")
        lvl = 0 if engine.deterministic else rng.choice([0, 0, 1, 1, 2])
        self.level[bus.id] = lvl
        self.spike_left[bus.id] = 0
        bus.occupancy = LEVELS[lvl]

    def spike(self, engine: Engine, bus_id: str, ticks: int | None = None) -> None:
        bus = engine.buses[bus_id]
        k = bus.knobs.occupancy_spike_ticks
        self.spike_left[bus_id] = int(ticks or k.max)
        bus.occupancy = "HIGH"
        engine._event("occupancy_spike", f"{bus_id} suddenly crowded", bus=bus_id, route=bus.route_code)

    def on_tick_end(self, engine: Engine) -> None:
        for bus in sorted(engine.buses.values(), key=lambda b: b.id):
            if bus.id not in self.level:
                self._init(engine, bus)
            rng = engine.rng.get("bus", bus.id, "occupancy")
            d_spike, d_drift, d_dir = rng.random(), rng.random(), rng.random()
            if bus.state == OFFLINE:
                continue
            if self.spike_left[bus.id] > 0:
                self.spike_left[bus.id] -= 1
                if self.spike_left[bus.id] == 0:
                    bus.occupancy = LEVELS[self.level[bus.id]]
                continue
            if engine.deterministic:
                continue
            k = bus.knobs
            if d_spike < k.occupancy_spike_probability_per_tick:
                self.spike_left[bus.id] = rng.randint(k.occupancy_spike_ticks.min, max(1, k.occupancy_spike_ticks.max))
                bus.occupancy = "HIGH"
                engine._event("occupancy_spike", f"{bus.id} suddenly crowded", bus=bus.id, route=bus.route_code)
            elif d_drift < k.occupancy_drift_probability_per_tick:
                step = 1 if d_dir < 0.5 else -1
                self.level[bus.id] = min(2, max(0, self.level[bus.id] + step))
                bus.occupancy = LEVELS[self.level[bus.id]]


class GpsNoise(Behavior):
    """Jitter the published lat/lon by N(0, gpsNoiseMetersStd) meters east/north. Measure stays exact."""

    name = "gps_noise"

    def published_lonlat(self, engine: Engine, bus: BusSim) -> tuple[float, float] | None:
        std = bus.knobs.gps_noise_meters_std
        if engine.deterministic or std <= 0 or bus.state == OFFLINE:
            return None
        rng = engine.rng.get("bus", bus.id, "gps")
        return offset_m(bus.true_lonlat, rng.gauss(0.0, std), rng.gauss(0.0, std))
