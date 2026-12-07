import math

import pytest

from coach.parcours.graph import Graph, build_graph
from coach.parcours.objectives import (
    OBJECTIVE_MIN_GAP_M,
    POI_REACH_AREA_M,
    POI_REACH_M,
    POIS_MAX,
    UNNAMED_MALUS,
    Target,
    diverse_order,
    objective_candidates,
    pois_seen,
)
from coach.parcours.appeal import node_scores
from coach.parcours.osm import OsmData
from coach.parcours.search import _reachable
from coach.parcours.trace import Step
from tests.parcours.factories import (
    FlatGrid,
    grid_node,
    grid_osm,
    make_poi,
    two_islands_osm,
    way,
)

LOOP_M = 10_000  # bornes d'objectif : de 1,5 à 4 km à vol d'oiseau


def grid() -> tuple[Graph, int, set[int]]:
    g = build_graph(grid_osm(), FlatGrid(100.0))
    start = grid_node(0, 0)
    return g, start, _reachable(g, start)


def sparse() -> tuple[Graph, int, set[int]]:
    """Deux ways de 1,5 km : seuls nœuds en (0, 0), (1500, 0) et (3000, 0)."""
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (1500, 0)]),
            way(2, [2, 3], [(1500, 0), (3000, 0)]),
        ],
        [],
    )
    g = build_graph(osm, FlatGrid(100.0))
    return g, 1, _reachable(g, 1)


def ids(targets) -> list[str]:
    return [t.poi.osm_id for t in targets]


def test_candidates_within_distance_bounds():
    g, s, reach = grid()
    pois = [
        make_poi("n10", "viewpoint", 1000, 20),  # 1 km : trop proche
        make_poi("n25", "viewpoint", 2400, 20),  # 2,4 km : retenu
        make_poi("n45", "viewpoint", 3600, 2600),  # 4,4 km : trop loin
    ]
    assert ids(objective_candidates(g, s, reach, pois, LOOP_M, node_scores(g))) == ["n25"]


def test_candidate_without_approach_node_dropped():
    g, s, reach = sparse()
    pois = [
        make_poi("near", "viewpoint", 1500, 50),
        make_poi("far", "viewpoint", 1500, 300),  # à 300 m de tout nœud
    ]
    assert ids(objective_candidates(g, s, reach, pois, LOOP_M, {})) == ["near"]


def test_candidate_outside_start_component_dropped():
    g = build_graph(two_islands_osm(small_has_start=False), FlatGrid(100.0))
    pois = [make_poi("island", "viewpoint", 2050, 0)]
    start = 10
    assert objective_candidates(g, start, _reachable(g, start), pois, LOOP_M, {}) == []
    # contrôle : le point est bien retenu si l'îlot était accessible
    assert ids(objective_candidates(g, start, set(g.nodes), pois, LOOP_M, {})) == ["island"]


def test_area_poi_has_wider_reach():
    g, s, reach = sparse()
    assert POI_REACH_M < 130 < POI_REACH_AREA_M
    pois = [
        make_poi("area", "castle", 1500, 130, area=True),
        make_poi("point", "castle", 1500, -130),
    ]
    assert ids(objective_candidates(g, s, reach, pois, LOOP_M, {})) == ["area"]


def test_candidates_sorted_by_score():
    g, s, reach = grid()
    pois = [
        make_poi("worship", "worship", 20, 2400, notable=True),  # 0,5 + 0,3
        make_poi("view", "viewpoint", 2400, 20),  # 1,0
    ]
    targets = objective_candidates(g, s, reach, pois, LOOP_M, {})
    assert ids(targets) == ["view", "worship"]
    assert targets[0].score == 1.0 and targets[1].score == 0.8


def test_candidate_score_adds_node_appeal_and_bearing():
    g, s, reach = grid()
    poi = make_poi("view", "viewpoint", 2400, 20)
    (t,) = objective_candidates(g, s, reach, [poi], LOOP_M, {grid_node(0, 12): 2.0})
    assert t.node == grid_node(0, 12)
    assert t.score == 1.0 + 0.5 * 2.0
    assert 89 < t.bearing_deg < 91  # plein est


def test_named_poi_ahead_of_unnamed_at_equal_weight():
    g, s, reach = grid()
    pois = [
        make_poi("a", "viewpoint", 2400, 20, name=None),
        make_poi("b", "viewpoint", 20, 2400, name="Belvédère du Rocher"),
    ]
    targets = objective_candidates(g, s, reach, pois, LOOP_M, {})
    assert ids(targets) == ["b", "a"]
    assert targets[0].score - targets[1].score == pytest.approx(UNNAMED_MALUS)


