"""Tours par les points imposés : distance minimale, boucles de secours, aller simple."""

import itertools
import time
from random import Random

import pytest

from coach.parcours import tours
from coach.parcours.geo import LocalProjection, Sector, haversine_m
from coach.parcours.graph import build_graph
from coach.parcours.models import ElevationGoal, JobCancelled, LatLon, RouteRequest
from coach.parcours.osm import OsmData
from coach.parcours.search import keeps_side, overlap, visits_all
from coach.parcours.tours import (
    announced_km,
    shortest_tour,
    tour_loops,
    via_overlap_max,
    via_routes,
)
from coach.parcours.via import Vias, find_vias
from tests.parcours.factories import FlatGrid, grid_node, way
from tests.parcours.helpers import (
    BIG,
    BIG_CENTER,
    CENTER,
    big_grid,
    climb_along,
    dead_end,
    hills,
    loop_req,
    never,
    nodes_of,
)


def node(i: int, j: int) -> int:
    return grid_node(i, j, BIG)


def soon(s: float = 20.0) -> float:
    return time.monotonic() + s


def loops(g, start, req, vias=None, sector=None, seconds=20.0, **kw):
    return tour_loops(
        g, start, req, soon(seconds), never, Random(1), vias=vias, sector=sector, **kw
    )


# -- distance minimale ---------------------------------------------------------------


def test_shortest_tour_visits_every_point_whatever_the_order():
    g = big_grid()
    points = [node(15, 22), node(20, 20), node(11, 17)]
    lengths = set()
    for order in itertools.permutations(points):
        path, c = shortest_tour(g, BIG_CENTER, loop_req(8), find_vias(g, BIG_CENTER, order),
                                soon(), never)
        assert set(points) <= set(nodes_of(g, path, BIG_CENTER)) and not c.rejected
        lengths.add(c.distance_km)
    assert len(lengths) == 1


def test_shortest_tour_comes_back_another_way():
    g = big_grid()
    vias = find_vias(g, BIG_CENTER, [node(15, 25)])  # à 2 km à l'est
    _, c = shortest_tour(g, BIG_CENTER, loop_req(8), vias, soon(), never)
    assert c.distance_km == pytest.approx(4.4, abs=0.05)  # deux côtés de plus qu'un aller-retour
    assert c.reused_share <= 0.10


def test_shortest_tour_to_a_dead_end():
    g, _ = dead_end(1500)
    vias = find_vias(g, BIG_CENTER, [99])
    _, c = shortest_tour(g, BIG_CENTER, loop_req(12), vias, soon(), never)
    assert not c.rejected and c.distance_km == pytest.approx(2 * (2.8 + 1.5) + 0.4, abs=0.05)


def crossed_paths():
    """Départ 1, point 4 à 2,8 km. Le plus court chemin (1-2-3-4) prend un bout de chacun des
    deux accès 1-2-4 et 1-3-4 : parti par lui, on ne revient que par un long retour."""
    return build_graph(
        OsmData(
            ways=[
                way(1, [1, 2, 3, 4], [(0, 0), (1400, 100), (1600, -100), (3000, 0)]),
                way(2, [1, 5, 3], [(0, 0), (800, -600), (1600, -100)]),
                way(3, [2, 6, 4], [(1400, 100), (2200, 600), (3000, 0)]),
            ],
            forests=[],
        ),
        FlatGrid(200),
    )


def test_shortest_tour_leaves_the_shortest_path_when_the_loop_gains():
    g = crossed_paths()
    _, c = shortest_tour(g, 1, loop_req(5), find_vias(g, 1, [4]), soon(), never)
    assert c.distance_km == pytest.approx(2 * (1.40 + 1.94), abs=0.05)  # pas 7,26


def test_shortest_tour_when_the_only_other_access_is_long():
    """Reprendre le sentier de 400 m coûte moins que le détour de 2,6 km, même pénalisé,
    mais le contrôle le refuse."""
    edge, back = node(15, BIG - 1), node(10, BIG - 1)
    g = big_grid([
        way(9999, [edge, 99], [(5800, 3000), (6200, 3000)]),
        way(9998, [99, 97, 96, back], [(6200, 3000), (7300, 3000), (7300, 2000), (5800, 2000)]),
    ])
    start = node(15, 23)
    _, c = shortest_tour(g, start, loop_req(5), find_vias(g, start, [99]), soon(), never)
    assert c.distance_km == pytest.approx(1.2 + 3.0 + 3.2, abs=0.05) and c.reused_share == 0


