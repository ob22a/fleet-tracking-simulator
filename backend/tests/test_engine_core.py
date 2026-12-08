import pytest

from velocity_sim.engine import HELD, INBOUND, OUTBOUND, QUEUED, RUNNING

from helpers import make_engine, straight_route


def _bus(code, route="R1", order=1, **kw):
    return {"code": code, "routeCode": route, "queueOrder": order, **kw}


def test_worked_example_from_teaching_guide():
    """m=0.22, v=6.1 m/s, dt=5 s, L=3500 m  ->  m' ~= 0.2287."""
    eng = make_engine([straight_route(length_m=3500)], [_bus("SYN-12")],
                      {"defaults": {"baseSpeedMps": 6.1}, "queueing": {"enabled": False}})
    eng.step()
    bus = eng.buses["SYN-12"]
    assert bus.state == RUNNING
    bus.measure = 0.22
    eng.step()
    L = eng.network.routes["R1"].length_m
    assert pytest.approx(3500, rel=1e-3) == L
    assert bus.measure == pytest.approx(0.22 + 6.1 * 5 / L, abs=1e-9)
    assert bus.measure == pytest.approx(0.2287, abs=1e-4)
    assert bus.speed_mps == pytest.approx(6.1)


def test_follower_waits_at_gate_until_leader_clears_and_headway():
    """SYN-13 stays at measure 0 until SYN-12 is past startClearMeasure AND minHeadwaySeconds passed."""
    eng = make_engine([straight_route(length_m=2000)], [_bus("SYN-12", order=1), _bus("SYN-13", order=2)],
                      {"defaults": {"baseSpeedMps": 5},
                       "queueing": {"minHeadwaySeconds": 30, "startClearMeasure": 0.05}})
    lead, follow = eng.buses["SYN-12"], eng.buses["SYN-13"]
    eng.step()  # tick 1: leader released
    assert lead.state == RUNNING and follow.state == QUEUED
    release_tick = None
    for _ in range(60):
        eng.step()
        if follow.state == RUNNING and release_tick is None:
            release_tick = eng.tick
            # leader had cleared the gate measure before the follower went
            assert lead.measure >= 0.05
        if release_tick is None:
            assert follow.measure == 0.0
    # leader needs 0.05*2000/5 = 20 s to clear but headway is 30 s -> released at tick 1 + 6
    assert release_tick == 7


def test_clearance_dominates_when_headway_is_short():
    eng = make_engine([straight_route(length_m=2000)], [_bus("A", order=1), _bus("B", order=2)],
                      {"defaults": {"baseSpeedMps": 2},
                       "queueing": {"minHeadwaySeconds": 5, "startClearMeasure": 0.05}})
    eng.step()
    ticks = 0
    while eng.buses["B"].state == QUEUED:
        eng.step()
        ticks += 1
    # 100 m at 2 m/s = 50 s = 10 ticks of 5 s
    assert ticks == 10


def test_release_order_follows_queue_order():
    buses = [_bus("Z", order=1), _bus("A", order=3), _bus("M", order=2)]
    eng = make_engine([straight_route()], buses, {"queueing": {"minHeadwaySeconds": 10, "startClearMeasure": 0.0}})
    order = []
    for _ in range(20):
        eng.step()
        for e in eng.drain_events():
            if e["kind"] == "gate_release":
                order.append(e["busId"])
    assert order[:3] == ["Z", "M", "A"]


def test_reverse_at_end_of_route():
    eng = make_engine([straight_route(length_m=500)], [_bus("B1")],
                      {"defaults": {"baseSpeedMps": 10}, "queueing": {"layoverSeconds": 10}})
    route = eng.network.routes["R1"]
    seen_inbound = False
    for _ in range(40):
        eng.step()
        b = eng.buses["B1"]
        if b.direction == INBOUND and b.state == RUNNING:
            seen_inbound = True
            break
    assert seen_inbound
    kinds = [e["kind"] for e in eng.events]
    assert "reversed" in kinds
    # inbound measure 0 is the far end of the drawn line; bus is moving back towards the start
    b = eng.buses["B1"]
    end = route.line.coords[-1]
    assert abs(b.true_lonlat[0] - end[0]) < abs(b.true_lonlat[0] - route.line.coords[0][0])
    for _ in range(20):
        eng.step()
    assert b.laps >= 2  # keeps shuttling back and forth


