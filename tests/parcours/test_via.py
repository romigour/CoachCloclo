"""Points imposés : accès uniques, et contrôle des aller-retours qu'ils demandent."""

import pytest

from coach.parcours.graph import build_graph
from coach.parcours.models import ElevationGoal, LatLon, RouteRequest
from coach.parcours.orders import Stop
from coach.parcours.search import visits_all
from coach.parcours.trace import SPUR_MAX_M, check
from coach.parcours.via import Vias, find_vias
from tests.parcours.factories import FlatGrid, grid_node, rect_osm, way
from tests.parcours.helpers import (
    BIG,
    BIG_CENTER,
    big_column,
    big_grid,
    big_row,
    climb_along,
    dead_end,
    loop_req,
    walk,
)

U_TURN = "Demi-tour sur le parcours"


def node(i: int, j: int) -> int:
    return grid_node(i, j, BIG)


def length(g, edges) -> float:
    return sum(g.edges[e].length_m for e in edges)


# -- accès uniques -------------------------------------------------------------------


def test_forced_edges_are_the_only_access():
    g, _ = dead_end(600)  # nœud 99 au bout d'un sentier de 600 m
    v = find_vias(g, BIG_CENTER, [99])
    assert v.nodes == (99,)
    assert length(g, v.forced) == pytest.approx(600, rel=1e-2)


def test_no_forced_edge_inside_a_grid():
    assert find_vias(big_grid(), BIG_CENTER, [node(20, 20)]).forced == frozenset()


def test_dead_end_beyond_a_via_is_not_forced():
    g, _ = dead_end(600, stub=True)  # 60 m de sentier au-delà du nœud 99
    assert length(g, find_vias(g, BIG_CENTER, [99]).forced) == pytest.approx(600, rel=1e-2)


def test_access_shared_by_two_vias():
    ways = [
        way(1, [node(15, 29), 90], [(5800, 3000), (6100, 3000)]),
        way(2, [90, 91], [(6100, 3000), (6100, 3200)]),
        way(3, [90, 92], [(6100, 3000), (6100, 2800)]),
    ]
    v = find_vias(big_grid(ways), BIG_CENTER, [91, 92])
    assert length(big_grid(ways), v.forced) == pytest.approx(700, rel=1e-2)


def test_start_at_the_end_of_a_dead_end():
    g, _ = dead_end(600)  # le départ est au bout : le sentier est le seul accès au reste
    assert length(g, find_vias(g, 99, [BIG_CENTER]).forced) == pytest.approx(600, rel=1e-2)


def test_same_place_start_and_end_are_dropped():
    g = big_grid()
    a, b = node(20, 20), node(10, 10)
    assert find_vias(g, BIG_CENTER, [BIG_CENTER, a, a, b]).nodes == (a, b)
    assert find_vias(g, BIG_CENTER, [a, b], end=b).nodes == (a,)
    assert find_vias(g, BIG_CENTER, [BIG_CENTER]) is None
    assert find_vias(g, BIG_CENTER, []) is None


# -- contrôle ------------------------------------------------------------------------


def to_the_edge_and_back(*beyond: int) -> list[int]:
    """Du centre au bord est, détour par les nœuds `beyond`, retour par le sud : 8 km."""
    return [
        *big_row(15, 15, 29),
        *beyond,
        *big_column(29, 14, 10),
        *big_row(10, 28, 15),
        *big_column(15, 11, 15),
    ]


def test_long_dead_end_is_allowed_at_a_via():
    g, _ = dead_end(1500, stub=True)
    path = walk(g, to_the_edge_and_back(99, node(15, 29)))
    free = check(g, path, loop_req(10.6))
    assert free.rejected and U_TURN in free.issues
    c = check(g, path, loop_req(10.6), vias=find_vias(g, BIG_CENTER, [99]))
    assert not c.rejected and c.conforming and c.issues == []
    # L'aller-retour reste affiché dans la part reprise.
    assert c.reused_share == free.reused_share == pytest.approx(1500 / 10600, rel=0.02)


def test_short_spur_is_allowed_at_a_via():
    g = big_grid()
    path = walk(g, [*big_row(15, 15, 22), node(16, 22), *big_row(15, 22, 29),
                    *to_the_edge_and_back()[15:]])
    assert check(g, path, loop_req(8)).rejected
    c = check(g, path, loop_req(8), vias=find_vias(g, BIG_CENTER, [node(16, 22)]))
    assert 200 <= SPUR_MAX_M and not c.rejected and c.reused_share > 0


