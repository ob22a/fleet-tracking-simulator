import os

import pytest

from velocity_sim.errors import ProblemError
from velocity_sim.store import NetworkStore

LINE = [[38.7453, 9.0103], [38.7552, 9.0108], [38.7612, 9.0107]]


@pytest.fixture
def store(new_store_url):
    return NetworkStore(new_store_url())


def test_route_creates_termini_and_attaches_nearby_stops(store):
    store.create_stop({"name": "Legehar", "lat": 9.0109, "lon": 38.7552}, "abebe")
    r = store.create_route({"coordinates": LINE, "name": "Mexico - Meskel"}, "ob22a")
    assert r["code"] == "R1"
    names = [s["name"] for s in r["stops"]]
    assert names == ["R1 start", "Legehar", "R1 end"]
    assert r["stops"][0]["pos"] == 0 and r["stops"][-1]["pos"] == pytest.approx(1)
    assert store.next_route_code() == "R2"


def test_duplicate_path_needs_force(store):
    store.create_route({"coordinates": LINE}, "a")
    shifted = [[x, y + 0.0001] for x, y in LINE]
    with pytest.raises(ProblemError) as exc:
        store.create_route({"coordinates": shifted}, "b")
    assert exc.value.status == 409 and exc.value.extra["duplicateOf"]["code"] == "R1"
    assert store.create_route({"coordinates": shifted, "force": True, "createTermini": False}, "b")["code"] == "R2"


def test_audit_log_records_author_and_revision(store):
    r = store.create_route({"coordinates": LINE}, "ob22a")
    store.create_buses({"routeId": r["id"], "count": 3}, "hanna")
    store.update_route(r["code"], {"name": "Renamed"}, "kebede")
    log = store.audit()
    assert [e["author"] for e in log[:3]] == ["kebede", "hanna", "ob22a"]
    assert log[0]["revision"] == store.revision()
    assert {c["author"] for c in store.contributors()} == {"ob22a", "hanna", "kebede"}
    r2 = store.get_route("R1")
    assert r2["updatedBy"] == "kebede" and r2["createdBy"] == "ob22a"


def test_optimistic_concurrency(store):
    r = store.create_route({"coordinates": LINE}, "a")
    store.update_route(r["id"], {"name": "x", "version": r["version"]}, "a")
    with pytest.raises(ProblemError) as exc:
        store.update_route(r["id"], {"name": "y", "version": r["version"]}, "b")
    assert exc.value.status == 409 and exc.value.extra["updatedBy"] == "a"


def test_bulk_buses_get_sequential_codes_and_queue_order(store):
    store.create_route({"coordinates": LINE}, "a")
    first = store.create_buses({"routeCode": "R1", "count": 2}, "a")
    more = store.create_buses({"routeCode": "R1", "count": 2, "overrides": {"baseSpeedMps": 5}}, "a")
    assert [b["code"] for b in first + more] == ["R1-01", "R1-02", "R1-03", "R1-04"]
    assert [b["queueOrder"] for b in first + more] == [1, 2, 3, 4]
    assert more[0]["overrides"] == {"baseSpeedMps": 5.0}
    with pytest.raises(ProblemError):
        store.create_buses({"routeCode": "R1", "overrides": {"baseSpeedMps": -1}}, "a")


def test_stop_far_from_route_is_rejected_when_explicit(store):
    r = store.create_route({"coordinates": LINE, "createTermini": False}, "a")
    far = store.create_stop({"name": "Far", "lat": 9.03, "lon": 38.75}, "a")
    with pytest.raises(ProblemError) as exc:
        store.set_route_stops(r["id"], [far["id"]], "a")
    assert exc.value.status == 422


def test_moving_a_stop_updates_its_position_on_routes(store):
    store.create_route({"coordinates": LINE, "createTermini": False}, "a")
    st = store.create_stop({"name": "S", "lat": 9.0106, "lon": 38.75}, "a")
    pos1 = store.get_route("R1")["stops"][0]["pos"]
    store.update_stop(st["id"], {"lon": 38.758, "lat": 9.0108}, "a")
    pos2 = store.get_route("R1")["stops"][0]["pos"]
    assert pos2 > pos1
    store.update_stop(st["id"], {"lat": 9.03}, "a")  # far away now -> detached
    assert store.get_route("R1")["stops"] == []


