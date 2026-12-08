import pytest

from velocity_sim.engine import OFFLINE, OUTBOUND, QUEUED, RUNNING
from velocity_sim.engine.availability import Breakdowns, RouteChanges
from velocity_sim.engine.congestion import Congestion

from helpers import make_engine, straight_route


def _bus(code, route="R1", order=1, **kw):
    return {"code": code, "routeCode": route, "queueOrder": order, **kw}


def _seg_route(likelihood, factor=0.5, lo=3, hi=9, length=2000):
    r = straight_route(length_m=length)
    r["segments"] = [{"id": "s1", "fromPos": 0.0, "toPos": 1.0, "congestionLikelihood": likelihood,
                      "speedFactorWhenCongested": factor, "holdTicksMin": lo, "holdTicksMax": hi}]
    return r


@pytest.mark.parametrize("p", [0.1, 0.35, 0.7])
def test_congested_share_matches_likelihood(p):
    eng = make_engine([_seg_route(p)], [], {"simulation": {"deterministic": False}}, behaviors=[Congestion()])
    cong = eng.behavior("congestion")
    hits = 0
    n = 40_000
    for _ in range(n):
        eng.step()
        hits += cong.remaining["s1"] > 0
    assert hits / n == pytest.approx(p, abs=0.03)


def test_congestion_slows_buses_by_factor():
    eng = make_engine([_seg_route(0.0, factor=0.4)], [_bus("A")],
                      {"defaults": {"baseSpeedMps": 10}, "queueing": {"enabled": False}}, behaviors=[Congestion()])
    eng.step()
    free_speed = eng.buses["A"].speed_mps
    eng.force_congestion("s1", 5)
    eng.step()
    b = eng.buses["A"]
    assert free_speed == pytest.approx(10)
    assert b.speed_mps == pytest.approx(4) and b.congested and b.segment_id == "s1"
    assert any(s["congested"] for s in eng.segment_views())
    eng.step(5)
    assert not eng.buses["A"].congested


def test_deterministic_mode_never_congests():
    eng = make_engine([_seg_route(0.9)], [_bus("A")], behaviors=[Congestion()])
    eng.step(500)
    assert not any(e["kind"] == "congestion_started" for e in eng.events)


def test_breakdown_rate_matches_config():
    rate = 6.0  # per bus-hour
    buses = [_bus(f"B{i}", order=i) for i in range(20)]
    eng = make_engine([straight_route(length_m=50_000)], buses,
                      {"simulation": {"deterministic": False, "tickSeconds": 10},
                       "defaults": {"offlineProbabilityPerHour": rate, "offlineDurationTicks": {"min": 1, "max": 1}},
                       "queueing": {"enabled": False}}, behaviors=[Breakdowns()])
    eng.step(1)
    count = 0
    for _ in range(3600):
        eng.step()
        count += sum(e["kind"] == "bus_offline" for e in eng.drain_events())
    hours = 20 * 3600 * 10 / 3600  # 20 buses x 10 simulated hours
    assert count / hours == pytest.approx(rate, rel=0.15)


def test_offline_bus_is_reported_and_auto_recovers_through_gate():
    eng = make_engine([straight_route(length_m=5000)], [_bus("A")],
                      {"defaults": {"baseSpeedMps": 10}}, behaviors=[Breakdowns()])
    eng.step(10)
    eng.go_offline("A", ticks=3)
    a = eng.buses["A"]
    v = eng.bus_view(a)
    assert v["operationalStatus"] == "OFFLINE" and v["state"] == OFFLINE and v["occupancy"] == "UNKNOWN"
    m = a.measure
    eng.step(2)
    assert a.state == OFFLINE and a.measure == m
    eng.step(1)
    assert a.state in (QUEUED, RUNNING) and a.direction == OUTBOUND
    assert any(e["kind"] == "bus_online" for e in eng.events)


def test_manual_recovery_waits_for_button():
    eng = make_engine([straight_route()], [_bus("A")],
                      {"simulation": {"deterministic": False},
                       "defaults": {"offlineProbabilityPerHour": 60, "offlineRecovery": "manual"}},
                      behaviors=[Breakdowns()])
    for _ in range(500):
        eng.step()
        if eng.buses["A"].state == OFFLINE:
            break
    assert eng.buses["A"].state == OFFLINE
    eng.step(50)
    assert eng.buses["A"].state == OFFLINE
    eng.bring_online("A")
    assert eng.buses["A"].state == QUEUED and eng.buses["A"].measure == 0.0


def test_offline_leader_does_not_block_follower():
    eng = make_engine([straight_route(length_m=3000)], [_bus("A", order=1), _bus("B", order=2)],
                      {"defaults": {"baseSpeedMps": 10},
                       "queueing": {"minHeadwaySeconds": 0, "startClearMeasure": 0.01, "minSpacingMeasures": 0.02}},
                      behaviors=[Breakdowns()])
    eng.step(10)
    eng.go_offline("A")
    m_a = eng.buses["A"].measure
    eng.step(30)
    assert eng.buses["B"].measure > m_a
    assert eng.buses["B"].blocked_by is None


def test_offline_bus_in_queue_leaves_the_queue():
    eng = make_engine([straight_route()], [_bus("A", order=1), _bus("B", order=2)],
                      {"queueing": {"minHeadwaySeconds": 600}}, behaviors=[Breakdowns()])
    eng.step()
    eng.go_offline("B")
    assert "B" not in eng.gates[("R1", OUTBOUND)].queue


def test_route_change_picks_route_starting_nearby():
    from velocity_sim.geo import offset_m
    r1 = straight_route("R1", length_m=300)
    end = r1["coordinates"][-1]
    r2 = {"code": "R2", "coordinates": [list(offset_m(tuple(end), 50, 50)), list(offset_m(tuple(end), 50, 900))]}
    r3 = {"code": "R3", "coordinates": [[38.80, 9.05], [38.81, 9.05]]}  # far away, never chosen
    eng = make_engine([r1, r2, r3], [_bus("A")],
                      {"simulation": {"deterministic": False}, "defaults": {"baseSpeedMps": 15, "routeChangeProbability": 1.0}},
                      behaviors=[RouteChanges()])
    eng.step(10)
    a = eng.buses["A"]
    assert a.route_code == "R2"
    assert any(e["kind"] == "route_changed" for e in eng.events)


def test_new_bus_does_not_change_other_buses_draws():
    cfg = {"simulation": {"deterministic": False},
           "defaults": {"offlineProbabilityPerHour": 30, "speedJitterPct": 10}}
    routes = [straight_route(length_m=4000)]
    a = make_engine(routes, [_bus("A")], cfg, behaviors=[Breakdowns()])
    b = make_engine(routes, [_bus("A"), _bus("Z", route="R1", order=9)], cfg, behaviors=[Breakdowns()])
    offs_a, offs_b = [], []
    for _ in range(300):
        a.step()
        b.step()
        offs_a += [e["tick"] for e in a.drain_events() if e["kind"] == "bus_offline" and e["busId"] == "A"]
        offs_b += [e["tick"] for e in b.drain_events() if e["kind"] == "bus_offline" and e["busId"] == "A"]
    assert offs_a == offs_b and offs_a
