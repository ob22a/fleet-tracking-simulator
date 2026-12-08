import hashlib
import json
import statistics

import pytest

from velocity_sim.config import SimConfig
from velocity_sim.engine import DWELLING, RUNNING, Engine
from velocity_sim.engine.realism import Dwell, GpsNoise, Occupancy
from velocity_sim.geo import haversine_m

from helpers import FIXTURES, T0, fixture_network, make_engine, straight_route


def _bus(code, route="R1", order=1, **kw):
    return {"code": code, "routeCode": route, "queueOrder": order, **kw}


def test_bus_dwells_at_each_stop_for_the_mean_in_deterministic_mode():
    route = straight_route(length_m=1000, stops=[("S1", 0.3), ("S2", 0.6)])
    eng = make_engine([route], [_bus("A")], {"defaults": {"baseSpeedMps": 10, "dwellSecondsMean": 15}},
                      behaviors=[Dwell()])
    dwell_ticks = []
    for _ in range(40):
        eng.step()
        a = eng.buses["A"]
        if a.state == DWELLING:
            dwell_ticks.append(round(a.measure, 6))
    # 15 s at 5 s ticks: arrival tick + 3 dwelling ticks at each stop
    assert dwell_ticks.count(0.3) == 3 and dwell_ticks.count(0.6) == 3


def test_dwell_never_at_start_or_end_terminus():
    route = straight_route(length_m=500, stops=[("T0", 0.0), ("T1", 1.0)])
    eng = make_engine([route], [_bus("A")], {"defaults": {"baseSpeedMps": 10, "dwellSecondsMean": 30}},
                      behaviors=[Dwell()])
    for _ in range(12):
        eng.step()
        assert eng.buses["A"].state != DWELLING


def test_random_dwell_has_configured_mean():
    d = Dwell()
    eng = make_engine([straight_route()], [_bus("A")],
                      {"simulation": {"deterministic": False}, "defaults": {"dwellSecondsMean": 20, "dwellSecondsStd": 5}})
    samples = [d.dwell_seconds(eng, eng.buses["A"], "S") for _ in range(5000)]
    assert statistics.mean(samples) == pytest.approx(20, abs=0.5)
    assert min(samples) >= 0


def test_occupancy_spikes_then_returns():
    eng = make_engine([straight_route()], [_bus("A")],
                      {"defaults": {"occupancySpikeTicks": {"min": 3, "max": 3}}}, behaviors=[Occupancy()])
    a = eng.buses["A"]
    assert a.occupancy == "LOW"
    eng.spike_occupancy("A", ticks=3)
    assert a.occupancy == "HIGH"
    eng.step(2)
    assert a.occupancy == "HIGH"
    eng.step(1)
    assert a.occupancy == "LOW"


def test_random_occupancy_changes_and_stays_in_enum():
    eng = make_engine([straight_route(length_m=50_000)], [_bus("A")],
                      {"simulation": {"deterministic": False},
                       "defaults": {"occupancySpikeProbabilityPerTick": 0.05, "occupancyDriftProbabilityPerTick": 0.1}},
                      behaviors=[Occupancy()])
    seen = set()
    for _ in range(500):
        eng.step()
        seen.add(eng.buses["A"].occupancy)
    assert seen == {"LOW", "MEDIUM", "HIGH"}
    assert any(e["kind"] == "occupancy_spike" for e in eng.events)


def test_gps_noise_moves_point_but_not_measure():
    cfg = {"simulation": {"deterministic": False}, "defaults": {"baseSpeedMps": 5, "gpsNoiseMetersStd": 10}}
    eng = make_engine([straight_route(length_m=50_000)], [_bus("A")], cfg, behaviors=[GpsNoise()])
    ref = make_engine([straight_route(length_m=50_000)], [_bus("A")], {"defaults": {"baseSpeedMps": 5}})
    errors = []
    for _ in range(400):
        eng.step()
        ref.step()
        a = eng.buses["A"]
        assert a.measure == pytest.approx(ref.buses["A"].measure)
        errors.append(haversine_m(a.true_lonlat, a.shown_lonlat))
    # distance of a 2-D gaussian with sigma 10 m has mean sigma*sqrt(pi/2) ~ 12.5 m
    assert statistics.mean(errors) == pytest.approx(12.5, rel=0.15)
    v = eng.bus_view(eng.buses["A"])
    assert (v["lat"], v["lon"]) != (v["trueLat"], v["trueLon"])


def _golden_config():
    return SimConfig.model_validate({
        "simulation": {"seed": 2026, "tickSeconds": 2},
        "defaults": {"gpsNoiseMetersStd": 6, "offlineProbabilityPerHour": 2, "occupancySpikeProbabilityPerTick": 0.01,
                     "routeChangeProbability": 0.3, "segment": {"congestionLikelihood": 0.3}},
    })


def _digest(eng: Engine) -> str:
    views = [{k: v for k, v in b.items()} for b in eng.bus_views()]
    return hashlib.sha256(json.dumps(views, sort_keys=True).encode()).hexdigest()[:16]


def test_golden_replay_is_stable():
    """Same seed + network + config => byte-identical bus views. Regenerate with UPDATE_GOLDEN=1."""
    import os

    eng = Engine(fixture_network(), _golden_config(), start_time=T0)
    marks = {}
    for t in (50, 300, 1500):
        eng.step(t - eng.tick)
        marks[str(t)] = _digest(eng)
    path = FIXTURES / "golden-replay.json"
    if os.environ.get("UPDATE_GOLDEN") or not path.exists():
        path.write_text(json.dumps(marks, indent=1) + "\n")
    assert json.loads(path.read_text()) == marks


def test_all_states_show_up_in_a_busy_run():
    eng = Engine(fixture_network(), _golden_config(), start_time=T0)
    states, kinds = set(), set()
    for _ in range(3000):
        eng.step()
        states |= {eng.display_state(b) for b in eng.buses.values()}
        kinds |= {e["kind"] for e in eng.drain_events()}
    assert {"QUEUED", RUNNING, DWELLING, "LAYOVER", "OFFLINE"} <= states
    assert {"gate_release", "reversed", "congestion_started", "bus_offline", "bus_online"} <= kinds
