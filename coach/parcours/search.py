"""Recherche de parcours (spec 6.5) : coût des tronçons, A*, itinéraires A→B, boucles.

Les boucles relient le départ à 2 ou 3 points de passage posés sur un cercle autour
du départ ; le rayon est ajusté par dichotomie sur la distance (estimée par les sommes
du graphe, peu coûteuses), et pour une cible de D+ le coefficient de relief `k` est
réajusté sur le D+ mesuré par `check` (analyze_gpx), la référence de l'appli.

Avec des points d'intérêt (spec 6.6), des boucles à objectif sont construites d'abord :
départ → point libre → objectif → point libre → départ, la distance s'ajustant par
l'écart angulaire des points libres à l'axe départ–objectif.

La recherche ne modifie pas le graphe : les points de passage s'accrochent sur un
nœud existant (une scission par `snap` changerait les ids des arêtes des chemins
déjà construits).
"""

import heapq
import math
import random
import time
from collections import deque
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from typing import Literal

from coach.parcours.appeal import appeal_factor, is_car_free_class, node_scores
from coach.parcours.geo import LocalProjection, Sector, haversine_m
from coach.parcours.interest import interest_score
from coach.parcours.graph import SAMPLE_STEP_M, SNAP_MAX_M, Graph
from coach.parcours.models import RouteRequest
from coach.parcours.objectives import Target, diverse_order, objective_candidates, pois_seen
from coach.parcours.osm import PROFILES, CostClass
from coach.parcours.poi import Poi
from coach.parcours.trace import (
    D_PLUS_SMALL_TARGET,
    D_PLUS_SMALL_TOL_M,
    D_PLUS_TOL,
    REUSE_MAX_LOOP,
    SPUR_MAX_M,
    Check,
    Step,
    check,
    spur_edges,
)
from coach.parcours.via import Vias
from coach.parcours.models import JobCancelled

SEARCH_BUDGET_S = 10.0

# -- coût (spec 6.5) --
FOREST_FACTOR = 1.5  # préférence forêt : tronçon peu boisé
FOREST_MIN_SHARE = 0.5
CLIMB_FLOOR = 0.3  # plancher du terme de relief en mode « climb »
K_FLAT = 12.0  # objectif « plat »
K_CLIMB = 6.0  # objectif « max »
# Cible de D+ : premier k en quittant le mode neutre, puis × ou ÷ K_STEP.
K_TARGET_CLIMB = 3.0
K_TARGET_FLAT = 6.0
K_STEP = 1.8
K_READJUSTS = 3

# -- pénalités de reprise --
LOOP_REUSE_PENALTY = 4.0  # tronçon déjà pris dans la boucle en cours
KEPT_PENALTY = 1.0  # tronçon d'une proposition déjà retenue

# -- boucles --
LOOP_DIRECTIONS = 12
LOOP_ROUNDS = 3  # tours de directions (décalés) jusqu'au réservoir de LOOP_POOL_FACTOR × count
LOOP_MIN_PROPOSALS = 3
# Candidats conformes distincts visés : LOOP_POOL_FACTOR × req.count, puis on classe.
LOOP_POOL_FACTOR = 2
WAYPOINTS_SHORT = 2  # boucle ≤ 15 km
WAYPOINTS_LONG = 3
WAYPOINTS_LONG_FROM_KM = 15.0
WAYPOINT_SPACING_DEG = 120.0
WAYPOINT_JITTER_DEG = 15.0
# Accroche d'un point de passage : angles essayés, puis rapprochement du départ.
WAYPOINT_ANGLE_TRIES = (0.0, 20.0, -20.0)
WAYPOINT_RADIUS_TRIES = (1.0, 0.85, 0.7, 0.55, 0.4, 0.25, 0.1)
# Choix du point de passage dans une fenêtre autour du point géométrique.
WP_WINDOW_SHARE = 0.25  # fenêtre = part du rayon de la boucle…
WP_WINDOW_MIN_M, WP_WINDOW_MAX_M = 150.0, 800.0  # …bornée
WP_DIST_PENALTY = 1.0  # en unités de note, par rayon de fenêtre d'éloignement
WP_TOP_K = 3  # tirage au sort parmi les k meilleurs candidats
R_MIN, R_MAX = 0.3, 2.5  # bornes du rayon × distance / (2π)
RADIUS_ITERS = 8
# Marge interne sur la distance estimée (le contrôle accepte ±5 %).
FIT_TOL = 0.04
LOOP_OVERLAP_MAX = 0.5
# Raquette (le chemin revient sur un nœud déjà passé) coupée si courte et hors forêt.
LOLLIPOP_MAX_M = 800.0
LOLLIPOP_FOREST_MAX = 0.5

# -- boucles à objectif (spec 6.6) --
# Points libres projetés sur l'axe départ–objectif à OBJECTIVE_FREE_ALONG × D (D :
# distance départ–objectif), écartés de l'axe de l'angle w vu du départ ; w est ajusté
# par dichotomie (plus large = boucle plus longue).
OBJECTIVE_FREE_ALONG = 0.5  # points libres à 0,5 × D de l'axe départ–objectif
W_MIN_DEG, W_MAX_DEG = 10.0, 80.0  # écart angulaire des points libres (dichotomie)
ANGLE_ITERS = 8
# Phase des objectifs : au plus OBJECTIVE_TRIES_FACTOR × count objectifs essayés, dans
# OBJECTIVE_BUDGET_SHARE du budget restant ; les caps habituels complètent ensuite.
OBJECTIVE_TRIES_FACTOR = 2
OBJECTIVE_BUDGET_SHARE = 0.6

