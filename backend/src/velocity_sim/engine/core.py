"""The simulation engine.

The engine is a pure, deterministic state machine: ``step()`` advances the
world by one tick of ``simulation.tickSeconds`` simulated seconds. It never
reads the wall clock, so the same seed, network and config always produce the
same run. Optional realism (congestion, breakdowns, dwell, occupancy, GPS
noise, route changes) is plugged in through :class:`Behavior` objects.

Motion is measure-first: ``m <- m + v_eff * dt / L`` where ``m`` is the 0..1
fraction of the route in the direction of travel.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from ..config import DefaultsConfig, SimConfig
from .network import INBOUND, OUTBOUND, BusRT, NetworkRT, RouteRT, SegmentRT, to_pos
from .rng import RngBank

REDRAW_KEEP_M = 150.0  # a bus this close to a redrawn path keeps its place on it

QUEUED, RUNNING, DWELLING, OFFLINE, HELD, LAYOVER = "QUEUED", "RUNNING", "DWELLING", "OFFLINE", "HELD", "LAYOVER"
EPS = 1e-9


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def opposite(direction: str) -> str:
    return INBOUND if direction == OUTBOUND else OUTBOUND


@dataclass
class BusSim:
    """Mutable runtime state of one bus."""

    bus: BusRT
    knobs: DefaultsConfig
    route_code: str
    direction: str = OUTBOUND
    measure: float = 0.0
    state: str = QUEUED
    ready_tick: int = 0
    dwell_left_s: float = 0.0
    offline_left_ticks: int | None = None
    occupancy: str = "UNKNOWN"
    speed_mps: float = 0.0
    congested: bool = False
    segment_id: str | None = None
    speed_factor: float = 1.0
    blocked_by: str | None = None
    laps: int = 0
    next_stop_idx: int = 0
    pending_route: str | None = None
    true_lonlat: tuple[float, float] = (0.0, 0.0)
    shown_lonlat: tuple[float, float] = (0.0, 0.0)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return self.bus.code

    @property
    def on_track(self) -> bool:
        return self.state in (RUNNING, DWELLING)


@dataclass
class Gate:
    """Start-gate queue for one route direction."""

    queue: list[str] = field(default_factory=list)
    last_release_tick: int | None = None
    last_released: str | None = None


class Behavior:
    """Hook points for optional realism. Every hook is a no-op by default."""

    name = "behavior"

    def reset(self, engine: Engine) -> None: ...

    def on_tick_start(self, engine: Engine) -> None: ...

    def speed_factor(self, engine: Engine, bus: BusSim) -> tuple[float, SegmentRT | None]:
        return 1.0, None

    def dwell_seconds(self, engine: Engine, bus: BusSim, stop_code: str) -> float:
        return 0.0

    def choose_route_change(self, engine: Engine, bus: BusSim) -> str | None:
        return None

    def on_tick_end(self, engine: Engine) -> None: ...

    def published_lonlat(self, engine: Engine, bus: BusSim) -> tuple[float, float] | None:
        return None


class Engine:
    def __init__(self, network: NetworkRT, config: SimConfig, behaviors: Iterable[Behavior] | None = None,
                 start_time: datetime | None = None) -> None:
        self.config = config
        self.behaviors: list[Behavior] = list(behaviors) if behaviors is not None else _default_behaviors()
        self.network = network
        self._start_time_override = start_time
        self.events: deque[dict[str, Any]] = deque(maxlen=max(10, config.server.event_buffer))
        self._pending_events: list[dict[str, Any]] = []
        self.reset()

    # ------------------------------------------------------------------ setup
    @property
    def dt(self) -> float:
        return self.config.simulation.tick_seconds

    @property
    def deterministic(self) -> bool:
        return self.config.simulation.deterministic

    @property
    def sim_time(self) -> datetime:
        return self._clock

    @property
    def follows_wall_clock(self) -> bool:
        """False when the run was given a fixed start time, which the clock must keep."""
        return self._start_time_override is None and not self.config.simulation.start_time

    def anchor_clock(self, now: datetime | None = None, max_lead_s: float = 0.0) -> None:
        """Make the simulated clock equal to the wall clock (used when real time resumes after a fast run or a pause)."""
        now = (now or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
        if timedelta(0) < self._clock - now <= timedelta(seconds=max_lead_s):
            return  # slightly ahead is harmless; moving it back would make Spring see older positions as stale
        self._clock = now

    def reset(self, seed: int | None = None, start_time: datetime | None = None) -> None:
        if seed is not None:
            self.config = self.config.model_copy(
                update={"simulation": self.config.simulation.model_copy(update={"seed": int(seed)})})
        if start_time is not None:
            self._start_time_override = start_time
        st = self._start_time_override
        if st is None and self.config.simulation.start_time:
            st = datetime.fromisoformat(self.config.simulation.start_time.replace("Z", "+00:00"))
        self.start_time = (st or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
        self._clock = self.start_time  # advanced by tickSeconds on every step, so changing the tick length is safe
        self.seed = self.config.simulation.seed
        self.rng = RngBank(self.seed)
        self.tick = 0
        self.buses: dict[str, BusSim] = {}
        self.gates: dict[tuple[str, str], Gate] = {}
        for b in sorted(self._active_buses(), key=lambda x: (x.route_code, x.queue_order, x.code)):
            self._spawn(b)
        for beh in self.behaviors:
            beh.reset(self)
        self._refresh_positions()
        self._event("sim_reset", f"Simulation reset (seed {self.seed}, {len(self.buses)} buses)")

    def _active_buses(self) -> list[BusRT]:
        return [b for b in self.network.buses if b.active and b.route_code in self.network.routes]

    def _spawn(self, b: BusRT) -> BusSim:
        bus = BusSim(bus=b, knobs=self.config.knobs_for(b.code, b.overrides), route_code=b.route_code)
        self.buses[b.code] = bus
        self._enqueue(bus, b.route_code, OUTBOUND, ready_tick=self.tick)
        return bus

    def apply_config(self, config: SimConfig) -> None:
        """Take new knobs into use without resetting (seed changes need reset())."""
        self.config = config
        for bus in self.buses.values():
            bus.knobs = config.knobs_for(bus.id, bus.bus.overrides)

    def load_network(self, network: NetworkRT) -> None:
        """Swap in a new network revision, keeping buses whose route is unchanged."""
        old = self.network
        self.network = network
        keep_routes = {
            code for code, r in network.routes.items()
            if code in old.routes and old.routes[code].line.coords == r.line.coords
        }
        wanted = {b.code: b for b in self._active_buses()}
        for code in list(self.buses):
            if code not in wanted:
                self._remove_from_queues(code)
                del self.buses[code]
        for code, b in sorted(wanted.items(), key=lambda kv: (kv[1].route_code, kv[1].queue_order, kv[0])):
            bus = self.buses.get(code)
            if bus is None:
                self._spawn(b)
                continue
            bus.bus = b
            bus.knobs = self.config.knobs_for(code, b.overrides)
            same_route = b.route_code == bus.route_code and bus.route_code in network.routes
            if same_route and bus.route_code not in keep_routes and bus.on_track:
                # The path was redrawn under a moving bus: carry on from the nearest point of the new path
                # when it is close, instead of sending every bus on the route back to the start queue.
                pos, dist = network.routes[bus.route_code].line.project(bus.true_lonlat)
                if dist <= REDRAW_KEEP_M:
                    bus.measure = min(max(to_pos(pos, bus.direction), 0.0), 1.0 - 1e-6)
                    bus.segment_id, bus.congested, bus.speed_factor, bus.blocked_by = None, False, 1.0, None
                    keep_routes_for_bus = True
                else:
                    keep_routes_for_bus = False
            else:
                keep_routes_for_bus = bus.route_code in keep_routes
            if keep_routes_for_bus and same_route and bus.on_track:
                # stops may have been added or moved: point at the next stop ahead of the bus
                stops = network.routes[bus.route_code].stops_in_direction(bus.direction)
                bus.next_stop_idx = next((i for i, (m, _) in enumerate(stops) if m > bus.measure + 1e-9), len(stops))
            if not keep_routes_for_bus or not same_route:
                self._remove_from_queues(code)
                bus.route_code = b.route_code
                bus.state = QUEUED
                self._enqueue(bus, b.route_code, OUTBOUND, ready_tick=self.tick)
        for key in list(self.gates):
            if key[0] not in network.routes:
                del self.gates[key]
        for beh in self.behaviors:
            beh.reset(self) if getattr(beh, "reset_on_network", False) else None
        self._refresh_positions()
        self._event("network_reloaded", f"Network revision {network.revision} loaded ({len(self.buses)} buses)")

    # ----------------------------------------------------------------- queues
    def gate(self, route_code: str, direction: str) -> Gate:
        return self.gates.setdefault((route_code, direction), Gate())

    def _enqueue(self, bus: BusSim, route_code: str, direction: str, ready_tick: int) -> None:
        self._remove_from_queues(bus.id)
        bus.route_code, bus.direction, bus.measure = route_code, direction, 0.0
        bus.state, bus.ready_tick, bus.speed_mps = QUEUED, ready_tick, 0.0
        bus.dwell_left_s, bus.blocked_by, bus.congested, bus.segment_id, bus.speed_factor = 0.0, None, False, None, 1.0
        self.gate(route_code, direction).queue.append(bus.id)

    def _remove_from_queues(self, bus_id: str) -> None:
        for g in self.gates.values():
            if bus_id in g.queue:
                g.queue.remove(bus_id)

    def _queue_cfg(self, route_code: str):
        return self.config.queueing_for(route_code)

    def _try_release(self, key: tuple[str, str], gate: Gate) -> None:
        q = self._queue_cfg(key[0])
        while gate.queue:
            bus = self.buses[gate.queue[0]]
            if bus.ready_tick > self.tick:
                return
            if q.enabled:
                if gate.last_release_tick is not None and (self.tick - gate.last_release_tick) * self.dt < q.min_headway_seconds - EPS:
                    return
                leader = self.buses.get(gate.last_released or "")
                if (leader is not None and leader.route_code == key[0] and leader.direction == key[1]
                        and leader.on_track and leader.measure < q.start_clear_measure - EPS):
                    return
            gate.queue.pop(0)
            gate.last_release_tick, gate.last_released = self.tick, bus.id
            bus.state = RUNNING
            bus.measure = 0.0
            stops = self.route(bus).stops_in_direction(bus.direction)
            bus.next_stop_idx = next((i for i, (m, _) in enumerate(stops) if m > 1e-6), len(stops))
            self._event("gate_release", f"{bus.id} left the {key[1]} start of {key[0]}", bus=bus.id, route=key[0])
            if q.enabled:
                return  # at most one departure per gate per tick

    # ------------------------------------------------------------------- tick
    def route(self, bus: BusSim) -> RouteRT:
        return self.network.routes[bus.route_code]

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            self._step_once()

    def _step_once(self) -> None:
        self.tick += 1
        self._clock += timedelta(seconds=self.dt)
        for beh in self.behaviors:
            beh.on_tick_start(self)
        for bus_id in sorted(b.id for b in self.buses.values() if b.state == HELD):
            self._release_if_no_longer_held(self.buses[bus_id])
        for key, gate in sorted(self.gates.items()):
            if key[0] in self.network.routes:
                self._try_release(key, gate)
        groups: dict[tuple[str, str], list[BusSim]] = {}
        for bus in self.buses.values():
            if bus.on_track:
                groups.setdefault((bus.route_code, bus.direction), []).append(bus)
            elif bus.state != OFFLINE:
                bus.speed_mps = 0.0
        for key in sorted(groups):
            ordered = sorted(groups[key], key=lambda b: (-b.measure, b.id))
            leader: BusSim | None = None
            for bus in ordered:
                arrived = self._move(bus, leader)
                if not arrived:
                    leader = bus
        for beh in self.behaviors:
            beh.on_tick_end(self)
        self._refresh_positions()

    def _move(self, bus: BusSim, leader: BusSim | None) -> bool:
        route = self.route(bus)
        q = self._queue_cfg(bus.route_code)
        if bus.state == DWELLING:
            bus.dwell_left_s -= self.dt
            bus.speed_mps = 0.0
            if bus.dwell_left_s > EPS:
                return False
            bus.dwell_left_s = 0.0
            bus.state = RUNNING
            return False
        factor, seg = 1.0, None
        for beh in self.behaviors:
            f, s = beh.speed_factor(self, bus)
            if f < factor:
                factor, seg = f, s
        jitter = 1.0
        pct = bus.knobs.speed_jitter_pct
        if pct and not self.deterministic:
            jitter = min(1.5, max(0.5, 1.0 + self.rng.get("bus", bus.id, "speed").gauss(0.0, pct / 100.0)))
        v = bus.knobs.base_speed_mps * jitter * factor
        old = bus.measure
        new = old + v * self.dt / route.length_m
        bus.blocked_by = None
        if leader is not None and not q.allow_overtake:
            limit = leader.measure - q.min_spacing_measures
            if new > limit:
                new = max(old, limit)
                bus.blocked_by = leader.id
        bus.congested, bus.segment_id, bus.speed_factor = seg is not None, seg.id if seg else None, factor
        stops = route.stops_in_direction(bus.direction)
        while bus.next_stop_idx < len(stops):
            sm, code = stops[bus.next_stop_idx]
            if sm > new + EPS or sm >= 1.0 - 1e-6:
                break
            bus.next_stop_idx += 1
            dwell = 0.0
            for beh in self.behaviors:
                dwell = max(dwell, beh.dwell_seconds(self, bus, code))
            if dwell > 0:
                new = sm
                bus.state = DWELLING
                bus.dwell_left_s = dwell
                break
        bus.measure = min(1.0, new)
        bus.speed_mps = (bus.measure - old) * route.length_m / self.dt
        if bus.measure >= 1.0 - EPS:
            self._arrive(bus)
            return True
        return False

    def _arrive(self, bus: BusSim) -> None:
        route_code, direction = bus.route_code, bus.direction
        bus.laps += 1
        layover_ticks = int(round(self._queue_cfg(route_code).layover_seconds / self.dt))
        here = self.route(bus).start(opposite(direction))
        new_route = bus.pending_route
        if new_route is None:
            for beh in self.behaviors:
                new_route = beh.choose_route_change(self, bus)
                if new_route:
                    break
        if new_route and new_route in self.network.routes and new_route != route_code:
            bus.pending_route = None
            d, dist = self.network.nearest_terminus(new_route, here)
            self._enqueue(bus, new_route, d, self.tick + layover_ticks)
            self._event("route_changed", f"{bus.id} switched from {route_code} to {new_route} ({dist:.0f} m to its start)",
                        bus=bus.id, route=new_route)
            return
        bus.pending_route = None
        policy = self.config.end_policy_for(route_code)
        if policy == "reverse":
            self._enqueue(bus, route_code, opposite(direction), self.tick + layover_ticks)
            self._event("reversed", f"{bus.id} reached the end of {route_code} and will head {opposite(direction)}",
                        bus=bus.id, route=route_code)
        elif policy == "loop":
            self._enqueue(bus, route_code, direction, self.tick + layover_ticks)
            self._event("looped", f"{bus.id} looped back to the start of {route_code}", bus=bus.id, route=route_code)
        else:
            bus.state, bus.measure, bus.speed_mps = HELD, 1.0, 0.0
            self._event("arrived_terminus", f"{bus.id} is holding at the end of {route_code}", bus=bus.id, route=route_code)

    def _release_if_no_longer_held(self, bus: BusSim) -> None:
        """A bus held at a terminus goes back into service once its end policy is no longer 'hold'."""
        if bus.route_code not in self.network.routes:
            return
        policy = self.config.end_policy_for(bus.route_code)
        if policy == "hold":
            return
        direction = opposite(bus.direction) if policy == "reverse" else bus.direction
        self._enqueue(bus, bus.route_code, direction, self.tick)
        self._event("released", f"{bus.id} left the end of {bus.route_code}: the end policy is now '{policy}'",
                    bus=bus.id, route=bus.route_code)

    def _refresh_positions(self) -> None:
        for bus in self.buses.values():
            route = self.network.routes.get(bus.route_code)
            if route is None:
                continue
            bus.true_lonlat = route.line.point_at(to_pos(bus.measure, bus.direction))
            shown = None
            for beh in self.behaviors:
                shown = beh.published_lonlat(self, bus) or shown
            bus.shown_lonlat = shown or bus.true_lonlat

    # --------------------------------------------------------------- commands
    def go_offline(self, bus_id: str, ticks: int | None = None, reason: str = "breakdown") -> None:
        bus = self.buses[bus_id]
        if bus.state == OFFLINE:
            return
        self._remove_from_queues(bus_id)
        bus.state, bus.speed_mps, bus.offline_left_ticks, bus.dwell_left_s = OFFLINE, 0.0, ticks, 0.0
        bus.blocked_by, bus.congested = None, False
        until = "until brought back" if ticks is None else f"for {ticks * self.dt:.0f} s"
        self._event("bus_offline", f"{bus_id} went offline ({reason}) {until}", bus=bus_id, route=bus.route_code)

    def bring_online(self, bus_id: str, reason: str = "manual") -> None:
        """Offline bus re-enters service through the start gate of its current direction (delayed start)."""
        bus = self.buses[bus_id]
        if bus.state != OFFLINE:
            return
        bus.offline_left_ticks = None
        self._enqueue(bus, bus.route_code, bus.direction, self.tick)
        self._event("bus_online", f"{bus_id} is back ({reason}) and waits at the {bus.direction} start gate",
                    bus=bus_id, route=bus.route_code)

    def reassign_route(self, bus_id: str, route_code: str | None) -> None:
        """Switch a bus to another route. Applied now if it is waiting, else at its next terminus."""
        bus = self.buses[bus_id]
        if route_code is not None and route_code not in self.network.routes:
            raise KeyError(route_code)
        bus.pending_route = route_code
        if route_code and bus.state in (QUEUED, HELD):
            here = bus.true_lonlat
            d, dist = self.network.nearest_terminus(route_code, here)
            old = bus.route_code
            bus.pending_route = None
            self._enqueue(bus, route_code, d, self.tick)
            self._event("route_changed", f"{bus_id} moved from {old} to {route_code} ({dist:.0f} m to its start)",
                        bus=bus_id, route=route_code)
            self._refresh_positions()

    def behavior(self, name: str) -> Behavior | None:
        return next((b for b in self.behaviors if b.name == name), None)

    def force_congestion(self, segment_id: str, ticks: int | None = None) -> None:
        beh = self.behavior("congestion")
        if beh is None:
            raise RuntimeError("congestion behaviour is not enabled")
        beh.force(self, segment_id, ticks)  # type: ignore[attr-defined]

    def clear_congestion(self, segment_id: str) -> None:
        beh = self.behavior("congestion")
        if beh is not None:
            beh.clear(self, segment_id)  # type: ignore[attr-defined]

    def spike_occupancy(self, bus_id: str, ticks: int | None = None) -> None:
        beh = self.behavior("occupancy")
        if beh is None:
            raise RuntimeError("occupancy behaviour is not enabled")
        beh.spike(self, bus_id, ticks)  # type: ignore[attr-defined]

    # ------------------------------------------------------------------ views
    def _event(self, kind: str, message: str, bus: str | None = None, route: str | None = None,
               segment: str | None = None) -> None:
        ev = {"type": "event", "tick": self.tick, "simTime": _iso(self.sim_time) if hasattr(self, "_clock") else None,
              "kind": kind, "busId": bus, "routeCode": route, "segmentId": segment, "message": message}
        self.events.append(ev)
        self._pending_events.append(ev)

    def drain_events(self) -> list[dict[str, Any]]:
        out, self._pending_events = self._pending_events, []
        return out

    def operational_status(self, bus: BusSim) -> str:
        if bus.state == OFFLINE:
            return "OFFLINE"
        return "IN_SERVICE" if bus.on_track else "AT_TERMINUS"

    def display_state(self, bus: BusSim) -> str:
        if bus.state == QUEUED and bus.ready_tick > self.tick:
            return LAYOVER
        return bus.state

    def bus_view(self, bus: BusSim) -> dict[str, Any]:
        route = self.network.routes[bus.route_code]
        gate = self.gates.get((bus.route_code, bus.direction))
        qpos = gate.queue.index(bus.id) + 1 if gate and bus.id in gate.queue else None
        release_in = None
        if qpos == 1 and gate is not None:
            q = self._queue_cfg(bus.route_code)
            wait = max(0.0, (bus.ready_tick - self.tick) * self.dt)
            if q.enabled and gate.last_release_tick is not None:
                wait = max(wait, q.min_headway_seconds - (self.tick - gate.last_release_tick) * self.dt)
            release_in = round(wait, 1)
        stops = route.stops_in_direction(bus.direction)
        next_stop = stops[bus.next_stop_idx][1] if bus.on_track and bus.next_stop_idx < len(stops) else None
        return {
            "busId": bus.id,
            "routeCode": bus.route_code,
            "direction": bus.direction,
            "measure": round(bus.measure, 6),
            "distanceM": round(bus.measure * route.length_m, 1),
            "lat": round(bus.shown_lonlat[1], 7),
            "lon": round(bus.shown_lonlat[0], 7),
            "trueLat": round(bus.true_lonlat[1], 7),
            "trueLon": round(bus.true_lonlat[0], 7),
            "bearing": round(route.line.bearing_at(to_pos(bus.measure, bus.direction)) + (180 if bus.direction == INBOUND else 0), 1) % 360,
            "speedMps": round(bus.speed_mps, 2),
            "baseSpeedMps": bus.knobs.base_speed_mps,
            "state": self.display_state(bus),
            "operationalStatus": self.operational_status(bus),
            "congested": bus.congested,
            "segmentId": bus.segment_id,
            "speedFactor": round(bus.speed_factor, 3),
            "blockedBy": bus.blocked_by,
            "occupancy": "UNKNOWN" if bus.state == OFFLINE else bus.occupancy,
            "queuePosition": qpos,
            "gateReleaseInSeconds": release_in,
            "dwellRemainingSeconds": round(max(0.0, bus.dwell_left_s), 1),
            "offlineRemainingSeconds": None if bus.offline_left_ticks is None else bus.offline_left_ticks * self.dt,
            "nextStop": next_stop,
            "laps": bus.laps,
            "pendingRouteCode": bus.pending_route,
        }

    def bus_views(self) -> list[dict[str, Any]]:
        return [self.bus_view(b) for b in sorted(self.buses.values(), key=lambda b: b.id)]

    def segment_views(self) -> list[dict[str, Any]]:
        out = []
        for beh in self.behaviors:
            fn = getattr(beh, "segment_views", None)
            if fn:
                out.extend(fn(self))
        return out

    def tick_message(self) -> dict[str, Any]:
        return {"type": "tick", "tick": self.tick, "simTime": _iso(self.sim_time),
                "buses": self.bus_views(), "segments": self.segment_views()}

    def fingerprint(self) -> list[tuple[str, str, str, float, str]]:
        """Compact state used by replay tests."""
        return [(b.id, b.route_code, b.direction, round(b.measure, 6), b.state) for b in
                sorted(self.buses.values(), key=lambda b: b.id)]


def _default_behaviors() -> list[Behavior]:
    from .behaviors import default_behaviors

    return default_behaviors()