def test_long_spur_with_another_access_is_rejected():
    g = big_grid()
    path = walk(g, [*big_row(15, 15, 22), node(16, 22), node(17, 22), node(16, 22),
                    *big_row(15, 22, 29), *to_the_edge_and_back()[15:]])
    c = check(g, path, loop_req(8), vias=find_vias(g, BIG_CENTER, [node(17, 22)]))
    assert c.rejected and U_TURN in c.issues


def test_second_u_turn_at_the_same_via_is_rejected():
    g = big_grid()
    spur = [node(16, 22), node(15, 22)]
    path = walk(g, [*big_row(15, 15, 22), *spur, *spur, *big_row(15, 23, 29),
                    *to_the_edge_and_back()[15:]])
    c = check(g, path, loop_req(8), vias=find_vias(g, BIG_CENTER, [node(16, 22)]))
    assert c.rejected and U_TURN in c.issues


def test_u_turn_elsewhere_is_still_rejected():
    g = big_grid()
    path = walk(g, [*big_row(15, 15, 22), node(16, 22), *big_row(15, 22, 29),
                    *to_the_edge_and_back()[15:]])
    c = check(g, path, loop_req(8), vias=find_vias(g, BIG_CENTER, [node(15, 25)]))
    assert c.rejected and U_TURN in c.issues


def test_reuse_elsewhere_still_counts():
    # Carré de 1 km, dont deux côtés refaits : 1 km repris hors de tout point imposé.
    g = build_graph(rect_osm(1000, 1000), FlatGrid(200))
    path = walk(g, [1, 2, 3, 4, 1, 2, 3, 4, 1])
    v = Vias((3,), frozenset())
    c = check(g, path, loop_req(8), vias=v)
    assert c.rejected and "% du parcours repris" in c.issues[0]


def test_forced_access_is_free_only_once():
    """Deux aller-retours au même point au bout d'un long sentier : le second est de trop."""
    g, _ = dead_end(1500)
    there = [99, node(15, 29)]
    v = find_vias(g, BIG_CENTER, [99])
    once = check(g, walk(g, to_the_edge_and_back(*there)), loop_req(10.6), vias=v)
    twice = check(g, walk(g, to_the_edge_and_back(*there, *there)), loop_req(13.6), vias=v)
    assert not once.rejected and twice.rejected


def test_start_trunk_is_not_taken_off_twice():
    """Départ au bout d'un sentier de 600 m, imposé : ses 600 m de retour sont admis, mais ils
    n'usent ni ne doublent les 500 m de tronc admis au départ."""
    g, _ = dead_end(600)
    v = find_vias(g, 99, [BIG_CENTER])
    # Sentier, puis 6 côtés de la rangée (1,2 km) repris au retour : 700 m de trop sur 7,6 km.
    loop = [99, *big_row(15, 29, 23), *big_row(15, 22, 15), *big_column(15, 14, 11),
            *big_row(11, 16, 23), *big_column(23, 12, 15), *big_row(15, 24, 29), 99]
    c = check(g, walk(g, loop), loop_req(8.4), vias=v)
    total = length(g, [e for e, _ in walk(g, loop)])
    assert c.reused_share == pytest.approx((600 + 1200 - 500) / total, rel=0.02)
    assert (1200 - 500) / total < 0.10 < c.reused_share
    assert not c.rejected


def a_to_b(g, end: int) -> RouteRequest:
    lat, lon = g.nodes[end]
    return RouteRequest(
        kind="a_to_b", start=LatLon(lat=45.0, lon=5.0), end=LatLon(lat=lat, lon=lon),
        elevation=ElevationGoal(mode="flat"),
    )


def test_a_to_b_with_vias_tolerates_small_reuse():
    g = big_grid()
    end = node(15, 29)
    straight = walk(g, big_row(15, 15, 29))  # 2,8 km
    path = walk(g, [*big_row(15, 15, 21), node(16, 21), node(16, 20), node(15, 20),
                    *big_row(15, 21, 29)])  # 200 m repris sur 3,6 km
    v = find_vias(g, BIG_CENTER, [node(16, 21)], end=end)
    assert not check(g, straight, a_to_b(g, end)).rejected
    assert check(g, path, a_to_b(g, end)).rejected
    c = check(g, path, a_to_b(g, end), vias=v)
    assert not c.rejected and c.reused_share == pytest.approx(200 / 3600, rel=0.02)


