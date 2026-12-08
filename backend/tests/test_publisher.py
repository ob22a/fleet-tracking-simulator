import asyncio
import json

import httpx
import pytest

from velocity_sim.config import SimConfig
from velocity_sim.publisher import IngestPublisher, build_batch

from helpers import make_engine, straight_route


def _engine():
    return make_engine([straight_route()], [{"code": "A", "routeCode": "R1"}, {"code": "B", "routeCode": "R1",
                                                                              "queueOrder": 2}])


def _cfg(**ingest):
    return SimConfig.model_validate({"ingest": {"enabled": True, "retry": {"backoffSeconds": 0.01}, **ingest}})


async def _drain(pub, task, n_expected, attr="sent"):
    for _ in range(300):
        if pub.status[attr] >= n_expected and not pub.queue:
            break
        await asyncio.sleep(0.01)
    pub.stop()
    await task


async def test_retries_reuse_batch_id_then_succeed():
    seen = []
    responses = iter([503, 500, 202])

    def handler(req):
        seen.append(json.loads(req.content)["batchId"])
        return httpx.Response(next(responses), json={})

    cfg = _cfg()
    pub = IngestPublisher(lambda: cfg, httpx.MockTransport(handler))
    task = asyncio.create_task(pub.run())
    eng = _engine()
    eng.step()
    pub.offer(eng)
    await _drain(pub, task, 1)
    assert len(seen) == 3 and len(set(seen)) == 1
    assert pub.status["state"] == "ok" and pub.status["retries"] == 2


async def test_client_errors_are_not_retried():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(401, json={"title": "Unauthorized"})

    events = []
    cfg = _cfg()
    pub = IngestPublisher(lambda: cfg, httpx.MockTransport(handler), lambda k, m: events.append(k))
    task = asyncio.create_task(pub.run())
    eng = _engine()
    eng.step()
    pub.offer(eng)
    await _drain(pub, task, 1, "failed")
    assert len(calls) == 1 and pub.status["state"] == "rejected" and events == ["ingest_error"]


async def test_gives_up_after_max_attempts():
    cfg = _cfg(retry={"maxAttempts": 2, "backoffSeconds": 0.01})
    pub = IngestPublisher(lambda: cfg, httpx.MockTransport(lambda r: httpx.Response(502)))
    task = asyncio.create_task(pub.run())
    eng = _engine()
    eng.step()
    pub.offer(eng)
    await _drain(pub, task, 1, "failed")
    assert pub.status["state"] == "error"


def test_disabled_and_fast_clock_do_not_queue():
    eng = _engine()
    eng.step()
    pub = IngestPublisher(lambda: SimConfig())
    pub.offer(eng)
    assert pub.status["state"] == "disabled" and not pub.queue
    fast = SimConfig.model_validate({"ingest": {"enabled": True}, "simulation": {"timeScale": 5}})
    pub = IngestPublisher(lambda: fast)
    pub.offer(eng)
    assert pub.status["state"] == "paused" and not pub.queue


def test_queue_is_bounded():
    cfg = _cfg(maxQueueBatches=3)
    pub = IngestPublisher(lambda: cfg)
    eng = _engine()
    for _ in range(5):
        eng.step()
        pub.offer(eng)
    assert len(pub.queue) == 3 and pub.status["dropped"] == 2


@pytest.mark.parametrize("mode,expected", [("status", 2), ("omit", 1)])
def test_offline_reporting_modes(mode, expected):
    eng = _engine()
    eng.step()
    eng.go_offline("B")
    batch = build_batch(eng, _cfg(offlineReporting=mode), "run")
    assert len(batch["vehicles"]) == expected


def test_two_runs_started_in_the_same_second_never_share_batch_ids():
    from velocity_sim.publisher import _new_run_id

    assert len({_new_run_id() for _ in range(50)}) == 50
