"""Points imposés : les points de passage de l'athlète, une fois posés sur le graphe."""

from collections.abc import Sequence
from dataclasses import dataclass

from coach.parcours.graph import Graph


@dataclass(frozen=True)
class Vias:
    """Points par lesquels toutes les propositions passent."""

    nodes: tuple[int, ...]  # distincts, dans l'ordre de saisie, sans le départ ni l'arrivée
    # Tronçons sans autre accès entre le départ et l'un des points : il faut bien les
    # reprendre au retour.
    forced: frozenset[int]


def find_vias(
    graph: Graph, start: int, nodes: Sequence[int], end: int | None = None
) -> Vias | None:
    """Points imposés utiles ; None s'il n'y en a pas (liste vide, ou tous au départ)."""
    useful = tuple(n for n in dict.fromkeys(nodes) if n not in (start, end))
    if not useful:
        return None
    return Vias(useful, _only_access(graph, start, useful))


def _only_access(graph: Graph, start: int, nodes: Sequence[int]) -> frozenset[int]:
    """Tronçons que tout chemin du départ à l'un des points doit prendre (ponts du graphe,
    sens ignorés).

    Parcours en profondeur : un tronçon de l'arbre est un pont si rien, au-delà, ne
    ramène à un nœud vu avant lui."""
    rank = {start: 0}  # ordre de découverte
    low = {start: 0}  # plus petit rang atteignable sans reprendre le tronçon d'arrivée
    came: dict[int, tuple[int, int]] = {}  # nœud → (tronçon d'arrivée, nœud précédent)
    bridges: set[int] = set()
    stack = [(start, iter(graph._incident[start]))]
    while stack:
        node, edges = stack[-1]
        for eid in edges:
            if node in came and eid == came[node][0]:
                continue
            e = graph.edges[eid]
            other = e.v if e.u == node else e.u
            if other in rank:
                low[node] = min(low[node], rank[other])
                continue
            rank[other] = low[other] = len(rank)
            came[other] = (eid, node)
            stack.append((other, iter(graph._incident[other])))
            break
        else:
            stack.pop()
            if node in came:
                eid, before = came[node]
                low[before] = min(low[before], low[node])
                if low[node] > rank[before]:
                    bridges.add(eid)
    out: set[int] = set()
    for node in nodes:
        while node in came:
            eid, node = came[node]
            if eid in bridges:
                out.add(eid)
    return frozenset(out)
