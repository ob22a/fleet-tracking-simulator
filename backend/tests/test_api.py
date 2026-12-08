import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from velocity_sim.api import create_app

LINE = [[38.7453, 9.0103], [38.7552, 9.0108], [38.7612, 9.0107]]


def _schema(repo_root, name):
    return json.loads((repo_root / "contracts" / "schemas" / f"{name}.schema.json").read_text())


@pytest.fixture
def received():
    return {"positions": [], "network": []}


@pytest.fixture
def client(tmp_path, repo_root, received, new_store_url):
    cfg = tmp_path / "config" / "simulator.config.yaml"
    cfg.parent.mkdir()
    cfg.write_text("simulation:\n  autoStart: false\n  tickSeconds: 1\ningest:\n  enabled: true\n  token: t0k\n")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("X-Ingest-Token") != "t0k":
            return httpx.Response(401, json={"title": "Unauthorized", "status": 401})
        body = json.loads(request.content)
        if request.url.path.endswith("/network/import"):
            received["network"].append(body)
            return httpx.Response(200, json={"imported": {"routes": len(body["routes"])}})
        received["positions"].append(body)
        return httpx.Response(202, json={"batchId": body["batchId"], "accepted": len(body["vehicles"])})

    app = create_app(cfg, store_url=new_store_url(), transport=httpx.MockTransport(handler), ui_dist=None)
    with TestClient(app) as c:
        yield c


def test_curation_flow_and_problem_errors(client):
    r = client.post("/api/v1/routes", json={"coordinates": LINE, "name": "Mexico - Meskel"}, headers={"X-Author": "hanna"})
    assert r.status_code == 201, r.text
    route = r.json()
    assert route["createdBy"] == "hanna" and len(route["stops"]) == 2
    dup = client.post("/api/v1/routes", json={"coordinates": LINE})
    assert dup.status_code == 409 and dup.headers["content-type"].startswith("application/problem+json")
    assert dup.json()["duplicateOf"]["code"] == "R1"
    bad = client.post("/api/v1/routes", json={"coordinates": [[1, 2]]})
    assert bad.status_code == 422 and bad.json()["violations"]
    s = client.post("/api/v1/stops", json={"name": "Legehar", "lat": 9.0109, "lon": 38.7552}).json()
    assert s["routes"] == ["R1"]
    buses = client.post("/api/v1/buses", json={"routeCode": "R1", "count": 4}).json()
    assert len(buses) == 4
    seg = client.post("/api/v1/segments", json={"routeCode": "R1", "fromPos": 0.3, "toPos": 0.6,
                                                "congestionLikelihood": 0.4}).json()
    assert seg["routeCode"] == "R1"
    # engine picked the network up
    state = client.get("/api/v1/sim/state").json()
    assert state["buses"] == 4 and state["routes"] == 1
    assert client.get("/api/v1/network/audit").json()[0]["author"] == "ob22a"
    assert client.get("/api/v1/network/validate").json()["ok"] is True


def test_sim_controls_and_bus_actions(client):
    client.post("/api/v1/routes", json={"coordinates": LINE})
    client.post("/api/v1/buses", json={"routeCode": "R1", "count": 3})
    st = client.post("/api/v1/sim/step", json={"ticks": 5}).json()
    assert st["tick"] == 5
    views = client.get("/api/v1/sim/buses").json()
    assert {v["state"] for v in views} >= {"RUNNING", "QUEUED"}
    v = client.post("/api/v1/sim/buses/R1-01/actions", json={"action": "force_offline"}).json()
    assert v["operationalStatus"] == "OFFLINE"
    v = client.post("/api/v1/sim/buses/R1-01/actions", json={"action": "bring_online"}).json()
    assert v["state"] in ("QUEUED", "LAYOVER")
    assert client.post("/api/v1/sim/buses/NOPE/actions", json={"action": "bring_online"}).status_code == 404
    assert client.post("/api/v1/sim/reset", json={"seed": 7}).json()["seed"] == 7
    assert client.patch("/api/v1/sim/speed", json={"timeScale": 4}).json()["timeScale"] == 4
    detail = client.get("/api/v1/sim/buses/R1-02").json()
    assert "knobs" in detail and "events" in detail


