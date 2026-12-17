"""Ordres de passage les plus courts."""

import itertools
import math
import random

import pytest

from coach.parcours.orders import Stop, best_orders, best_stops


def scene(n: int, seed: int = 1):
    """Départ 0, arrivée −1 et points 1 à n tirés au sort dans un carré."""
    rng = random.Random(seed)
    at = {i: (rng.random(), rng.random()) for i in (*range(n + 1), -1)}
    return {(a, b): math.dist(at[a], at[b]) for a in at for b in at}


def every_order(dist, start, nodes, end):
    out = []
    for order in itertools.permutations(nodes):
        if start == end and order > order[::-1]:
            continue  # une boucle et son inverse n'en font qu'une
        stops = (start, *order, end)
        out.append(sum(dist[a, b] for a, b in zip(stops, stops[1:])))
    return sorted(out)


@pytest.mark.parametrize("end", [0, -1])
def test_best_orders_are_exact(end):
    dist, nodes = scene(6), [1, 2, 3, 4, 5, 6]
    found = best_orders(dist, 0, nodes, end, 3)
    assert [length for length, _ in found] == pytest.approx(every_order(dist, 0, nodes, end)[:3])
    for length, order in found:
        stops = (0, *order, end)
        assert sorted(order) == nodes
        assert length == pytest.approx(sum(dist[a, b] for a, b in zip(stops, stops[1:])))


def test_reverse_loop_counts_once():
    found = best_orders(scene(3), 0, [1, 2, 3], 0, 10)
    assert len(found) == 3  # 3! / 2
    assert all(order[::-1] not in [o for _, o in found] for _, order in found)


def test_few_points():
    dist = scene(1)
    assert best_orders(dist, 0, [], 0) == [(0.0, ())]
    assert best_orders(dist, 0, [], -1) == [(dist[0, -1], ())]
    assert best_orders(dist, 0, [1], 0) == [(pytest.approx(2 * dist[0, 1]), (1,))]


def test_unreachable_point_gives_no_order():
    dist = scene(2)
    for a in (0, 1):
        dist[a, 2] = math.inf
    assert best_orders(dist, 0, [1, 2], 0) == []


# -- arrêts à deux bouts -------------------------------------------------------------


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("end", [0, -1])
def test_stops_without_climb_give_the_same_orders(seed, end):
    dist, nodes = scene(5, seed), [1, 2, 3, 4, 5]
    orders = best_orders(dist, 0, nodes, end, 3)
    found = best_stops(dist, 0, [Stop(n, n) for n in nodes], end, 3)
    assert found == [(length, (0, *order, end)) for length, order in orders]


def brute_force(dist, start, stops, end):
    """Longueurs de tous les ordres, chaque arrêt pris de l'entrée à la sortie."""
    out = []
    for order in itertools.permutations(stops):
        at, total = start, 0.0
        for stop in order:
            total += dist[at, stop.entry] + stop.inner
            at = stop.exit
        out.append(total + dist[at, end])
    return sorted(out)


@pytest.mark.parametrize("end", [0, -1])
def test_climb_is_entered_at_the_bottom(end):
    dist = scene(5)
    stops = [Stop(1, 1), Stop(2, 2), Stop(3, 3), Stop(4, 5, 0.7)]
    found = best_stops(dist, 0, stops, end, 3)
    assert [length for length, _ in found] == pytest.approx(brute_force(dist, 0, stops, end)[:3])
    for _, nodes in found:
        assert nodes[0] == 0 and nodes[-1] == end and sorted(nodes[1:-1]) == [1, 2, 3, 4, 5]
        assert nodes[nodes.index(4) + 1] == 5


def test_both_ways_round_a_climb_are_kept():
    # En ligne : le point 1 à gauche du départ, la côte (2 → 3) à droite.
    at = {0: 0.0, 1: -1.0, 2: 1.0, 3: 4.0}
    dist = {(a, b): abs(at[a] - at[b]) for a in at for b in at}
    dist[3, 1] = 9.0  # redescendre vers le point 1 est plus long que l'inverse
    found = best_stops(dist, 0, [Stop(1, 1), Stop(2, 3, 3.0)], 0, 2)
    assert found == [(1 + 2 + 3 + 4, (0, 1, 2, 3, 0)), (1 + 3 + 9 + 1, (0, 2, 3, 1, 0))]


def test_climb_at_the_start_or_the_end():
    dist = scene(2)
    up = best_stops(dist, 0, [Stop(0, 1, 5.0)], 0)
    assert up == [(pytest.approx(5 + dist[1, 0]), (0, 1, 0))]
    down = best_stops(dist, 0, [Stop(1, 0, 5.0)], 0)
    assert down == [(pytest.approx(dist[0, 1] + 5), (0, 1, 0))]


def test_no_stop():
    dist = scene(1)
    assert best_stops(dist, 0, [], 0) == [(0.0, (0, 0))]
    assert best_stops(dist, 0, [], -1) == [(dist[0, -1], (0, -1))]
