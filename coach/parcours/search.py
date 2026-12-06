"""Recherche de parcours (spec 6.5) : coût des tronçons, A*, itinéraires A→B, boucles.

Les boucles relient le départ à 2 ou 3 points de passage posés sur un cercle autour
du départ ; le rayon est ajusté par dichotomie sur la distance (estimée par les sommes
du graphe, peu coûteuses), et pour une cible de D+ le coefficient de relief `k` est
réajusté sur le D+ mesuré par `check` (analyze_gpx), la référence de l'appli.

La recherche ne modifie pas le graphe : les points de passage s'accrochent sur un
nœud existant (une scission par `snap` changerait les ids des arêtes des chemins
déjà construits).
"""

import heapq
import math
import random
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from coach.parcours.appeal import appeal_factor, is_car_free_class, node_scores
from coach.parcours.interest import interest_score
from coach.parcours.graph import SAMPLE_STEP_M, SNAP_MAX_M, Graph
from coach.parcours.models import RouteRequest
from coach.parcours.osm import PROFILES, CostClass
from coach.parcours.trace import (
    D_PLUS_SMALL_TARGET,
    D_PLUS_SMALL_TOL_M,
    D_PLUS_TOL,
    Check,
    Step,
    check,
)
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
LOOP_ROUNDS = 3  # tours de directions (décalés) tant que < 3 boucles conformes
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

