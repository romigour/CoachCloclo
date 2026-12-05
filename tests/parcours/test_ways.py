"""Couche des chemins : les tronçons du graphe tels que le générateur les voit."""

from coach.parcours.graph import build_graph, component_with, snap
from coach.parcours.osm import OsmData
from coach.parcours.ways import ways_layer
from tests.parcours.factories import FlatGrid, pt, straight_osm, two_islands_osm, way


def _graph(osm: OsmData):
    return build_graph(osm, FlatGrid(100.0), None)


def test_one_section_per_edge_with_class_and_forest():
    full = _graph(two_islands_osm())
    layer = ways_layer(full, None)
    ids = sorted(full.edge_ids())
    assert len(layer.sections) == len(ids) == 6
    for eid, s in zip(ids, layer.sections):
        e = full.edge(eid)
        assert s.cls == e.cls
        assert s.forest_share == round(e.forest_share, 2)


def test_geometry_is_simplified_and_rounded():
    full = _graph(straight_osm(1000))
    (s,) = ways_layer(full, None).sections
    assert len(full.edge(0).points) > 40
    assert len(s.geometry) == 2
    for lat, lon in s.geometry:
        assert lat == round(lat, 5) and lon == round(lon, 5)


def test_linked_follows_component():
    full = _graph(two_islands_osm(small_has_start=False))
    big = component_with(full, 10)
    layer = ways_layer(full, big)
    linked = {s.geometry[0][1] < pt(1000, 0)[1] for s in layer.sections if s.linked}
    unlinked = [s for s in layer.sections if not s.linked]
    assert linked == {True}  # les cinq tronçons de la grande île, à l'ouest
    assert len(unlinked) == 1 and unlinked[0].geometry[0][1] > pt(1000, 0)[1]


def test_all_linked_without_component():
    full = _graph(two_islands_osm())
    assert all(s.linked for s in ways_layer(full, None).sections)


def test_carries_oneway_no_waypoint():
    tags = {"highway": "service", "service": "parking_aisle", "oneway:foot": "yes", "name": "Allée"}
    full = _graph(OsmData([way(1, [1, 2], [(0, 0), (300, 0)], tags)], []))
    (s,) = ways_layer(full, None).sections
    assert s.no_waypoint is True and s.oneway is True


def test_plain_path_defaults():
    (s,) = ways_layer(_graph(straight_osm(300)), None).sections
    assert s.cls == "car_free" and s.oneway is False and s.no_waypoint is False


def test_crop_keeps_sections_with_a_point_inside():
    full = _graph(two_islands_osm())
    south, west = pt(-10, -10)
    north, east = pt(150, 10)  # touche seulement le bas du carré de la grande île
    layer = ways_layer(full, None, (south, west, north, east))
    # tronçons partant de (0, 0) : bas (10), gauche (13), diagonale (14) ; la petite île est exclue
    assert len(layer.sections) == 3


def test_compact_format():
    tags = {"highway": "service", "service": "parking_aisle", "oneway:foot": "yes"}
    full = _graph(OsmData([way(1, [1, 2], [(0, 0), (300, 0)], tags)], []))
    layer = ways_layer(full, None)
    (s,) = layer.sections
    out = layer.compact()
    assert out["classes"] == ["car_free", "quasi_car_free", "small_road", "road", "major_road", "steps"]
    (cls, flags, forest, coords) = out["sections"][0]
    assert out["classes"][cls] == s.cls
    assert flags == 1 | 2 | 4 and forest == 0
    (lat0, lon0), (lat1, lon1) = s.geometry
    assert coords == [
        round(lat0 * 1e5), round(lon0 * 1e5),
        round(lat1 * 1e5) - round(lat0 * 1e5), round(lon1 * 1e5) - round(lon0 * 1e5),
    ]


def test_compact_forest_percent_and_unlinked():
    full = _graph(two_islands_osm(small_has_start=False))
    layer = ways_layer(full, component_with(full, 10))
    flags = sorted(sec[1] for sec in layer.compact()["sections"])
    assert flags == [0, 1, 1, 1, 1, 1]


def test_edge_ids_after_split_and_in_component():
    full = _graph(straight_osm(1000))
    before = full.edge_ids()
    snap(full, pt(500, 10))  # scinde l'unique arête en deux
    after = full.edge_ids()
    assert len(before) == 1 and len(after) == 2
    assert sum(full.edge(i).length_m for i in after) == full.total_length_m()
    sub = component_with(full, 1)
    assert sub.edge_ids() <= after
    assert len(ways_layer(full, None).sections) == 2