def test_layover_delays_departure_after_reversing():
    eng = make_engine([straight_route(length_m=300)], [_bus("B1")],
                      {"defaults": {"baseSpeedMps": 20}, "queueing": {"layoverSeconds": 20}})
    eng.step(3)  # released at tick 1, 100 m per tick -> arrives at tick 3
    b = eng.buses["B1"]
    assert b.direction == INBOUND and b.state == QUEUED and b.ready_tick == 7
    assert eng.bus_view(b)["state"] == "LAYOVER"
    eng.step(3)
    assert b.state == QUEUED
    eng.step(1)
    assert b.state == RUNNING and b.direction == INBOUND


def test_loop_and_hold_policies():
    eng = make_engine([straight_route(length_m=100)], [_bus("B1")],
                      {"defaults": {"baseSpeedMps": 20}, "routes": [{"routeCode": "R1", "endPolicy": "loop"}]})
    eng.step(3)
    assert eng.buses["B1"].direction == OUTBOUND and any(e["kind"] == "looped" for e in eng.events)
    eng = make_engine([straight_route(length_m=100)], [_bus("B1")],
                      {"defaults": {"baseSpeedMps": 20}, "defaultEndPolicy": "hold"})
    eng.step(5)
    assert eng.buses["B1"].state == HELD and eng.buses["B1"].measure == 1.0
    assert eng.operational_status(eng.buses["B1"]) == "AT_TERMINUS"
    # switching the policy back puts the held bus into service again (it used to stay held for ever)
    eng.apply_config(eng.config.model_copy(update={"default_end_policy": "reverse"}))
    eng.step(1)
    kinds = [e["kind"] for e in eng.events]
    assert eng.buses["B1"].state != HELD and kinds[kinds.index("released") + 1:][:2] == ["gate_release", "reversed"]


def test_no_overtaking_and_spacing():
    buses = [_bus("SLOW", order=1, overrides={"baseSpeedMps": 2}), _bus("FAST", order=2, overrides={"baseSpeedMps": 15})]
    eng = make_engine([straight_route(length_m=3000)], buses,
                      {"queueing": {"minHeadwaySeconds": 0, "startClearMeasure": 0.0, "minSpacingMeasures": 0.02}})
    blocked = False
    for _ in range(100):
        eng.step()
        s, f = eng.buses["SLOW"], eng.buses["FAST"]
        if s.direction == f.direction == OUTBOUND and s.state == RUNNING and f.state == RUNNING:
            assert f.measure <= max(0.0, s.measure - 0.02) + 1e-9
            blocked = blocked or f.blocked_by == "SLOW"
    assert blocked


def test_overtaking_allowed_when_configured():
    buses = [_bus("SLOW", order=1, overrides={"baseSpeedMps": 2}), _bus("FAST", order=2, overrides={"baseSpeedMps": 15})]
    eng = make_engine([straight_route(length_m=3000)], buses,
                      {"queueing": {"minHeadwaySeconds": 0, "startClearMeasure": 0.0, "allowOvertake": True}})
    eng.step(30)
    assert eng.buses["FAST"].measure > eng.buses["SLOW"].measure or eng.buses["FAST"].direction == INBOUND


def test_same_seed_same_run_and_reset():
    from velocity_sim.config import SimConfig
    from velocity_sim.engine import Engine

    from helpers import fixture_network
    cfg = SimConfig.model_validate({"simulation": {"seed": 3}})
    a = Engine(fixture_network(), cfg)
    b = Engine(fixture_network(), cfg)
    a.step(200)
    b.step(200)
    assert a.fingerprint() == b.fingerprint()
    snap = a.fingerprint()
    a.reset()
    a.step(200)
    assert a.fingerprint() == snap


