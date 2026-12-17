"""Côtes à afficher autour d'un centre."""

import pytest

from coach.parcours.discover import climbs_around
from coach.parcours.geo import haversine_m
from coach.parcours.graph import build_graph
from coach.parcours.models import JobCancelled, LatLon
from coach.parcours.osm import OsmData
from tests.parcours.factories import HillGrid, RampGrid, grid_osm, pt, way

LANE = {"highway": "residential", "name": "Rue du Haut"}


def at(x: float, y: float = 0) -> LatLon:
    lat, lon = pt(x, y)
    return LatLon(lat=lat, lon=lon)


def ramp(*extra, length_m: float = 600, flat_m: float = 4000):
    """Côte de 600 m vers l'est depuis l'origine, au bout d'une longue rue en travers de la
    pente (plate)."""
    ways = [
        way(1, [1, 2], [(0, 0), (length_m, 0)], LANE),
        way(2, [1, 3], [(0, 0), (0, flat_m)], {"highway": "path"}),
    ]
    return build_graph(OsmData([*ways, *extra], []), RampGrid(0.08))


def test_climb_is_described():
    [c] = climbs_around(ramp(), at(0), 5)
    assert (c.id, c.name, c.length_m, c.up_m) == ("c1", "Rue du Haut", 600, 48)
    assert c.grade == pytest.approx(0.08, abs=1e-3)
    assert (c.car_free_share, c.forest_share, c.distance_km) == (0, 0, 0)


def test_distance_is_from_the_bottom_to_the_center():
    [c] = climbs_around(ramp(), at(-1500), 5)
    assert c.distance_km == 1.5
    assert haversine_m((c.bottom.lat, c.bottom.lon), pt(0, 0)) < 1
    assert haversine_m((c.top.lat, c.top.lon), pt(600, 0)) < 1


def test_radius_applies_to_the_bottom_only():
    assert len(climbs_around(ramp(), at(-1900), 2)) == 1  # haut à 2,5 km
    assert climbs_around(ramp(), at(2100), 2) == []  # haut à 1,5 km, bas à 2,1 km


@pytest.mark.parametrize(("length", "count"), [(140, 0), (160, 1)])
def test_short_climbs_are_not_shown(length, count):
    assert len(climbs_around(ramp(length_m=length), at(0), 5)) == count


def test_climbs_on_an_islet_are_not_shown():
    islet = way(5, [50, 51], [(0, 6000), (700, 6000)])
    assert [c.length_m for c in climbs_around(ramp(islet), at(0, 5000), 6)] == [600]


def test_profile_goes_up_from_the_bottom():
    [c] = climbs_around(ramp(), at(0), 5)
    assert c.profile[0].km == 0 and c.profile[-1].km == pytest.approx(0.6, abs=0.005)
    assert c.profile[-1].ele_m - c.profile[0].ele_m == pytest.approx(48, abs=0.5)
    assert [p.km for p in c.profile] == sorted(p.km for p in c.profile)
    assert haversine_m(c.geometry[0], pt(0, 0)) < 2 and haversine_m(c.geometry[-1], pt(600, 0)) < 2


def test_nearest_first():
    g = build_graph(grid_osm(), HillGrid(60, 1600))
    found = climbs_around(g, at(2000, 2000), 2)
    assert len(found) >= 5
    far = [c.distance_km for c in found]
    assert far == sorted(far) and far[-1] <= 2
    assert [c.id for c in found] == [f"c{k}" for k in range(1, len(found) + 1)]


def test_cancelled():
    g = build_graph(grid_osm(), HillGrid(60, 1600))
    with pytest.raises(JobCancelled):
        climbs_around(g, at(2000, 2000), 2, cancelled=lambda: True)