def test_config_patch_validation_and_origins(client):
    r = client.patch("/api/v1/config", json={"queueing": {"minHeadwaySeconds": 45}})
    assert r.status_code == 200
    body = r.json()
    assert body["effective"]["queueing"]["minHeadwaySeconds"] == 45 and body["unsaved"]
    assert body["origins"]["queueing.minHeadwaySeconds"] == "runtime"
    bad = client.patch("/api/v1/config", json={"simulation": {"tickSeconds": -3}})
    assert bad.status_code == 422
    client.post("/api/v1/config/save")
    assert client.get("/api/v1/config").json()["unsaved"] is False


def test_ingest_batches_follow_contract(client, received, repo_root):
    client.post("/api/v1/routes", json={"coordinates": LINE})
    client.post("/api/v1/buses", json={"routeCode": "R1", "count": 3})
    for _ in range(3):  # one batch per tick (a multi-tick step burst reports only its final state)
        client.post("/api/v1/sim/step", json={"ticks": 1})
    client.post("/api/v1/sim/buses/R1-03/actions", json={"action": "force_offline"})
    for _ in range(2):
        client.post("/api/v1/sim/step", json={"ticks": 1})
    deadline = time.time() + 5
    while len(received["positions"]) < 5 and time.time() < deadline:
        time.sleep(0.05)
    assert len(received["positions"]) == 5
    validator = Draft202012Validator(_schema(repo_root, "ingest-batch"))
    for b in received["positions"]:
        validator.validate(b)
    last = received["positions"][-1]["vehicles"]
    assert {v["operationalStatus"] for v in last} == {"IN_SERVICE", "AT_TERMINUS", "OFFLINE"}
    ids = [b["batchId"] for b in received["positions"]]
    assert len(set(ids)) == len(ids)
    status = client.get("/api/v1/ingest/status").json()
    assert status["state"] == "ok" and status["sent"] == 5


def test_publish_sends_valid_package(client, received, repo_root):
    client.post("/api/v1/routes", json={"coordinates": LINE})
    client.post("/api/v1/buses", json={"routeCode": "R1", "count": 1})
    r = client.post("/api/v1/network/publish", headers={"X-Author": "hanna"}).json()
    assert r["ok"] and r["sent"] == {"stops": 2, "routes": 2, "buses": 1}
    Draft202012Validator(_schema(repo_root, "network-package")).validate(received["network"][0])
    log = client.get("/api/v1/network/publish-log").json()
    assert log[0]["status"] == "ok" and log[0]["author"] == "hanna"


def test_websocket_stream_messages_follow_contract(client, repo_root):
    client.post("/api/v1/routes", json={"coordinates": LINE})
    client.post("/api/v1/buses", json={"routeCode": "R1", "count": 2})
    validator = Draft202012Validator(_schema(repo_root, "live-message"))
    with client.websocket_connect("/ws/live") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        validator.validate(hello)
        first = ws.receive_json()
        validator.validate(first)
        client.post("/api/v1/sim/step", json={"ticks": 1})
        kinds = set()
        for _ in range(6):
            m = ws.receive_json()
            if m["type"] in ("hello", "tick", "event", "status", "changed"):
                validator.validate(m)
            kinds.add(m["type"])
        assert "tick" in kinds


def test_admin_token_guards_writes(tmp_path, new_store_url):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("server:\n  adminToken: s3cret\nsimulation:\n  autoStart: false\n")
    app = create_app(cfg, store_url=new_store_url(), run_loop=False, ui_dist=None)
    with TestClient(app) as c:
        assert c.post("/api/v1/routes", json={"coordinates": LINE}).status_code == 401
        assert c.post("/api/v1/routes", json={"coordinates": LINE}, headers={"X-Admin-Token": "s3cret"}).status_code == 201
        assert c.get("/api/v1/routes").status_code == 200


