import time

import numpy as np
import pytest

import coach.parcours.graph as graph_mod

from coach.parcours.appeal import STREAM_WEIGHT
from coach.parcours.geo import haversine_m
from coach.parcours.graph import (
    SAMPLE_STEP_M,
    SNAP_MAX_M,
    SnapTooFar,
    build_graph,
    component_lengths,
    component_with,
    snap,
)
from coach.parcours.models import JobCancelled, ParcoursError
from coach.parcours.osm import ForestIndex, OsmData, classify
from coach.parcours.zone import _fusionner
from tests.parcours.factories import (
    CENTER,
    SMALL_ISLAND_NODES,
    START,
    FlatGrid,
    RampGrid,
    cross_osm,
    pt,
    ring,
    straight_osm,
    two_islands_osm,
    way,
    xy,
)


def reachable_edge_ids(g) -> set[int]:
    return {eid for lst in g.adj.values() for eid, _ in lst}


def assert_ids_are_positions(g) -> None:
    for eid in reachable_edge_ids(g):
        assert g.edges[eid].id == eid
        e = g.edges[eid]
        assert e.u in g.nodes and e.v in g.nodes
    assert all(e.id == i for i, e in enumerate(g.edges))


def test_constants():
    assert SAMPLE_STEP_M == 20 and SNAP_MAX_M == 300


def test_ways_split_at_shared_nodes():
    g = build_graph(cross_osm(), FlatGrid(100))
    assert len(g.edges) == 4 and g.degree(CENTER) == 4
    assert {g.degree(n) for n in (1, 2, 3, 4)} == {1}
    assert all(e.length_m == pytest.approx(200, abs=0.5) for e in g.edges)
    assert all(e.up_m == 0 and e.down_m == 0 for e in g.edges)


def test_split_at_node_repeated_in_same_way():
    # Way en « raquette » : 1 → 2 → 3 → 4 → 2 ; le nœud 2 est une intersection.
    osm = OsmData(
        [way(1, [1, 2, 3, 4, 2], [(0, 0), (100, 0), (200, 0), (200, 100), (100, 0)])],
        [],
    )
    g = build_graph(osm, FlatGrid(0))
    assert len(g.edges) == 2
    assert g.degree(2) == 3  # la boucle compte deux fois


def test_up_down_per_direction_on_ramp():
    g = build_graph(straight_osm(length_m=1000), RampGrid(slope=0.05))  # +50 m vers l'est
    e = g.edges[0]
    assert (e.u, e.v) == (1, 2)
    assert g.edge_up(e.id, True) == pytest.approx(50, abs=1)
    assert g.edge_up(e.id, False) == pytest.approx(0, abs=1)
    assert g.edge_down(e.id, True) == pytest.approx(0, abs=1)
    assert g.edge_down(e.id, False) == pytest.approx(50, abs=1)


def test_points_every_20m():
    g = build_graph(straight_osm(length_m=1000), RampGrid(slope=0.05))
    e = g.edges[0]
    assert len(e.points) == 51
    assert e.points[0][:2] == g.nodes[e.u] and e.points[-1][:2] == g.nodes[e.v]
    for a, b in zip(e.points, e.points[1:]):
        assert haversine_m(a[:2], b[:2]) == pytest.approx(20, abs=0.5)
    assert e.points[25][2] == pytest.approx(25, abs=0.5)
    assert e.length_m == pytest.approx(1000, abs=0.5)


def test_edge_metadata():
    osm = straight_osm(200, tags={"highway": "residential", "name": "Rue Haute"})
    e = build_graph(osm, FlatGrid(0)).edges[0]
    assert e.cls == "small_road" and e.name == "Rue Haute" and e.way_id == 1
    assert e.forest_share == 0


def test_oneway_foot_respected():
    osm = straight_osm(200, tags={"highway": "path", "oneway:foot": "yes"})
    g = build_graph(osm, FlatGrid(0))
    eid = g.edges[0].id
    assert g.adj[1] == [(eid, True)]
    assert g.adj[2] == []
    assert g.degree(2) == 1