# -- passage par tous les points -----------------------------------------------------


def test_visits_all():
    g = big_grid()
    path = walk(g, big_row(15, 15, 29))
    assert visits_all(g, path, BIG_CENTER, None)
    assert visits_all(g, path, BIG_CENTER, find_vias(g, BIG_CENTER, [node(15, 20), node(15, 29)]))
    off = find_vias(g, BIG_CENTER, [node(15, 20), node(14, 20)])
    assert not visits_all(g, path, BIG_CENTER, off)


# -- côte imposée --------------------------------------------------------------------


def test_climb_ends_are_nodes_and_the_climb_is_one_stop():
    g = big_grid()
    climb = climb_along(g, big_row(20, 18, 22))
    v = find_vias(g, BIG_CENTER, [node(10, 10)], climb=climb)
    assert v.nodes == (node(10, 10), node(20, 18), node(20, 22))
    assert v.stops == (
        Stop(node(10, 10), node(10, 10)),
        Stop(node(20, 18), node(20, 22), climb.length_m),
    )
    assert v.climb is climb and v.avoid == {e for e, _ in climb.steps} and not v.forced


def test_point_on_the_climb_is_not_another_stop():
    g = big_grid()
    points = [node(20, 20), node(20, 18), node(10, 10)]  # au milieu, en bas, ailleurs
    v = find_vias(g, BIG_CENTER, points, climb=climb_along(g, big_row(20, 18, 22)))
    assert v.nodes == (node(20, 20), node(20, 18), node(10, 10), node(20, 22))
    assert [(s.entry, s.exit) for s in v.stops] == [
        (node(10, 10), node(10, 10)),
        (node(20, 18), node(20, 22)),
    ]


@pytest.mark.parametrize("end", [0, -1])
def test_start_at_an_end_of_the_climb_is_not_a_node(end):
    g = big_grid()
    nodes = big_row(20, 18, 22)
    v = find_vias(g, nodes[end], [], climb=climb_along(g, nodes))
    assert v.nodes == (nodes[-1 - end],)
    assert [(s.entry, s.exit) for s in v.stops] == [(nodes[0], nodes[-1])]


def test_climb_in_a_dead_end_is_forced():
    g, _ = dead_end(600)
    climb = climb_along(g, [node(15, 29), 99])
    v = find_vias(g, BIG_CENTER, [], climb=climb)
    assert v.forced == {e for e, _ in climb.steps} and v.avoid == frozenset()


def test_climbs_it_needs_the_whole_climb_upwards():
    g = big_grid()
    up = big_row(20, 18, 22)
    v = find_vias(g, BIG_CENTER, [], climb=climb_along(g, up))

    def climbs(nodes) -> bool:
        return v.climbs_it(walk(g, nodes))

    assert climbs(up) and climbs([*big_row(20, 15, 17), *up, *big_row(20, 23, 25)])
    assert not climbs(up[::-1])
    assert not climbs(up[:3])
    # Les deux moitiés, mais séparées par un détour.
    assert not climbs([*up[:3], node(21, 20), *up[2:]])


def test_visits_all_wants_the_climb_too():
    g = big_grid()
    up = big_row(20, 18, 22)
    v = find_vias(g, up[0], [], climb=climb_along(g, up))
    there_and_back = [*big_column(18, 20, 21), *big_row(21, 19, 22), *up[::-1]]
    assert not visits_all(g, walk(g, there_and_back), up[0], v)  # les deux bouts, pas la côte
    assert visits_all(g, walk(g, there_and_back[::-1]), up[0], v)


def test_no_climb_changes_nothing():
    g, _ = dead_end(600)
    v = find_vias(g, BIG_CENTER, [99, node(10, 10)])
    assert v == Vias((99, node(10, 10)), v.forced)
    assert v.stops == (Stop(99, 99), Stop(node(10, 10), node(10, 10)))
    assert v.climb is None and v.avoid == frozenset() and v.climbs_it([])
