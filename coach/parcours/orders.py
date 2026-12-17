"""Ordres de passage les plus courts par quelques points, exacts."""

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise


@dataclass(frozen=True)
class Stop:
    """Arrêt imposé. Une côte a deux bouts, et une longueur à parcourir de l'un à l'autre."""

    entry: int
    exit: int
    inner: float = 0.0


def best_orders(
    dist: Mapping[tuple[int, int], float],
    start: int,
    nodes: Sequence[int],
    end: int,
    k: int = 1,
    *,
    one_way: bool = False,
) -> list[tuple[float, tuple[int, ...]]]:
    """Les `k` meilleurs ordres de `nodes` entre `start` et `end` : (longueur, ordre),
    le plus court d'abord. En boucle, un ordre et son inverse ne comptent qu'une fois, sauf
    avec `one_way` (distances différentes dans les deux sens).

    Programmation dynamique sur les sous-ensembles de points, en gardant assez de débuts
    par état pour que le résultat soit exact (0,1 s à 10 points). Une distance infinie
    écarte l'ordre.
    """
    if not nodes:
        return [(0.0 if start == end else dist[start, end], ())]
    loop = start == end
    room = 2 * k if loop else k  # chaque boucle est trouvée dans les deux sens
    n = len(nodes)
    # (points vus, dernier point) → meilleurs débuts (longueur, rangs des points)
    best: dict[tuple[int, int], list[tuple[float, tuple[int, ...]]]] = {
        (1 << i, i): [(dist[start, node], (i,))] for i, node in enumerate(nodes)
    }
    for seen in range(1, 1 << n):
        for i in range(n):
            before = seen ^ (1 << i)
            if not seen >> i & 1 or not before:
                continue
            best[seen, i] = heapq.nsmallest(
                room,
                (
                    (length + dist[nodes[j], nodes[i]], (*ranks, i))
                    for j in range(n)
                    if before >> j & 1
                    for length, ranks in best[before, j]
                ),
            )
    everything = (1 << n) - 1
    ends = sorted(
        (length + dist[nodes[i], end], ranks)
        for i in range(n)
        for length, ranks in best[everything, i]
    )
    out: list[tuple[float, tuple[int, ...]]] = []
    known: set[tuple[int, ...]] = set()
    for length, ranks in ends:
        if length == math.inf or len(out) == k:
            break
        if loop and not one_way and ranks[::-1] in known:
            continue
        known.add(ranks)
        out.append((length, tuple(nodes[i] for i in ranks)))
    return out


def best_stops(
    dist: Mapping[tuple[int, int], float], start: int, stops: Sequence[Stop], end: int, k: int = 1
) -> list[tuple[float, tuple[int, ...]]]:
    """Les `k` meilleurs ordres des arrêts entre `start` et `end` : (longueur, nœuds du départ
    à l'arrivée compris), l'entrée puis la sortie de chaque arrêt, sans nœud répété de suite.
    """
    # Rangs des arrêts ; −1 est le départ, −2 l'arrivée d'un aller simple.
    last = -1 if start == end else -2
    ends = {-1: Stop(start, start), last: Stop(end, end), **dict(enumerate(stops))}
    between = {
        (a, b): dist[x.exit, y.entry] + y.inner for a, x in ends.items() for b, y in ends.items()
    }
    two_ended = any(s.entry != s.exit for s in stops)
    found = best_orders(between, -1, range(len(stops)), last, k, one_way=two_ended)
    out = []
    for length, order in found:
        nodes = [start, *(n for i in order for n in (stops[i].entry, stops[i].exit)), end]
        if stops:
            nodes = [nodes[0], *(b for a, b in pairwise(nodes) if a != b)]
        out.append((length, tuple(nodes)))
    return out