def test_openapi_contract_is_current(repo_root):
    app = create_app(None, store_url="sqlite:///:memory:", run_loop=False, ui_dist=None)
    committed = json.loads((repo_root / "contracts" / "simulator-api.openapi.json").read_text())
    assert committed == json.loads(json.dumps(app.openapi())), "run: velocity-sim openapi"


def test_clock_returns_to_wall_time_after_a_fast_run(client):
    """After running at 20x, going back to 1x must not leave observedAt in the future (Spring would reject it)."""
    from datetime import UTC, datetime

    client.post("/api/v1/routes", json={"coordinates": LINE})
    client.post("/api/v1/buses", json={"routeCode": "R1", "count": 2})
    client.patch("/api/v1/sim/speed", json={"timeScale": 20})
    client.post("/api/v1/sim/step", json={"ticks": 600})  # 600 s of simulated time in an instant
    ahead = datetime.fromisoformat(client.get("/api/v1/sim/state").json()["simTime"].replace("Z", "+00:00"))
    assert (ahead - datetime.now(UTC)).total_seconds() > 500
    state = client.patch("/api/v1/sim/speed", json={"timeScale": 1}).json()
    now = datetime.fromisoformat(state["simTime"].replace("Z", "+00:00"))
    assert abs((now - datetime.now(UTC)).total_seconds()) < 3


def test_changing_tick_length_does_not_move_the_clock(client):
    t1 = client.post("/api/v1/sim/step", json={"ticks": 10}).json()["simTime"]
    client.patch("/api/v1/config", json={"simulation": {"tickSeconds": 5}})
    t2 = client.get("/api/v1/sim/state").json()["simTime"]
    assert t1 == t2
    t3 = client.post("/api/v1/sim/step", json={"ticks": 2}).json()["simTime"]
    from datetime import datetime
    assert (datetime.fromisoformat(t3.replace("Z", "+00:00")) - datetime.fromisoformat(t2.replace("Z", "+00:00"))).total_seconds() == 10


def test_config_view_never_exposes_secrets(tmp_path, new_store_url):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("simulation:\n  autoStart: false\nserver:\n  adminToken: s3cret-admin\ningest:\n  token: s3cret-ingest\n")
    app = create_app(cfg, store_url=new_store_url(), run_loop=False, ui_dist=None)
    with TestClient(app) as c:
        h = {"X-Admin-Token": "s3cret-admin"}
        c.patch("/api/v1/config", json={"queueing": {"minHeadwaySeconds": 45}}, headers=h)
        for r in (c.get("/api/v1/config"), c.patch("/api/v1/config", json={"simulation": {"seed": 3}}, headers=h)):
            assert "s3cret" not in r.text
            body = r.json()["effective"]
            assert body["ingest"]["token"] == "***" and body["server"]["adminToken"] == "***"
    from velocity_sim.store import mask_url

    assert "hunter2" not in mask_url("postgresql+psycopg://velocity:hunter2@db.example.com:5432/velocity_sim")
    assert mask_url("sqlite:///data/x.db") == "sqlite:///data/x.db"


def test_step_burst_never_sends_future_timestamps_and_clock_recovers(client, received):
    """Stepping hundreds of ticks runs the clock ahead of real time; Spring would reject those positions."""
    import time
    from datetime import UTC, datetime, timedelta

    client.post("/api/v1/routes", json={"coordinates": LINE})
    client.post("/api/v1/buses", json={"routeCode": "R1", "count": 2})
    client.post("/api/v1/sim/step", json={"ticks": 200})  # tickSeconds is 1 in this fixture: 200 s ahead
    time.sleep(0.5)
    limit = datetime.now(UTC) + timedelta(seconds=6)
    sent = [v["observedAt"] for b in received["positions"] for v in b["vehicles"]]
    assert all(datetime.fromisoformat(t.replace("Z", "+00:00")) <= limit for t in sent)
    client.post("/api/v1/sim/start")
    time.sleep(1.5)  # the loop notices the drift and re-anchors
    now = datetime.fromisoformat(client.get("/api/v1/sim/state").json()["simTime"].replace("Z", "+00:00"))
    assert abs((now - datetime.now(UTC)).total_seconds()) < 5
    client.post("/api/v1/sim/pause")