def test_shortest_tour_is_not_refined_when_the_distance_is_enough(monkeypatch):
    """Le temps de recherche va aux boucles, pas à un minimum qui ne servira pas."""
    monkeypatch.setattr(tours._Tours, "tight", lambda *a: pytest.fail("tour raffiné pour rien"))
    g = crossed_paths()
    _, c = shortest_tour(g, 1, loop_req(8), find_vias(g, 1, [4]), soon(), never)
    assert c.distance_km == pytest.approx(7.26, abs=0.05)


def test_shortest_tour_out_of_time_is_still_given(monkeypatch):
    """Beaucoup de points sur une grande carte : un tour un peu trop long vaut mieux que rien."""
    monkeypatch.setattr(tours, "TIGHT_TIME_S", 0.0)
    g, points = big_grid(), [node(15, 22), node(20, 20), node(11, 17)]
    path, c = shortest_tour(g, BIG_CENTER, loop_req(3), find_vias(g, BIG_CENTER, points),
                            soon(), never)
    assert set(points) <= set(nodes_of(g, path, BIG_CENTER)) and not c.rejected


@pytest.mark.parametrize(
    "km, announced",
    [(13.64, 14), (4.6, 4.6), (4.61, 4.7), (17.86, 18), (12.0, 12), (6.01, 6), (2.1, 3)],
)
def test_announced_km(km, announced):
    assert announced_km(km) == pytest.approx(announced)


@pytest.mark.parametrize(
    "cells", [[(10, 17)], [(10, 14), (14, 10)], [(6, 10), (10, 15), (13, 8)]]
)
def test_a_loop_exists_at_the_announced_distance(cells):
    g = hills()
    vias = find_vias(g, CENTER, [grid_node(i, j) for i, j in cells])
    _, c = shortest_tour(g, CENTER, loop_req(6), vias, soon(), never)
    req = loop_req(announced_km(c.distance_km))
    out = loops(g, CENTER, req, vias)
    assert out
    for path, c in out:
        assert not c.rejected and visits_all(g, path, CENTER, vias)
        assert c.distance_km == pytest.approx(req.distance_km, rel=0.05)


def test_a_loop_exists_at_the_announced_distance_out_of_time(monkeypatch):
    """Le minimum vient alors du tour fait une liaison après l'autre : la boucle aussi."""
    monkeypatch.setattr(tours, "TIGHT_TIME_S", 0.0)
    g = hills()
    vias = find_vias(g, CENTER, [grid_node(i, j) for i, j in [(6, 10), (10, 15), (13, 8)]])
    _, c = shortest_tour(g, CENTER, loop_req(3), vias, soon(), never)
    search = tours._TourLoops(
        g, CENTER, loop_req(announced_km(c.distance_km)), soon(), never, Random(1),
        vias, None, (), (), 3,
    )
    monkeypatch.setattr(search, "_with_free_point", lambda: None)
    real = search.tours.join
    # Au plus agréable, le tour est trop long : il ne reste que le plus court.
    monkeypatch.setattr(
        search.tours, "join", lambda stops, taste, *a: real((*stops, *stops[1:]), taste, *a)
        if taste == tours.NICEST else real(stops, taste, *a),
    )
    assert search.run()


# -- boucles de secours --------------------------------------------------------------


def test_free_point_fills_a_long_distance():
    g = big_grid()
    vias = find_vias(g, BIG_CENTER, [node(15, 18)])  # à 600 m
    out = loops(g, BIG_CENTER, loop_req(8), vias)
    assert len(out) >= 3
    for path, c in out:
        assert visits_all(g, path, BIG_CENTER, vias) and not c.rejected
        assert c.distance_km == pytest.approx(8, rel=0.05)


def test_loops_differ_from_each_other_and_from_the_kept_ones():
    g = big_grid()
    vias = find_vias(g, BIG_CENTER, [node(15, 18)])
    first = loops(g, BIG_CENTER, loop_req(8), vias)
    more = loops(g, BIG_CENTER, loop_req(8), vias, kept=first[:2])
    for (a, _), (b, _) in itertools.combinations([*first[:2], *more], 2):
        assert overlap(g, a, b) <= via_overlap_max(vias)
    assert sum(c.conforming for _, c in more) == 1  # il n'en manquait qu'une


def test_overlap_is_wider_from_three_points():
    assert via_overlap_max(None) == 0.5
    assert via_overlap_max(Vias((1, 2), frozenset())) == 0.5
    assert via_overlap_max(Vias((1, 2, 3), frozenset())) == 0.7