def test_plain_oneway_ignored():
    osm = straight_osm(200, tags={"highway": "residential", "oneway": "yes"})
    g = build_graph(osm, FlatGrid(0))
    eid = g.edges[0].id
    assert g.adj[2] == [(eid, False)]


def test_component_with_start_not_largest():
    g = build_graph(two_islands_osm(small_has_start=True), FlatGrid(0))
    sub = component_with(g, START)
    assert set(sub.nodes) == SMALL_ISLAND_NODES
    assert reachable_edge_ids(sub) == {5}
    e = sub.edges[5]
    assert sub.edge_up(e.id, True) == 0 and set(sub.adj) == SMALL_ISLAND_NODES


def test_component_with_big_island():
    g = build_graph(two_islands_osm(), FlatGrid(0))
    sub = component_with(g, 10)
    assert set(sub.nodes) == {10, 11, 12, 13}
    assert reachable_edge_ids(sub) == {0, 1, 2, 3, 4}


def test_snap_inserts_node_mid_edge():
    g = build_graph(straight_osm(200), RampGrid(slope=0.1))
    total_up = g.edges[0].up_m
    n = snap(g, pt(100, 10))
    assert n < 0
    assert xy(*g.nodes[n]) == pytest.approx((100, 0), abs=1)
    assert len(g.edges) == 2
    assert sorted(e.length_m for e in g.edges) == pytest.approx([100, 100], abs=1)
    assert sum(e.up_m for e in g.edges) == pytest.approx(total_up, abs=0.01)
    assert g.degree(n) == 2 and g.degree(1) == 1 and g.degree(2) == 1
    # Adjacence cohérente : depuis 1 on atteint n, depuis 2 on atteint n.
    for node in (1, 2):
        ((eid, fwd),) = g.adj[node]
        e = next(e for e in g.edges if e.id == eid)
        assert (e.v if fwd else e.u) == n
    for e in g.edges:
        assert e.points[0][:2] == g.nodes[e.u] and e.points[-1][:2] == g.nodes[e.v]
    assert len({e.id for e in g.edges}) == 2
    # Deuxième accroche : nouvel identifiant négatif distinct.
    n2 = snap(g, pt(50, -5))
    assert n2 < 0 and n2 != n and len(g.edges) == 3


def test_snap_reuses_existing_node():
    g = build_graph(cross_osm(), FlatGrid(0))
    assert snap(g, pt(0.5, 30)) == -1  # au milieu d'une branche
    g = build_graph(cross_osm(), FlatGrid(0))
    assert snap(g, pt(0.3, 0.4)) == CENTER
    assert len(g.edges) == 4
    assert snap(g, pt(-200, 50)) == 1


def test_snap_respects_oneway():
    osm = straight_osm(200, tags={"highway": "path", "oneway:foot": "yes"})
    g = build_graph(osm, FlatGrid(0))
    n = snap(g, pt(100, 5))
    assert [len(g.adj[k]) for k in (1, n, 2)] == [1, 1, 0]


def test_snap_too_far():
    g = build_graph(straight_osm(200), FlatGrid(0))
    with pytest.raises(SnapTooFar, match="Aucun chemin praticable"):
        snap(g, pt(100, 400))
    assert issubclass(SnapTooFar, ParcoursError)


def test_snap_accept_filters_edges():
    g = build_graph(two_islands_osm(), FlatGrid(0))
    # Point à 150 m de la petite île (2000 → 2100 m) et à 1700 m de la grande : seule
    # la petite île est assez proche ; refusée par le filtre, l'accroche échoue.
    with pytest.raises(SnapTooFar):
        snap(g, pt(1850, 0), accept=lambda e: e.way_id != 50)
    # Le filtre retient une arête plus lointaine que la plus proche.
    osm = OsmData(
        [way(1, [1, 2], [(0, 0), (200, 0)]), way(2, [3, 4], [(0, 200), (200, 200)])], []
    )
    g = build_graph(osm, FlatGrid(0))
    n = snap(g, pt(100, 50), accept=lambda e: e.way_id == 2)
    assert xy(*g.nodes[n]) == pytest.approx((100, 200), abs=1)


