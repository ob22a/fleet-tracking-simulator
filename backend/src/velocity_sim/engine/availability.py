"""Random breakdowns (bus offline) and route changes at termini."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from ..geo import haversine_m
from .core import OFFLINE, Behavior, BusSim
from .network import OUTBOUND

if TYPE_CHECKING:
    from .core import Engine


class Breakdowns(Behavior):
    """Poisson breakdowns at ``offlineProbabilityPerHour``.

    An offline bus is reported with operationalStatus OFFLINE (it is hidden on the
    live map). With ``offlineRecovery: auto`` it comes back after
    ``offlineDurationTicks``; with ``manual`` it waits for "Bring online". Either
    way it re-enters service through the start gate of its direction.
    """

    name = "breakdowns"

    def on_tick_start(self, engine: Engine) -> None:
        for bus in sorted(engine.buses.values(), key=lambda b: b.id):
            if bus.state == OFFLINE:
                if bus.offline_left_ticks is not None:
                    bus.offline_left_ticks -= 1
                    if bus.offline_left_ticks <= 0:
                        engine.bring_online(bus.id, reason="repaired")
                continue
            rate = bus.knobs.offline_probability_per_hour
            rng = engine.rng.get("bus", bus.id, "offline")
            draw = rng.random()
            if engine.deterministic or rate <= 0:
                continue
            p = 1.0 - math.exp(-rate * engine.dt / 3600.0)
            if draw < p:
                k = bus.knobs
                ticks = rng.randint(k.offline_duration_ticks.min, k.offline_duration_ticks.max) \
                    if k.offline_recovery == "auto" else None
                engine.go_offline(bus.id, ticks)


class RouteChanges(Behavior):
    """At a terminus a bus may switch to another route whose start is close by."""

    name = "route_changes"

    def choose_route_change(self, engine: Engine, bus: BusSim) -> str | None:
        p = bus.knobs.route_change_probability
        rng = engine.rng.get("bus", bus.id, "route")
        draw = rng.random()
        if engine.deterministic or p <= 0 or draw >= p:
            return None
        here = engine.network.routes[bus.route_code].start("inbound" if bus.direction == OUTBOUND else OUTBOUND)
        limit = engine.config.route_change.max_terminus_distance_m
        candidates = sorted(
            code for code, r in engine.network.routes.items()
            if code != bus.route_code and min(haversine_m(here, r.start(OUTBOUND)), haversine_m(here, r.start("inbound"))) <= limit
        )
        return rng.choice(candidates) if candidates else None
