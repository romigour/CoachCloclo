import pytest

from coach.parcours.graph import build_graph
from coach.parcours.interest import (
    POI_SCORE_CAP,
    W_APPEAL,
    W_CAR_FREE,
    W_POI,
    W_ZIGZAG,
    interest_score,
    zigzags_per_km,
)
from coach.parcours.poi import Poi, PoiSeen, weight
from coach.parcours.trace import Check
from coach.parcours.osm import OsmData
from tests.parcours.factories import FlatGrid, grid_node, grid_osm, way


def stub(**kw) -> Check:
    base = dict(
        distance_km=6.0,
        d_plus_m=100,
        d_minus_m=100,
        reused_share=0.0,
        car_free_share=0.0,
        forest_share=0.0,
        u_turns=0,
        forbidden=0,
        conforming=True,
        rejected=False,
    )
    base.update(kw)
    return Check(**base)


def poi(osm_id: str, category="viewpoint", notable=False) -> Poi:
    return Poi(osm_id, category, None, 45.0, 5.0, notable, False)


def seen(p: Poi, objective=False) -> PoiSeen:
    return PoiSeen(p, 1.0, objective)


G = build_graph(grid_osm(20, 200), FlatGrid(200))


def walk(cells: list[tuple[int, int]]):
    """Pas du chemin passant par les cellules (rangée, colonne) de la grille."""
    steps = []
    for (i1, j1), (i2, j2) in zip(cells, cells[1:]):
        a, b = grid_node(i1, j1), grid_node(i2, j2)
        for e in G.edges:
            if (e.u, e.v) == (a, b):
                steps.append((e.id, True))
                break
            if (e.u, e.v) == (b, a):
                steps.append((e.id, False))
                break
        else:
            raise AssertionError(f"pas d'arête {a}-{b}")
    return steps


def test_straight_path_has_no_zigzag():
    path = walk([(0, j) for j in range(8)])
    assert zigzags_per_km(G, path) == 0.0


def test_empty_path_has_no_zigzag():
    assert zigzags_per_km(G, []) == 0.0


def test_zigzags_counts_sharp_turns_at_junctions():
    # Escalier de 4 virages à 90° sur 8 arêtes de 200 m (1,6 km).
    cells = [(0, 0), (0, 1), (1, 1), (1, 2), (2, 2), (2, 3), (2, 4), (2, 5), (2, 6)]
    assert zigzags_per_km(G, walk(cells)) == pytest.approx(4 / 1.6, rel=1e-3)


def test_turn_at_degree_two_node_is_ignored():
    # L'angle d'un tracé qui ne passe pas par une intersection ne compte pas :
    # coin de la grille 20 × 20 en (0, 0) est de degré 2.
    path = walk([(0, 1), (0, 0), (1, 0)])
    assert zigzags_per_km(G, path) == 0.0


def test_interest_score_weights():
    c = stub(appeal_share=0.5, car_free_share=1.0, zigzags_per_km=2.0)
    assert interest_score(c) == pytest.approx(0.5 * W_APPEAL + W_CAR_FREE - 2 * W_ZIGZAG)


def test_interest_score_counts_seen_pois_and_objective_once():
    objective = poi("n1")
    other = poi("n2", "worship")
    c = stub(objective=objective, pois=[seen(objective, True), seen(other)])
    expected = W_POI * (weight(objective) + weight(other))
    assert interest_score(c) == pytest.approx(expected)


def test_interest_score_adds_objective_missing_from_seen():
    objective = poi("n1")
    assert interest_score(stub(objective=objective)) == pytest.approx(
        W_POI * weight(objective)
    )


def test_interest_score_caps_pois():
    many = [seen(poi(f"n{i}", "castle", notable=True)) for i in range(10)]
    assert interest_score(stub(pois=many)) == pytest.approx(W_POI * POI_SCORE_CAP)


def test_turn_at_junction_with_one_way_edge_is_counted():
    # Nœud 2 : deux tronçons ordinaires et un sens unique (4 -> 2) absent de `adj`
    # côté 2 ; le virage de 90° du sens unique vers l'est compte tout de même.
    ways = [
        way(1, [1, 2], [(0, 0), (200, 0)]),
        way(2, [2, 3], [(200, 0), (400, 0)]),
        way(3, [4, 2], [(200, 200), (200, 0)], {"highway": "path", "oneway:foot": "yes"}),
    ]
    g = build_graph(OsmData(ways, []), FlatGrid(200))
    assert g.edges[2].oneway
    assert len({eid for eid, _ in g.adj[2]}) == 2
    assert zigzags_per_km(g, [(2, True), (1, True)]) == pytest.approx(1 / 0.4, rel=1e-3)