# -- ordre d'essai des objectifs ---------------------------------------------------

BIG = 30
BIG_START = grid_node(15, 15, BIG)  # (3000, 3000)
BIG_LOOP_M = 8_000  # objectifs de 1,2 à 3,2 km du départ


def big() -> tuple[Graph, int, set[int]]:
    g = build_graph(grid_osm(BIG, 200), FlatGrid(100.0))
    return g, BIG_START, _reachable(g, BIG_START)


def cluster_and_castle():
    """Quatre belvédères sans nom au nord-est du départ (caps de 56 à 84°, à plus de 600 m
    les uns des autres) et un château nommé à l'opposé ; les nœuds à l'est du départ sont
    bien notés : au score, les belvédères (0,7 + 0,5) passent devant le château (1,0)."""
    offsets = [(2000, 1000), (2000, 200), (1200, 800), (2800, 1200)]
    views = [
        make_poi(f"v{i}", "viewpoint", 3000 + dx, 3000 + dy, name=None)
        for i, (dx, dy) in enumerate(offsets)
    ]
    castle = make_poi("castle", "castle", 1000, 2000, name="Château de Fléville")
    scores = {grid_node(i, j, BIG): 1.0 for i in range(BIG) for j in range(BIG) if j > 15}
    return [*views, castle], scores


def test_diverse_order_tries_each_bearing_first():
    g, s, reach = big()
    pois, scores = cluster_and_castle()
    targets = objective_candidates(g, s, reach, pois, BIG_LOOP_M, scores)
    assert ids(targets) == ["v0", "v1", "v2", "v3", "castle"]  # au score seul
    assert ids(diverse_order(targets)) == ["v0", "castle", "v1", "v2", "v3"]


def target(osm_id: str, x: float, y: float, node: int, score: float) -> Target:
    """Cible à (x, y) m de l'origine, cap vu de l'origine."""
    poi = make_poi(osm_id, "viewpoint", x, y)
    return Target(poi, node, score, math.degrees(math.atan2(x, y)) % 360.0)


def test_diverse_order_keeps_one_target_per_approach_node():
    a = target("a", 0, 2000, node=7, score=1.0)
    b = target("b", 2000, 0, node=7, score=1.2)  # même nœud d'approche, plus fort
    c = target("c", -2000, 0, node=8, score=0.5)
    assert ids(diverse_order([a, b, c])) == ["b", "c"]


def test_diverse_order_drops_target_too_close_to_a_kept_one():
    a = target("a", 0, 2000, node=1, score=1.0)
    b = target("b", 300, 2000, node=2, score=0.9)  # à 300 m de a
    c = target("c", 0, 2010 + OBJECTIVE_MIN_GAP_M, node=3, score=0.8)
    assert ids(diverse_order([b, c, a])) == ["a", "c"]


def test_diverse_order_empty():
    assert diverse_order([]) == []


def walk(g: Graph, nodes: list[int]) -> list[Step]:
    path: list[Step] = []
    for a, b in zip(nodes, nodes[1:]):
        for eid, fwd in g.adj[a]:
            e = g.edges[eid]
            if (e.v if fwd else e.u) == b:
                path.append((eid, fwd))
                break
    return path


def row_path() -> tuple[Graph, list[Step]]:
    """Rangée 0 de la grille, de x = 0 à 2 km."""
    g = build_graph(grid_osm(), FlatGrid(100.0))
    return g, walk(g, [grid_node(0, j) for j in range(11)])


def test_pois_seen_km_and_cap():
    g, path = row_path()
    cats = ["artwork", "viewpoint", "peak", "castle", "cave", "worship", "memorial", "tree"]
    pois = [make_poi(f"n{i + 1}", c, 100 + 200 * i, 20) for i, c in enumerate(cats)]
    seen = pois_seen(g, path, pois, objective=pois[0])
    assert len(seen) == POIS_MAX and [s.km for s in seen] == sorted(s.km for s in seen)
    assert sum(s.objective for s in seen) == 1 and seen[0].poi.osm_id == "n1"
    # les deux plus légers (mémorial, puis arbre au poids égal à l'église, id plus grand) sont écartés
    assert {s.poi.osm_id for s in seen} == {"n1", "n2", "n3", "n4", "n5", "n6"}
    assert abs(seen[0].km - 0.1) < 0.01 and abs(seen[-1].km - 1.1) < 0.01