def test_segments_validate_range(store):
    store.create_route({"coordinates": LINE}, "a")
    sg = store.create_segment({"routeCode": "R1", "fromPos": 0.6, "toPos": 0.2, "congestionLikelihood": 0.3}, "a")
    assert (sg["fromPos"], sg["toPos"]) == (0.2, 0.6)
    with pytest.raises(ProblemError):
        store.create_segment({"routeCode": "R1", "fromPos": 0.2, "toPos": 0.2}, "a")


def test_delete_route_cascades(store):
    store.create_route({"coordinates": LINE}, "a")
    store.create_buses({"routeCode": "R1", "count": 2}, "a")
    store.create_segment({"routeCode": "R1", "fromPos": 0.1, "toPos": 0.3}, "a")
    store.delete_route("R1", "a")
    assert store.list_buses() == [] and store.list_segments() == []
    assert len(store.list_stops()) == 2  # termini stay


def test_validation_reports_problems(store):
    v = store.validate()
    assert v[0]["code"] == "network.empty"
    store.create_route({"coordinates": LINE}, "a")
    codes = {x["code"] for x in store.validate()}
    assert "route.no_buses" in codes


def test_export_import_roundtrip(store, new_store_url):
    store.create_stop({"name": "Legehar", "lat": 9.0109, "lon": 38.7552}, "a")
    store.create_route({"coordinates": LINE, "name": "Mexico - Meskel"}, "a")
    store.create_segment({"routeCode": "R1", "fromPos": 0.4, "toPos": 0.7, "congestionLikelihood": 0.3}, "a")
    store.create_buses({"routeCode": "R1", "count": 2}, "a")
    store.update_route("R1", {"color": "#db2777"}, "a")
    store.update_bus("R1-02", {"overrides": {"baseSpeedMps": 6}}, "a")
    pkg = store.export_package(fixture_set="t", instance="i", author="a", include_conditions=True)
    assert [r["direction"] for r in pkg["routes"]] == ["outbound", "inbound"]
    inbound = pkg["routes"][1]
    assert inbound["stops"][0]["stopCode"] == "stp_r1_end" and inbound["stops"][0]["measure"] == 0
    other = NetworkStore(new_store_url())
    counts = other.import_package(pkg, "b", "replace")["imported"]
    assert counts == {"stops": 3, "routes": 1, "buses": 2, "segments": 1}
    assert other.get_route("R1")["color"] == "#db2777"  # colours and bus knobs survive a round trip
    assert {b["code"]: b["overrides"] for b in other.list_buses()}["R1-02"] == {"baseSpeedMps": 6}
    again = other.export_package(fixture_set="t", instance="i", author="a", include_conditions=True)
    strip = lambda p: {k: v for k, v in p.items() if k != "package"}  # noqa: E731
    assert strip(again) == strip(pkg)


def test_runtime_network_matches_store(store):
    store.create_route({"coordinates": LINE}, "a")
    store.create_buses({"routeCode": "R1", "count": 2}, "a")
    store.create_segment({"routeCode": "R1", "fromPos": 0.1, "toPos": 0.3, "congestionLikelihood": 0.2}, "a")
    net = store.to_runtime()
    assert net.revision == store.revision()
    r = net.routes["R1"]
    assert len(r.stops) == 2 and len(r.segments) == 1 and [b.code for b in net.buses] == ["R1-01", "R1-02"]


@pytest.mark.skipif(not os.environ.get("VSIM_TEST_POSTGRES_URL"), reason="needs VSIM_TEST_POSTGRES_URL")
def test_several_simulators_can_start_on_one_empty_postgres_at_once(new_store_url):
    """Teammates starting their simulators together must not crash on the table creation race."""
    from concurrent.futures import ThreadPoolExecutor

    url = new_store_url()
    with ThreadPoolExecutor(6) as pool:
        stores = list(pool.map(lambda _: NetworkStore(url), range(6)))
    stores[0].create_route({"coordinates": LINE}, "a")
    assert all(len(st.list_routes()) == 1 for st in stores)


def test_route_must_be_long_enough_to_drive(store):
    with pytest.raises(ProblemError) as exc:
        store.create_route({"coordinates": [[38.7, 9.0], [38.70001, 9.0]]}, "a")
    assert exc.value.status == 422
    with pytest.raises(ProblemError):
        store.create_route({"coordinates": [[38.7, 9.0], [38.7, 9.0]]}, "a")
    assert store.create_route({"coordinates": [[38.7, 9.0], [38.7006, 9.0]]}, "a")["code"] == "R1"
