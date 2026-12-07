"""Objectifs candidats d'une boucle et points d'intérêt vus en chemin."""

import math
from dataclasses import dataclass

import numpy as np

from coach.parcours.geo import LocalProjection
from coach.parcours.graph import SAMPLE_STEP_M, Graph
from coach.parcours.poi import Poi, PoiSeen, label, weight
from coach.parcours.trace import Step, points_of

# Distance à vol d'oiseau du départ à l'objectif, en part de la longueur de boucle.
OBJECTIVE_MIN_SHARE, OBJECTIVE_MAX_SHARE = 0.15, 0.40
# Distance maximale d'un point d'intérêt à un nœud d'approche ou à la trace (m).
POI_REACH_M, POI_REACH_AREA_M = 100.0, 150.0
# Poids de la note du nœud d'approche dans le score d'un objectif.
AROUND_WEIGHT = 0.5
# Malus du score d'un objectif sans nom (un belvédère anonyme passe après un château nommé).
UNNAMED_MALUS = 0.3
# Ordre d'essai des objectifs : distance minimale entre deux objectifs essayés (m), et
# largeur des secteurs de cap (°) dont on essaie d'abord le meilleur objectif.
OBJECTIVE_MIN_GAP_M = 600.0
OBJECTIVE_SECTOR_DEG = 45.0
# Nombre maximal de points d'intérêt par proposition (objectif compris).
POIS_MAX = 6
# Points vus de même libellé à moins de cette distance (m) : un même lieu présent deux
# fois dans OSM (nœud et contour, deux catégories), gardé une seule fois.
SAME_PLACE_M = 100.0


@dataclass(frozen=True)
class Target:
    poi: Poi
    node: int  # nœud d'approche
    score: float  # weight(poi) + AROUND_WEIGHT × note du nœud d'approche − malus sans nom
    bearing_deg: float  # cap depuis le départ, de 0 (nord) à 360 (exclu)


def _reach_m(poi: Poi) -> float:
    return POI_REACH_AREA_M if poi.area else POI_REACH_M


def _usable(graph: Graph, node: int) -> bool:
    """Le nœud touche au moins un tronçon où un point de passage est permis."""
    return any(not graph.edges[eid].no_waypoint for eid, _ in graph.adj.get(node, ()))


def _approach_node(
    graph: Graph, reach: set[int], proj: LocalProjection, p: Poi, px: float, py: float
) -> int | None:
    """Nœud d'approche d'un point d'intérêt (projeté en px, py) : le nœud atteignable le
    plus proche qui touche un tronçon où un point de passage est permis, à moins de
    `_reach_m(p)` ; None sinon. Les nœuds voisins sont les extrémités des arêtes que
    l'index spatial du graphe donne autour du point."""
    r = _reach_m(p)
    best: tuple[float, int] | None = None
    for eid in graph._candidates(p.lat, p.lon, r + SAMPLE_STEP_M):
        e = graph.edges[eid]
        for n in (e.u, e.v):
            if n not in reach or n not in graph.nodes:
                continue
            nx, ny = proj.to_xy(*graph.nodes[n])
            d = math.hypot(nx - px, ny - py)
            if d <= r and (best is None or (d, n) < best) and _usable(graph, n):
                best = (d, n)
    return None if best is None else best[1]


def objective_candidates(
    graph: Graph,
    start: int,
    reach: set[int],
    pois: list[Poi],
    loop_m: float,
    scores: dict[int, float],
) -> list[Target]:
    """Points d'intérêt pouvant servir d'objectif, du meilleur score au moindre."""
    if start not in graph.nodes:
        return []
    proj = LocalProjection(graph.nodes[start])
    out: list[Target] = []
    for p in pois:
        px, py = proj.to_xy(p.lat, p.lon)
        straight = math.hypot(px, py)
        if not OBJECTIVE_MIN_SHARE * loop_m <= straight <= OBJECTIVE_MAX_SHARE * loop_m:
            continue
        node = _approach_node(graph, reach, proj, p, px, py)
        if node is None:
            continue
        out.append(
            Target(
                p,
                node,
                weight(p)
                + AROUND_WEIGHT * scores.get(node, 0.0)
                - (0.0 if p.name else UNNAMED_MALUS),
                math.degrees(math.atan2(px, py)) % 360.0,
            )
        )
    out.sort(key=lambda t: (-t.score, t.poi.osm_id))
    return out


