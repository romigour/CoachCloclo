"""Attrait d'un tronçon : eau, parcs, forêt, itinéraires de randonnée.

L'attrait (0 à 1) est le meilleur des signaux de l'arête ; il devient un malus de coût
≥ 1 (`appeal_factor`), de sorte que l'heuristique A* reste admissible.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from coach.parcours.osm import OsmData
from coach.parcours.roadside import SegmentIndex

if TYPE_CHECKING:  # graph.py importe ce module : pas d'import circulaire à l'exécution
    from coach.parcours.graph import Edge, Graph

# Distance (m) en deçà de laquelle un point est « au bord de l'eau ».
WATER_RADIUS_M = 40.0
# Poids d'un ruisseau dans la part d'eau (une rivière ou un plan d'eau pèse 1).
STREAM_WEIGHT = 0.5
# Attrait d'une arête entièrement en forêt (α).
FOREST_APPEAL = 0.6
# Attrait d'une arête sur un itinéraire de randonnée (β).
HIKING_APPEAL = 0.7
# Malus (M) d'une arête sans aucun attrait : son coût est multiplié par 1 + M.
NO_APPEAL_MALUS = 0.3
# Bonus d'un nœud, proportionnel à la part de ses tronçons sans voiture (sentier, escalier).
CAR_FREE_NODE_BONUS = 0.5

_WATER_LEVEL = 2
_STREAM_LEVEL = 1


def water_index(osm: OsmData) -> SegmentIndex | None:
    """Index de l'eau : niveau 2 pour les lignes et anneaux d'eau, 1 pour les ruisseaux ;
    None s'il n'y a aucune eau."""
    lines = [(c, _WATER_LEVEL) for c in (*osm.water_lines, *osm.water_rings)]
    lines += [(c, _STREAM_LEVEL) for c in osm.streams]
    if not any(len(c) >= 2 for c, _ in lines):
        return None
    return SegmentIndex(lines, WATER_RADIUS_M)


def edge_appeal(e: Edge) -> float:
    """Attrait de l'arête, de 0 à 1 : max(eau, parc, forêt × α, randonnée × β)."""
    return max(
        e.water_share,
        e.park_share,
        e.forest_share * FOREST_APPEAL,
        HIKING_APPEAL if e.hiking else 0.0,
    )


def appeal_factor(e: Edge) -> float:
    """Facteur de coût ≥ 1 : 1 + M × (1 − attrait)."""
    return 1.0 + NO_APPEAL_MALUS * (1.0 - edge_appeal(e))


_NO_CAR = frozenset({"car_free", "quasi_car_free", "steps"})


def is_car_free_class(e: Edge) -> bool:
    """Tronçon sans voiture : tout sauf une route (small_road, road, major_road)."""
    return e.cls in _NO_CAR


def node_scores(graph: Graph) -> dict[int, float]:
    """Note de chaque nœud : attrait moyen des tronçons incidents, plus
    CAR_FREE_NODE_BONUS × la part de ces tronçons sans voiture. Un seul passage."""
    total: dict[int, float] = {}
    car_free: dict[int, int] = {}
    count: dict[int, int] = {}
    for eid in graph._members:
        e = graph.edges[eid]
        a = edge_appeal(e)
        free = 1 if is_car_free_class(e) else 0
        for n in {e.u, e.v}:
            total[n] = total.get(n, 0.0) + a
            car_free[n] = car_free.get(n, 0) + free
            count[n] = count.get(n, 0) + 1
    return {
        n: total[n] / c + CAR_FREE_NODE_BONUS * car_free[n] / c for n, c in count.items()
    }