# -- classement --
# Palier de D+ (plat / max) : max(D_PLUS_BAND_M, D_PLUS_BAND_SHARE × |meilleur D+|) ;
# à palier égal, l'intérêt départage.
D_PLUS_BAND_M, D_PLUS_BAND_SHARE = 10.0, 0.10
# Garde sans voiture (« Sans voiture » coché) : une boucle à objectif ne passe devant les
# boucles sans objectif que si sa part sans voiture est au moins la meilleure des
# conformes sans objectif moins CAR_FREE_GUARD.
CAR_FREE_GUARD = 0.10

# -- A→B --
A_TO_B_VARIANTS = 3
A_TO_B_TRIES = 6
A_TO_B_OVERLAP_MAX = 0.7

_M_PER_DEG = math.radians(1) * 6_371_000.0
# Marge de l'heuristique : l'équirectangulaire (cos de la latitude d'arrivée) peut
# dépasser la distance vraie de quelques ‰ sur 30 km ; 3 % couvre largement cet écart
# et garde l'heuristique admissible (A* reste optimal pour le coût).
_H_MARGIN = 0.97
# A* consulte l'échéance et l'annulation toutes les ASTAR_POLL extractions du tas.
ASTAR_POLL = 2048
# Marge des comparaisons de parts : une valeur pile à la borne passe.
_EPS = 1e-9

ReliefMode = Literal["flat", "climb", "neutral"]
Candidate = tuple[list[Step], Check]


@dataclass
class CostParams:
    profile: dict[CostClass, float]
    forest: bool
    relief_mode: ReliefMode
    k: float
    used: dict[int, float]  # pénalité de reprise par id d'arête (les deux sens)


# -- coût -------------------------------------------------------------------------


def _base_cost(graph: Graph, edge_id: int, forward: bool, p: CostParams) -> float:
    """Coût sans la pénalité de reprise ; infini pour une classe hors profil."""
    e = graph.edges[edge_id]
    factor = p.profile.get(e.cls)  # type: ignore[arg-type]
    if factor is None:
        return math.inf
    cost = e.length_m * factor * appeal_factor(e)
    if p.forest and e.forest_share < FOREST_MIN_SHARE:
        cost *= FOREST_FACTOR
    if e.length_m > 0 and p.relief_mode != "neutral":
        up = e.up_m if forward else e.down_m
        if p.relief_mode == "climb":
            cost *= max(CLIMB_FLOOR, 1 - p.k * up / e.length_m)
        else:
            cost *= 1 + p.k * (e.up_m + e.down_m) / e.length_m
    return cost


def edge_cost(graph: Graph, edge_id: int, forward: bool, p: CostParams) -> float:
    """longueur × classe × attrait × forêt × relief × (1 + reprise) (spec 6.5)."""
    return _base_cost(graph, edge_id, forward, p) * (1 + p.used.get(edge_id, 0.0))


class _Costs:
    """Coûts de base mémorisés par jeu de paramètres (hors pénalité de reprise)."""

    def __init__(self, graph: Graph):
        self.graph = graph
        self._tables: dict[tuple, dict[tuple[int, bool], float]] = {}

    def table(self, p: CostParams) -> dict[tuple[int, bool], float]:
        key = (tuple(sorted(p.profile.items())), p.forest, p.relief_mode, p.k)
        return self._tables.setdefault(key, {})

    def get(self, table: dict, edge_id: int, forward: bool, p: CostParams) -> float:
        c = table.get((edge_id, forward))
        if c is None:
            c = table[(edge_id, forward)] = _base_cost(self.graph, edge_id, forward, p)
        return c


# -- A* ---------------------------------------------------------------------------


def _h_factor(p: CostParams) -> float:
    """Minorant du coût par mètre à vol d'oiseau (heuristique admissible)."""
    relief = CLIMB_FLOOR if p.relief_mode == "climb" else 1.0
    return min(p.profile.values()) * relief * _H_MARGIN


