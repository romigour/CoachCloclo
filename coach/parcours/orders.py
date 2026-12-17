"""Ordres de passage les plus courts par quelques points, exacts."""

import heapq
import math
from collections.abc import Mapping, Sequence


def best_orders(
    dist: Mapping[tuple[int, int], float], start: int, nodes: Sequence[int], end: int, k: int = 1
) -> list[tuple[float, tuple[int, ...]]]:
    """Les `k` meilleurs ordres de `nodes` entre `start` et `end` : (longueur, ordre),
    le plus court d'abord. En boucle, un ordre et son inverse ne comptent qu'une fois.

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
        if loop and ranks[::-1] in known:
            continue
        known.add(ranks)
        out.append((length, tuple(nodes[i] for i in ranks)))
    return out