def test_component_lengths():
    g = build_graph(two_islands_osm(), FlatGrid(0))
    label, length = component_lengths(g)
    assert label[10] == label[12] != label[START]
    assert length[label[START]] == pytest.approx(100, abs=0.5)
    assert length[label[10]] == pytest.approx(1200 + 300 * 2**0.5, abs=1)
    assert component_with(g, START).total_length_m() == pytest.approx(100, abs=0.5)


def test_build_graph_cancelled():
    with pytest.raises(JobCancelled):
        build_graph(cross_osm(), FlatGrid(0), cancelled=lambda: True)


def test_build_graph_polls_cancellation_while_building():
    osm = OsmData([way(i, [2 * i, 2 * i + 1], [(0, 10 * i), (50, 10 * i)]) for i in range(1000)], [])
    calls = []

    def cancelled():
        calls.append(1)
        return len(calls) > 1

    with pytest.raises(JobCancelled):
        build_graph(osm, FlatGrid(0), cancelled=cancelled)
    assert len(calls) == 2


def test_graph_connected_across_tiles():
    # Le way 2 traverse la limite des carreaux : présent dans les deux réponses.
    tile_a = OsmData(
        [way(1, [1, 2], [(0, 0), (500, 0)]), way(2, [2, 3, 4], [(500, 0), (900, 0), (1300, 0)])],
        [],
    )
    tile_b = OsmData(
        [way(2, [2, 3, 4], [(500, 0), (900, 0), (1300, 0)]), way(3, [4, 5], [(1300, 0), (1800, 0)])],
        [],
    )
    g = build_graph(_fusionner([tile_a, tile_b]), FlatGrid(0))
    assert len(g.edges) == 3
    assert set(component_with(g, 1).nodes) == {1, 2, 4, 5}


def test_forest_share():
    forest = [pt(200, -50), pt(600, -50), pt(600, 50), pt(200, 50), pt(200, -50)]
    g = build_graph(straight_osm(400), FlatGrid(0), ForestIndex([forest]))
    assert g.edges[0].forest_share == pytest.approx(0.5, abs=0.05)


PRIMARY = {"highway": "primary"}
RESID = {"highway": "residential"}
SIDEWALK = {"highway": "footway", "footway": "sidewalk"}


def _cls_by_way(osm: OsmData) -> dict[int, str]:
    return {e.way_id: e.cls for e in build_graph(osm, FlatGrid(0)).edges}


def test_path_along_road_takes_road_class():
    osm = OsmData(
        [way(1, [1, 2], [(0, 0), (400, 0)], PRIMARY), way(2, [3, 4], [(0, 8), (400, 8)])], []
    )
    assert _cls_by_way(osm)[2] == "major_road"


def test_path_40m_from_road_stays_car_free():
    osm = OsmData(
        [way(1, [1, 2], [(0, 0), (400, 0)], PRIMARY), way(2, [3, 4], [(0, 40), (400, 40)])], []
    )
    assert _cls_by_way(osm)[2] == "car_free"


def test_path_leaving_road_stays_car_free():
    osm = OsmData(
        [
            way(1, [1, 2, 3], [(0, 0), (200, 0), (400, 0)], PRIMARY),
            way(2, [2, 4], [(200, 0), (200, 300)]),
        ],
        [],
    )
    assert _cls_by_way(osm)[2] == "car_free"


def test_long_path_crossing_road_stays_car_free():
    osm = OsmData(
        [
            way(1, [1, 2], [(-500, 0), (500, 0)], PRIMARY),
            way(2, [3, 4], [(0, -300), (0, 300)]),  # pas de nœud partagé
        ],
        [],
    )
    assert _cls_by_way(osm)[2] == "car_free"


def test_sidewalk_ending_on_boulevard_is_small_road():
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (400, 0)], RESID),
            way(3, [5, 6], [(400, -200), (400, 200)], PRIMARY),
            way(2, [3, 4], [(0, 8), (392, 8)]),
        ],
        [],
    )
    assert _cls_by_way(osm)[2] == "small_road"


