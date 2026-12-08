"""Segment congestion (traffic lights and junction delays are folded in here).

Each segment is a two-state process shared by every bus on it: FREE or
CONGESTED. ``congestionLikelihood`` is the long-run share of time the segment
is congested. Episodes last a uniform number of ticks between
``congestionHoldTicksMin`` and ``congestionHoldTicksMax`` (mean H), so the
per-tick chance to start one is q = p / ((1 - p) * H). There is no calendar:
the process only depends on the seed and the knobs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .core import Behavior, BusSim
from .network import SegmentRT, to_pos

if TYPE_CHECKING:
    from .core import Engine


class Congestion(Behavior):
    name = "congestion"

    def __init__(self) -> None:
        self.remaining: dict[str, int] = {}

    def reset(self, engine: Engine) -> None:
        self.remaining = {}

    def params(self, engine: Engine, seg: SegmentRT) -> tuple[float, float, int, int]:
        d = engine.config.defaults.segment
        p = d.congestion_likelihood if seg.congestion_likelihood is None else seg.congestion_likelihood
        f = d.speed_factor_when_congested if seg.speed_factor_when_congested is None else seg.speed_factor_when_congested
        lo = d.congestion_hold_ticks_min if seg.hold_ticks_min is None else seg.hold_ticks_min
        hi = d.congestion_hold_ticks_max if seg.hold_ticks_max is None else seg.hold_ticks_max
        lo, hi = max(1, int(lo)), max(1, int(hi))
        return float(p), float(f), min(lo, hi), max(lo, hi)

    @staticmethod
    def start_probability(likelihood: float, hold_min: int, hold_max: int) -> float:
        if likelihood <= 0:
            return 0.0
        likelihood = min(likelihood, 0.999)
        mean_hold = (hold_min + hold_max) / 2
        return min(1.0, likelihood / ((1 - likelihood) * mean_hold))

    def on_tick_start(self, engine: Engine) -> None:
        for seg in engine.network.segments():
            rem = self.remaining.get(seg.id, 0)
            p, _, lo, hi = self.params(engine, seg)
            rng = engine.rng.get("segment", seg.id)
            if rem > 0:
                rem -= 1
                if rem == 0:
                    engine._event("congestion_ended", f"Traffic cleared on {seg.route_code} ({seg.notes or seg.id})",
                                  route=seg.route_code, segment=seg.id)
            else:
                draw = rng.random()  # always draw so the stream stays aligned
                if not engine.deterministic and draw < self.start_probability(p, lo, hi):
                    rem = rng.randint(lo, hi)
                    engine._event("congestion_started", f"Congestion on {seg.route_code} ({seg.notes or seg.id}) "
                                  f"for {rem * engine.dt:.0f} s", route=seg.route_code, segment=seg.id)
            self.remaining[seg.id] = rem

    def force(self, engine: Engine, segment_id: str, ticks: int | None) -> None:
        seg = next(s for s in engine.network.segments() if s.id == segment_id)
        _, _, lo, hi = self.params(engine, seg)
        self.remaining[segment_id] = int(ticks or hi)
        engine._event("congestion_started", f"Congestion forced on {seg.route_code} ({seg.notes or seg.id})",
                      route=seg.route_code, segment=seg.id)

    def clear(self, engine: Engine, segment_id: str) -> None:
        if self.remaining.get(segment_id):
            self.remaining[segment_id] = 0
            engine._event("congestion_ended", f"Congestion cleared on {segment_id}", segment=segment_id)

    def speed_factor(self, engine: Engine, bus: BusSim) -> tuple[float, SegmentRT | None]:
        route = engine.network.routes[bus.route_code]
        pos = to_pos(bus.measure, bus.direction)
        best: tuple[float, SegmentRT | None] = (1.0, None)
        for seg in route.segments:
            if self.remaining.get(seg.id, 0) > 0 and seg.from_pos - 1e-9 <= pos <= seg.to_pos + 1e-9:
                f = self.params(engine, seg)[1]
                if f < best[0]:
                    best = (f, seg)
        return best

    def segment_views(self, engine: Engine) -> list[dict[str, Any]]:
        return [{"id": s.id, "routeCode": s.route_code, "congested": self.remaining.get(s.id, 0) > 0,
                 "remainingTicks": self.remaining.get(s.id, 0)} for s in engine.network.segments()]
