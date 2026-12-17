"""Points imposés : les points de passage de l'athlète et la côte qu'il a choisie, une fois
posés sur le graphe."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from coach.parcours.graph import Graph
from coach.parcours.orders import Stop

if TYPE_CHECKING:  # climbs → trace → via : l'importer ici ferait un cycle
    from coach.parcours.climbs import Climb
    from coach.parcours.trace import Step


@dataclass(frozen=True)
class Vias:
    """Points par lesquels toutes les propositions passent, et côte qu'elles montent."""

    # Distincts, dans l'ordre de saisie puis bas et haut de la côte, sans le départ ni
    # l'arrivée.
    nodes: tuple[int, ...]
    # Tronçons sans autre accès entre le départ et l'un des points : il faut bien les
    # reprendre au retour.
    forced: frozenset[int]
    climb: Climb | None = None
    # Avec une côte : le plus court tour prend déjà l'essentiel de la distance demandée.
    tight: bool = False
    # Points posés sur la côte : la monter suffit à y passer.
    on_climb: frozenset[int] = frozenset()

    @property
    def stops(self) -> tuple[Stop, ...]:
        """Arrêts à ordonner : les points, puis la côte, du bas vers le haut."""
        c = self.climb
        if c is None:
            return tuple(Stop(n, n) for n in self.nodes)
        apart = (n for n in self.nodes if n not in self.on_climb)
        return (*(Stop(n, n) for n in apart), Stop(c.bottom, c.top, c.length_m))

    @property
    def avoid(self) -> frozenset[int]:
        """Tronçons de la côte à ne pas prendre ailleurs : la descendre pour la remonter
        gâcherait la boucle."""
        if self.climb is None:
            return frozenset()
        return frozenset(e for e, _ in self.climb.steps) - self.forced

    def climbs_it(self, path: Sequence[Step]) -> bool:
        """Le chemin monte-t-il la côte en entier, d'une traite ? Vrai sans côte."""
        if self.climb is None:
            return True
        steps = list(self.climb.steps)
        return any(
            s == steps[0] and list(path[i : i + len(steps)]) == steps for i, s in enumerate(path)
        )


def find_vias(
    graph: Graph,
    start: int,
    nodes: Sequence[int],
    end: int | None = None,
    climb: Climb | None = None,
) -> Vias | None:
    """Points imposés utiles ; None s'il n'y en a pas (ni côte, et aucun point hors du départ
    et de l'arrivée)."""
    ends = () if climb is None else (climb.bottom, climb.top)
    useful = tuple(n for n in dict.fromkeys((*nodes, *ends)) if n not in (start, end))
    if not useful and climb is None:
        return None
    # La côte relie ses deux bouts : même au départ ou à l'arrivée, leur accès compte.
    forced = _only_access(graph, start, (*useful, *ends))
    if climb is None:
        return Vias(useful, forced)
    heads = (graph.edges[e].v if fwd else graph.edges[e].u for e, fwd in climb.steps)
    return Vias(useful, forced, climb, on_climb=frozenset((climb.bottom, *heads)))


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
