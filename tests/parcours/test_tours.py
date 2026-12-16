"""Tours par les points imposés : distance minimale, boucles de secours, aller simple."""

import itertools
import time
from random import Random

import pytest

from coach.parcours.geo import LocalProjection, Sector, haversine_m
from coach.parcours.models import ElevationGoal, JobCancelled, LatLon, RouteRequest
from coach.parcours.search import keeps_side, overlap, visits_all
from coach.parcours.tours import (
    announced_km,
    shortest_tour,
    tour_loops,
    via_overlap_max,
    via_routes,
)
from coach.parcours.via import Vias, find_vias
from tests.parcours.factories import grid_node
from tests.parcours.helpers import (
    BIG,
    BIG_CENTER,
    CENTER,
    big_grid,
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


@pytest.mark.parametrize(
    "km, announced",
    [(13.64, 14), (4.6, 4.6), (4.61, 4.7), (17.86, 18), (12.0, 12), (12.04, 12.1), (2.1, 3)],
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