def test_short_passage_between_two_streets_stays_car_free():
    # Raccourci piéton de 40 m entre deux rues parallèles : ses extrémités touchent les
    # routes, mais il ne les longe pas.
    for gap in (40, 55):
        osm = OsmData(
            [
                way(1, [1, 2, 3], [(0, 0), (100, 0), (200, 0)], PRIMARY),
                way(3, [4, 5, 6], [(0, gap), (100, gap), (200, gap)], RESID),
                way(2, [2, 5], [(100, 0), (100, gap)]),
            ],
            [],
        )
        assert _cls_by_way(osm)[2] == "car_free", gap


def test_short_stub_from_road_stays_car_free():
    osm = OsmData(
        [
            way(1, [1, 2, 3], [(0, 0), (100, 0), (200, 0)], PRIMARY),
            way(2, [2, 4], [(100, 0), (100, 10)]),
            way(5, [4, 6], [(100, 10), (100, 300)]),
        ],
        [],
    )
    assert _cls_by_way(osm)[2] == "car_free"


def test_path_along_service_road_stays_car_free():
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (400, 0)], {"highway": "service"}),
            way(2, [3, 4], [(0, 8), (400, 8)]),
        ],
        [],
    )
    assert _cls_by_way(osm)[2] == "car_free"


def test_tagged_sidewalk_without_road_is_small_road():
    osm = OsmData([way(2, [3, 4], [(0, 8), (400, 8)], SIDEWALK)], [])
    assert _cls_by_way(osm)[2] == "small_road"


def test_tagged_sidewalk_along_primary_is_major_road():
    osm = OsmData(
        [way(1, [1, 2], [(0, 0), (400, 0)], PRIMARY), way(2, [3, 4], [(0, 8), (400, 8)], SIDEWALK)],
        [],
    )
    assert _cls_by_way(osm)[2] == "major_road"


def test_path_along_road_only_reclassified_where_it_runs_alongside():
    # Longe la route sur 400 m puis s'en écarte : coupé au nœud 9, partagé avec un autre chemin.
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (400, 0)], PRIMARY),
            way(2, [3, 9, 4], [(0, 8), (400, 8), (400, 400)]),
            way(5, [9, 6], [(400, 8), (600, 8)]),
        ],
        [],
    )
    g = build_graph(osm, FlatGrid(0))
    cls = {(e.way_id, round(e.length_m)): e.cls for e in g.edges}
    assert cls[(2, 400)] == "major_road"
    assert cls[(2, 392)] == "car_free"


def test_partially_covered_way_is_cut():
    # Altitude disponible seulement pour x ≤ 250 m.
    grid = FlatGrid(0, covered=lambda lat, lon: xy(lat, lon)[0] <= 250)
    osm = OsmData(
        [way(1, [1, 2, 3, 4, 5], [(0, 0), (100, 0), (200, 0), (300, 0), (400, 0)])], []
    )
    g = build_graph(osm, grid)
    assert grid.calls_outside == 0
    assert [(e.u, e.v) for e in g.edges] == [(1, 3)]
    assert g.edges[0].length_m == pytest.approx(200, abs=0.5)
    assert set(g.nodes) == {1, 3}


def test_uncovered_sample_drops_edge():
    # Extrémités couvertes mais trou au milieu de l'arête.
    grid = FlatGrid(0, covered=lambda lat, lon: not 90 <= xy(lat, lon)[0] <= 110)
    g = build_graph(straight_osm(200), grid)
    assert grid.calls_outside == 0
    assert g.edges == [] and g.nodes == {}


def test_fully_uncovered_way_dropped():
    grid = FlatGrid(0, covered=lambda lat, lon: xy(lat, lon)[1] < 1000)
    osm = OsmData(
        straight_osm(200).ways + [way(2, [7, 8], [(0, 2000), (200, 2000)])], []
    )
    g = build_graph(osm, grid)
    assert grid.calls_outside == 0
    assert [e.way_id for e in g.edges] == [1]


def test_only_uncovered_ways_gives_empty_graph():
    # Toutes les voies hors altitude : graphe vide (pas d'erreur numpy).
    grid = FlatGrid(0, covered=lambda lat, lon: False)
    g = build_graph(straight_osm(200), grid)
    assert g.edges == [] and g.nodes == {}


