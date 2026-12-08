"""Importing network files: validation, all-or-nothing behaviour, the CLI and the API."""

import copy
import json

import pytest
from fastapi.testclient import TestClient

from velocity_sim.api import create_app
from velocity_sim.cli import main
from velocity_sim.errors import ProblemError
from velocity_sim.store import NetworkStore

LINE = [[38.7453, 9.0103], [38.7552, 9.0108], [38.7612, 9.0107]]


def good_package():
    return {
        "stops": [{"code": "mexico", "name": "Mexico", "location": {"lat": 9.0103, "lon": 38.7453}, "isTerminus": True},
                  {"code": "meskel", "name": "Meskel", "location": {"lat": 9.0107, "lon": 38.7612}, "isTerminus": True}],
        "routes": [{"code": "R1", "name": "Mexico - Meskel", "direction": "outbound", "color": "#059669",
                    "geometry": {"type": "LineString", "coordinates": LINE},
                    "stops": [{"stopCode": "mexico"}, {"stopCode": "meskel"}],
                    "conditions": [{"fromPos": 0.2, "toPos": 0.5, "congestionLikelihood": 0.4}]}],
        "buses": [{"busCode": "R1-01", "routeCode": "R1", "active": True},
                  {"busCode": "R1-02", "routeCode": "R1", "active": True, "overrides": {"baseSpeedMps": 6}}],
    }


@pytest.fixture
def store(new_store_url):
    return NetworkStore(new_store_url())


def test_a_hand_written_file_imports(store):
    out = store.import_package(good_package(), "hanna")
    assert out["imported"] == {"stops": 2, "routes": 1, "buses": 2, "segments": 1} and out["warnings"] == []
    r = store.get_route("R1")
    assert [s["name"] for s in r["stops"]] == ["Mexico", "Meskel"] and r["color"] == "#059669"
    assert len(r["segments"]) == 1 and r["busCount"] == 2
    assert store.audit(limit=1)[0]["author"] == "hanna"


BAD = [
    ("not an object", lambda p: [p], "file"),
    ("no lists", lambda p: {"hello": 1}, "file"),
    ("stop off the planet", lambda p: p["stops"][0]["location"].update(lat=91) or p, "stops[0].location"),
    ("stop without location", lambda p: p["stops"][0].pop("location") and p, "stops[0].location"),
    ("duplicate stop code", lambda p: p["stops"].append(copy.deepcopy(p["stops"][0])) or p, "stops[2].code"),
    ("blank code", lambda p: p["stops"][0].update(code="  ") or p, "stops[0].code"),
    ("route too short", lambda p: p["routes"][0]["geometry"].update(coordinates=[LINE[0], [38.7454, 9.0103]]) or p,
     "routes[0].geometry"),
    ("lat/lon swapped far out", lambda p: p["routes"][0]["geometry"].update(coordinates=[[9.01, 238.7], [9.02, 238.8]]) or p,
     "routes[0].geometry"),
    ("text in coordinates", lambda p: p["routes"][0]["geometry"].update(coordinates=[["a", 1], [2, 3]]) or p,
     "routes[0].geometry"),
    ("unknown stop on route", lambda p: p["routes"][0]["stops"].append({"stopCode": "nowhere"}) or p, "routes[0].stops[2]"),
    ("bad colour", lambda p: p["routes"][0].update(color="red") or p, "routes[0].color"),
    ("segment backwards", lambda p: p["routes"][0]["conditions"][0].update(fromPos=0.6) or p, "routes[0].conditions[0]"),
    ("certain congestion", lambda p: p["routes"][0]["conditions"][0].update(congestionLikelihood=1) or p,
     "routes[0].conditions[0].congestionLikelihood"),
    ("bus on unknown route", lambda p: p["buses"][0].update(routeCode="R9") or p, "buses[0].routeCode"),
    ("duplicate bus", lambda p: p["buses"].append(dict(p["buses"][0])) or p, "buses[2].busCode"),
    ("two outbound records", lambda p: p["routes"].append(copy.deepcopy(p["routes"][0])) or p, "routes[1].code"),
    ("too many buses", lambda p: p.update(buses=[{"busCode": f"B{i}", "routeCode": "R1"} for i in range(10001)]) or p,
     "buses"),
]


@pytest.mark.parametrize("label,mutate,where", BAD, ids=[b[0] for b in BAD])
def test_bad_files_are_refused_whole_with_a_pointer_to_the_problem(store, label, mutate, where):
    store.create_route({"coordinates": [[38.70, 9.03], [38.71, 9.03]], "code": "R7"}, "a")
    before = store.revision()
    with pytest.raises(ProblemError) as exc:
        store.import_package(mutate(good_package()), "a", "replace")
    assert exc.value.status == 422
    assert any(v["message"].startswith(where + ":") for v in exc.value.violations), exc.value.violations
    assert store.revision() == before and [r["code"] for r in store.list_routes()] == ["R7"]  # nothing changed