def _astar(
    graph: Graph,
    src: int,
    dst: int,
    p: CostParams,
    costs: _Costs,
    deadline: float | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> list[Step] | None:
    """A* ; None si `dst` est injoignable ou si l'échéance passe pendant la recherche.

    Lève JobCancelled si `cancelled()` devient vrai (vérifié toutes les ASTAR_POLL
    extractions).
    """
    if src == dst:
        return []
    nodes, edges, adj, used = graph.nodes, graph.edges, graph.adj, p.used
    table = costs.table(p)
    lat0, lon0 = nodes[dst]
    kx = _M_PER_DEG * math.cos(math.radians(lat0)) * _h_factor(p)
    ky = _M_PER_DEG * _h_factor(p)

    def h(n: int) -> float:
        lat, lon = nodes[n]
        return math.hypot((lon - lon0) * kx, (lat - lat0) * ky)

    g = {src: 0.0}
    prev: dict[int, tuple[int, int, bool]] = {}
    closed: set[int] = set()
    heap = [(h(src), 0, src)]
    tie = 0
    pops = 0
    while heap:
        _, _, n = heapq.heappop(heap)
        pops += 1
        if pops % ASTAR_POLL == 0:
            if cancelled is not None and cancelled():
                raise JobCancelled()
            if deadline is not None and time.monotonic() > deadline:
                return None
        if n in closed:
            continue
        if n == dst:
            break
        closed.add(n)
        gn = g[n]
        for eid, fwd in adj.get(n, ()):
            e = edges[eid]
            m = e.v if fwd else e.u
            if m in closed:
                continue
            c = gn + costs.get(table, eid, fwd, p) * (1 + used.get(eid, 0.0))
            if c < g.get(m, math.inf):
                g[m] = c
                prev[m] = (n, eid, fwd)
                tie += 1
                heapq.heappush(heap, (c + h(m), tie, m))
    else:
        return None
    path: list[Step] = []
    n = dst
    while n != src:
        n, eid, fwd = prev[n]
        path.append((eid, fwd))
    path.reverse()
    return path


def astar(graph: Graph, src: int, dst: int, p: CostParams) -> list[Step] | None:
    """Chemin de coût minimal de `src` à `dst`, ou None s'il n'y en a pas."""
    return _astar(graph, src, dst, p, _Costs(graph))


# -- outils ------------------------------------------------------------------------


def _length(graph: Graph, path: list[Step]) -> float:
    return sum(graph.edges[e].length_m for e, _ in path)


def _up(graph: Graph, path: list[Step]) -> float:
    return sum(graph.edge_up(e, f) for e, f in path)


def overlap(graph: Graph, a: list[Step], b: list[Step]) -> float:
    """Longueur des arêtes communes / longueur (arêtes distinctes) du plus court."""
    ea, eb = {e for e, _ in a}, {e for e, _ in b}

    def total(ids: set[int]) -> float:
        return sum(graph.edges[e].length_m for e in ids)

    shortest = min(total(ea), total(eb))
    return total(ea & eb) / shortest if shortest > 0 else 1.0


def _params(req: RouteRequest, mode: ReliefMode, k: float, used: dict) -> CostParams:
    return CostParams(
        profile=PROFILES["car_free" if req.terrain.car_free else "soft"],
        forest=req.terrain.forest,
        relief_mode=mode,
        k=k,
        used=used,
    )


def _fixed_relief(req: RouteRequest) -> tuple[ReliefMode, float]:
    if req.elevation.mode == "flat":
        return "flat", K_FLAT
    if req.elevation.mode == "max":
        return "climb", K_CLIMB
    return "neutral", 0.0


def _d_plus_tol(target: int) -> float:
    return D_PLUS_SMALL_TOL_M if target < D_PLUS_SMALL_TARGET else D_PLUS_TOL * target


# -- classement --------------------------------------------------------------------


def _rank_key(
    c: Check, req: RouteRequest, best: float | None = None, ahead: bool = False
) -> tuple:
    """Clé de classement (spec 6.5), plus petite = meilleure.

    `best` : meilleur D+ (min en plat, max en « max ») des candidats conformes, pour les
    paliers ; None sans référence (un seul candidat à comparer : palier 0).
    Une boucle qui refait une montée passe après les conformes qui n'en refont pas.
    `ahead` : le candidat est déjà en avance sur l'objectif (voir `rank`).
    """
    asked = req.distance_km
    dist_gap = abs(c.distance_km - asked) / asked if asked else 0.0
    goal = req.elevation
    interest = -interest_score(c)
    if goal.mode == "target" and req.kind == "a_to_b":
        # Cible de D+ ignorée en A→B (neutre) : conformité puis intérêt.
        return (not c.conforming, interest)
    repeated = c.conforming and bool(c.repeated_climbs)
    if goal.mode == "target":
        target = goal.d_plus_m or 0
        if c.conforming:
            return (False, repeated, 0, not ahead, interest)
        # Hors tolérance : l'écart total départage déjà ; inutile d'ajouter dist_gap.
        metric = dist_gap + abs(c.d_plus_m - target) / max(target, 1)
        return (True, False, metric, not ahead, interest)
    # Plat / max : paliers de D+ autour du meilleur, puis l'intérêt. Un candidat non
    # conforme ne l'est que par sa distance : le plus proche de la demande d'abord.
    band = 0
    if best is not None:
        width = max(D_PLUS_BAND_M, D_PLUS_BAND_SHARE * abs(best))
        band = int(abs(c.d_plus_m - best) // width)
    gap = 0.0 if c.conforming else dist_gap
    return (not c.conforming, repeated, gap, band, not ahead, interest)


def _ahead_rule(kept: list[Candidate], req: RouteRequest) -> Callable[[Check], bool]:
    """Règle « boucle à objectif classée devant les boucles sans objectif » sur les
    candidats non rejetés `kept`, garde sans voiture comprise : référence = meilleure
    part sans voiture des conformes sans objectif ; sans une telle boucle, ou sans
    l'option, la garde laisse passer. Jamais pour une boucle qui refait une montée."""
    plain = [x[1].car_free_share for x in kept if x[1].conforming and x[1].objective is None]
    floor = max(plain) - CAR_FREE_GUARD if req.terrain.car_free and plain else None

    def ahead(c: Check) -> bool:
        if c.objective is None or c.repeated_climbs:
            return False
        return floor is None or c.car_free_share >= floor - _EPS

    return ahead


def rank(cands: list[Candidate], req: RouteRequest) -> list[Candidate]:
    """Conformes d'abord, puis par écart à la demande ; les rejetés ne sont jamais rendus."""
    kept = [x for x in cands if not x[1].rejected]
    best = None
    if req.elevation.mode in ("flat", "max") and kept:
        # Référence des paliers : les conformes, à défaut tous les candidats non rejetés.
        pool = [x[1].d_plus_m for x in kept if x[1].conforming] or [
            x[1].d_plus_m for x in kept
        ]
        best = min(pool) if req.elevation.mode == "flat" else max(pool)
    ahead = _ahead_rule(kept, req)
    return sorted(kept, key=lambda x: _rank_key(x[1], req, best, ahead(x[1])))


def _select(ranked: list[Candidate], req: RouteRequest) -> list[Candidate]:
    """Les `req.count` propositions parmi des conformes distincts déjà classés (spec 6.6,
    « places ») : les boucles à objectif exploitables (classées devant les boucles sans
    objectif par `rank`, garde sans voiture comprise) prennent les places d'abord, les
    places restantes vont aux autres ; la liste rendue garde l'ordre du classement (en
    Plat, une boucle à objectif plus vallonnée reste derrière les plates)."""
    ahead = _ahead_rule(ranked, req)
    first = [x for x in ranked if ahead(x[1])][: req.count]
    rest = [x for x in ranked if not ahead(x[1])][: req.count - len(first)]
    chosen = {id(x) for x in first + rest}
    return [x for x in ranked if id(x) in chosen]


# -- A→B ---------------------------------------------------------------------------


def search_a_to_b(
    graph: Graph,
    src: int,
    dst: int,
    req: RouteRequest,
    deadline: float,
    cancelled: Callable[[], bool] | None = None,
) -> list[Candidate]:
    """Jusqu'à 3 variantes, chacune pénalisant les tronçons déjà proposés.

    Lève JobCancelled si `cancelled()` devient vrai (y compris pendant un A*).
    """
    if cancelled is not None and cancelled():
        raise JobCancelled()
    costs = _Costs(graph)
    mode, k = _fixed_relief(req)
    used: dict[int, float] = {}
    kept: list[Candidate] = []
    wanted = min(A_TO_B_VARIANTS, req.count)
    for attempt in range(A_TO_B_TRIES):
        if len(kept) >= wanted or (attempt > 0 and time.monotonic() > deadline):
            break
        path = _astar(
            graph, src, dst, _params(req, mode, k, dict(used)), costs, deadline, cancelled
        )
        if not path:
            break
        for e in {e for e, _ in path}:
            used[e] = used.get(e, 0.0) + KEPT_PENALTY
        if any(overlap(graph, path, p) > A_TO_B_OVERLAP_MAX for p, _ in kept):
            continue
        c = check(graph, path, req)
        if not c.rejected:
            kept.append((path, c))
    return rank(kept, req)


# -- boucles -----------------------------------------------------------------------


def _reachable(graph: Graph, start: int) -> set[int]:
    seen = {start}
    queue = deque([start])
    while queue:
        n = queue.popleft()
        for eid, fwd in graph.adj.get(n, ()):
            e = graph.edges[eid]
            m = e.v if fwd else e.u
            if m not in seen:
                seen.add(m)
                queue.append(m)
    return seen


def _destination(
    origin: tuple[float, float], dist_m: float, bearing_deg: float
) -> tuple[float, float]:
    lat, lon = origin
    b = math.radians(bearing_deg)
    dlat = dist_m * math.cos(b) / _M_PER_DEG
    dlon = dist_m * math.sin(b) / (_M_PER_DEG * max(math.cos(math.radians(lat)), 1e-6))
    return lat + dlat, lon + dlon


def _nearest_node(
    graph: Graph, reach: set[int], point: tuple[float, float]
) -> int | None:
    """Extrémité atteignable de l'arête la plus proche (≤ 300 m), sans modifier le graphe,
    hors allées de parking et voies d'accès privées."""
    lat0, lon0 = point
    kx = _M_PER_DEG * math.cos(math.radians(lat0))

    def dist2(lat: float, lon: float) -> float:
        return ((lon - lon0) * kx) ** 2 + ((lat - lat0) * _M_PER_DEG) ** 2

    best: tuple[float, int] | None = None
    for eid in sorted(graph._candidates(lat0, lon0, SNAP_MAX_M + SAMPLE_STEP_M)):
        e = graph.edges[eid]
        if e.no_waypoint:
            continue
        ends = [n for n in (e.u, e.v) if n in reach]
        if not ends:
            continue
        d = min(dist2(lat, lon) for lat, lon, _ in e.points)
        if d > SNAP_MAX_M**2 or (best is not None and d >= best[0]):
            continue
        node = min(ends, key=lambda n: dist2(*graph.nodes[n]))
        best = (d, node)
    return None if best is None else best[1]


def _good_node(
    graph: Graph,
    reach: set[int],
    point: tuple[float, float],
    window_m: float,
    scores: dict[int, float],
    car_free: bool,
    rng: random.Random,
) -> int | None:
    """Nœud de passage choisi dans la fenêtre autour de `point` : valeur = note du nœud −
    WP_DIST_PENALTY × distance / fenêtre, tirage parmi les WP_TOP_K meilleurs.

    Avec `car_free`, un nœud n'ayant que des routes est écarté dès qu'un candidat touche
    un tronçon sans voiture. Fenêtre vide : repli sur `_nearest_node`."""
    lat0, lon0 = point
    kx = _M_PER_DEG * math.cos(math.radians(lat0))

    def dist2(lat: float, lon: float) -> float:
        return ((lon - lon0) * kx) ** 2 + ((lat - lat0) * _M_PER_DEG) ** 2

    cands: set[int] = set()
    for eid in sorted(graph._candidates(lat0, lon0, window_m + SAMPLE_STEP_M)):
        e = graph.edges[eid]
        if e.no_waypoint:
            continue
        if min(dist2(lat, lon) for lat, lon, _ in e.points) > window_m**2:
            continue
        cands.update(n for n in (e.u, e.v) if n in reach)
    if not cands:
        return _nearest_node(graph, reach, point)
    if car_free:
        free = {
            n
            for n in cands
            if any(is_car_free_class(graph.edges[eid]) for eid, _ in graph.adj[n])
        }
        cands = free or cands
    ranked = sorted(
        (
            scores.get(n, 0.0)
            - WP_DIST_PENALTY * math.sqrt(dist2(*graph.nodes[n])) / window_m,
            n,
        )
        for n in cands
    )
    top = [n for _, n in ranked[::-1][:WP_TOP_K]]
    return rng.choice(top)


def _end(graph: Graph, step: Step) -> int:
    e = graph.edges[step[0]]
    return e.v if step[1] else e.u


def _nodes(graph: Graph, path: list[Step], start: int) -> list[int]:
    """Nœuds successifs du chemin, départ compris."""
    return [start] + [_end(graph, s) for s in path]


def visits_all(graph: Graph, path: list[Step], start: int, vias: Vias | None) -> bool:
    """Le chemin passe-t-il par tous les points imposés, en montant la côte choisie ?"""
    return vias is None or (
        set(vias.nodes) <= set(_nodes(graph, path, start)) and vias.climbs_it(path)
    )


def keeps_side(
    graph: Graph, path: list[Step], start: int, sector: Sector | None, vias: Vias | None = None
) -> bool:
    """Le point de la boucle le plus loin du départ est-il du côté choisi ? Un point imposé
    hors de ce côté l'emporte sur la direction : la boucle est alors admise."""
    if sector is None:
        return True
    project = LocalProjection(graph.nodes[start])

    def at(node: int) -> tuple[float, float]:
        return project.to_xy(*graph.nodes[node])

    if vias is not None and not all(sector.holds(*at(n)) for n in vias.nodes):
        return True
    return sector.holds(*max(map(at, _nodes(graph, path, start)), key=lambda p: math.hypot(*p)))


def _cancel_backtracks(
    graph: Graph, path: list[Step], keep: Collection[int] = ()
) -> list[Step]:
    """Retire les allers-retours (même arête prise dans un sens puis dans l'autre),
    par exemple vers un point de passage, sauf ceux qui font demi-tour à un nœud de
    `keep`."""
    stack: list[Step] = []
    for step in path:
        if (
            stack
            and stack[-1][0] == step[0]
            and stack[-1][1] != step[1]
            and _end(graph, stack[-1]) not in keep
        ):
            stack.pop()
        else:
            stack.append(step)
    return stack


def spur_length(graph: Graph, path: list[Step], node: int) -> float:
    """Longueur (dans un sens) de l'aller-retour qui fait demi-tour en `node`, 0 s'il n'y
    en a pas."""
    best = 0.0
    for i, step in enumerate(path):
        if _end(graph, step) != node:
            continue
        best = max(best, sum(graph.edges[e].length_m for e in spur_edges(path, i)))
    return best


def _short_urban(graph: Graph, seg: list[Step]) -> bool:
    length = _length(graph, seg)
    forest = sum(graph.edges[e].length_m * graph.edges[e].forest_share for e, _ in seg)
    return length <= LOLLIPOP_MAX_M and forest < LOLLIPOP_FOREST_MAX * length


def cut_lollipops(
    graph: Graph, path: list[Step], start: int, keep: Collection[int] = ()
) -> list[Step]:
    """Retire les raquettes courtes hors forêt et les allers-retours qu'elles laissent.

    Une raquette est un morceau du chemin qui revient sur un nœud déjà passé (tour de
    parking, de pâté de maisons). Le retour final au départ n'en est pas une, et rien
    n'est coupé si le chemin restant serait vide : `path` est alors rendu tel quel.
    `keep` (nœud d'approche d'un objectif, points imposés) : ni l'aller-retour qui y fait
    demi-tour, ni une raquette qui en contient un ne sont retirés.
    """
    out = _cancel_backtracks(graph, path, keep)
    while True:
        nodes = _nodes(graph, out, start)
        seen: dict[int, int] = {}
        cut: tuple[int, int] | None = None
        for i, n in enumerate(nodes):
            j = seen.get(n)
            if (
                j is not None
                and not (j == 0 and i == len(nodes) - 1)
                and not any(k in nodes[j + 1 : i] for k in keep)
                and _short_urban(graph, out[j:i])
            ):
                cut = (j, i)
                break
            seen[n] = i  # dernier passage : la plus petite raquette est détectée
        if cut is None:
            return out
        shorter = _cancel_backtracks(graph, out[: cut[0]] + out[cut[1] :], keep)
        if not shorter:
            return out if out else path
        out = shorter


def control(
    graph: Graph,
    path: list[Step],
    start: int,
    req: RouteRequest,
    target: Target | None,
    pois: list[Poi],
    reuse_max: float = REUSE_MAX_LOOP,
    vias: Vias | None = None,
) -> Check:
    """`check` du chemin d'une boucle. Objectif encore sur le chemin : demi-tour admis à
    son nœud d'approche et objectif noté (perdu au nettoyage : boucle sans objectif).
    Points d'intérêt vus si des points sont donnés."""
    reached = None
    if target is not None and target.node in _nodes(graph, path, start):
        reached = target
    node = reached.node if reached is not None else None
    c = check(graph, path, req, objective_node=node, reuse_max=reuse_max, vias=vias)
    if reached is not None:
        c = replace(c, objective=reached.poi)
    if pois and not c.rejected:
        c = replace(c, pois=pois_seen(graph, path, pois, c.objective))
    return c


class _LoopSearch:
    def __init__(
        self,
        graph: Graph,
        start: int,
        req: RouteRequest,
        deadline: float,
        cancelled: Callable[[], bool],
        rng: random.Random,
        pois: list[Poi] | None = None,
        stats: dict | None = None,
    ):
        assert req.distance_km is not None
        self.g = graph
        self.start = start
        self.req = req
        self.deadline = deadline
        self.cancelled = cancelled
        self.rng = rng
        self.costs = _Costs(graph)
        self.reach = _reachable(graph, start)
        self.origin = graph.nodes[start]
        self.goal_m = req.distance_km * 1000
        self.base_r = self.goal_m / (2 * math.pi)
        self.n_wp = (
            WAYPOINTS_SHORT
            if req.distance_km <= WAYPOINTS_LONG_FROM_KM
            else WAYPOINTS_LONG
        )
        self.scores = node_scores(graph)
        self.pois = pois or []  # vide : boucles sans objectif ni points vus
        # Compteurs pour l'appelant : « objective_targets », objectifs candidats.
        self.stats = stats if stats is not None else {}
        self.kept_used: dict[int, float] = {}
        self._wp_cache: dict[tuple[float, float], int | None] = {}

    def _poll(self) -> bool:
        """Lève JobCancelled si annulé ; True tant que le budget n'est pas épuisé."""
        if self.cancelled():
            raise JobCancelled()
        return time.monotonic() < self.deadline

    # -- construction d'une boucle --

    def _waypoint(self, bearing: float, r: float) -> int | None:
        key = (round(bearing, 6), round(r, 3))
        if key not in self._wp_cache:
            node = None
            window = min(max(WP_WINDOW_SHARE * r, WP_WINDOW_MIN_M), WP_WINDOW_MAX_M)
            for frac in WAYPOINT_RADIUS_TRIES:
                for d_ang in WAYPOINT_ANGLE_TRIES:
                    p = _destination(self.origin, r * frac, bearing + d_ang)
                    node = _good_node(
                        self.g,
                        self.reach,
                        p,
                        window,
                        self.scores,
                        self.req.terrain.car_free,
                        self.rng,
                    )
                    if node is not None:
                        break
                if node is not None:
                    break
            self._wp_cache[key] = node
        return self._wp_cache[key]

    def _join(
        self, seq: list[int], p: CostParams, keep: Collection[int] = ()
    ) -> list[Step] | None:
        """Relie les nœuds de `seq` par A* (reprises pénalisées), puis coupe les raquettes ;
        `keep` : nœuds protégés de la coupe (approche de l'objectif)."""
        used = dict(p.used)
        params = replace(p, used=used)
        steps: list[Step] = []
        for a, b in zip(seq, seq[1:]):
            leg = _astar(
                self.g, a, b, params, self.costs,  # type: ignore[arg-type]
                self.deadline, self.cancelled,
            )
            if leg is None:
                return None
            for step in leg:
                used[step[0]] = used.get(step[0], 0.0) + LOOP_REUSE_PENALTY
            steps.extend(leg)
        return cut_lollipops(self.g, steps, self.start, keep) or None

    def _build(self, angles: list[float], r: float, p: CostParams) -> list[Step] | None:
        wps = [self._waypoint(a, r) for a in angles]
        if any(w is None for w in wps):
            return None
        return self._join([self.start, *wps, self.start], p)

    def _via(
        self, target: Target, d: float, w: float, p: CostParams, single: bool
    ) -> list[Step] | None:
        """Départ → libre → objectif → libre → départ ; avec `single`, départ → objectif →
        libre → départ. Points libres projetés à OBJECTIVE_FREE_ALONG × d sur l'axe,
        écartés de ±w vus du départ."""
        b = target.bearing_deg
        r = OBJECTIVE_FREE_ALONG * d / math.cos(math.radians(w))
        before = [] if single else [self._waypoint(b - w, r)]
        seq = [self.start, *before, target.node, self._waypoint(b + w, r), self.start]
        if any(n is None for n in seq):
            return None
        return self._join(seq, p, keep=(target.node,))

    def _fit(
        self,
        build: Callable[[float], list[Step] | None],
        x0: float,
        lo: float,
        hi: float,
        guess: Callable[[float, float], float],
        goal_m: float,
        iters: int,
    ) -> tuple[list[Step], float, float] | None:
        """Dichotomie sur un paramètre x (plus grand = boucle plus longue) : (chemin,
        longueur estimée, x) le plus proche de `goal_m`. `guess(x, longueur)` propose le
        x suivant (sécante) ; un échec de `build` fait reculer x."""
        x = min(max(x0, lo), hi)
        best: tuple[float, list[Step], float, float] | None = None
        for _ in range(iters):
            if not self._poll():
                break
            path = build(x)
            if path is None:
                hi = x  # point de passage introuvable ou injoignable : se rapprocher
            else:
                length = _length(self.g, path)
                gap = abs(length - goal_m)
                if best is None or gap < best[0]:
                    best = (gap, path, length, x)
                if gap <= FIT_TOL * goal_m:
                    break
                if length < goal_m:
                    lo = x
                else:
                    hi = x
                x_new = guess(x, length) if length > 0 else hi
                if lo < x_new < hi:
                    x = x_new
                    continue
            if lo >= hi:
                break  # intervalle réduit à un point déjà construit : rien de neuf
            x = (lo + hi) / 2
        return None if best is None else (best[1], best[2], best[3])

    def _control(self, path: list[Step], target: Target | None) -> Check:
        return control(self.g, path, self.start, self.req, target, self.pois)

    def _tune(
        self,
        fit: Callable[[CostParams, float], tuple[list[Step], float] | None],
        target: Target | None,
    ) -> Candidate | None:
        """Meilleur candidat contrôlé d'une construction `fit(params, longueur visée)` ;
        pour une cible de D+, `k` est réajusté sur le D+ mesuré.

        Avec un objectif, un aller-retour vers lui de plus de SPUR_MAX_M arrête
        l'ajustement : l'objectif est écarté si aucun candidat n'est encore retenu."""
        req = self.req
        d_plus = req.elevation.d_plus_m if req.elevation.mode == "target" else None
        mode, k = _fixed_relief(req)
        s = 0.0  # cible de D+ : > 0 « climb » (k = s), < 0 « flat » (k = −s)
        dist_ratio = 1.0  # distance contrôlée / somme du graphe
        up_ratio: float | None = None  # D+ contrôlé / somme du graphe
        best: Candidate | None = None
        attempts = 1 + (K_READJUSTS if d_plus is not None else 0)
        for attempt in range(attempts):
            if d_plus is not None:
                mode = "neutral" if s == 0 else ("climb" if s > 0 else "flat")
                k = abs(s)
            p = _params(req, mode, k, self.kept_used)
            built = fit(p, self.goal_m / dist_ratio)
            if built is None:
                break
            path, est_len = built
            if target is not None and spur_length(self.g, path, target.node) > SPUR_MAX_M:
                break
            if d_plus is not None and up_ratio is not None and attempt < attempts - 1:
                # D+ prévu (sommes du graphe corrigées) nettement hors cible :
                # inutile de contrôler, on réajuste k directement.
                gap = _up(self.g, path) * up_ratio - d_plus
                if abs(gap) > 1.5 * _d_plus_tol(d_plus):
                    s = _adjust(s, gap)
                    continue
            c = self._control(path, target)
            if est_len > 0:
                dist_ratio = c.distance_km * 1000 / est_len
            est_up = _up(self.g, path)
            if est_up > 0:
                up_ratio = c.d_plus_m / est_up
            if not c.rejected and (
                best is None or _rank_key(c, req) < _rank_key(best[1], req)
            ):
                best = (path, c)
            if d_plus is None:
                break
            gap = c.d_plus_m - d_plus
            if abs(gap) <= _d_plus_tol(d_plus):
                break
            s = _adjust(s, gap)
            if not self._poll():
                break
        return best

    def direction(self, theta: float) -> Candidate | None:
        """Meilleur candidat contrôlé pour un cap de départ."""
        angles = [
            theta + i * WAYPOINT_SPACING_DEG
            + self.rng.uniform(-WAYPOINT_JITTER_DEG, WAYPOINT_JITTER_DEG)
            for i in range(self.n_wp)
        ]
        r = self.base_r  # rayon gardé d'un réajustement de k au suivant

        def fit(p: CostParams, goal_m: float) -> tuple[list[Step], float] | None:
            nonlocal r
            res = self._fit(
                lambda x: self._build(angles, x, p),
                r,
                R_MIN * self.base_r,
                R_MAX * self.base_r,
                lambda x, length: x * goal_m / length,
                goal_m,
                RADIUS_ITERS,
            )
            if res is None:
                return None
            path, est_len, r = res
            return path, est_len

        return self._tune(fit, None)

    def objective(self, target: Target) -> Candidate | None:
        """Meilleur candidat contrôlé autour d'un objectif fixe ; None si l'objectif est
        écarté (aller-retour trop long, aucune boucle construite)."""
        d = haversine_m(self.origin, self.g.nodes[target.node])
        w = _angle_for(0.0, 2 * d / self.goal_m)  # écart gardé d'un réajustement au suivant

        def fit(p: CostParams, goal_m: float) -> tuple[list[Step], float] | None:
            nonlocal w

            def fit_w(single: bool, w0: float) -> tuple[list[Step], float, float] | None:
                return self._fit(
                    lambda x: self._via(target, d, x, p, single),
                    w0,
                    W_MIN_DEG,
                    W_MAX_DEG,
                    lambda x, length: _angle_for(x, length / goal_m),
                    goal_m,
                    ANGLE_ITERS,
                )

            res = fit_w(False, w)
            if res is None or res[1] > goal_m * (1 + FIT_TOL):
                # Trop longue même au plus près de l'axe : un seul point libre.
                alt = fit_w(True, W_MIN_DEG)
                if alt is not None and (
                    res is None or abs(alt[1] - goal_m) < abs(res[1] - goal_m)
                ):
                    res = alt
            if res is None:
                return None
            path, est_len, w = res
            return path, est_len

        return self._tune(fit, target)

    def _keep(
        self, cand: Candidate, retained: list[Candidate], others: list[Candidate]
    ) -> None:
        """Conforme et distinct des retenus : retenu (ses tronçons sont pénalisés pour la
        suite) ; non conforme : mis en réserve."""
        path, c = cand
        distinct = all(overlap(self.g, path, p) <= LOOP_OVERLAP_MAX for p, _ in retained)
        if c.conforming and distinct:
            retained.append(cand)
            for e in {e for e, _ in path}:
                self.kept_used[e] = self.kept_used.get(e, 0.0) + KEPT_PENALTY
        elif not c.conforming:
            others.append(cand)

    def _objectives(
        self, retained: list[Candidate], others: list[Candidate], pool: int
    ) -> None:
        """Phase 1 : une boucle par objectif, en variant les caps (`diverse_order`), au
        plus OBJECTIVE_TRIES_FACTOR × count essais dans OBJECTIVE_BUDGET_SHARE du budget
        restant."""
        targets = objective_candidates(
            self.g, self.start, self.reach, self.pois, self.goal_m, self.scores
        )
        self.stats["objective_targets"] = len(targets)
        tries = diverse_order(targets)[: OBJECTIVE_TRIES_FACTOR * self.req.count]
        end = self.deadline
        now = time.monotonic()
        self.deadline = min(end, now + OBJECTIVE_BUDGET_SHARE * (end - now))
        try:
            for target in tries:
                if len(retained) >= pool or not self._poll():
                    break
                cand = self.objective(target)
                if cand is not None:
                    self._keep(cand, retained, others)
        finally:
            self.deadline = end

    def run(self) -> list[Candidate]:
        req = self.req
        retained: list[Candidate] = []
        others: list[Candidate] = []
        step = 360.0 / LOOP_DIRECTIONS
        pool = math.ceil(LOOP_POOL_FACTOR * req.count)  # conformes distincts visés
        self.stats["objective_targets"] = 0
        if self.pois:
            self._objectives(retained, others, pool)
        for rnd in range(LOOP_ROUNDS):
            # Tours suivants : caps décalés d'une demi, puis d'un quart de pas.
            offset = (0.0, step / 2, step / 4)[rnd]
            thetas = [offset + i * step for i in range(LOOP_DIRECTIONS)]
            self.rng.shuffle(thetas)
            for theta in thetas:
                if len(retained) >= pool or not self._poll():
                    break
                cand = self.direction(theta)
                if cand is not None:
                    self._keep(cand, retained, others)
            if len(retained) >= pool or not self._poll():
                break
        out = _select(rank(retained, req), req)
        if len(out) < LOOP_MIN_PROPOSALS and len(out) < req.count:
            # Moins de 3 conformes : la meilleure hors tolérance, marquée comme telle.
            for cand in rank(others, req):
                if all(overlap(self.g, cand[0], p) <= LOOP_OVERLAP_MAX for p, _ in out):
                    out.append(cand)
                    break
        return out


def _angle_for(w_deg: float, ratio: float) -> float:
    """Écart w (°) des points libres qui ramènerait à la longueur visée une boucle dont
    la longueur vaut `ratio` × visée à l'écart `w_deg`, la longueur suivant 1 / cos w
    (losange départ–libre–objectif–libre, exact pour OBJECTIVE_FREE_ALONG = 0,5) ;
    0 si aucun écart ne suffit à raccourcir assez."""
    c = math.cos(math.radians(w_deg)) * ratio
    return math.degrees(math.acos(c)) if c < 1 else 0.0


def _adjust(s: float, gap: float) -> float:
    """Nouveau k signé : D+ trop bas → favoriser les montées, trop haut → le plat."""
    if gap < 0:  # trop bas
        return K_TARGET_CLIMB if s == 0 else (s * K_STEP if s > 0 else s / K_STEP)
    return -K_TARGET_FLAT if s == 0 else (s / K_STEP if s > 0 else s * K_STEP)


def search_loops(
    graph: Graph,
    start: int,
    req: RouteRequest,
    deadline: float,
    cancelled: Callable[[], bool],
    rng: random.Random,
    pois: list[Poi] | None = None,
    stats: dict | None = None,
) -> list[Candidate]:
    """Boucles conformes et distinctes (au plus `req.count`), les meilleures d'abord,
    choisies par le classement parmi un réservoir de LOOP_POOL_FACTOR × `req.count`.

    `pois` (points d'intérêt de la zone) : boucles à objectif essayées d'abord ; les
    exploitables prennent les places avant les boucles sans objectif (`_select`), et les
    points d'intérêt vus en chemin sont notés sur chaque boucle ; None ou [] : boucles
    simples. Moins de 3 conformes : s'y ajoute le meilleur candidat hors tolérance (non
    rejeté), marqué non conforme ; [] si tous les candidats sont rejetés.
    `stats` (facultatif) reçoit « objective_targets » : nombre d'objectifs candidats.
    """
    if cancelled():
        raise JobCancelled()
    return _LoopSearch(graph, start, req, deadline, cancelled, rng, pois, stats).run()