def test_only_degenerate_way_gives_empty_graph():
    osm = OsmData([way(3, [5, 5], [(0, 0), (0, 0)])], [])
    g = build_graph(osm, FlatGrid(0))
    assert g.edges == [] and g.nodes == {}


def test_build_performance_grid(monkeypatch):
    # Grille de 41 × 41 ways de 4 km (≈ 330 km de voies) : quelques secondes au plus.
    n, step = 41, 100
    ways = []
    for i in range(n):
        ways.append(
            way(
                1000 + i,
                [i * n + j for j in range(n)],
                [(j * step, i * step) for j in range(n)],
                RESID,
            )
        )
        ways.append(
            way(2000 + i, [j * n + i for j in range(n)], [(i * step, j * step) for j in range(n)])
        )
        # Trottoir non taggé à 8 m au nord de chaque route horizontale (nœuds propres).
        ways.append(
            way(
                3000 + i,
                [100_000 + i * n + j for j in range(n)],
                [(j * step, i * step + 8) for j in range(n)],
            )
        )
    t0 = time.perf_counter()
    g = build_graph(OsmData(ways, []), RampGrid(0.01))
    # Borne large (machine chargée) : un coût quadratique la dépasserait de loin.
    assert time.perf_counter() - t0 < 60
    assert len(g.edges) == 2 * n * (n - 1) + n
    assert {e.cls for e in g.edges if e.way_id >= 3000} == {"small_road"}
    # L'accroche n'examine que les arêtes voisines (index spatial), jamais tout le graphe.
    examined = []
    real = graph_mod._nearest_on_edge
    monkeypatch.setattr(
        graph_mod, "_nearest_on_edge", lambda proj, e: examined.append(e.id) or real(proj, e)
    )
    snap(g, pt(2050, 2030))
    assert 0 < len(examined) <= len(g.edges) // 8  # 3 280 arêtes au total


def test_edge_ids_are_list_positions_after_snaps():
    g = build_graph(cross_osm(), RampGrid(0.05))
    assert_ids_are_positions(g)
    a = snap(g, pt(-100, 3))  # arête 0 (1 → CENTER)
    b = snap(g, pt(5, 150))  # arête 3 (CENTER → 4)
    c = snap(g, pt(-50, -2))  # moitié déjà scindée
    assert len({a, b, c}) == 3 and len(g.edges) == 7
    assert_ids_are_positions(g)
    # Chaque entrée d'adjacence part bien du nœud qui la porte.
    for node, lst in g.adj.items():
        for eid, fwd in lst:
            e = g.edges[eid]
            assert (e.u if fwd else e.v) == node


def test_component_with_shares_id_indexed_edges():
    g = build_graph(two_islands_osm(), FlatGrid(0))
    snap(g, pt(150, 2))
    sub = component_with(g, START)
    assert_ids_are_positions(sub)
    assert len(sub.edges) == len(g.edges)
    assert sub.edges[5] is g.edges[5]
    # L'accroche sur le sous-graphe ignore les arêtes hors composante...
    with pytest.raises(ParcoursError, match="Aucun chemin praticable"):
        snap(sub, pt(150, 10))
    # ...scinde l'arête de la composante sans toucher au graphe d'origine.
    n_before = len(g.edges)
    n = snap(sub, pt(2050, 4))
    assert n < 0 and n not in g.nodes
    assert reachable_edge_ids(sub) == {5, len(sub.edges) - 1}
    assert_ids_are_positions(sub)
    assert len(g.edges) == n_before and g.edges[5].v == 501
    assert degree_sum(sub) == 2 * len(reachable_edge_ids(sub))


def degree_sum(g) -> int:
    return sum(g.degree(n) for n in g.nodes)


def test_usage_counts_only_kept_ways():
    # Le sentier touche en son milieu le nœud 9 d'une autoroute (exclue) :
    # pas de coupure à ce nœud.
    osm = OsmData(
        [
            way(1, [1, 9, 2], [(0, 0), (100, 0), (200, 0)]),
            way(2, [9, 8], [(100, 0), (100, 300)], {"highway": "motorway"}),
        ],
        [],
    )
    g = build_graph(osm, FlatGrid(0))
    assert [(e.u, e.v) for e in g.edges] == [(1, 2)]
    assert 9 not in g.nodes