def test_merge_may_use_stops_already_in_the_database_but_replace_may_not(store):
    store.import_package(good_package(), "a")
    pkg = {"routes": [{"code": "R2", "geometry": {"coordinates": [[38.7453, 9.0103], [38.7453, 9.0203]]},
                       "stops": [{"stopCode": "mexico"}]}]}
    assert store.import_package(pkg, "a", dry_run=True)["imported"]["routes"] == 1
    with pytest.raises(ProblemError):
        store.import_package(pkg, "a", "replace")
    store.import_package(pkg, "a")
    assert {r["code"] for r in store.list_routes()} == {"R1", "R2"}


def test_dry_run_changes_nothing(store):
    out = store.import_package(good_package(), "a", dry_run=True)
    assert out["dryRun"] and out["imported"]["buses"] == 2
    assert store.revision() == 0 and store.list_routes() == []


def test_inbound_only_route_is_reversed_with_a_warning(store):
    pkg = good_package()
    pkg["routes"][0]["direction"] = "inbound"
    out = store.import_package(pkg, "a")
    assert out["warnings"] and "inbound" in out["warnings"][0]
    assert store.get_route("R1")["coordinates"][0] == LINE[-1]


def test_cli_import_and_export_round_trip(tmp_path, capsys):
    cfg = tmp_path / "config" / "c.yaml"
    cfg.parent.mkdir()
    cfg.write_text("simulation:\n  autoStart: false\n")
    src = tmp_path / "net.json"
    src.write_text(json.dumps(good_package()), encoding="utf-8")
    db = f"sqlite:///{tmp_path / 'a.db'}"
    assert main(["--config", str(cfg), "import-network", str(src), "--store", db, "--dry-run"]) == 0
    assert "would import: 2 stops, 1 routes, 1 congestion segments, 2 buses" in capsys.readouterr().out
    assert NetworkStore(db).list_routes() == []
    assert main(["--config", str(cfg), "import-network", str(src), "--store", db, "--author", "meron"]) == 0
    out = tmp_path / "out.json"
    assert main(["--config", str(cfg), "export-network", "--store", db, "--out", str(out)]) == 0
    db2 = f"sqlite:///{tmp_path / 'b.db'}"
    assert main(["--config", str(cfg), "import-network", str(out), "--store", db2, "--mode", "replace"]) == 0
    a, b = NetworkStore(db), NetworkStore(db2)
    assert [(r["code"], r["color"], len(r["segments"]), r["busCount"]) for r in a.list_routes()] == \
        [(r["code"], r["color"], len(r["segments"]), r["busCount"]) for r in b.list_routes()]


def test_cli_reports_problems_and_bad_json(tmp_path, capsys):
    cfg = tmp_path / "config" / "c.yaml"
    cfg.parent.mkdir()
    cfg.write_text("{}\n")
    bad = good_package()
    bad["buses"][0]["routeCode"] = "R9"
    f = tmp_path / "bad.json"
    f.write_text(json.dumps(bad))
    db = f"sqlite:///{tmp_path / 'a.db'}"
    assert main(["--config", str(cfg), "import-network", str(f), "--store", db]) == 1
    assert "buses[0].routeCode: route 'R9' is not in the file" in capsys.readouterr().err
    assert main(["--config", str(cfg), "import-network", str(f), "--store", db, "--dry-run"]) == 1
    assert "nothing would be imported" in capsys.readouterr().err
    f.write_text("{not json")
    assert main(["--config", str(cfg), "import-network", str(f), "--store", db]) == 2
    assert main(["--config", str(cfg), "import-network", str(tmp_path / "missing.json"), "--store", db]) == 2


def test_api_import_reports_every_problem(tmp_path, new_store_url):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("simulation:\n  autoStart: false\n")
    app = create_app(cfg, store_url=new_store_url(), run_loop=False, ui_dist=None)
    bad = good_package()
    bad["buses"][0]["routeCode"] = "R9"
    bad["stops"][0]["location"]["lat"] = 123
    with TestClient(app) as c:
        r = c.post("/api/v1/network/import", json={"package": bad, "mode": "merge"})
        assert r.status_code == 422 and r.headers["content-type"].startswith("application/problem+json")
        msgs = [v["message"] for v in r.json()["violations"]]
        assert len(msgs) == 2 and "2 problems" in r.json()["detail"]
        r = c.post("/api/v1/network/import", json={"package": bad, "dryRun": True})
        assert r.status_code == 200 and r.json()["ok"] is False and len(r.json()["errors"]) == 2
        r = c.post("/api/v1/network/import", json={"package": good_package(), "dryRun": True})
        assert r.status_code == 200 and r.json()["dryRun"] and c.get("/api/v1/routes").json() == []
        r = c.post("/api/v1/network/import", json={"package": good_package()})
        assert r.json()["imported"]["routes"] == 1 and len(c.get("/api/v1/buses").json()) == 2