def test_reassign_route_applies_at_terminus():
    eng = make_engine([straight_route("R1", length_m=200), straight_route("R2", length_m=300, start=(38.75, 9.02))],
                      [_bus("B1")], {"defaults": {"baseSpeedMps": 10}})
    eng.step()
    eng.reassign_route("B1", "R2")
    assert eng.buses["B1"].route_code == "R1" and eng.buses["B1"].pending_route == "R2"
    eng.step(10)
    assert eng.buses["B1"].route_code == "R2"
    assert any(e["kind"] == "route_changed" for e in eng.events)


def test_queued_bus_reassigned_immediately():
    eng = make_engine([straight_route("R1"), straight_route("R2", start=(38.75, 9.02))],
                      [_bus("A", order=1), _bus("B", order=2)], {"queueing": {"minHeadwaySeconds": 600}})
    eng.step()
    eng.reassign_route("B", "R2")
    assert eng.buses["B"].route_code == "R2"
    assert eng.gates[("R2", OUTBOUND)].queue == ["B"]


def test_view_has_contract_fields():
    eng = make_engine([straight_route()], [_bus("A"), _bus("B", order=2)])
    eng.step()
    v = eng.bus_view(eng.buses["B"])
    assert v["queuePosition"] == 1 and v["gateReleaseInSeconds"] is not None
    assert v["operationalStatus"] == "AT_TERMINUS"


def test_network_reload_keeps_buses_moving_and_picks_up_new_stops():
    """Someone adds stops while a bus drives: it keeps going, stops at the one ahead and ignores the one behind."""
    from velocity_sim.engine import NetworkRT

    route = straight_route(length_m=3000)
    eng = make_engine([route], [_bus("A")], {"queueing": {"enabled": False}, "defaults": {"baseSpeedMps": 10}})
    eng.step(20)
    bus = eng.buses["A"]
    m_before = bus.measure
    assert bus.state == RUNNING and 0 < m_before < 0.5
    stop_pos = m_before + 0.1
    reloaded = NetworkRT.from_dict({
        "routes": [{**route, "stops": [{"stopCode": "BEHIND", "pos": m_before - 0.05}, {"stopCode": "NEW", "pos": stop_pos}]}],
        "buses": [_bus("A")],
        "stops": [],
    })
    eng.config = eng.config.model_copy(update={"defaults": eng.config.defaults.model_copy(
        update={"dwell_seconds_mean": 30.0})})
    eng.apply_config(eng.config)
    eng.load_network(reloaded)
    assert eng.buses["A"].state == RUNNING and eng.buses["A"].measure == pytest.approx(m_before)
    assert eng.buses["A"].next_stop_idx == 1  # the stop behind the bus is not visited
    seen, last = set(), m_before
    for _ in range(40):  # 40 ticks x 50 m is well short of the route end
        eng.step()
        assert eng.buses["A"].measure >= last - 1e-12  # never jumps backwards to a new stop
        last = eng.buses["A"].measure
        seen.add(eng.buses["A"].state)
    assert "DWELLING" in seen


def test_redrawing_a_path_keeps_moving_buses_in_place():
    """Editing a route's geometry while buses run on it keeps them near where they were (they used to restart)."""
    from velocity_sim.engine import NetworkRT
    from velocity_sim.geo import haversine_m

    route = straight_route(length_m=3000)
    eng = make_engine([route], [_bus("A")], {"queueing": {"enabled": False}, "defaults": {"baseSpeedMps": 10}})
    eng.step(25)
    bus = eng.buses["A"]
    assert bus.state == RUNNING and 0.2 < bus.measure < 0.8
    where = bus.true_lonlat
    bent = [route["coordinates"][0], [route["coordinates"][1][0], route["coordinates"][1][1] + 0.0004],
            route["coordinates"][2]]
    eng.load_network(NetworkRT.from_dict({"routes": [{**route, "coordinates": bent}], "buses": [_bus("A")], "stops": []}))
    assert eng.buses["A"].state == RUNNING
    assert haversine_m(where, eng.buses["A"].true_lonlat) < 60
    far = [[c[0], c[1] + 0.01] for c in route["coordinates"]]  # ~1.1 km away: start again
    eng.load_network(NetworkRT.from_dict({"routes": [{**route, "coordinates": far}], "buses": [_bus("A")], "stops": []}))
    assert eng.buses["A"].state == QUEUED