def test_isolated_closed_circuit_is_not_dead_end():
    osm = OsmData(
        [way(1, [1, 2, 3, 1], [(0, 0), (100, 0), (100, 100), (0, 0)])], []
    )
    g = build_graph(osm, FlatGrid(0))
    assert len(g.edges) == 1 and g.edges[0].u == g.edges[0].v == 1
    assert g.degree(1) == 2



# -- construction vectorisée : identique à l'algorithme scalaire sur la zone réelle ----


def _reference_build(osm, elevation, forests):
    """Construction scalaire d'origine (un way, puis un échantillon à la fois)."""
    from collections import Counter

    from coach.parcours.geo import resample
    from coach.parcours.graph import _length, _oneway, _up_down
    from coach.parcours.osm import ROADSIDE_CANDIDATES, is_roadside_tagged
    from coach.parcours.roadside import ROAD_LEVEL, RoadIndex, near_own_ends, roadside_class

    kept = [(w, c) for w in osm.ways if (c := classify(w.tags)) is not None
            and len(w.nodes) >= 2 and len(w.nodes) == len(w.coords)]
    roads = RoadIndex([(w.coords, c) for w, c in kept
                       if c in ROAD_LEVEL and not is_roadside_tagged(w.tags)])
    usage = Counter(n for w, _ in kept for n in w.nodes)
    edges = []
    for w, cls in kept:
        covered = [elevation.covers(lat, lon) for lat, lon in w.coords]
        last = len(w.nodes) - 1
        cuts = [i for i in range(len(w.nodes)) if i in (0, last) or usage[w.nodes[i]] >= 2
                or covered[i] != covered[i - 1] or covered[i] != covered[i + 1]]
        sens = _oneway(w.tags)
        for a, b in zip(cuts, cuts[1:]):
            if not all(covered[a : b + 1]):
                continue
            coords = w.coords[a : b + 1]
            nodes = (w.nodes[a], w.nodes[b])
            length = _length(coords)
            if nodes[0] == nodes[1] and length < 1.0:
                continue
            if sens == -1:
                coords, nodes = coords[::-1], nodes[::-1]
            samples = resample(coords, SAMPLE_STEP_M)
            if len(samples) > 2 and haversine_m(samples[-2], samples[-1]) < 1.0:
                del samples[-2]
            if not all(elevation.covers(*p) for p in samples):
                continue
            points = [(lat, lon, elevation.sample(lat, lon)) for lat, lon in samples]
            points[0] = (*coords[0], points[0][2])
            points[-1] = (*coords[-1], points[-1][2])
            up, down = _up_down(points)
            forest = sum(forests.contains(p[0], p[1]) for p in points) / len(points)
            edge_cls = cls
            tagged = is_roadside_tagged(w.tags)
            if tagged or (cls == "car_free" and w.tags.get("highway") in ROADSIDE_CANDIDATES):
                plats = np.array([p[0] for p in points])
                plons = np.array([p[1] for p in points])
                levels = roads.levels_near(plats, plons)
                if not tagged:
                    levels[near_own_ends(plats, plons, np.array([0]))] = -1
                edge_cls = roadside_class(levels, tagged) or cls
            edges.append((nodes, length, up, down, edge_cls, forest, w.id, points, sens != 0))
    return edges


