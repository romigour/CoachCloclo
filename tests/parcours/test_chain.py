"""Enchaînement des liaisons en boucles."""

import math
import time
from itertools import combinations
from random import Random
from statistics import median
from types import SimpleNamespace

import pytest

from coach.parcours import chain
from coach.parcours.appeal import node_scores
from coach.parcours.chain import chain_loops
from coach.parcours.geo import LocalProjection, Sector
from coach.parcours.models import JobCancelled
from coach.parcours.network import add_repeats, build_network
from coach.parcours.objectives import diverse_order, objective_candidates
from coach.parcours.search import (
    LOOP_OVERLAP_MAX,
    _reachable,
    overlap,
    search_loops,
    spur_length,
)
from coach.parcours.via import find_vias
from tests.parcours.factories import grid_node, make_poi, way
from tests.parcours.helpers import (
    BIG,
    BIG_CENTER,
    CENTER,
    VIEW,
    big_grid,
    climb_along,
    climb_behind_roads,
    dead_end,
    far_hills,
    hills,
    loop_req,
    never,
    nodes_of,
    one_hill,
)


def run(g, start, req, pois=(), *, pool=10, seconds=30.0, cancelled=never, **kw):
    """Réseau puis enchaînement, objectifs compris, avec la graine 1."""
    pois = list(pois)
    found = objective_candidates(
        g, start, _reachable(g, start), pois, req.distance_km * 1000, node_scores(g)
    )
    targets = {t.node: t for t in diverse_order(found)}
    rng = Random(1)
    net = build_network(g, start, req, time.monotonic() + 30, never, rng, list(targets))
    end = time.monotonic() + seconds
    return chain_loops(g, net, req, targets, pois, rng, end, cancelled, pool=pool, **kw)


def ups(cands):
    return [c.d_plus_m for _, c in cands]


def circle(g, req):
    return search_loops(g, CENTER, req, time.monotonic() + 8, never, Random(1))


# -- dénivelé ----------------------------------------------------------------------


def test_target_met_on_hills():
    g = hills(60, 1600)
    res = run(g, CENTER, loop_req(8, d_plus=500))
    assert len(res.conforming) >= 3
    for path, c in res.conforming:
        assert c.conforming and abs(c.d_plus_m - 500) <= 75
        assert c.distance_km == pytest.approx(8, rel=0.05) and c.reused_share <= 0.10
        assert nodes_of(g, path, CENTER)[-1] == CENTER


@pytest.mark.parametrize(("height", "km", "target"), [(60, 8, 500), (60, 8, 400), (40, 8, 300)])
def test_loops_come_close_to_the_target(height, km, target):
    """La tolérance n'est pas la cible : les boucles entourent le D+ demandé."""
    found = ups(run(hills(height, 1600), CENTER, loop_req(km, d_plus=target), pool=5).conforming)
    assert len(found) == 5
    assert median(abs(up - target) for up in found) <= 0.04 * target


@pytest.mark.parametrize(("beam", "km", "target"), [(200, 8, 250), (100, 10, 450)])
def test_flat_way_home_is_counted(monkeypatch, beam, km, target):
    """Départ en plaine, collines à 2 km : le retour plat est prévu dès les montées, même
    quand la recherche ne garde que peu de suites (comme en ville).

    Mesuré sur plusieurs grilles à peine différentes : deux côtes de mêmes bouts ont le même
    D+, au dernier bit près, et leur ordre change d'une machine à l'autre. Sur une seule
    grille, l'écart dépendrait de ce départage."""
    monkeypatch.setattr(chain, "BEAM", beam)
    req, grids = loop_req(km, d_plus=target), 8
    found = [
        up
        for seed in range(grids)
        for up in ups(run(far_hills(2000, wobble=seed), grid_node(10, 0), req, pool=5).conforming)
    ]
    assert len(found) >= 2 * grids
    assert median(abs(up - target) for up in found) <= 0.05 * target


def test_low_target_met_on_hills():
    assert len(run(hills(40, 1600), CENTER, loop_req(6, d_plus=150)).conforming) >= 3


def test_max_climbs_more_than_circle_search():
    g, req = hills(60, 1600), loop_req(6, mode="max")
    assert max(ups(run(g, CENTER, req).conforming)) > max(ups(circle(g, req)))


def test_flat_stays_as_flat_as_circle_search():
    g, req = hills(40, 1200), loop_req(6, mode="flat")
    assert min(ups(run(g, CENTER, req).conforming)) <= min(ups(circle(g, req)))


