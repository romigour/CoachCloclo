import pytest

from coach.parcours.osm import (
    PROFILES,
    ForestIndex,
    classify,
    is_roadside_tagged,
    no_waypoint,
    overpass_query,
    parse_overpass,
)
from coach.parcours.models import ZoneUnavailable


@pytest.mark.parametrize(
    "tags,expected",
    [
        ({"highway": "path"}, "car_free"),
        ({"highway": "track"}, "car_free"),
        ({"highway": "track", "tracktype": "grade1"}, "quasi_car_free"),
        ({"highway": "residential"}, "small_road"),
        ({"highway": "residential", "motor_vehicle": "no"}, "car_free"),
        ({"highway": "service", "service": "driveway"}, "small_road"),
        ({"highway": "service"}, "quasi_car_free"),
        ({"highway": "living_street"}, "quasi_car_free"),
        ({"highway": "tertiary"}, "road"),
        ({"highway": "primary"}, "major_road"),
        ({"highway": "steps"}, "steps"),
        ({"highway": "motorway"}, None),
        ({"highway": "track", "access": "private"}, None),
        ({"highway": "track", "access": "private", "foot": "yes"}, "car_free"),
        ({"highway": "residential", "access": "no", "foot": "yes"}, "car_free"),
        ({"highway": "footway", "foot": "no"}, None),
        ({"highway": "footway", "foot": "private"}, None),
        ({"highway": "pedestrian", "area": "yes"}, None),
        ({"highway": "abandoned"}, None),
        ({"highway": "path", "disused:highway": "path"}, None),
        ({"highway": "bus_stop"}, None),
        ({"name": "x"}, None),
        ({"highway": "track", "access": "customers"}, None),
        ({"highway": "track", "access": "permit"}, None),
        ({"highway": "service", "access": "delivery"}, None),
        ({"highway": "track", "access": "agricultural"}, None),
        ({"highway": "track", "access": "forestry"}, None),
        ({"highway": "track", "access": "forestry", "foot": "yes"}, "car_free"),
        ({"highway": "track", "access": "agricultural", "foot": "designated"}, "car_free"),
        ({"highway": "residential", "access": "permit", "foot": "permissive"}, "car_free"),
        ({"highway": "residential", "motor_vehicle": "private"}, "car_free"),
        ({"highway": "residential", "motor_vehicle": "agricultural"}, "car_free"),
        ({"highway": "unclassified", "motor_vehicle": "forestry"}, "car_free"),
        ({"highway": "service", "motor_vehicle": "no"}, "car_free"),
        ({"highway": "residential", "motorcar": "no"}, "car_free"),
        ({"highway": "residential", "motor_vehicle": "yes"}, "small_road"),
        ({"highway": "footway", "footway": "sidewalk"}, "small_road"),
        ({"highway": "footway", "footway": "crossing"}, "small_road"),
        ({"highway": "path", "footway": "sidewalk"}, "small_road"),
        ({"highway": "cycleway", "cycleway": "sidewalk"}, "small_road"),
        ({"highway": "cycleway", "cycleway": "crossing"}, "small_road"),
        ({"highway": "footway", "footway": "sidewalk", "motor_vehicle": "no"}, "small_road"),
        ({"highway": "footway", "footway": "sidewalk", "foot": "no"}, None),
        ({"highway": "footway", "footway": "access_aisle"}, "car_free"),
        # Tag ignoré hors des voies candidates (piétonnes ou cyclables).
        ({"highway": "residential", "footway": "sidewalk"}, "small_road"),
    ],
)
def test_classify(tags, expected):
    assert classify(tags) == expected


def test_is_roadside_tagged():
    assert is_roadside_tagged({"highway": "footway", "footway": "sidewalk"})
    assert is_roadside_tagged({"highway": "path", "path": "crossing"})
    assert not is_roadside_tagged({"highway": "footway"})
    assert not is_roadside_tagged({"highway": "residential", "footway": "sidewalk"})


def test_profiles_never_favour_roads():
    assert set(PROFILES) == {"car_free", "soft"}
    for p in PROFILES.values():
        assert p["car_free"] <= p["quasi_car_free"] <= p["small_road"] <= p["road"] <= p["major_road"]
    assert PROFILES["car_free"]["major_road"] == 12
    assert PROFILES["soft"]["steps"] == 1.5


def test_overpass_query():
    q = overpass_query(45.0, 5.0, 45.1, 5.1)
    assert "[out:json][timeout:90]" in q
    assert "45.000000,5.000000,45.100000,5.100000" in q
    assert "out body geom" in q
    assert '"highway"' in q and "forest" in q and "wood" in q and "relation" in q


def test_overpass_query_fixed_decimals_and_server_side_filters():
    q = overpass_query(45.0, 5.0, 45.1, 0.00001)
    assert "45.000000,5.000000,45.100000,0.000010" in q
    assert "e-" not in q
    assert (
        'way["highway"]["highway"!~"^(motorway|trunk|motorway_link|trunk_link|'
        "construction|proposed|raceway|bus_guideway|abandoned|disused|platform|"
        'bus_stop|elevator|corridor)$"]' in q
    )
    assert 'relation["type"="multipolygon"]["landuse"="forest"]' in q
    assert 'relation["type"="multipolygon"]["natural"="wood"]' in q


