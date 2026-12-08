"""Runtime view of the curated network used by the engine.

A route is drawn once (start -> pass-throughs -> end) and served in both
directions. ``pos`` is the fraction along the drawn geometry; ``measure`` is the
fraction in the bus's direction of travel (``pos`` outbound, ``1 - pos`` inbound).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..geo import Polyline, haversine_m

OUTBOUND, INBOUND = "outbound", "inbound"


def to_measure(pos: float, direction: str) -> float:
    return pos if direction == OUTBOUND else 1.0 - pos


def to_pos(measure: float, direction: str) -> float:
    return measure if direction == OUTBOUND else 1.0 - measure


@dataclass
class StopRT:
    id: str
    code: str
    name: str
    lat: float
    lon: float
    is_terminus: bool = False


@dataclass
class RouteStopRT:
    stop_code: str
    pos: float


@dataclass
class SegmentRT:
    id: str
    route_code: str
    from_pos: float
    to_pos: float
    congestion_likelihood: float | None = None
    speed_factor_when_congested: float | None = None
    hold_ticks_min: int | None = None
    hold_ticks_max: int | None = None
    notes: str = ""


@dataclass
class RouteRT:
    id: str
    code: str
    name: str
    line: Polyline
    stops: list[RouteStopRT] = field(default_factory=list)
    segments: list[SegmentRT] = field(default_factory=list)

    @property
    def length_m(self) -> float:
        return self.line.length_m

    def start(self, direction: str) -> tuple[float, float]:
        return self.line.coords[0] if direction == OUTBOUND else self.line.coords[-1]

    def stops_in_direction(self, direction: str) -> list[tuple[float, str]]:
        """(measure, stop_code) sorted along the direction of travel."""
        return sorted((to_measure(s.pos, direction), s.stop_code) for s in self.stops)


@dataclass
class BusRT:
    id: str
    code: str
    route_code: str
    queue_order: int = 0
    overrides: dict[str, Any] = field(default_factory=dict)
    active: bool = True


@dataclass
class NetworkRT:
    stops: dict[str, StopRT] = field(default_factory=dict)
    routes: dict[str, RouteRT] = field(default_factory=dict)
    buses: list[BusRT] = field(default_factory=list)
    revision: int = 0

    @staticmethod
    def from_dict(data: dict[str, Any]) -> NetworkRT:
        """Build from a plain dict (used by tests, fixtures and the store)."""
        net = NetworkRT(revision=int(data.get("revision", 0)))
        for s in data.get("stops", []):
            stop = StopRT(id=s.get("id", s["code"]), code=s["code"], name=s.get("name", s["code"]),
                          lat=s["lat"], lon=s["lon"], is_terminus=s.get("isTerminus", False))
            net.stops[stop.code] = stop
        for r in data.get("routes", []):
            line = Polyline(r["coordinates"])
            route = RouteRT(id=r.get("id", r["code"]), code=r["code"], name=r.get("name", r["code"]), line=line)
            for rs in r.get("stops", []):
                code = rs["stopCode"] if isinstance(rs, dict) else rs
                pos = rs.get("pos") if isinstance(rs, dict) else None
                if pos is None:
                    st = net.stops[code]
                    pos = line.project((st.lon, st.lat))[0]
                route.stops.append(RouteStopRT(code, float(pos)))
            route.stops.sort(key=lambda x: x.pos)
            for i, sg in enumerate(r.get("segments", [])):
                route.segments.append(SegmentRT(
                    id=sg.get("id", f"{r['code']}-seg{i + 1}"), route_code=r["code"],
                    from_pos=min(sg["fromPos"], sg["toPos"]), to_pos=max(sg["fromPos"], sg["toPos"]),
                    congestion_likelihood=sg.get("congestionLikelihood"),
                    speed_factor_when_congested=sg.get("speedFactorWhenCongested"),
                    hold_ticks_min=sg.get("holdTicksMin"), hold_ticks_max=sg.get("holdTicksMax"),
                    notes=sg.get("notes", "")))
            net.routes[route.code] = route
        for i, b in enumerate(data.get("buses", [])):
            net.buses.append(BusRT(id=b.get("id", b["code"]), code=b["code"], route_code=b["routeCode"],
                                   queue_order=b.get("queueOrder", i + 1), overrides=b.get("overrides") or {},
                                   active=b.get("active", True)))
        return net

    def segments(self) -> list[SegmentRT]:
        return [s for r in self.routes.values() for s in r.segments]

    def nearest_terminus(self, route_code: str, point: tuple[float, float]) -> tuple[str, float]:
        """(direction to start in, distance m) for the route end closest to ``point``."""
        r = self.routes[route_code]
        d_out = haversine_m(point, r.start("outbound"))
        d_in = haversine_m(point, r.start("inbound"))
        return (OUTBOUND, d_out) if d_out <= d_in else (INBOUND, d_in)
