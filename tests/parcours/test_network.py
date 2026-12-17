"""Points de passage et liaisons entre les côtes."""

import gc
import time
from random import Random

import pytest

from coach.parcours import network, search
from coach.parcours.climbs import detect_climbs
from coach.parcours.graph import build_graph
from coach.parcours.models import JobCancelled, TerrainPrefs
from coach.parcours.network import MAX_POINTS, add_repeats, build_network
from coach.parcours.osm import OsmData
from tests.parcours.factories import FlatGrid, ProfileGrid, grid_node, way
from tests.parcours.helpers import (
    CENTER,
    foothill,
    hills,
    loop_req,
    never,
    nodes_of,
    one_hill,
)


def net_of(g, start, req, seconds: float = 30, **kw):
    return build_network(g, start, req, time.monotonic() + seconds, never, Random(1), **kw)


def polls(n: int):
    """Annulation à la n-ième consultation."""
    calls = iter(range(1, 10**9))
    return lambda: next(calls) >= n


def all_legs(net):
    return [leg for legs in (*net.legs.values(), *net.home.values()) for leg in legs]


# -- liaisons ----------------------------------------------------------------------


def test_climb_is_a_leg():
    g = foothill(2800)
    [c] = detect_climbs(g)
    legs = [leg for leg in net_of(g, 1, loop_req(10, d_plus=100)).legs[2] if leg.b == 3]
    assert [leg.path for leg in legs] == [c.steps]


def test_climb_replaces_an_easier_way_up():
    """Une route plate en apparence moins chère contourne la côte : la côte reste prise."""
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (1500, 0)]),
            # La côte : route montant tout droit ; à côté, un sentier un peu plus long.
            way(2, [2, 3], [(1500, 0), (2000, 0)], {"highway": "residential"}),
            way(3, [2, 4], [(1500, 0), (1750, 120)]),
            way(4, [4, 3], [(1750, 120), (2000, 0)]),
        ],
        [],
    )
    g = build_graph(osm, ProfileGrid([0, 1500, 2000], [0, 0, 50]))
    req = loop_req(8, d_plus=100).model_copy(update={"terrain": TerrainPrefs(car_free=False)})
    # Route et sentier montent autant : la côte attendue est la plus raide.
    road = max(detect_climbs(g), key=lambda c: c.grade)
    net = net_of(g, 1, req)
    [leg] = [x for x in net.legs[road.bottom] if x.b == road.top]
    assert leg.path == road.steps == ((1, True),)


def test_legs_are_continuous_and_measured():
    g = hills()
    net = net_of(g, CENTER, loop_req(6, d_plus=150))
    legs = all_legs(net)
    assert len(legs) > 100 and len({leg.id for leg in legs}) == len(legs)
    for n, some in net.legs.items():
        assert all(leg.a == n and leg.b != net.start for leg in some)
    for n, some in net.home.items():
        assert all(leg.a == n and leg.b == net.start for leg in some)
    for leg in legs:
        path = list(leg.path)
        assert nodes_of(g, path, leg.a)[-1] == leg.b
        assert leg.length_m == pytest.approx(search._length(g, path))
        assert leg.up_m == pytest.approx(search._up(g, path))
        assert leg.edges == {e for e, _ in path}


def test_direct_variant_only_when_15_percent_shorter():
    def lengths(trail):
        net = net_of(foothill(trail), 1, loop_req(10, d_plus=100))
        out = [round(leg.length_m, -1) for leg in net.legs[1] if leg.b == 2]
        back = [round(leg.length_m, -1) for leg in net.home[2]]
        return out, back

    assert lengths(2800) == ([2800, 2000], [2800, 2000])
    assert lengths(2200) == ([2200], [2200])


def test_direct_variant_is_not_taken_back_on_a_oneway():
    road = {"highway": "residential", "oneway:foot": "yes"}
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (2000, 0)], road),
            way(2, [1, 4, 2], [(0, 0), (1000, 1000), (2000, 0)]),
            way(3, [2, 3], [(2000, 0), (2300, 0)]),
        ],
        [],
    )
    net = net_of(build_graph(osm, FlatGrid(0)), 1, loop_req(10, d_plus=50), targets=[2])
    assert [round(leg.length_m, -1) for leg in net.legs[1] if leg.b == 2] == [2830, 2000]
    assert [round(leg.length_m, -1) for leg in net.home[2]] == [2830]


def test_home_legs_respect_oneways():
    """Sentier à sens unique vers le point 2 : le retour passe par l'autre chemin."""
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (1000, 0)], {"highway": "path", "oneway:foot": "yes"}),
            way(2, [1, 4, 2], [(0, 0), (500, 400), (1000, 0)]),
            way(3, [2, 3], [(1000, 0), (1300, 0)]),
        ],
        [],
    )
    net = net_of(build_graph(osm, FlatGrid(0)), 1, loop_req(6, d_plus=50), targets=[2])
    assert [round(leg.length_m, -1) for leg in net.home[2]] == [1280]


def test_flat_legs_go_round_the_hills():
    """En Plat, une liaison contourne le relief, quitte à s'allonger un peu."""
    g = hills()
    flat = net_of(g, CENTER, loop_req(6))
    hilly = net_of(g, CENTER, loop_req(6, d_plus=150))

    def climb_rate(net):
        legs = all_legs(net)
        return sum(leg.up_m for leg in legs) / sum(leg.length_m for leg in legs)

    assert climb_rate(flat) < 0.6 * climb_rate(hilly)


# -- points ------------------------------------------------------------------------