def test_unreachable_target_gives_near_loops():
    res = run(hills(40, 1600), CENTER, loop_req(8, d_plus=600))
    assert res.conforming == [] and res.near
    assert all(not c.conforming and not c.rejected for _, c in res.near)
    assert all(c.distance_km == pytest.approx(8, rel=0.05) for _, c in res.near)
    gaps = [600 - up for up in ups(res.near)]
    assert gaps == sorted(gaps) and res.near[0][1].d_plus_m >= 370


def test_refused_loop_is_not_tried_again(monkeypatch):
    """Plusieurs suites de liaisons donnent la même boucle : refusée une fois, elle ne prend
    pas la place des suivantes."""
    tried = []

    def refuse(self, loop, others=()):
        tried.append(frozenset(step for leg in loop.legs for step in leg.path))

    monkeypatch.setattr(chain._Picker, "_control", refuse)
    assert run(hills(40, 1600), CENTER, loop_req(8, d_plus=600)).near == []
    assert len(tried) == len(set(tried)) == chain.NEAR_CHECKS


@pytest.mark.parametrize("target", [900, 1500])
def test_out_of_reach_target_climbs_like_max(monkeypatch, target):
    """Demande impossible : « au mieux » doit approcher ce que trouve le mode « max », même
    quand la recherche ne garde que peu de suites (comme en ville).

    Avec si peu de suites, la part atteinte varie de 0,8 à 1,1 selon le départage des chemins
    égaux, différent d'une machine à l'autre ; un retard compté en mètres donne au plus 0,5."""
    monkeypatch.setattr(chain, "BEAM", 100)
    g, start = far_hills(2000), grid_node(10, 0)
    best = max(ups(run(g, start, loop_req(10, mode="max")).conforming))
    near = ups(run(g, start, loop_req(10, d_plus=target)).near)
    assert near and max(near) >= 0.7 * best


def test_no_near_loops_when_enough_conform():
    assert run(hills(60, 1600), CENTER, loop_req(8, d_plus=500)).near == []


# -- variété, reproductibilité, temps ----------------------------------------------


def test_loops_are_distinct_also_from_kept():
    g, req = hills(60, 1600), loop_req(8, d_plus=500)
    first = run(g, CENTER, req).conforming
    more = run(g, CENTER, req, kept=first[:2]).conforming
    assert more and not any(p == q for p, _ in first[:2] for q, _ in more)
    both = first[:2] + more
    assert all(overlap(g, a, b) <= 0.5 for (a, _), (b, _) in combinations(both, 2))


def test_pool_counts_kept_loops():
    g, req = hills(60, 1600), loop_req(8, d_plus=500)
    first = run(g, CENTER, req).conforming[:2]
    assert len(run(g, CENTER, req, pool=3, kept=first).conforming) == 1


def test_same_seed_same_loops():
    g, req = hills(60, 1600), loop_req(8, d_plus=500)
    a, b = (run(g, CENTER, req).conforming for _ in range(2))
    assert [p for p, _ in a] == [p for p, _ in b]


def test_cancelled():
    with pytest.raises(JobCancelled):
        run(hills(), CENTER, loop_req(8, d_plus=500), cancelled=lambda: True)


def test_cancelled_during_controls():
    calls = []

    def cancelled():
        calls.append(1)
        return len(calls) > 30

    with pytest.raises(JobCancelled):
        run(hills(), CENTER, loop_req(8, d_plus=500), cancelled=cancelled, pool=1000)


def test_fruitless_controls_stop_early(monkeypatch):
    """Boucles toutes refusées : on rend la main à la recherche en cercle."""
    monkeypatch.setattr(chain, "PICK_STALL_S", 0.3)

    def refuse(self, loop, others=()):
        time.sleep(0.01)

    monkeypatch.setattr(chain._Picker, "_control", refuse)
    g, req = hills(40, 1200), loop_req(6, mode="flat")
    net = build_network(g, CENTER, req, time.monotonic() + 30, never, Random(1))
    begin = time.monotonic()
    res = chain_loops(g, net, req, {}, [], Random(1), begin + 30, never, pool=10)
    assert res.conforming == [] and time.monotonic() - begin < 6


