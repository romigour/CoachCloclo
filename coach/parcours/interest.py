"""Note d'intérêt d'un parcours : attrait, absence de voiture, points d'intérêt, zigzags."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from coach.parcours.poi import weight

if TYPE_CHECKING:  # trace.py importe ce module : pas d'import circulaire à l'exécution
    from coach.parcours.graph import Graph
    from coach.parcours.trace import Check, Step

# Virage « sec » : changement de cap supérieur à cet angle (°) à une intersection.
ZIGZAG_ANGLE_DEG = 45.0
# Poids de chaque terme de la note.
W_APPEAL, W_CAR_FREE, W_POI, W_ZIGZAG = 1.0, 0.6, 0.5, 0.05
# Plafond de la somme des poids des points d'intérêt (objectif et points vus).
POI_SCORE_CAP = 2.0
# Nœud à partir duquel un virage compte (intersection : au moins 3 tronçons).
ZIGZAG_MIN_DEGREE = 3


def _heading(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    """Cap (radians) de a vers b, en projection équirectangulaire locale."""
    dx = (b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    dy = b[0] - a[0]
    return math.atan2(dx, dy)


def _turn_deg(a: float, b: float) -> float:
    d = abs(math.degrees(a - b)) % 360.0
    return min(d, 360.0 - d)


def zigzags_per_km(graph: Graph, path: list[Step]) -> float:
    """Virages de plus de ZIGZAG_ANGLE_DEG aux nœuds de degré ≥ 3, par km de chemin."""
    total_m = sum(graph.edges[e].length_m for e, _ in path)
    if total_m <= 0:
        return 0.0
    turns = 0
    for (e1, f1), (e2, f2) in zip(path, path[1:]):
        edge1, edge2 = graph.edges[e1], graph.edges[e2]
        node = edge1.v if f1 else edge1.u
        # `degree` compte aussi les tronçons à sens unique, absents de `adj` à l'arrivée.
        if graph.degree(node) < ZIGZAG_MIN_DEGREE:
            continue
        p1 = edge1.points if f1 else edge1.points[::-1]
        p2 = edge2.points if f2 else edge2.points[::-1]
        if len(p1) < 2 or len(p2) < 2:
            continue
        if _turn_deg(_heading(p1[-2], p1[-1]), _heading(p2[0], p2[1])) > ZIGZAG_ANGLE_DEG:
            turns += 1
    return turns / (total_m / 1000.0)


def interest_score(c: Check) -> float:
    """Note d'intérêt : attrait, sans voiture et points d'intérêt, moins les zigzags."""
    pois = sum(weight(s.poi) for s in c.pois)
    if c.objective is not None and all(s.poi.osm_id != c.objective.osm_id for s in c.pois):
        pois += weight(c.objective)
    return (
        W_APPEAL * c.appeal_share
        + W_CAR_FREE * c.car_free_share
        + W_POI * min(pois, POI_SCORE_CAP)
        - W_ZIGZAG * c.zigzags_per_km
    )
