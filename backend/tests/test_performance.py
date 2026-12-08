"""Rough performance guard: a few hundred buses must tick far faster than real time."""

from __future__ import annotations

import json
import time

from velocity_sim.config import SimConfig
from velocity_sim.engine import Engine, NetworkRT

from helpers import FIXTURES, T0


def _big_network(per_route: int) -> NetworkRT:
    data = json.loads((FIXTURES / "addis-demo.json").read_text())
    codes = [r["code"] for r in data["routes"]]
    data["buses"] = [{"code": f"{r}-{i:03d}", "routeCode": r, "queueOrder": i} for r in codes for i in range(per_route)]
    return NetworkRT.from_dict(data)


def test_300_buses_tick_quickly() -> None:
    net = _big_network(100)
    cfg = SimConfig.model_validate({"simulation": {"seed": 3, "tickSeconds": 2},
                                    "queueing": {"minHeadwaySeconds": 10, "startClearMeasure": 0.005},
                                    "defaults": {"gpsNoiseMetersStd": 5, "offlineProbabilityPerHour": 0.5,
                                                 "occupancySpikeProbabilityPerTick": 0.01}})
    eng = Engine(net, cfg, start_time=T0)
    assert len(eng.buses) == 300
    eng.step(50)  # warm up, release part of the queue
    t = time.perf_counter()
    eng.step(200)
    per_tick_ms = (time.perf_counter() - t) / 200 * 1000
    views = eng.bus_views()
    assert len(views) == 300
    assert sum(v["state"] != "QUEUED" for v in views) > 100
    # a 2 s tick at 20x leaves 100 ms; stay well under that
    assert per_tick_ms < 50, f"{per_tick_ms:.1f} ms per tick"
    print(f"\n300 buses: {per_tick_ms:.2f} ms per tick")
