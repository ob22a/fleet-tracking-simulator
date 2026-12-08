"""Outbound feeds to the Spring backend.

* :class:`IngestPublisher` turns engine ticks into ingest batches and sends them
  in order with retries (same ``batchId`` on every retry) and a bounded queue.
* :func:`publish_network` posts a curated network package to the import endpoint.
"""

from __future__ import annotations

import asyncio
import secrets
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from .config import SimConfig
from .engine import Engine


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

FUTURE_LIMIT_S = 5  # Spring rejects observedAt ahead of its clock; going back later would also look stale


def _new_run_id() -> str:
    """Unique per run, even for two resets within one second (a repeated batchId would be dropped as a duplicate)."""
    return datetime.now(UTC).strftime("%Y%m%d%H%M%S") + secrets.token_hex(2)


def build_batch(engine: Engine, cfg: SimConfig, run_id: str) -> dict[str, Any]:
    observed = engine.tick_message()["simTime"]
    vehicles = []
    for v in engine.bus_views():
        if v["operationalStatus"] == "OFFLINE" and cfg.ingest.offline_reporting == "omit":
            continue
        vehicles.append({
            "busId": v["busId"], "routeCode": v["routeCode"], "direction": v["direction"],
            "lat": v["lat"], "lon": v["lon"], "measure": min(1.0, max(0.0, v["measure"])),
            "speedMps": max(0.0, v["speedMps"]), "occupancy": v["occupancy"],
            "operationalStatus": v["operationalStatus"], "observedAt": observed,
        })
    return {"batchId": f"{cfg.ingest.simulator_instance}-{run_id}-{engine.tick:06d}",
            "simulatorInstance": cfg.ingest.simulator_instance, "sentAt": _now_iso(),
            "measureUnit": "fraction", "vehicles": vehicles}


class IngestPublisher:
    def __init__(self, get_config: Callable[[], SimConfig], transport: httpx.AsyncBaseTransport | None = None,
                 on_event: Callable[[str, str], None] | None = None) -> None:
        self.get_config = get_config
        self.transport = transport
        self.on_event = on_event or (lambda kind, msg: None)
        self.queue: deque[dict[str, Any]] = deque()
        self.wake = asyncio.Event()
        self.run_id = _new_run_id()
        self.status: dict[str, Any] = {"state": "disabled", "sent": 0, "failed": 0, "dropped": 0, "retries": 0,
                                       "lastBatchId": None, "lastStatus": None, "lastError": None,
                                       "lastSentAt": None, "queueDepth": 0, "target": None}
        self._stopped = False

    def new_run(self) -> None:
        self.run_id = _new_run_id()
        self.queue.clear()

    def offer(self, engine: Engine) -> None:
        cfg = self.get_config()
        ing = cfg.ingest
        self.status["target"] = ing.base_url.rstrip("/") + ing.positions_path
        if not ing.enabled:
            self.status["state"] = "disabled"
            self.queue.clear()
            return
        if cfg.simulation.time_scale > 1 and not ing.allow_fast_clock:
            self.status["state"] = "paused"
            self.status["lastError"] = "timeScale > 1: observedAt would run ahead of real time (set ingest.allowFastClock)"
            return
        if engine.sim_time - datetime.now(UTC) > timedelta(seconds=FUTURE_LIMIT_S):
            self.status["state"] = "paused"
            self.status["lastError"] = "simulated clock is ahead of real time (fast run or step burst); not sending until it is back"
            return
        if engine.tick % ing.every_ticks:
            return
        if len(self.queue) >= ing.max_queue_batches:
            self.queue.popleft()
            self.status["dropped"] += 1
        self.queue.append(build_batch(engine, cfg, self.run_id))
        self.status["queueDepth"] = len(self.queue)
        if self.status["state"] in ("disabled", "paused"):
            self.status.update(state="ok", lastError=None)
        self.wake.set()

    def stop(self) -> None:
        self._stopped = True
        self.wake.set()

    async def run(self) -> None:
        async with httpx.AsyncClient(transport=self.transport) as client:
            while not self._stopped:
                if not self.queue:
                    self.wake.clear()
                    await self.wake.wait()
                    continue
                await self._send_head(client)

    async def _send_head(self, client: httpx.AsyncClient) -> None:
        cfg = self.get_config().ingest
        batch = self.queue[0]
        url = cfg.base_url.rstrip("/") + cfg.positions_path
        attempt = 0
        while not self._stopped:
            attempt += 1
            err: str | None = None
            code: int | None = None
            try:
                resp = await client.post(url, json=batch, headers={cfg.token_header: cfg.token},
                                         timeout=cfg.timeout_seconds)
                code = resp.status_code
                if code < 300:
                    self._done(batch, ok=True, code=code)
                    return
                if code < 500:
                    err = f"HTTP {code}: {resp.text[:300]}"
                    self._done(batch, ok=False, code=code, error=err, final_state="rejected")
                    return
                err = f"HTTP {code}"
            except httpx.HTTPError as exc:
                err = f"{type(exc).__name__}: {exc}"
            self.status.update(state="retrying", lastError=err, lastStatus=code)
            self.status["retries"] += 1
            if attempt >= cfg.retry.max_attempts:
                self._done(batch, ok=False, code=code, error=err, final_state="error")
                return
            await asyncio.sleep(min(cfg.retry.max_backoff_seconds, cfg.retry.backoff_seconds * 2 ** (attempt - 1)))

    def _done(self, batch: dict[str, Any], ok: bool, code: int | None, error: str | None = None,
              final_state: str = "ok") -> None:
        if self.queue and self.queue[0] is batch:
            self.queue.popleft()
        prev = self.status["state"]
        self.status.update(lastBatchId=batch["batchId"], lastStatus=code, queueDepth=len(self.queue))
        if ok:
            self.status["sent"] += 1
            self.status.update(state="ok", lastSentAt=_now_iso(), lastError=None)
            if prev in ("retrying", "error", "rejected"):
                self.on_event("ingest_recovered", "Live feed to Spring recovered")
                self.status["lastError"] = None
        else:
            self.status["failed"] += 1
            self.status.update(state=final_state, lastError=error)
            if prev not in ("error", "rejected"):
                self.on_event("ingest_error", f"Live feed to Spring failed: {error}")


async def publish_network(cfg: SimConfig, package: dict[str, Any],
                          transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    url = cfg.ingest.base_url.rstrip("/") + cfg.ingest.network_import_path
    try:
        async with httpx.AsyncClient(transport=transport) as client:
            resp = await client.post(url, json=package, headers={cfg.ingest.token_header: cfg.ingest.token},
                                     timeout=max(10.0, cfg.ingest.timeout_seconds))
        try:
            body: Any = resp.json()
        except ValueError:
            body = resp.text[:500]
        return {"ok": resp.status_code < 300, "httpStatus": resp.status_code, "body": body, "target": url}
    except httpx.HTTPError as exc:
        return {"ok": False, "httpStatus": None, "body": None, "target": url, "error": f"{type(exc).__name__}: {exc}"}