def _geom(pts):
    return [{"lat": la, "lon": lo} for la, lo in pts]


def test_parse_overpass_filters_and_collects_forests():
    carre = [(45.0, 5.0), (45.0, 5.1), (45.1, 5.1), (45.1, 5.0), (45.0, 5.0)]
    ext = [(44.0, 4.0), (44.0, 4.2), (44.2, 4.2), (44.2, 4.0)]
    payload = {
        "elements": [
            {"type": "way", "id": 1, "nodes": [10, 11], "tags": {"highway": "path"},
             "geometry": _geom([(45.0, 5.0), (45.01, 5.01)])},
            {"type": "way", "id": 2, "nodes": [12, 13], "tags": {"highway": "motorway"},
             "geometry": _geom([(45.0, 5.0), (45.02, 5.02)])},
            {"type": "way", "id": 3, "nodes": [20, 21, 22, 23, 20],
             "tags": {"landuse": "forest"}, "geometry": _geom(carre)},
            {"type": "way", "id": 4, "nodes": [30, 31], "tags": {"natural": "wood"},
             "geometry": _geom([(46.0, 5.0), (46.1, 5.0)])},  # non fermé : ignoré
            {"type": "relation", "id": 5, "tags": {"type": "multipolygon", "natural": "wood"},
             "members": [
                 {"type": "way", "role": "outer", "geometry": _geom(ext[:3])},
                 {"type": "way", "role": "outer", "geometry": _geom([ext[2], ext[3], ext[0]])},
                 {"type": "way", "role": "inner", "geometry": _geom(carre)},
             ]},
        ]
    }
    data = parse_overpass(payload)
    assert [w.id for w in data.ways] == [1]
    assert data.ways[0].nodes == [10, 11]
    assert data.ways[0].coords == [(45.0, 5.0), (45.01, 5.01)]
    assert data.ways[0].tags == {"highway": "path"}
    assert len(data.forests) == 2
    assert any(len(r) >= 4 and r[0] == r[-1] for r in data.forests)


def test_parse_overpass_runtime_error_is_unavailable():
    payload = {
        "remark": "runtime error: Query timed out in \"query\" at line 1 after 91 seconds.",
        "elements": [
            {"type": "way", "id": 1, "nodes": [10, 11], "tags": {"highway": "path"},
             "geometry": _geom([(45.0, 5.0), (45.01, 5.01)])},
        ],
    }
    with pytest.raises(ZoneUnavailable) as exc:
        parse_overpass(payload)
    assert str(exc.value) == "Le service de cartes est saturé, réessaie dans une minute"


def test_parse_overpass_other_remark_is_fine():
    assert parse_overpass({"remark": "note", "elements": []}).ways == []


def test_parse_overpass_drops_inconsistent_geometry():
    payload = {
        "elements": [
            {"type": "way", "id": 1, "nodes": [10, 11, 12], "tags": {"highway": "path"},
             "geometry": [{"lat": 45.0, "lon": 5.0}, None, {"lat": 45.02, "lon": 5.02}]},
            {"type": "way", "id": 2, "nodes": [10, 11, 12], "tags": {"highway": "path"},
             "geometry": _geom([(45.0, 5.0), (45.01, 5.01)])},
            {"type": "way", "id": 3, "nodes": [10, 11], "tags": {"highway": "path"},
             "geometry": _geom([(45.0, 5.0), (45.01, 5.01)])},
        ]
    }
    assert [w.id for w in parse_overpass(payload).ways] == [3]


def test_forest_index_contains():
    carre = [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)]
    idx = ForestIndex([carre])
    assert idx.contains(0.5, 0.5)
    assert not idx.contains(2.0, 0.5)
    assert not idx.contains(0.5, -0.5)
    assert not ForestIndex([]).contains(0.5, 0.5)


def test_forest_index_matches_brute_force():
    import random

    rng = random.Random(7)
    polys = []
    for _ in range(60):
        lat0, lon0 = rng.uniform(45, 45.2), rng.uniform(5, 5.2)
        n = rng.randint(3, 12)
        ring = [
            (lat0 + rng.uniform(0, 0.03), lon0 + rng.uniform(0, 0.03)) for _ in range(n)
        ]
        polys.append([*ring, ring[0]])
    idx = ForestIndex(polys)
    for _ in range(3000):
        lat, lon = rng.uniform(44.98, 45.25), rng.uniform(4.98, 5.25)
        brute = any(ForestIndex._dans(lat, lon, p) for p in polys)
        assert idx.contains(lat, lon) == brute


def test_forest_index_large_polygon_spanning_many_cells():
    grand = [(44.0, 4.0), (44.0, 6.0), (46.0, 6.0), (46.0, 4.0), (44.0, 4.0)]
    idx = ForestIndex([grand])
    assert idx.contains(45.0, 5.0) and idx.contains(44.001, 5.999)
    assert not idx.contains(46.5, 5.0)


@pytest.mark.parametrize(
    "tags, expected",
    [
        ({"highway": "service", "service": "parking_aisle"}, True),
        ({"highway": "service", "service": "driveway"}, True),
        ({"highway": "service"}, False),
        ({"highway": "service", "service": "alley"}, False),
        ({"highway": "path"}, False),
    ],
)
def test_no_waypoint(tags, expected):
    assert no_waypoint(tags) is expected
