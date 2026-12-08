"""Registry of the realism behaviours plugged into the engine."""

from __future__ import annotations

from .availability import Breakdowns, RouteChanges
from .congestion import Congestion
from .core import Behavior


def default_behaviors() -> list[Behavior]:
    return [Congestion(), Breakdowns(), RouteChanges()]