def test_vectorised_build_matches_scalar_reference_on_real_zone():
    from coach.parcours.zone import ZoneStore, request_bbox
    from tests.fixtures.parcours.make_fixture import (
        FIXTURE_DIR,
        FIXTURE_NOW,
        fixture_request,
    )

    class NoDownload:
        def overpass(self, query, cancelled=None, progress=None):
            raise AssertionError("téléchargement inattendu")

        def elevation_tile(self, z, x, y):
            raise AssertionError("téléchargement inattendu")

    osm, elev = ZoneStore(FIXTURE_DIR, NoDownload(), now=lambda: FIXTURE_NOW).load(
        request_bbox(fixture_request())
    )
    forests = ForestIndex(osm.forests)
    g = build_graph(osm, elev, forests)
    ref = _reference_build(osm, elev, forests)
    assert len(g.edges) == len(ref) > 1000
    assert any(r[5] > 0 for r in ref)  # la zone a des forêts
    forest_diffs = 0
    cls_diffs = 0
    for e, (nodes, length, up, down, cls, forest, way_id, points, oneway) in zip(g.edges, ref):
        assert (e.u, e.v, e.way_id, e.oneway) == (*nodes, way_id, oneway)
        # Points interpolés à 1e-4 m près : une arête pile à un seuil peut basculer.
        cls_diffs += e.cls != cls
        assert e.length_m == pytest.approx(length, abs=1e-6)
        assert e.up_m == pytest.approx(up, abs=1e-6)
        assert e.down_m == pytest.approx(down, abs=1e-6)
        assert len(e.points) == len(points)
        # Un échantillon pile sur le bord d'une forêt peut basculer à 1e-12 ° près.
        if e.forest_share != pytest.approx(forest, abs=1e-12):
            forest_diffs += 1
            assert abs(e.forest_share - forest) <= 1 / len(points) + 1e-12
        assert e.points[0] == points[0] and e.points[-1] == points[-1]
        for p, q in zip(e.points, points):
            assert haversine_m(p[:2], q[:2]) < 1e-4 and p[2] == pytest.approx(q[2], abs=1e-6)
    assert forest_diffs <= len(ref) // 1000
    assert cls_diffs <= len(ref) // 1000
    # La zone réelle a des chemins en bord de route : le reclassement s'y applique.
    raw = {w.id: classify(w.tags) for w in osm.ways}
    assert sum(e.cls != raw[e.way_id] for e in g.edges) > 0


PARKING_AISLE = {"highway": "service", "service": "parking_aisle"}


def test_edge_no_waypoint_from_tags():
    assert build_graph(straight_osm(400, PARKING_AISLE), FlatGrid(0)).edges[0].no_waypoint
    assert not build_graph(straight_osm(400), FlatGrid(0)).edges[0].no_waypoint


def test_snap_keeps_no_waypoint():
    g = build_graph(straight_osm(400, PARKING_AISLE), FlatGrid(0))
    snap(g, pt(200, 10))
    assert len(g.edges) == 2
    assert all(e.no_waypoint for e in g.edges)


def _straight_with(**fields) -> OsmData:
    osm = straight_osm(1000)
    for k, v in fields.items():
        setattr(osm, k, v)
    return osm


def test_water_share_along_river():
    near = _straight_with(water_lines=[[pt(-100, 20), pt(1100, 20)]])
    assert build_graph(near, FlatGrid(0)).edges[0].water_share == pytest.approx(1.0)
    far = _straight_with(water_lines=[[pt(-100, 100), pt(1100, 100)]])
    assert build_graph(far, FlatGrid(0)).edges[0].water_share == 0.0


def test_stream_counts_half():
    osm = _straight_with(streams=[[pt(-100, 20), pt(1100, 20)]])
    g = build_graph(osm, FlatGrid(0))
    assert g.edges[0].water_share == pytest.approx(STREAM_WEIGHT)


def test_park_share_inside_park():
    park = ring([(-100, -100), (1100, -100), (1100, 100), (-100, 100)])
    g = build_graph(_straight_with(parks=[park]), FlatGrid(0))
    assert g.edges[0].park_share == pytest.approx(1.0)


def test_hiking_flag_from_relation_members():
    assert build_graph(_straight_with(hiking_ways={1}), FlatGrid(0)).edges[0].hiking is True
    assert build_graph(straight_osm(1000), FlatGrid(0)).edges[0].hiking is False


def test_snap_keeps_appeal_fields():
    osm = _straight_with(hiking_ways={1}, water_lines=[[pt(-100, 20), pt(1100, 20)]])
    g = build_graph(osm, FlatGrid(0))
    snap(g, pt(500, 0))
    assert len(g.edges) == 2
    for e in g.edges:
        assert e.hiking is True
        assert e.water_share == pytest.approx(1.0)
        assert e.park_share == 0.0
