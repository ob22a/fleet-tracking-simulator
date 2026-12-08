"""Registry of the realism behaviours plugged into the engine.

Order matters only for hooks that combine results: the slowest speed factor
wins, the longest dwell wins, and the last published position override wins.
"""

from __future__ import annotations

from .availability import Breakdowns, RouteChanges
from .congestion import Congestion
from .core import Behavior
from .realism import Dwell, GpsNoise, Occupancy


def default_behaviors() -> list[Behavior]:
    return [Congestion(), Breakdowns(), RouteChanges(), Dwell(), Occupancy(), GpsNoise()]