def diverse_order(targets: list[Target]) -> list[Target]:
    """Ordre d'essai des objectifs, en variant les caps (spec 6.6).

    Cibles parcourues par score décroissant : une cible au nœud d'approche d'une cible
    déjà gardée, ou à moins de OBJECTIVE_MIN_GAP_M d'elle, est écartée (la plus forte
    gagne). Viennent d'abord la meilleure cible de chaque secteur de cap de
    OBJECTIVE_SECTOR_DEG (secteurs dans l'ordre du score de leur meilleure cible), puis
    les autres cibles gardées, par score.
    """
    ordered = sorted(targets, key=lambda t: (-t.score, t.poi.osm_id))
    if not ordered:
        return []
    proj = LocalProjection((ordered[0].poi.lat, ordered[0].poi.lon))
    gap = OBJECTIVE_MIN_GAP_M
    cells: dict[tuple[int, int], list[tuple[float, float]]] = {}  # cases de côté `gap`
    nodes: set[int] = set()
    kept: list[Target] = []
    for t in ordered:
        if t.node in nodes:
            continue
        x, y = proj.to_xy(t.poi.lat, t.poi.lon)
        ci, cj = math.floor(x / gap), math.floor(y / gap)
        near = (
            q
            for di in (-1, 0, 1)
            for dj in (-1, 0, 1)
            for q in cells.get((ci + di, cj + dj), ())
        )
        if any(math.hypot(x - qx, y - qy) < gap for qx, qy in near):
            continue
        nodes.add(t.node)
        cells.setdefault((ci, cj), []).append((x, y))
        kept.append(t)
    sectors = round(360.0 / OBJECTIVE_SECTOR_DEG)
    best: dict[int, Target] = {}  # par secteur ; ordre d'insertion = ordre du score
    for t in kept:
        best.setdefault(int(t.bearing_deg // OBJECTIVE_SECTOR_DEG) % sectors, t)
    first = list(best.values())
    return first + [t for t in kept if t not in first]


def pois_seen(
    graph: Graph, path: list[Step], pois: list[Poi], objective: Poi | None
) -> list[PoiSeen]:
    """Points d'intérêt à portée de la trace, triés par distance parcourue.

    L'objectif (s'il est à portée) est toujours gardé, les autres par poids décroissant
    jusqu'à POIS_MAX. `km` est la distance cumulée au point de la trace le plus proche.
    Un point de même libellé (casse et espaces ignorés) qu'un point déjà gardé, à moins de
    SAME_PLACE_M, est le même lieu : seul le premier gardé compte (l'objectif, sinon le
    plus lourd).
    """
    pts = points_of(graph, path)
    if not pts or not pois:
        return []
    proj = LocalProjection((pts[0][0], pts[0][1]))
    x, y = proj.to_xy_np(np.array([p[0] for p in pts]), np.array([p[1] for p in pts]))
    seg = np.hypot(np.diff(x), np.diff(y))
    cum = np.concatenate(([0.0], np.cumsum(seg)))
    ax, ay, bx, by = x[:-1], y[:-1], x[1:], y[1:]
    dx, dy = bx - ax, by - ay
    len2 = dx * dx + dy * dy
    x_lo, x_hi, y_lo, y_hi = float(x.min()), float(x.max()), float(y.min()), float(y.max())

    found: dict[str, tuple[Poi, float, float, float]] = {}  # point, km, x, y
    for p in pois:
        if p.osm_id in found:
            continue
        px, py = proj.to_xy(p.lat, p.lon)
        r = _reach_m(p)
        if not (x_lo - r <= px <= x_hi + r and y_lo - r <= py <= y_hi + r):
            continue  # hors de l'emprise de la trace : forcément hors de portée
        if len(pts) == 1:
            d, km = math.hypot(px - x[0], py - y[0]), 0.0
        else:
            # Projection du point sur chaque segment (bornée aux extrémités).
            t = np.clip(
                ((px - ax) * dx + (py - ay) * dy) / np.where(len2 > 0, len2, 1.0), 0.0, 1.0
            )
            dist = np.hypot(px - (ax + t * dx), py - (ay + t * dy))
            i = int(np.argmin(dist))
            d, km = float(dist[i]), float(cum[i] + t[i] * seg[i])
        if d <= r:
            found[p.osm_id] = (p, km / 1000.0, px, py)

    def is_objective(p: Poi) -> bool:
        return objective is not None and p.osm_id == objective.osm_id

    def norm_label(p: Poi) -> str:
        return " ".join(label(p).split()).casefold()

    order = sorted(
        found.values(), key=lambda v: (not is_objective(v[0]), -weight(v[0]), v[0].osm_id)
    )
    keep: list[tuple[Poi, float, float, float]] = []
    for v in order:
        p, _, px, py = v
        if any(
            norm_label(q) == norm_label(p) and math.hypot(qx - px, qy - py) < SAME_PLACE_M
            for q, _, qx, qy in keep
        ):
            continue
        keep.append(v)
        if len(keep) == POIS_MAX:
            break
    seen = [PoiSeen(p, km, is_objective(p)) for p, km, _, _ in keep]
    seen.sort(key=lambda s: s.km)
    return seen