def test_sector_without_via():
    g = big_grid()
    sector = Sector(90, 500)
    out = loops(g, BIG_CENTER, loop_req(8), sector=sector)
    assert out
    project = LocalProjection(g.nodes[BIG_CENTER])
    for path, _ in out:
        far = max(nodes_of(g, path, BIG_CENTER),
                  key=lambda n: haversine_m(g.nodes[BIG_CENTER], g.nodes[n]))
        assert sector.holds(*project.to_xy(*g.nodes[far]))


def test_keeps_side():
    g = big_grid()
    vias = find_vias(g, BIG_CENTER, [node(15, 25)])
    path, _ = shortest_tour(g, BIG_CENTER, loop_req(5), vias, soon(), never)
    assert keeps_side(g, path, BIG_CENTER, None)
    assert keeps_side(g, path, BIG_CENTER, Sector(90, 100))
    assert not keeps_side(g, path, BIG_CENTER, Sector(270, 100))
    # Point imposé à l'opposé de la direction : il l'emporte.
    assert keeps_side(g, path, BIG_CENTER, Sector(270, 100), vias)
    assert not keeps_side(
        g, path, BIG_CENTER, Sector(270, 100), find_vias(g, BIG_CENTER, [node(15, 10)])
    )


def test_pois_on_the_way_are_listed():
    g, view = dead_end(600)
    vias = find_vias(g, BIG_CENTER, [99])  # le belvédère est au point imposé
    out = loops(g, BIG_CENTER, loop_req(9), vias, pois=[view])
    assert out and all([s.poi for s in c.pois] == [view] for _, c in out)
    assert all(c.objective is None for _, c in out)


def test_past_deadline_gives_nothing():
    g = big_grid()
    vias = find_vias(g, BIG_CENTER, [node(15, 18)])
    assert loops(g, BIG_CENTER, loop_req(8), vias, seconds=-1) == []


def test_cancel_stops_the_search():
    g = big_grid()
    vias = find_vias(g, BIG_CENTER, [node(15, 18)])
    with pytest.raises(JobCancelled):
        tour_loops(g, BIG_CENTER, loop_req(8), soon(), lambda: True, Random(1), vias=vias)
    with pytest.raises(JobCancelled):
        shortest_tour(g, BIG_CENTER, loop_req(8), vias, soon(), lambda: True)


# -- aller simple --------------------------------------------------------------------


def a_to_b(g, end: int, count: int = 5) -> RouteRequest:
    lat, lon = g.nodes[end]
    return RouteRequest(
        kind="a_to_b", start=LatLon(lat=45.0, lon=5.0), end=LatLon(lat=lat, lon=lon),
        elevation=ElevationGoal(mode="flat"), count=count,
    )


def test_via_routes_take_the_best_order():
    g = big_grid()
    end = node(15, 27)
    vias = find_vias(g, BIG_CENTER, [node(17, 24), node(13, 18)], end=end)  # saisis à l'envers
    out = via_routes(g, BIG_CENTER, end, a_to_b(g, end), soon(), never, vias)
    assert 1 <= len(out) <= 3
    for path, c in out:
        visited = nodes_of(g, path, BIG_CENTER)
        assert visited[-1] == end and visits_all(g, path, BIG_CENTER, vias)
        assert visited.index(node(13, 18)) < visited.index(node(17, 24))
        assert not c.rejected
    assert out[0][1].distance_km == pytest.approx(0.2 * (12 + 8), abs=0.45)
    assert len(via_routes(g, BIG_CENTER, end, a_to_b(g, end, 1), soon(), never, vias)) == 1


def test_via_routes_to_a_dead_end():
    g, _ = dead_end(600)
    end = node(5, 25)
    vias = find_vias(g, BIG_CENTER, [99], end=end)
    out = via_routes(g, BIG_CENTER, end, a_to_b(g, end), soon(), never, vias)
    assert out and all(99 in nodes_of(g, p, BIG_CENTER) for p, _ in out)


# -- côte imposée --------------------------------------------------------------------

# Colonne 6 des collines : 800 m et 120 m de D+ d'un creux à un sommet, à 800 m du centre.
CLIMB = [grid_node(i, 6) for i in range(10, 15)]
BOTTOM, TOP = CLIMB[0], CLIMB[-1]


def on_climb(start: int, points=(), end: int | None = None):
    g = hills()
    climb = climb_along(g, CLIMB)
    assert climb.up_m > 100
    return g, climb, find_vias(g, start, points, end, climb)


