"""Ordres de passage les plus courts."""

import itertools
import math
import random

import pytest

from coach.parcours.orders import best_orders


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