def test_targets_are_points_and_points_are_capped():
    net = net_of(hills(), CENTER, loop_req(8, d_plus=300), targets=[grid_node(3, 3)])
    assert CENTER in net.points and grid_node(3, 3) in net.points
    assert len(net.points) == len(set(net.points)) <= MAX_POINTS + 1


def test_hilly_zone_keeps_ordinary_points():
    # Sans eux, seules les boucles les plus hautes seraient possibles.
    g = hills()
    ends = {n for c in detect_climbs(g) for n in (c.bottom, c.top)}
    assert len(set(net_of(g, CENTER, loop_req(6, d_plus=150)).points) - ends) >= 20


def test_points_are_near_enough_to_come_back():
    net = net_of(hills(), CENTER, loop_req(4, d_plus=150))
    assert len(net.points) > 20
    assert all(n in net.home for n in net.points if n != CENTER)


@pytest.mark.parametrize("car_free", [True, False])
def test_road_climb_kept_only_without_car_free(car_free):
    g = foothill(2800, climb_tags={"highway": "residential"})
    req = loop_req(10, d_plus=100).model_copy(update={"terrain": TerrainPrefs(car_free=car_free)})
    assert (3 in net_of(g, 1, req).points) is not car_free


def test_same_seed_same_network():
    g = hills()
    a, b = (net_of(g, CENTER, loop_req(6, d_plus=150)) for _ in range(2))
    assert a.points == b.points
    assert [leg.path for leg in all_legs(a)] == [leg.path for leg in all_legs(b)]


# -- montées refaites ----------------------------------------------------------------


def repeats(g, net, req, seconds: float = 30) -> int:
    return add_repeats(g, net, req, time.monotonic() + seconds, never)


def test_repeat_goes_down_another_way():
    g, req = one_hill(), loop_req(10.5, d_plus=200)
    net = net_of(g, 1, req)
    assert repeats(g, net, req) >= 1
    climb = next(leg for leg in net.legs[1] if leg.b == 2)
    again = next(leg for leg in net.legs[2] if leg.after == climb.id)
    assert (again.a, again.b) == (2, 2) and again.climb == climb.path
    assert again.up_m == pytest.approx(100, rel=0.05)
    assert again.length_m == pytest.approx(2281, rel=0.01)  # descente 1 281 m, montée 1 000 m
    assert nodes_of(g, again.path, 2)[-1] == 2


def test_no_repeat_without_another_way_down():
    g, req = foothill(2800), loop_req(10, d_plus=100)  # la côte 2 → 3 est un cul-de-sac
    assert repeats(g, net_of(g, 1, req), req) == 0


def test_repeats_stop_at_the_deadline_and_when_cancelled():
    g, req = hills(), loop_req(8, d_plus=600)
    net = net_of(g, CENTER, req)
    assert repeats(g, net, req, seconds=-1) == 0
    with pytest.raises(JobCancelled):
        add_repeats(g, net, req, time.monotonic() + 30, lambda: True)
    n = repeats(g, net, req)
    again = [leg for leg in all_legs(net) if leg.after is not None]
    assert n == len(again) > 0
    assert len({leg.a for leg in again}) == n  # une par sommet
    for leg in again:  # de vraies montées, pas des chemins en dents de scie
        down = sum(g.edge_down(eid, fwd) for eid, fwd in leg.climb)
        assert search._up(g, list(leg.climb)) - down >= 0.05 * search._length(g, list(leg.climb))


# -- temps et annulation -----------------------------------------------------------


def test_past_deadline_during_preparation_gives_an_empty_network(monkeypatch):
    """Zone trop longue à préparer : on rend la main aussitôt, sans liaisons."""

    def unexpected(self, keep):
        raise AssertionError("préparation poursuivie après l'échéance")

    monkeypatch.setattr(network._Router, "contracted", unexpected)
    net = net_of(hills(), CENTER, loop_req(6, d_plus=100), seconds=-1)
    assert net.legs == {} and net.home == {}


def test_past_deadline_gives_fewer_legs_and_no_error():
    g = hills()
    net = net_of(g, CENTER, loop_req(6, d_plus=150), seconds=-1)
    full = net_of(g, CENTER, loop_req(6, d_plus=150))
    assert len(all_legs(net)) < len(all_legs(full)) / 2
    assert all(leg.b in net.home for legs in net.legs.values() for leg in legs)


def test_cancelled():
    with pytest.raises(JobCancelled):
        build_network(
            hills(), CENTER, loop_req(6, d_plus=150), time.monotonic() + 30, lambda: True, Random(1)
        )


def test_contraction_keeps_the_best_paths():
    """Les liaisons calculées sur le graphe réduit sont celles du graphe entier."""
    g = hills()
    b = network._Builder(g, CENTER, loop_req(6, d_plus=150), time.monotonic() + 30, never, Random(1))
    b._choose([])
    keep = set(b.net.points)
    small = b.router.contracted(keep)
    assert len(small.ids) < len(b.router.ids)
    for n in b.net.points[:20]:
        a, c = small.tree(n, 2500), b.router.tree(n, 2500)
        for m in keep:
            i, j = small.pos[m], b.router.pos[m]
            assert a.cost[i] == pytest.approx(c.cost[j]) or None in (a.length[i], c.length[j])
            if a.length[i] is not None:
                path = a.path(i)
                assert nodes_of(g, path, n)[-1] == m
                assert a.length[i] == pytest.approx(search._length(g, path))


def test_garbage_collector_is_back_on_even_after_an_error():
    g, req = hills(), loop_req(4, d_plus=150)
    net_of(g, CENTER, req)
    assert gc.isenabled()
    with pytest.raises(JobCancelled):
        build_network(g, CENTER, req, time.monotonic() + 9, polls(2), Random(1))
    assert gc.isenabled()
