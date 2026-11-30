import pytest

from coach.parcours.geo import LocalProjection, haversine_m, resample


def test_haversine_one_degree_latitude():
    assert haversine_m((45, 2), (46, 2)) == pytest.approx(111_195, rel=1e-3)


def test_projection_round_trip():
    p = LocalProjection((45.0, 2.0))
    x, y = p.to_xy(45.01, 2.01)
    assert p.to_latlon(x, y) == pytest.approx((45.01, 2.01), abs=1e-7)


def test_resample_every_20m_keeps_ends():
    line = [(45.0, 2.0), (45.0 + 100 / 111_195, 2.0)]  # 100 m
    pts = resample(line, 20)
    assert len(pts) == 6 and pts[0] == line[0] and pts[-1] == pytest.approx(line[-1])


def test_resample_keeps_last_point_when_not_multiple():
    line = [(45.0, 2.0), (45.0 + 50 / 111_195, 2.0)]  # 50 m
    pts = resample(line, 20)
    assert len(pts) == 4 and pts[-1] == line[-1]
