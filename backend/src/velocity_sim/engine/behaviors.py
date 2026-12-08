"""Registry of the realism behaviours plugged into the engine."""

from __future__ import annotations

from .core import Behavior


def default_behaviors() -> list[Behavior]:
    return []
