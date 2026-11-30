import pytest

from coach.parcours.osm import (
    PROFILES,
    ForestIndex,
    classify,
    overpass_query,
    parse_overpass,
)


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
    ],
)
def test_classify(tags, expected):
    assert classify(tags) == expected


def test_profiles_never_favour_roads():
    assert set(PROFILES) == {"car_free", "soft"}
    for p in PROFILES.values():
        assert p["car_free"] <= p["quasi_car_free"] <= p["small_road"] <= p["road"] <= p["major_road"]
    assert PROFILES["car_free"]["major_road"] == 12
    assert PROFILES["soft"]["steps"] == 1.5


def test_overpass_query():
    q = overpass_query(45.0, 5.0, 45.1, 5.1)
    assert "[out:json][timeout:90]" in q
    assert "45.0,5.0,45.1,5.1" in q
    assert "out body geom" in q
    assert '"highway"' in q and "forest" in q and "wood" in q and "relation" in q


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


def test_forest_index_contains():
    carre = [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)]
    idx = ForestIndex([carre])
    assert idx.contains(0.5, 0.5)
    assert not idx.contains(2.0, 0.5)
    assert not idx.contains(0.5, -0.5)
    assert not ForestIndex([]).contains(0.5, 0.5)