# -- classement --
# Palier de D+ (plat / max) : max(D_PLUS_BAND_M, D_PLUS_BAND_SHARE × |meilleur D+|) ;
# à palier égal, l'intérêt départage.
D_PLUS_BAND_M, D_PLUS_BAND_SHARE = 10.0, 0.10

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
    `ahead` : le candidat est déjà en avance sur l'objectif (voir `rank`).
    """
    asked = req.distance_km
    dist_gap = abs(c.distance_km - asked) / asked if asked else 0.0
    goal = req.elevation
    interest = -interest_score(c)
    if goal.mode == "target" and req.kind == "a_to_b":
        # Cible de D+ ignorée en A→B (neutre) : conformité puis intérêt.
        return (not c.conforming, interest)
    if goal.mode == "target":
        target = goal.d_plus_m or 0
        if c.conforming:
            return (False, 0, not ahead, interest)
        # Hors tolérance : l'écart total départage déjà ; inutile d'ajouter dist_gap.
        metric = dist_gap + abs(c.d_plus_m - target) / max(target, 1)
        return (True, metric, not ahead, interest)
    # Plat / max : paliers de D+ autour du meilleur, puis l'intérêt. Un candidat non
    # conforme ne l'est que par sa distance : le plus proche de la demande d'abord.
    band = 0
    if best is not None:
        width = max(D_PLUS_BAND_M, D_PLUS_BAND_SHARE * abs(best))
        band = int(abs(c.d_plus_m - best) // width)
    return (not c.conforming, 0.0 if c.conforming else dist_gap, band, not ahead, interest)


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
    # Le drapeau « en avance sur l'objectif » est calculé à la Task 7 : faux d'ici là.
    ahead = False
    return sorted(kept, key=lambda x: _rank_key(x[1], req, best, ahead))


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


def _cancel_backtracks(path: list[Step]) -> list[Step]:
    """Retire les allers-retours (même arête prise dans un sens puis dans l'autre),
    par exemple vers un point de passage."""
    stack: list[Step] = []
    for step in path:
        if stack and stack[-1][0] == step[0] and stack[-1][1] != step[1]:
            stack.pop()
        else:
            stack.append(step)
    return stack


def _short_urban(graph: Graph, seg: list[Step]) -> bool:
    length = _length(graph, seg)
    forest = sum(graph.edges[e].length_m * graph.edges[e].forest_share for e, _ in seg)
    return length <= LOLLIPOP_MAX_M and forest < LOLLIPOP_FOREST_MAX * length


def cut_lollipops(graph: Graph, path: list[Step], start: int) -> list[Step]:
    """Retire les raquettes courtes hors forêt et les allers-retours qu'elles laissent.

    Une raquette est un morceau du chemin qui revient sur un nœud déjà passé (tour de
    parking, de pâté de maisons). Le retour final au départ n'en est pas une, et rien
    n'est coupé si le chemin restant serait vide : `path` est alors rendu tel quel.
    """
    out = _cancel_backtracks(path)
    while True:
        nodes = [start] + [
            graph.edges[e].v if fwd else graph.edges[e].u for e, fwd in out
        ]
        seen: dict[int, int] = {}
        cut: tuple[int, int] | None = None
        for i, n in enumerate(nodes):
            j = seen.get(n)
            if (
                j is not None
                and not (j == 0 and i == len(nodes) - 1)
                and _short_urban(graph, out[j:i])
            ):
                cut = (j, i)
                break
            seen[n] = i  # dernier passage : la plus petite raquette est détectée
        if cut is None:
            return out
        shorter = _cancel_backtracks(out[: cut[0]] + out[cut[1] :])
        if not shorter:
            return out if out else path
        out = shorter


class _LoopSearch:
    def __init__(
        self,
        graph: Graph,
        start: int,
        req: RouteRequest,
        deadline: float,
        cancelled: Callable[[], bool],
        rng: random.Random,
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

    def _build(self, angles: list[float], r: float, p: CostParams) -> list[Step] | None:
        wps = [self._waypoint(a, r) for a in angles]
        if any(w is None for w in wps):
            return None
        seq = [self.start, *wps, self.start]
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
        return cut_lollipops(self.g, steps, self.start) or None

    def _fit_radius(
        self, angles: list[float], r0: float, p: CostParams, goal_m: float
    ) -> tuple[list[Step], float, float] | None:
        """Dichotomie sur le rayon : (chemin, longueur estimée, rayon) le plus proche."""
        lo, hi = R_MIN * self.base_r, R_MAX * self.base_r
        r = min(max(r0, lo), hi)
        best: tuple[float, list[Step], float, float] | None = None
        for _ in range(RADIUS_ITERS):
            if not self._poll():
                break
            path = self._build(angles, r, p)
            if path is None:
                hi = r  # point de passage introuvable ou injoignable : se rapprocher
            else:
                length = _length(self.g, path)
                gap = abs(length - goal_m)
                if best is None or gap < best[0]:
                    best = (gap, path, length, r)
                if gap <= FIT_TOL * goal_m:
                    break
                if length < goal_m:
                    lo = r
                else:
                    hi = r
                r_new = r * goal_m / length if length > 0 else hi
                if lo < r_new < hi:
                    r = r_new
                    continue
            r = (lo + hi) / 2
        return None if best is None else (best[1], best[2], best[3])

    def direction(self, theta: float) -> Candidate | None:
        """Meilleur candidat contrôlé pour un cap de départ."""
        req = self.req
        angles = [
            theta + i * WAYPOINT_SPACING_DEG
            + self.rng.uniform(-WAYPOINT_JITTER_DEG, WAYPOINT_JITTER_DEG)
            for i in range(self.n_wp)
        ]
        target = req.elevation.d_plus_m if req.elevation.mode == "target" else None
        mode, k = _fixed_relief(req)
        s = 0.0  # cible de D+ : > 0 « climb » (k = s), < 0 « flat » (k = −s)
        r = self.base_r
        dist_ratio = 1.0  # distance contrôlée / somme du graphe
        up_ratio: float | None = None  # D+ contrôlé / somme du graphe
        best: Candidate | None = None
        attempts = 1 + (K_READJUSTS if target is not None else 0)
        for attempt in range(attempts):
            if target is not None:
                mode = "neutral" if s == 0 else ("climb" if s > 0 else "flat")
                k = abs(s)
            p = _params(req, mode, k, self.kept_used)
            fit = self._fit_radius(angles, r, p, self.goal_m / dist_ratio)
            if fit is None:
                break
            path, est_len, r = fit
            if target is not None and up_ratio is not None and attempt < attempts - 1:
                # D+ prévu (sommes du graphe corrigées) nettement hors cible :
                # inutile de contrôler, on réajuste k directement.
                gap = _up(self.g, path) * up_ratio - target
                if abs(gap) > 1.5 * _d_plus_tol(target):
                    s = _adjust(s, gap)
                    continue
            c = check(self.g, path, req)
            if est_len > 0:
                dist_ratio = c.distance_km * 1000 / est_len
            est_up = _up(self.g, path)
            if est_up > 0:
                up_ratio = c.d_plus_m / est_up
            if not c.rejected and (
                best is None or _rank_key(c, req) < _rank_key(best[1], req)
            ):
                best = (path, c)
            if target is None:
                break
            gap = c.d_plus_m - target
            if abs(gap) <= _d_plus_tol(target):
                break
            s = _adjust(s, gap)
            if not self._poll():
                break
        return best

    def run(self) -> list[Candidate]:
        req = self.req
        retained: list[Candidate] = []
        others: list[Candidate] = []
        step = 360.0 / LOOP_DIRECTIONS
        pool = math.ceil(LOOP_POOL_FACTOR * req.count)  # conformes distincts visés
        for rnd in range(LOOP_ROUNDS):
            # Tours suivants : caps décalés d'une demi, puis d'un quart de pas.
            offset = (0.0, step / 2, step / 4)[rnd]
            thetas = [offset + i * step for i in range(LOOP_DIRECTIONS)]
            self.rng.shuffle(thetas)
            for theta in thetas:
                if len(retained) >= pool or not self._poll():
                    break
                cand = self.direction(theta)
                if cand is None:
                    continue
                path, c = cand
                distinct = all(
                    overlap(self.g, path, p) <= LOOP_OVERLAP_MAX for p, _ in retained
                )
                if c.conforming and distinct:
                    retained.append(cand)
                    for e in {e for e, _ in path}:
                        self.kept_used[e] = self.kept_used.get(e, 0.0) + KEPT_PENALTY
                elif not c.conforming:
                    others.append(cand)
            if len(retained) >= pool or not self._poll():
                break
        out = rank(retained, req)[: req.count]
        if len(out) < LOOP_MIN_PROPOSALS and len(out) < req.count:
            # Moins de 3 conformes : la meilleure hors tolérance, marquée comme telle.
            for cand in rank(others, req):
                if all(overlap(self.g, cand[0], p) <= LOOP_OVERLAP_MAX for p, _ in out):
                    out.append(cand)
                    break
        return out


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
) -> list[Candidate]:
    """Boucles conformes et distinctes (au plus `req.count`), les meilleures d'abord,
    choisies par le classement parmi un réservoir de LOOP_POOL_FACTOR × `req.count`.

    Moins de 3 conformes : s'y ajoute le meilleur candidat hors tolérance (non
    rejeté), marqué non conforme ; [] si tous les candidats sont rejetés.
    """
    if cancelled():
        raise JobCancelled()
    return _LoopSearch(graph, start, req, deadline, cancelled, rng).run()
