"""Builders shared by engine tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from velocity_sim.config import SimConfig, deep_merge
from velocity_sim.engine import Engine, NetworkRT
from velocity_sim.geo import offset_m

FIXTURES = Path(__file__).parent / "fixtures"
T0 = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)

DETERMINISTIC = {
    "simulation": {"seed": 1, "tickSeconds": 5, "deterministic": True},
    "defaults": {"speedJitterPct": 0, "dwellSecondsMean": 0, "dwellSecondsStd": 0,
                 "occupancyDriftProbabilityPerTick": 0},
    "queueing": {"layoverSeconds": 0},
}


def straight_route(code: str = "R1", length_m: float = 3500.0, start=(38.745, 9.015), stops=()) -> dict[str, Any]:
    end = offset_m(start, length_m, 0.0)
    mid = offset_m(start, length_m / 2, 0.0)
    return {"code": code, "coordinates": [list(start), list(mid), list(end)], "stops": [
        {"stopCode": s, "pos": p} for s, p in stops]}


def make_engine(routes, buses, cfg: dict | None = None, behaviors=None, stops=None) -> Engine:
    net = NetworkRT.from_dict({"routes": routes, "buses": buses, "stops": stops or []})
    config = SimConfig.model_validate(deep_merge(DETERMINISTIC, cfg or {}))
    return Engine(net, config, behaviors=behaviors, start_time=T0)


def fixture_network(name: str = "addis-demo") -> NetworkRT:
    return NetworkRT.from_dict(json.loads((FIXTURES / f"{name}.json").read_text()))