def climb_taken_again(g, climb, path) -> float:
    """Longueur (m) de la côte parcourue plus d'une fois."""
    taken = [e for e, _ in path]
    return sum(g.edges[e].length_m for e, _ in climb.steps if taken.count(e) > 1)


def test_shortest_tour_goes_up_the_climb():
    g, climb, vias = on_climb(CENTER)
    path, c = shortest_tour(g, CENTER, loop_req(8), vias, soon(), never)
    assert vias.climbs_it(path) and not c.rejected
    # 800 m jusqu'au bas, 800 m de côte, 1 600 m en biais par la grille.
    assert c.distance_km == pytest.approx(3.2, abs=0.05)


def test_shortest_tour_does_not_go_down_the_climb_first():
    start = grid_node(16, 6)  # au-dessus du haut : le plus court serait de descendre la côte
    g, climb, vias = on_climb(start)
    path, c = shortest_tour(g, start, loop_req(3), vias, soon(), never)
    assert vias.climbs_it(path) and not c.rejected
    assert climb_taken_again(g, climb, path) <= 300


def test_tour_with_a_climb_and_a_point():
    point = grid_node(6, 12)
    g, climb, vias = on_climb(CENTER, [point])
    path, c = shortest_tour(g, CENTER, loop_req(8), vias, soon(), never)
    assert vias.climbs_it(path) and point in nodes_of(g, path, CENTER) and not c.rejected


@pytest.mark.parametrize("where", [0, -1, 2], ids=["bas", "haut", "milieu"])
def test_start_on_the_climb(where):
    start = CLIMB[where]
    g, climb, vias = on_climb(start)
    out = loops(g, start, loop_req(6), vias)
    assert out
    for path, c in out:
        assert vias.climbs_it(path) and not c.rejected
        assert climb_taken_again(g, climb, path) <= 300
        assert c.distance_km == pytest.approx(6, rel=0.05)


@pytest.mark.parametrize("cells", [[], [(6, 12)]])
def test_a_loop_exists_at_the_announced_distance_with_a_climb(cells):
    g, climb, vias = on_climb(CENTER, [grid_node(i, j) for i, j in cells])
    _, c = shortest_tour(g, CENTER, loop_req(3), vias, soon(), never)
    req = loop_req(announced_km(c.distance_km))
    out = loops(g, CENTER, req, vias)
    assert out
    for path, c in out:
        assert visits_all(g, path, CENTER, vias) and not c.rejected
        assert c.distance_km == pytest.approx(req.distance_km, rel=0.05)


def test_free_point_is_never_put_inside_the_climb(monkeypatch):
    g, climb, vias = on_climb(CENTER)
    joined = []
    real = tours._Tours.join
    monkeypatch.setattr(
        tours._Tours, "join", lambda self, stops, *a: joined.append(stops) or real(self, stops, *a)
    )
    out = loops(g, CENTER, loop_req(10), vias)  # bien plus que le tour : il faut l'allonger
    assert out and any(len(stops) == 5 for stops in joined)
    for stops in joined:
        assert stops[stops.index(BOTTOM) + 1] == TOP


def test_overlap_is_wider_when_the_tour_is_tight():
    _, climb, vias = on_climb(CENTER)
    assert via_overlap_max(vias) == 0.5
    assert via_overlap_max(Vias(vias.nodes, vias.forced, climb, tight=True)) == 0.7


def test_a_climb_counts_as_one_point_for_variety():
    # La côte compte pour un point : avec un seul autre, on reste à 50 %, comme pour deux.
    _, _, vias = on_climb(CENTER, [grid_node(6, 12)])
    assert len(vias.nodes) == 3 and via_overlap_max(vias) == 0.5
    _, _, vias = on_climb(CENTER, [grid_node(6, 12), grid_node(16, 12)])
    assert via_overlap_max(vias) == 0.7
    _, _, vias = on_climb(CENTER, [CLIMB[2]])  # posé sur la côte : la monter y passe
    assert via_overlap_max(vias) == 0.5


@pytest.mark.parametrize("end", [grid_node(17, 9), TOP], ids=["ailleurs", "en haut"])
def test_via_routes_go_up_the_climb(end):
    g, climb, vias = on_climb(CENTER, end=end)
    out = via_routes(g, CENTER, end, a_to_b(g, end), soon(), never, vias)
    assert out
    for path, c in out:
        assert vias.climbs_it(path) and nodes_of(g, path, CENTER)[-1] == end and not c.rejected
