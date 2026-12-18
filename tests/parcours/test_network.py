"""Points de passage et liaisons entre les côtes."""

import gc
import time
from random import Random

import pytest

from coach.parcours import network, search
from coach.parcours.climbs import detect_climbs
from coach.parcours.geo import LocalProjection, Sector
from coach.parcours.graph import build_graph
from coach.parcours.models import JobCancelled, TerrainPrefs
from coach.parcours.network import MAX_POINTS, add_repeats, build_network
from coach.parcours.osm import OsmData
from coach.parcours.via import find_vias
from tests.parcours.factories import FlatGrid, ProfileGrid, grid_node, way
from tests.parcours.helpers import (
    BIG,
    BIG_CENTER,
    CENTER,
    big_grid,
    climb_along,
    climb_behind_roads,
    dead_end,
    foothill,
    hills,
    loop_req,
    never,
    nodes_of,
    one_hill,
    step,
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


# -- points imposés et côté choisi ---------------------------------------------------


def node(i: int, j: int) -> int:
    return grid_node(i, j, BIG)


def size(net):
    return len(net.points), sum(map(len, net.legs.values())), sum(map(len, net.home.values()))


@pytest.mark.parametrize("seed", [1, 2])
def test_network_is_unchanged_without_via_nor_side(seed):
    """Valeurs relevées sur la version 1.12.0. À 20 % près : des côtes à égalité se
    départagent au dernier bit, donc autrement d'une machine à l'autre."""

    def build(req):
        return build_network(hills(), CENTER, req, time.monotonic() + 60, never, Random(seed))

    assert size(build(loop_req(6, d_plus=200))) == pytest.approx((68, 2489, 71), rel=0.2)
    assert size(build(loop_req(6))) == pytest.approx((149, 12922, 172), rel=0.2)


@pytest.mark.parametrize("seed", [1, 2])
def test_network_is_unchanged_without_climb(seed):
    """Valeurs relevées sur la version 1.13.0, avec des points imposés et sans côte ; à 20 %
    près, comme au-dessus."""

    def build(req):
        g = hills()
        vias = find_vias(g, CENTER, [grid_node(6, 10), grid_node(13, 8)])
        end = time.monotonic() + 60
        return build_network(g, CENTER, req, end, never, Random(seed), vias=vias)

    assert size(build(loop_req(6, d_plus=200))) == pytest.approx((61, 2128, 64), rel=0.2)
    assert size(build(loop_req(6))) == pytest.approx((142, 12298, 165), rel=0.2)


def test_vias_are_points_even_very_close_to_the_start():
    g = big_grid([way(9999, [node(15, 15), 99], [(3000, 3000), (3080, 3060)]),
                  way(9998, [99, node(16, 15)], [(3080, 3060), (3000, 3200)])])
    vias = find_vias(g, BIG_CENTER, [99])
    net = net_of(g, BIG_CENTER, loop_req(8), vias=vias)
    assert 99 in net.points and net.vias is vias
    assert any(leg.b == 99 for leg in net.legs[BIG_CENTER])  # 100 m
    assert len(net.legs[99]) > 20


def test_far_via_has_a_way_home():
    """Plus loin que la limite de retour des points ordinaires (0,45 × la distance)."""
    g, _ = dead_end(600)
    vias = find_vias(g, BIG_CENTER, [99])  # à 3,4 km
    net = net_of(g, BIG_CENTER, loop_req(7), vias=vias)
    assert net.home[99][0].length_m == pytest.approx(3400, rel=0.01)
    assert all(net.home[n][0].length_m <= 0.45 * 7000 for n in net.points[1:] if n != 99)


def test_way_to_each_via():
    vias = find_vias(big_grid(), BIG_CENTER, [node(15, 20), node(20, 15)])
    net = net_of(big_grid(), BIG_CENTER, loop_req(8), vias=vias)
    to = net.to_via[node(15, 20)]
    assert to[BIG_CENTER] == pytest.approx(1000, rel=0.01) and to[node(15, 20)] == 0
    assert to[node(20, 15)] == pytest.approx(2000, rel=0.01)
    assert set(to) == set(net.points)


def test_sector_limits_points_but_not_vias():
    g, sector = big_grid(), Sector(90, 500)
    vias = find_vias(g, BIG_CENTER, [node(15, 8)])  # à l'ouest
    net = net_of(g, BIG_CENTER, loop_req(8), vias=vias, sector=sector)
    project = LocalProjection(g.nodes[BIG_CENTER])
    outside = [n for n in net.points if not sector.holds(*project.to_xy(*g.nodes[n]))]
    assert outside == [node(15, 8)] and len(net.points) > 30 and net.sector == sector


def two_ways_in():
    """Nœud 99 hors de la grille : sentier de 500 m, ou route de 900 m un peu plus bas."""
    return big_grid([
        way(9999, [node(15, 29), 99], [(5800, 3000), (6300, 3000)]),
        way(9998, [99, 98, node(13, 29)], [(6300, 3000), (6300, 2600), (5800, 2600)],
            {"highway": "residential"}),
    ])


def test_second_way_out_of_a_badly_served_via():
    g = two_ways_in()
    path_edge, _ = step(g, node(15, 29), 99)
    vias = find_vias(g, BIG_CENTER, [99])
    assert not vias.forced
    net = net_of(g, BIG_CENTER, loop_req(9), vias=vias)
    by_path = [leg for leg in net.legs[99] if path_edge in leg.edges]
    by_road = [leg for leg in net.legs[99] if path_edge not in leg.edges]
    assert len(by_path) > 10 and len(by_road) > 10
    assert any(path_edge not in leg.edges for leg in net.home[99])
    # Dans l'autre sens aussi, et toujours mesurées et continues.
    back = [leg for legs in net.legs.values() for leg in legs
            if leg.b == 99 and path_edge not in leg.edges]
    assert len(back) > 10
    for leg in (*by_road, *back, *net.home[99]):
        assert nodes_of(g, leg.path, leg.a)[-1] == leg.b
        assert leg.length_m == pytest.approx(sum(g.edges[e].length_m for e, _ in leg.path))


def test_no_second_way_at_the_end_of_a_dead_end():
    g, _ = dead_end(600)
    net = net_of(g, BIG_CENTER, loop_req(9), vias=find_vias(g, BIG_CENTER, [99]))
    assert len(net.home[99]) == 1


# -- côte imposée --------------------------------------------------------------------

# Côte en baïonnette : du bas au haut, la colonne 6 serait plus courte de 400 m.
BAYONET = [grid_node(10, 6), *(grid_node(i, 7) for i in range(10, 15)), grid_node(14, 6)]


def imposed(start=CENTER, nodes=BAYONET):
    g = hills()
    climb = climb_along(g, nodes)
    return g, climb, find_vias(g, start, [], climb=climb)


@pytest.mark.parametrize("goal", [{"d_plus": 250}, {"mode": "flat"}])
@pytest.mark.parametrize("start", [CENTER, BAYONET[0], BAYONET[-1]], ids=["loin", "bas", "haut"])
def test_imposed_climb_is_the_only_leg_between_its_ends(start, goal):
    g, climb, vias = imposed(start)
    net = net_of(g, start, loop_req(8, **goal), vias=vias)
    ways = [leg.path for leg in all_legs(net) if (leg.a, leg.b) == (climb.bottom, climb.top)]
    assert ways == [climb.steps]


@pytest.mark.parametrize("goal", [{"d_plus": 250}, {"mode": "flat"}])
def test_other_legs_avoid_the_imposed_climb(goal):
    g, climb, vias = imposed()
    net = net_of(g, CENTER, loop_req(8, **goal), vias=vias)
    assert len(vias.avoid) == len(climb.steps)
    # À 400 m au plus de la portée (2,8 km), le contournement n'est plus cherché.
    others = [
        leg for leg in all_legs(net) if leg.path != climb.steps and leg.length_m <= 2000
    ]
    assert len(others) > 100 and not any(leg.edges & vias.avoid for leg in others)


def test_way_to_the_bottom_of_the_climb():
    g, climb, vias = imposed()
    net = net_of(g, CENTER, loop_req(8, d_plus=250), vias=vias)
    assert set(net.to_via) == {climb.bottom}  # le haut ne s'atteint que par la côte
    # 800 m par la rue du centre, mais elle finit sur la côte : on la contourne.
    assert net.to_via[climb.bottom][CENTER] == pytest.approx(1200, rel=0.01)


@pytest.mark.parametrize(("roads", "out", "back"), [(True, [2400, 4000], [2800, 3600]),
                                                     (False, [2400], [2800])])
def test_shortest_way_to_a_far_climb(roads, out, back):
    """Côte derrière une route : la liaison la plus courte, du départ au bas et du haut au
    départ, s'ajoute à celle qu'on préfère, quand elle fait gagner au moins 15 %."""
    g, climb = climb_behind_roads(roads)
    vias = find_vias(g, BIG_CENTER, [], climb=climb)
    net = net_of(g, BIG_CENTER, loop_req(8.5, mode="max"), vias=vias)
    lengths = sorted({round(leg.length_m, -2) for leg in net.legs[BIG_CENTER]
                      if leg.b == climb.bottom})
    assert lengths == out
    assert sorted({round(leg.length_m, -2) for leg in net.home[climb.top]}) == back
