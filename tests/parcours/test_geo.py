import pytest

from coach.parcours.geo import (
    BEARINGS,
    LocalProjection,
    Sector,
    haversine_m,
    resample,
    sector_of,
)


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


# -- côté choisi ---------------------------------------------------------------------


def test_sector_holds_sixty_degrees_each_side():
    s = Sector(90, 1000)  # vers l'est
    assert s.holds(5000, 0)
    assert s.holds(2500, 4300) and s.holds(2500, -4300)
    assert not s.holds(2500, 4400) and not s.holds(2500, -4400)


def test_sector_is_free_around_the_start():
    s = Sector(90, 1000)
    assert s.holds(-900, 0) and not s.holds(-1100, 0) and s.holds(0, 0)


def test_sector_across_north():
    s = Sector(0, 0)
    assert s.holds(-100, 1000) and s.holds(100, 1000) and not s.holds(0, -1000)


def test_sector_of_a_direction():
    s = sector_of("no", 20)
    assert s == Sector(315, 1200)  # 6 % de 20 km
    assert s.holds(-3000, 3000) and not s.holds(3000, -3000)
    assert sector_of(None, 20) is None


def test_bearings_are_every_45_degrees():
    assert [BEARINGS[k] for k in ("n", "ne", "e", "se", "s", "so", "o", "no")] == [
        0, 45, 90, 135, 180, 225, 270, 315
    ]
