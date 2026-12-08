"""Seeded random streams.

Each (seed, kind, id, purpose) gets its own independent ``random.Random``.
Adding a bus or a segment therefore never changes the draws of another one,
which keeps replays stable while the network grows.
"""

from __future__ import annotations

import hashlib
import random


class RngBank:
    def __init__(self, seed: int) -> None:
        self.seed = int(seed)
        self._streams: dict[tuple[str, ...], random.Random] = {}

    def get(self, *key: str) -> random.Random:
        k = tuple(str(x) for x in key)
        rng = self._streams.get(k)
        if rng is None:
            digest = hashlib.sha256(("|".join((str(self.seed), *k))).encode()).digest()
            rng = random.Random(int.from_bytes(digest[:8], "big"))
            self._streams[k] = rng
        return rng
