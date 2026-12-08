"""Runs the engine in real time and fans out ticks to the UI and the Spring feed."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import WebSocket

from .config import ConfigManager, SimConfig
from .engine import Engine
from .publisher import IngestPublisher
from .store import NetworkStore

log = logging.getLogger("velocity_sim")
CLOCK_DRIFT_S = 5  # re-anchor the clock when it runs this far ahead of real time


class Hub:
    """Set of connected live-view WebSockets."""

    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def broadcast(self, msg: dict[str, Any]) -> None:
        if not self.clients:
            return
        text = json.dumps(msg, separators=(",", ":"))
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_text(text)
            except Exception:  # noqa: BLE001 - a closed socket must not stop the loop
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


class SimRunner:
    def __init__(self, config: ConfigManager, store: NetworkStore,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.cfgm = config
        self.store = store
        self.transport = transport
        self.engine = Engine(store.to_runtime(), config.config)
        self.status = "running" if config.config.simulation.auto_start else "paused"
        self.hub = Hub()
        self.publisher = IngestPublisher(lambda: self.cfgm.config, transport, self._publisher_event)
        self.revision = self.engine.network.revision
        self.tasks: list[asyncio.Task[Any]] = []
        self.ticks_per_second = 0.0
        self._lock = asyncio.Lock()

    @property
    def config(self) -> SimConfig:
        return self.cfgm.config

    # ---------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        self.tasks = [asyncio.create_task(self._loop(), name="sim-loop"),
                      asyncio.create_task(self._housekeeping(), name="sim-housekeeping"),
                      asyncio.create_task(self.publisher.run(), name="ingest-publisher")]

    async def stop(self) -> None:
        self.publisher.stop()
        for t in self.tasks:
            t.cancel()
        for t in self.tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t

    async def _loop(self) -> None:
        next_at = time.monotonic()
        while True:
            interval = self.config.simulation.tick_seconds / self.config.simulation.time_scale
            if self.status == "running":
                async with self._lock:
                    e = self.engine
                    if (self.config.simulation.time_scale <= 1 and e.follows_wall_clock
                            and e.sim_time - datetime.now(UTC) > timedelta(seconds=CLOCK_DRIFT_S)):
                        e.anchor_clock()  # a big manual step burst ran the clock ahead of real time
                    await self._tick()
                next_at += interval
                delay = next_at - time.monotonic()
                if delay < -interval * 5:  # fell far behind (e.g. laptop slept): resync instead of bursting
                    next_at = time.monotonic()
                    delay = 0
                await asyncio.sleep(max(0.0, delay))
            else:
                next_at = time.monotonic() + interval
                await asyncio.sleep(0.1)

    async def _tick(self, n: int = 1) -> None:
        t0 = time.perf_counter()
        for i in range(n):
            self.engine.step()
            if i == n - 1:  # a step burst reports its final state only
                self.publisher.offer(self.engine)
        await self.hub.broadcast(self.engine.tick_message())
        for ev in self.engine.drain_events():
            await self.hub.broadcast(ev)
        self.ticks_per_second = 1.0 / max(1e-6, time.perf_counter() - t0)

    async def _housekeeping(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                rev = await asyncio.to_thread(self.store.revision)
                if rev != self.revision:
                    change = await asyncio.to_thread(self.store.last_change)
                    await self.reload_network(by=(change or {}).get("author"))
                await self.hub.broadcast(self.status_message())
            except Exception:  # noqa: BLE001 - keep the loop alive (e.g. shared DB briefly unreachable)
                log.exception("housekeeping failed")

    def _publisher_event(self, kind: str, message: str) -> None:
        self.engine._event(kind, message)

    # ----------------------------------------------------------------- controls
    def state(self) -> dict[str, Any]:
        e = self.engine
        return {"status": self.status, "tick": e.tick, "simTime": e.tick_message()["simTime"], "seed": e.seed,
                "tickSeconds": e.dt, "timeScale": self.config.simulation.time_scale,
                "buses": len(e.buses), "routes": len(e.network.routes), "networkRevision": e.network.revision,
                "deterministic": e.deterministic, "profile": self.config.profile}

    def status_message(self) -> dict[str, Any]:
        return {"type": "status", "sim": self.state(), "publisher": dict(self.publisher.status)}

    async def set_status(self, status: str) -> dict[str, Any]:
        if status == "running" and self.status != "running" and self.config.simulation.time_scale <= 1:
            self.engine.anchor_clock(max_lead_s=CLOCK_DRIFT_S)  # real time resumes: observedAt must not lag behind the wall clock
        self.status = status
        await self.hub.broadcast(self.status_message())
        return self.state()

    async def step(self, n: int = 1) -> dict[str, Any]:
        async with self._lock:
            await self._tick(n)
        return self.state()

    async def reset(self, seed: int | None = None) -> dict[str, Any]:
        async with self._lock:
            if seed is not None:
                self.cfgm.patch({"simulation": {"seed": int(seed)}})
            self.engine.config = self.config
            self.engine.reset(seed=seed, start_time=None)
            self.publisher.new_run()
            await self.hub.broadcast(self.engine.tick_message())
            for ev in self.engine.drain_events():
                await self.hub.broadcast(ev)
        return self.state()

    async def reload_network(self, by: str | None = None) -> None:
        net = await asyncio.to_thread(self.store.to_runtime)
        async with self._lock:
            self.engine.load_network(net)
            self.revision = net.revision
            await self.hub.broadcast({"type": "changed", "what": "network", "networkRevision": net.revision, "by": by})
            await self.hub.broadcast(self.engine.tick_message())
            for ev in self.engine.drain_events():
                await self.hub.broadcast(ev)

    async def config_changed(self, old: SimConfig) -> None:
        new = self.config
        async with self._lock:
            if new.simulation.seed != old.simulation.seed or new.simulation.deterministic != old.simulation.deterministic:
                self.engine.config = new
                self.engine.reset(seed=new.simulation.seed)
                self.publisher.new_run()
            else:
                self.engine.apply_config(new)
                if new.simulation.time_scale <= 1 < old.simulation.time_scale:
                    self.engine.anchor_clock(max_lead_s=CLOCK_DRIFT_S)  # back to real time after a fast run: drop the head start
        await self.hub.broadcast({"type": "changed", "what": "config", "by": None})
        await self.hub.broadcast(self.status_message())