def test_pois_seen_objective_not_on_path_is_absent():
    g, path = row_path()
    near = make_poi("n1", "viewpoint", 500, 20)
    far = make_poi("n2", "castle", 500, 1000)
    seen = pois_seen(g, path, [near, far], objective=far)
    assert [s.poi.osm_id for s in seen] == ["n1"] and not seen[0].objective


def test_poi_far_from_trace_not_seen():
    g, path = row_path()
    pois = [
        make_poi("far", "viewpoint", 1000, 150),
        make_poi("close", "viewpoint", 1000, 90),
        make_poi("area", "castle", 1000, -140, area=True),
    ]
    seen = pois_seen(g, path, pois, objective=None)
    assert {s.poi.osm_id for s in seen} == {"close", "area"}


def test_pois_seen_same_place_kept_once():
    g, path = row_path()
    ruins = make_poi("w1", "ruins", 500, 20, name="Fort du Questel")  # 0,8
    castle = make_poi("n2", "castle", 560, 40, name=" fort du  QUESTEL")  # 1,0 ; à 63 m
    other = make_poi("n3", "castle", 900, 20, name="Fort du Questel")  # à 400 m : autre lieu
    seen = pois_seen(g, path, [ruins, castle, other], objective=None)
    assert [s.poi.osm_id for s in seen] == ["n2", "n3"]


def test_pois_seen_objective_wins_over_heavier_duplicate():
    g, path = row_path()
    ruins = make_poi("w1", "ruins", 500, 20, name="Fort du Questel")
    castle = make_poi("n2", "castle", 520, 30, name="Fort du Questel")
    seen = pois_seen(g, path, [castle, ruins], objective=ruins)
    assert [(s.poi.osm_id, s.objective) for s in seen] == [("w1", True)]


def test_pois_seen_empty():
    g, path = row_path()
    assert pois_seen(g, [], [make_poi("a", "viewpoint", 0, 0)], None) == []
    assert pois_seen(g, path, [], None) == []


# -- nœud d'approche par l'index spatial ----------------------------------------------


def _reference_candidates(graph, start, reach, pois, loop_m, scores):
    """objective_candidates d'avant l'index spatial (nœud le plus proche parmi tous les
    nœuds atteignables, en force brute) : référence du test suivant."""
    import numpy as np

    from coach.parcours.geo import LocalProjection
    from coach.parcours.objectives import (
        AROUND_WEIGHT,
        OBJECTIVE_MAX_SHARE,
        OBJECTIVE_MIN_SHARE,
        _reach_m,
        _usable,
    )
    from coach.parcours.poi import weight

    nodes = [n for n in reach if n in graph.nodes and _usable(graph, n)]
    if not nodes or start not in graph.nodes:
        return []
    proj = LocalProjection(graph.nodes[start])
    coords = np.array([graph.nodes[n] for n in nodes])
    nx, ny = proj.to_xy_np(coords[:, 0], coords[:, 1])
    out = []
    for p in pois:
        px, py = proj.to_xy(p.lat, p.lon)
        straight = math.hypot(px, py)
        if not OBJECTIVE_MIN_SHARE * loop_m <= straight <= OBJECTIVE_MAX_SHARE * loop_m:
            continue
        d = np.hypot(nx - px, ny - py)
        i = int(np.argmin(d))
        if d[i] > _reach_m(p):
            continue
        node = nodes[i]
        score = (
            weight(p) + AROUND_WEIGHT * scores.get(node, 0.0) - (0.0 if p.name else UNNAMED_MALUS)
        )
        out.append(Target(p, node, score, math.degrees(math.atan2(px, py)) % 360.0))
    out.sort(key=lambda t: (-t.score, t.poi.osm_id))
    return out


def test_spatial_index_matches_brute_force_on_real_zone():
    from coach.parcours.graph import component_with, snap
    from coach.parcours.osm import ForestIndex
    from coach.parcours.zone import ZoneStore, request_bbox
    from tests.fixtures.parcours.make_fixture import (
        FIXTURE_DIR,
        FIXTURE_NOW,
        FIXTURE_START,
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
    full = build_graph(osm, elev, ForestIndex(osm.forests))
    start = snap(full, FIXTURE_START)
    g = component_with(full, start)
    reach = _reachable(g, start)
    scores = node_scores(g)
    assert len(osm.pois) > 20
    found = 0
    for loop_m in (2_000, 3_000, 5_000, 8_000, 12_000):
        got = objective_candidates(g, start, reach, osm.pois, loop_m, scores)
        assert got == _reference_candidates(g, start, reach, osm.pois, loop_m, scores)
        found += len(got)
    assert found > 10