def test_route_check_reports_duplicates_without_saving(client):
    client.post("/api/v1/routes", json={"coordinates": LINE})
    shifted = [[x, y + 0.00005] for x, y in LINE]
    r = client.post("/api/v1/routes/check", json={"coordinates": shifted})
    assert r.status_code == 200 and r.json()["duplicateOf"]["code"] == "R1"
    assert client.post("/api/v1/routes/check", json={"coordinates": LINE, "excludeRoute": "R1"}).json()["duplicateOf"] is None
    assert client.post("/api/v1/routes/check", json={"coordinates": [LINE[0], LINE[0]]}).status_code == 422
    assert len(client.get("/api/v1/routes").json()) == 1


def test_author_names_in_any_script_are_recorded(client):
    from urllib.parse import quote

    r = client.post("/api/v1/stops", json={"lat": 9.01, "lon": 38.75, "name": "መስቀል አደባባይ"},
                    headers={"X-Author": quote("አበበ ቢቂላ")})
    assert r.status_code == 201 and r.json()["createdBy"] == "አበበ ቢቂላ"
    r = client.post("/api/v1/stops", json={"lat": 9.02, "lon": 38.75}, headers={"X-Author": "x" * 500})
    assert r.json()["createdBy"] == "x" * 80


def test_codes_colors_and_seeds_are_checked(client):
    line = [[38.80, 9.05], [38.81, 9.06]]
    for body in ({"code": "R\n1"}, {"code": "R\u200b1"}, {"color": "red;}"}, {"color": "#12345"}):
        r = client.post("/api/v1/routes", json={"coordinates": line, "force": True, **body})
        assert r.status_code == 422, body
    r = client.post("/api/v1/stops", json={"lat": 9.0, "lon": 38.7, "code": "S\t1"})
    assert r.status_code == 422
    r = client.post("/api/v1/routes", json={"coordinates": line, "name": "Bole\nRoad \u202eX", "color": "#AbCdEf"})
    assert r.status_code == 201 and r.json()["name"] == "Bole Road X" and r.json()["color"] == "#AbCdEf"
    r = client.post("/api/v1/routes", json={"coordinates": [[38.70, 9.0], [38.71, 9.01]], "code": "ሀ1", "name": "መስቀል 🚌"})
    assert r.status_code == 201 and r.json()["code"] == "ሀ1"
    assert client.post("/api/v1/sim/reset", json={"seed": 2**80}).status_code == 422
    assert client.post("/api/v1/sim/reset", json={"seed": -(2**53 - 1)}).status_code == 200
    exported = client.get("/api/v1/network/export").json()
    r = client.post("/api/v1/network/import", json={"package": exported, "mode": "replace", "dryRun": True})
    assert r.json()["ok"], r.json()


def test_many_buses_are_removed_in_one_call(client):
    r = client.post("/api/v1/routes", json={"coordinates": [[38.70, 9.0], [38.71, 9.01]], "createTermini": True})
    made = client.post("/api/v1/buses", json={"routeId": r.json()["id"], "count": 120}).json()
    ids = [b["id"] for b in (made if isinstance(made, list) else made["buses"])]
    assert client.post("/api/v1/buses/delete", json={"ids": ids[:3] + ["nope"]}).status_code == 404
    assert len(client.get("/api/v1/buses").json()) == 120  # nothing removed
    assert client.post("/api/v1/buses/delete", json={"ids": ids}).json() == {"deleted": 120}
    assert client.get("/api/v1/buses").json() == []
