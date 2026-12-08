import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from velocity_sim.geo import Polyline, haversine_m, is_duplicate_path, offset_m, path_similarity


def test_haversine_one_degree_latitude():
    assert haversine_m((38.0, 9.0), (38.0, 10.0)) == pytest.approx(111_195, rel=1e-3)


def test_offset_roundtrip():
    p = offset_m((38.75, 9.01), 300.0, 400.0)
    assert haversine_m((38.75, 9.01), p) == pytest.approx(500.0, rel=1e-3)


def test_point_at_endpoints_and_middle():
    line = Polyline([(38.745, 9.015), (38.755, 9.015)])
    assert line.point_at(0) == (38.745, 9.015)
    assert line.point_at(1) == pytest.approx((38.755, 9.015))
    assert line.point_at(0.5)[0] == pytest.approx(38.75)
    assert line.point_at(-1) == line.point_at(0) and line.point_at(2) == line.point_at(1)


def test_duplicate_points_are_dropped_and_short_lines_rejected():
    assert len(Polyline([(1, 1), (1, 1), (1.001, 1)]).coords) == 2
    with pytest.raises(ValueError):
        Polyline([(1, 1), (1, 1)])


@given(st.floats(min_value=0, max_value=1))
def test_project_inverts_point_at(f):
    line = Polyline([(38.745, 9.015), (38.75, 9.02), (38.76, 9.018)])
    frac, dist = line.project(line.point_at(f))
    assert dist < 0.5
    assert frac == pytest.approx(f, abs=1e-4)


def test_project_off_line_distance():
    line = Polyline([(38.745, 9.015), (38.755, 9.015)])
    p = offset_m((38.75, 9.015), 0, 30)
    frac, dist = line.project(p)
    assert dist == pytest.approx(30, abs=0.2)
    assert frac == pytest.approx(0.5, abs=1e-3)


def test_bearing_east():
    assert Polyline([(38.745, 9.015), (38.755, 9.015)]).bearing_at(0.5) == pytest.approx(90, abs=0.5)


def test_duplicate_detection():
    a = Polyline([(38.745, 9.015), (38.755, 9.015)])
    near = Polyline([offset_m(p, 0, 10) for p in a.coords])
    far = Polyline([offset_m(p, 0, 200) for p in a.coords])
    assert is_duplicate_path(a, near, 25)
    assert is_duplicate_path(a, a.reversed(), 25)  # direction does not matter
    assert not is_duplicate_path(a, far, 25)
    mean, ratio = path_similarity(a, near)
    assert mean == pytest.approx(10, abs=1) and math.isclose(ratio, 1, rel_tol=1e-3)