def test_loops_already_controlled_are_kept_at_the_deadline(monkeypatch):
    """Échéance passée pendant les premiers contrôles : leurs boucles conformes restent, sauf
    celles qui ressemblent à une autre."""
    g, req = hills(60, 1600), loop_req(8, d_plus=500)
    real, good = chain._Picker._control, []

    def slow(self, loop, others=()):
        cand = real(self, loop, others)
        time.sleep(1)
        if cand is not None and cand[1].conforming:
            good.append(cand)
        return cand

    monkeypatch.setattr(chain._Picker, "_control", slow)
    monkeypatch.setattr(chain, "BEAM", 300)
    monkeypatch.setattr(chain, "BEAM_TIME_SHARE", 0.5)
    net = build_network(g, CENTER, req, time.monotonic() + 30, never, Random(1))
    end = time.monotonic() + 2
    res = chain_loops(g, net, req, {}, [], Random(1), end, never, pool=10)
    kept = [path for path, _ in res.conforming]
    assert good and kept
    assert all(any(overlap(g, p, q) > LOOP_OVERLAP_MAX for q in kept) for p, _ in good)


@pytest.mark.parametrize(
    ("imposed", "per_round", "rounds"),
    [("via", 1, 60), ("via", 0, 80), ("sector", 0, 80), (None, 0, 60)],
)
def test_chaining_goes_on_while_few_loops_are_closed(monkeypatch, imposed, per_round, rounds):
    """60 % du temps pour enchaîner ; avec des points ou un côté imposés, 80 % si presque
    rien n'est encore fermé. Sans eux, rien ne change."""
    now, done = [0.0], []

    def extend(self, chains):
        now[0] += 1
        done.append(now[0])
        self.loops += [SimpleNamespace(goal=None)] * per_round
        return chains

    g = hills(60, 1600)
    req = loop_req(8, d_plus=500)
    sides = {
        "via": {"vias": find_vias(g, CENTER, [grid_node(6, 10)])},
        "sector": {"sector": Sector(90, 500)},
        None: {},
    }
    net = build_network(
        g, CENTER, req, time.monotonic() + 30, never, Random(1), **sides[imposed]
    )
    monkeypatch.setattr(chain, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(chain._Beam, "_extend", extend)
    monkeypatch.setattr(chain._Beam, "_close", lambda self, chain: None)
    monkeypatch.setattr(chain, "_Picker", lambda *a: SimpleNamespace(
        retained=[], pick=lambda loops, end: None, pick_near=lambda loops: None, result=list
    ))
    chain_loops(g, net, req, {}, [], Random(1), 100.0, never, pool=10)
    assert len(done) == rounds


def test_past_deadline_returns_quickly():
    start = time.monotonic()
    res = run(hills(), CENTER, loop_req(8, d_plus=500), seconds=-1)
    assert res.conforming == res.near == []
    assert time.monotonic() - start < 5


# -- objectifs ---------------------------------------------------------------------


def test_loop_goes_through_the_objective():
    res = run(big_grid(), BIG_CENTER, loop_req(8), [VIEW])
    with_view = [c for _, c in res.conforming if c.objective is not None]
    assert [c.objective for c in with_view] == [VIEW]
    assert [seen.poi for seen in with_view[0].pois if seen.objective] == [VIEW]
    assert any(c.objective is None for _, c in res.conforming)


def test_at_most_one_loop_per_objective():
    views = [
        make_poi("n10", "viewpoint", 3000, 5000),  # nord
        make_poi("n11", "viewpoint", 4732, 2000),  # sud-est
        make_poi("n12", "viewpoint", 1268, 2000),  # sud-ouest
    ]
    res = run(big_grid(), BIG_CENTER, loop_req(8), views)
    names = [c.objective.osm_id for _, c in res.conforming if c.objective is not None]
    assert sorted(names) == ["n10", "n11", "n12"]


def test_short_way_to_the_objective_and_back():
    g, poi = dead_end(200, stub=True)
    start = grid_node(15, 18, BIG)
    res = run(g, start, loop_req(8), [poi])
    [(path, c)] = [x for x in res.conforming if x[1].objective is not None]
    assert c.conforming and 0 < spur_length(g, path, 99) <= 300


def test_objective_at_the_end_of_a_long_dead_end_is_dropped():
    g, poi = dead_end(450)
    res = run(g, grid_node(15, 18, BIG), loop_req(8), [poi])
    assert res.conforming and all(c.objective is None for _, c in res.conforming)


# -- montées refaites ----------------------------------------------------------------


def one_hill_run(redo: bool):
    g, req, rng = one_hill(), loop_req(10.5, d_plus=200), Random(1)
    end = time.monotonic() + 30
    net = build_network(g, 1, req, end, never, rng)
    assert add_repeats(g, net, req, end, never) >= 1
    return chain_loops(g, net, req, {}, [], rng, end, never, pool=5, redo=redo)


def test_hill_climbed_twice_meets_target():
    res = one_hill_run(redo=True)
    assert res.conforming
    _, c = res.conforming[0]
    assert c.repeated_climbs == [("Chemin du Mont", 2)]
    assert 0.10 < c.reused_share <= 0.25 and abs(c.d_plus_m - 200) <= 30


def test_without_repeat_the_target_is_out_of_reach():
    res = one_hill_run(redo=False)
    assert res.conforming == []
    assert all(c.repeated_climbs == [] for _, c in res.near)


def test_redo_gives_only_loops_with_a_repeated_climb():
    g, req, rng = hills(60, 1600), loop_req(8, d_plus=500), Random(1)
    end = time.monotonic() + 30
    net = build_network(g, CENTER, req, end, never, rng)
    add_repeats(g, net, req, end, never)
    res = chain_loops(g, net, req, {}, [], rng, end, never, pool=5, redo=True)
    assert res.conforming
    for _, c in res.conforming:
        assert c.repeated_climbs and all(times == 2 for _, times in c.repeated_climbs)
        assert c.reused_share <= 0.25


# -- points imposés et côté choisi ---------------------------------------------------


def node(i: int, j: int) -> int:
    return grid_node(i, j, BIG)


def run_with(g, start, req, via=(), sector=None, *, climb=None, pool=5, seed=1, **kw):
    vias = find_vias(g, start, via, climb=climb)
    rng = Random(seed)
    net = build_network(g, start, req, time.monotonic() + 30, never, rng, vias=vias, sector=sector)
    return chain_loops(g, net, req, {}, [], rng, time.monotonic() + 30, never, pool=pool, **kw)


@pytest.mark.parametrize(
    "cells",
    [[(6, 10)], [(6, 10), (10, 15), (13, 8)], [(13, 8), (6, 10), (10, 15)]],
)
def test_every_loop_visits_every_via(cells):
    g, via = hills(), [grid_node(i, j) for i, j in cells]
    res = run_with(g, CENTER, loop_req(8, d_plus=350), via)
    assert len(res.conforming) >= 3
    for path, c in res.conforming + res.near:
        assert set(via) <= set(nodes_of(g, path, CENTER)) and not c.rejected


def test_via_passed_in_the_middle_of_a_leg_counts():
    """Deux points sur le même chemin : le second est vu en allant au premier."""
    g, via = big_grid(), [node(15, 22), node(15, 20)]
    res = run_with(g, BIG_CENTER, loop_req(8), via)
    assert len(res.conforming) >= 3


def test_dead_end_via_gives_loops():
    g, _ = dead_end(600)
    res = run_with(g, BIG_CENTER, loop_req(10), [99])
    assert len(res.conforming) >= 2
    for path, c in res.conforming:
        assert 99 in nodes_of(g, path, BIG_CENTER) and c.reused_share >= 0.05


def test_badly_served_via_gives_loops():
    """Un seul bon chemin vers le point : la boucle revient par l'autre accès."""
    g = big_grid([
        way(9999, [node(15, 29), 99], [(5800, 3000), (6300, 3000)]),
        way(9998, [99, 98, node(13, 29)], [(6300, 3000), (6300, 2600), (5800, 2600)],
            {"highway": "residential"}),
    ])
    assert len(run_with(g, BIG_CENTER, loop_req(9), [99]).conforming) >= 2


def test_loops_of_three_vias_may_look_more_alike():
    g, via = big_grid(), [node(15, 20), node(19, 18), node(18, 13)]
    res = run_with(g, BIG_CENTER, loop_req(6), via)
    assert len(res.conforming) >= 3
    worst = max(overlap(g, a, b) for (a, _), (b, _) in combinations(res.conforming, 2))
    assert worst <= 0.7


@pytest.mark.parametrize("bearing", [0, 90, 180, 270])
def test_farthest_node_is_on_the_chosen_side(bearing):
    g, sector = big_grid(), Sector(bearing, 500)
    res = run_with(g, BIG_CENTER, loop_req(8), sector=sector)
    assert len(res.conforming) >= 3
    project = LocalProjection(g.nodes[BIG_CENTER])
    for path, _ in res.conforming:
        x, y = max((project.to_xy(*g.nodes[n]) for n in nodes_of(g, path, BIG_CENTER)),
                   key=lambda p: math.hypot(*p))
        assert sector.holds(x, y)


def test_via_too_far_gives_nothing():
    g = big_grid()
    res = run_with(g, BIG_CENTER, loop_req(3), [node(15, 25)])  # 2 km à l'aller
    assert res.conforming == [] and res.near == []


# -- côte imposée --------------------------------------------------------------------

# Colonne 6 des collines : 800 m et 120 m de D+, à 800 m du centre.
CLIMB = [grid_node(i, 6) for i in range(10, 15)]


def goes_up(climb, path) -> bool:
    steps, n = list(climb.steps), len(climb.steps)
    return any(path[i : i + n] == steps for i in range(len(path)))


@pytest.mark.parametrize("goal", [{"d_plus": 300}, {"mode": "max"}, {"mode": "flat"}])
def test_every_loop_goes_up_the_climb(goal):
    g = hills()
    climb = climb_along(g, CLIMB)
    res = run_with(g, CENTER, loop_req(8, **goal), climb=climb)
    assert len(res.conforming) >= 2
    for path, c in res.conforming + res.near:
        assert goes_up(climb, path) and not c.rejected


def test_climb_and_points():
    g, via = hills(), [grid_node(6, 12), grid_node(12, 6)]  # le second est sur la côte
    climb = climb_along(g, CLIMB)
    res = run_with(g, CENTER, loop_req(9, d_plus=400), via, climb=climb)
    assert res.conforming
    for path, _ in res.conforming:
        assert goes_up(climb, path) and set(via) <= set(nodes_of(g, path, CENTER))


@pytest.mark.parametrize("where", [0, -1, 2], ids=["bas", "haut", "milieu"])
def test_start_on_the_climb(where):
    g = hills()
    climb = climb_along(g, CLIMB)
    res = run_with(g, CLIMB[where], loop_req(8, d_plus=350), climb=climb)
    assert res.conforming
    for path, c in res.conforming:
        assert goes_up(climb, path) and not c.rejected


def test_climb_in_a_dead_end():
    """Le seul retour est la côte elle-même : elle est redescendue."""
    g, _ = dead_end(600)
    climb = climb_along(g, [node(15, 29), 99])
    res = run_with(g, BIG_CENTER, loop_req(10), climb=climb)
    assert res.conforming and all(goes_up(climb, path) for path, _ in res.conforming)


@pytest.mark.parametrize("seed", [1, 2])
def test_far_climb_behind_a_road(seed):
    """Les liaisons qu'on préfère contournent la route : par elles, le plus court tour fait
    déjà la distance demandée (8,4 km pour 8,5), et la recherche ne trouvait qu'une boucle.
    Le plus court chemin (6 km en tout) laisse la place d'en trouver au moins trois."""
    g, climb = climb_behind_roads()
    res = run_with(g, BIG_CENTER, loop_req(8.5, mode="max"), climb=climb, seed=seed)
    assert len(res.conforming) >= 3
    for path, c in res.conforming:
        assert goes_up(climb, path) and not c.rejected


def served(monkeypatch, g, vias) -> list[list[tuple[float, bool]]]:
    """(longueur, tout est vu) des suites servies par chaque appel de `_options`, quand leur
    valeur est leur longueur."""
    out = []
    real = chain._Beam._options

    def options(self, chains):
        found = list(real(self, chains))
        out.append([
            (length, c.seen | self.legs.seen(leg) == self.legs.every)
            for c, leg, length, _, _ in found
        ])
        return iter(found)

    monkeypatch.setattr(chain._Beam, "_value", lambda self, leg, length, up, cost: length)
    monkeypatch.setattr(chain._Beam, "_options", options)
    monkeypatch.setattr(chain, "BEAM", 60)
    rng, req = Random(1), loop_req(8, d_plus=300)
    net = build_network(g, CENTER, req, time.monotonic() + 30, never, rng, vias=vias)
    chain_loops(g, net, req, {}, [], rng, time.monotonic() + 30, never, pool=5)
    return out


@pytest.mark.parametrize("cells", [[], [(6, 10), (13, 8)]])
def test_chains_are_served_by_value_without_climb(monkeypatch, cells):
    g = hills()
    rounds = served(monkeypatch, g, find_vias(g, CENTER, [grid_node(i, j) for i, j in cells]))
    assert len(rounds) > 2
    for lengths in ([length for length, _ in r] for r in rounds):
        assert lengths == sorted(lengths)


def test_chains_with_the_climb_keep_their_place(monkeypatch):
    """Les suites qui ont monté la côte, plus longues donc moins bonnes ici, sont servies en
    alternance avec les autres : jamais évincées. Dans chaque groupe, la meilleure d'abord."""
    g = hills()
    rounds = served(monkeypatch, g, find_vias(g, CENTER, [], climb=climb_along(g, CLIMB)))
    mixed = [r for r in rounds if 5 <= sum(up for _, up in r) <= len(r) - 5]
    assert mixed
    for r in mixed:
        assert sum(up for _, up in r[:10]) == 5
        for side in (True, False):
            lengths = [length for length, up in r if up is side]
            assert lengths == sorted(lengths)
