"""Tours par les points imposés (spec 5.6) : plus court tour, boucles de secours, aller simple.

Près de la plus petite distance possible, l'enchaînement de liaisons ne trouve presque
rien : les points imposés ne lui laissent pas de choix. On part alors du tour lui-même.
Ses chemins sont dosés entre le plus court et le plus agréable pour tomber sur la
distance demandée ; s'il reste trop court même au plus agréable, un point libre l'allonge.
"""

import heapq
import math
import random
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from itertools import chain

import numpy as np

from coach.parcours.geo import LocalProjection, Sector
from coach.parcours.graph import Graph
from coach.parcours.models import DISTANCE_MIN_KM, JobCancelled, RouteRequest
from coach.parcours.orders import best_stops
from coach.parcours.poi import Poi
from coach.parcours.search import (
    A_TO_B_OVERLAP_MAX,
    A_TO_B_TRIES,
    A_TO_B_VARIANTS,
    ASTAR_POLL,
    KEPT_PENALTY,
    LOOP_MIN_PROPOSALS,
    LOOP_OVERLAP_MAX,
    LOOP_REUSE_PENALTY,
    Candidate,
    CostParams,
    ReliefMode,
    _astar,
    _base_cost,
    _Costs,
    _fixed_relief,
    _length,
    _params,
    control,
    cut_lollipops,
    keeps_side,
    overlap,
    rank,
    visits_all,
)
from coach.parcours.trace import DISTANCE_TOL, Step, check
from coach.parcours.via import Vias

TOUR_ORDERS = 3  # ordres de passage essayés, les plus courts d'abord
# Dès 3 points, ou quand monter la côte choisie prend l'essentiel de la distance, les
# boucles se ressemblent forcément : on les admet plus proches, comme les variantes d'un
# aller simple.
VIA_OVERLAP_FROM = 3
VIA_OVERLAP_MAX = 0.7
ROUND_DOWN = 0.01  # 6,01 km s'annoncent « 6 km », que la tolérance couvre largement

# -- plus court tour --
# Reprendre un tronçon coûte de plus en plus cher : le premier tour accepté ne s'écarte des
# plus courts chemins que là où il le faut. Les deux derniers poids forcent les détours.
SHARE_PENALTIES = (*(k / 10 for k in range(12)), 4.0, 20.0)
SHARE_MEMORY = 0.05  # surcoût gardé, à chaque passe, par un tronçon encore repris
TIGHT_TIME_S = 1.5  # temps laissé au plus court tour
TOUR_ERROR = 0.05  # il est au plus trop long d'autant (mesuré : 4 % au pire)

# -- dosage --
SHORTEST, NICEST = 0.0, 1.0  # exposant des préférences : 0 = la longueur seule compte
DOSE_TRIES = 4  # dosages intermédiaires essayés par ordre
TOUR_FIT = 0.048  # écart admis à la distance, juste sous celui du contrôle (5 %)

# -- point libre --
FREE_SAMPLE = 600
FREE_REACH = 0.45  # distance au départ, en part de la distance demandée
FREE_CHOICES = 15  # tirage parmi les meilleures estimations
FREE_GAP_MAX = 0.12  # estimation trop loin de la distance demandée : inutile d'essayer
DETOUR = 1.35  # chemin / vol d'oiseau, au départ ; corrigé à chaque essai
DETOUR_STEP = 0.3
DETOUR_MIN, DETOUR_MAX = 1.0, 2.5


def via_overlap_max(vias: Vias | None) -> float:
    """Part de longueur que deux boucles proposées peuvent avoir en commun."""
    # Arrêts, et non nœuds : la côte compte pour un point (conception, 6.3).
    alike = vias is not None and (vias.tight or len(vias.stops) >= VIA_OVERLAP_FROM)
    return VIA_OVERLAP_MAX if alike else LOOP_OVERLAP_MAX


def announced_km(shortest_km: float) -> float:
    """Distance à demander pour que le plus court tour y tienne : au km près s'il reste
    dans la tolérance, sinon au dixième (4,6 km annoncés « 5 km » ne donneraient rien)."""
    whole = math.ceil(round(shortest_km / (1 + ROUND_DOWN), 2))
    if shortest_km >= whole * (1 - DISTANCE_TOL):
        return max(float(whole), DISTANCE_MIN_KM)
    return max(math.ceil(round(shortest_km * 10, 2)) / 10, DISTANCE_MIN_KM)


class _Dosed(_Costs):
    """Coûts entre la longueur seule (`taste` 0) et toutes les préférences (1)."""

    def __init__(self, graph: Graph, taste: float):
        super().__init__(graph)
        self.taste = taste

    def get(self, table: dict, edge_id: int, forward: bool, p: CostParams) -> float:
        c = table.get((edge_id, forward))
        if c is None:
            c = _base_cost(self.graph, edge_id, forward, p)
            length = self.graph.edges[edge_id].length_m
            if length > 0 and self.taste != NICEST:
                c = length * (c / length) ** self.taste
            table[edge_id, forward] = c
        return c


class _Tours:
    """Tours d'une demande, du départ à l'arrivée par les points imposés."""

    def __init__(
        self,
        graph: Graph,
        start: int,
        end: int,
        req: RouteRequest,
        vias: Vias | None,
        deadline: float,
        cancelled: Callable[[], bool],
    ):
        self.g, self.start, self.end, self.req, self.vias = graph, start, end, req, vias
        self.deadline, self.cancelled = deadline, cancelled
        self.nodes = vias.nodes if vias is not None else ()
        self.forced = vias.forced if vias is not None else frozenset()
        self.climb = vias.climb if vias is not None else None
        self._costs: dict[float, _Dosed] = {}

    def late(self) -> bool:
        if self.cancelled():
            raise JobCancelled()
        return time.monotonic() > self.deadline

    def costs(self, taste: float) -> _Dosed:
        return self._costs.setdefault(taste, _Dosed(self.g, taste))

    def climbs(self, a: int, b: int) -> bool:
        """La liaison de `a` à `b` est-elle la côte choisie ?"""
        return self.climb is not None and (a, b) == (self.climb.bottom, self.climb.top)

    def join(
        self,
        stops: Sequence[int],
        taste: float,
        used: dict[int, float] | None = None,
        relief: tuple[ReliefMode, float] = ("neutral", 0.0),
    ) -> list[Step] | None:
        """Chemin d'arrêt en arrêt, les tronçons déjà pris étant pénalisés sauf s'il n'y a
        pas d'autre accès ; None sans chemin, ou si le nettoyage fait perdre un point."""
        used = dict(used or {})
        if self.vias is not None:
            for e in self.vias.avoid:
                used[e] = used.get(e, 0.0) + LOOP_REUSE_PENALTY
        p = _params(self.req, *relief, used)
        path: list[Step] = []
        for a, b in zip(stops, stops[1:]):
            if self.climbs(a, b):
                path += self.climb.steps
                continue
            leg = _astar(self.g, a, b, p, self.costs(taste), self.deadline, self.cancelled)
            if leg is None:
                return None
            for e, _ in leg:
                if e not in self.forced:
                    used[e] = used.get(e, 0.0) + LOOP_REUSE_PENALTY
            path += leg
        path = cut_lollipops(self.g, path, self.start, self.nodes) if path else path
        return path if path and visits_all(self.g, path, self.start, self.vias) else None

    def tight(self, stops: Sequence[int], deadline: float = math.inf) -> Iterator[Candidate]:
        """Boucles acceptées par le contrôle, au plus près des plus courts chemins.

        Toutes les liaisons sont cherchées ensemble : celles qui se partagent un tronçon
        s'en écartent peu à peu, là où le détour coûte le moins. Les faire l'une après
        l'autre laisserait la première prendre le seul chemin dont la dernière a besoin."""
        pairs = list(zip(stops, stops[1:]))
        legs: list[list[Step]] = [
            list(self.climb.steps) if self.climbs(a, b) else [] for a, b in pairs
        ]
        past: dict[int, float] = {}
        shared: set[int] = set()
        for penalty in SHARE_PENALTIES:
            for i, (a, b) in enumerate(pairs):
                if self.climbs(a, b):
                    continue  # c'est aux autres liaisons de s'en écarter
                if legs[i] and not any(e in shared for e, _ in legs[i]):
                    continue  # rien ne la gêne : elle est déjà au plus court
                if self.late() or time.monotonic() > deadline:
                    return
                used = dict(past)
                for e, n in self._uses(legs[:i] + legs[i + 1 :]).items():
                    used[e] = used.get(e, 0.0) + penalty * n
                leg = _astar(
                    self.g, a, b, _params(self.req, "neutral", 0.0, used),
                    self.costs(SHORTEST), self.deadline, self.cancelled,
                )
                if leg is None:
                    return
                legs[i] = leg
            shared = {e for e, n in self._uses(legs).items() if n > 1}
            for e in shared:
                past[e] = past.get(e, 0.0) + SHARE_MEMORY
            path = cut_lollipops(self.g, [s for leg in legs for s in leg], self.start, self.nodes)
            if path and visits_all(self.g, path, self.start, self.vias):
                c = check(self.g, path, self.req, vias=self.vias)
                if not c.rejected:
                    yield path, c
            if not shared:
                return  # plus rien à écarter

    def _uses(self, legs: Sequence[list[Step]]) -> Counter[int]:
        """Nombre de liaisons par tronçon, hors seul accès à un point."""
        return Counter(e for leg in legs for e in {e for e, _ in leg} if e not in self.forced)

    def lengths(self, taste: float) -> dict[tuple[int, int], float]:
        """Longueur (m) du meilleur chemin entre deux arrêts, infinie s'il n'y en a pas."""
        stops = list(dict.fromkeys((self.start, *self.nodes, self.end)))
        dist = {(a, b): 0.0 if a == b else math.inf for a in stops for b in stops}
        for a in stops:
            dist.update(((a, b), m) for b, m in self._lengths_from(a, set(stops), taste))
        return dist

    def _lengths_from(self, src: int, targets: set[int], taste: float):
        p = _params(self.req, "neutral", 0.0, {})
        costs = self.costs(taste)
        table = costs.table(p)
        left = set(targets)
        best = {src: 0.0}
        done: set[int] = set()
        heap = [(0.0, src, 0.0)]
        while heap and left:
            c, n, length = heapq.heappop(heap)
            if n in done:
                continue
            done.add(n)
            if len(done) % ASTAR_POLL == 0 and self.late():
                return
            if n in left:
                left.discard(n)
                yield n, length
            for eid, fwd in self.g.adj[n]:
                e = self.g.edges[eid]
                m = e.v if fwd else e.u
                cost = c + costs.get(table, eid, fwd, p)
                if m not in done and cost < best.get(m, math.inf):
                    best[m] = cost
                    heapq.heappush(heap, (cost, m, length + e.length_m))

    def orders(
        self, dist: dict[tuple[int, int], float], count: int = TOUR_ORDERS
    ) -> list[tuple[float, tuple[int, ...]]]:
        """(longueur, arrêts du départ à l'arrivée compris), le plus court d'abord. Le bas et
        le haut de la côte se suivent toujours."""
        stops = self.vias.stops if self.vias is not None else ()
        return best_stops(dist, self.start, stops, self.end, count)


def shortest_tour(
    graph: Graph,
    start: int,
    req: RouteRequest,
    vias: Vias,
    deadline: float,
    cancelled: Callable[[], bool],
) -> Candidate | None:
    """Plus courte boucle trouvée qui passe par tous les points et respecte les règles de
    reprise ; None si aucun des `TOUR_ORDERS` meilleurs ordres n'en donne une.

    Faite une liaison après l'autre, elle suffit quand la distance demandée la dépasse.
    Sinon elle est raffinée, et n'est plus trop longue que de `TOUR_ERROR` au plus."""
    tours = _Tours(graph, start, start, req, vias, deadline, cancelled)
    if tours.late():
        return None
    orders = tours.orders(tours.lengths(SHORTEST))
    best: Candidate | None = None

    def beaten(length: float) -> bool:
        return best is not None and length / 1000 >= best[1].distance_km

    for length, stops in orders:
        path = None if beaten(length) else tours.join(stops, SHORTEST)
        if path is not None:
            c = check(graph, path, req, vias=vias)
            if not c.rejected and not beaten(c.distance_km * 1000):
                best = (path, c)
    if best is not None and best[1].distance_km <= req.distance_km:
        return best
    stop = time.monotonic() + TIGHT_TIME_S
    for length, stops in orders:
        if beaten(length):
            break  # aucun ordre suivant ne peut faire moins
        for path, c in tours.tight(stops, stop):
            if not beaten(c.distance_km * 1000):
                best = (path, c)
    return best


def tour_loops(
    graph: Graph,
    start: int,
    req: RouteRequest,
    deadline: float,
    cancelled: Callable[[], bool],
    rng: random.Random,
    *,
    vias: Vias | None = None,
    sector: Sector | None = None,
    pois: Sequence[Poi] = (),
    kept: Sequence[Candidate] = (),
    want: int = LOOP_MIN_PROPOSALS,
) -> list[Candidate]:
    """Boucles non rejetées à la distance demandée, par tous les points et du côté choisi,
    jusqu'à `want` conformes avec celles de `kept`, dont elles diffèrent.

    Hors tolérance (le D+ n'est pas visé ici), elles sont rendues aussi."""
    search = _TourLoops(
        graph, start, req, deadline, cancelled, rng, vias, sector, pois, kept, want
    )
    return search.run()


class _TourLoops:
    def __init__(self, graph, start, req, deadline, cancelled, rng, vias, sector, pois, kept, want):
        self.g, self.start, self.req, self.rng = graph, start, req, rng
        self.vias, self.sector, self.pois = vias, sector, list(pois)
        self.tours = _Tours(graph, start, start, req, vias, deadline, cancelled)
        self.goal_m = req.distance_km * 1000
        self.overlap_max = via_overlap_max(vias)
        self.known = list(kept)
        self.good: list[Candidate] = []
        self.near: list[Candidate] = []
        self.missing = want - len(kept)

    def run(self) -> list[Candidate]:
        if self.missing > 0 and not self.tours.late():
            if self.vias is not None:
                self._dosed()
            self._with_free_point()
        return self.good + self.near

    def _full(self) -> bool:
        return len(self.good) >= self.missing or self.tours.late()

    def _gap(self, path: list[Step]) -> float:
        """Écart à la distance demandée, en part de celle-ci."""
        return _length(self.g, path) / self.goal_m - 1

    def _add(self, path: list[Step]) -> bool:
        """Contrôle la boucle et la garde ; faux si elle est rejetée."""
        c = control(self.g, path, self.start, self.req, None, self.pois, vias=self.vias)
        if c.rejected or not keeps_side(self.g, path, self.start, self.sector, self.vias):
            return False
        others = self.known + self.good + ([] if c.conforming else self.near)
        if all(overlap(self.g, path, p) <= self.overlap_max for p, _ in others):
            (self.good if c.conforming else self.near).append((path, c))
        return True

    def _dosed(self) -> None:
        """Le tour seul, entre le plus court et le plus agréable."""
        for length, stops in self.tours.orders(self.tours.lengths(SHORTEST)):
            if self._full() or length > (1 + TOUR_FIT) * self.goal_m:
                return
            low, high, taste = SHORTEST, NICEST, NICEST
            for attempt in range(1 + DOSE_TRIES):
                path = self.tours.join(stops, taste)
                if path is None:
                    break
                gap = self._gap(path)
                if abs(gap) <= TOUR_FIT and self._add(path):
                    break
                if attempt == 0 and gap < 0:
                    break  # trop court au plus agréable
                if attempt == 0 and not self._tight(stops):
                    break  # trop long même au plus court, ou trouvé
                if attempt > 0:
                    low, high = (low, taste) if gap > 0 else (taste, high)
                taste = (low + high) / 2

    def _tight(self, stops: Sequence[int]) -> bool:
        """Garde les plus courts tours qui ont la bonne distance ; vrai s'il n'y en a pas et
        qu'ils sont plus courts que demandé, donc à allonger."""
        stop = time.monotonic() + TIGHT_TIME_S
        shorter = found = False
        # Le tour rapide d'abord : avec beaucoup de points, l'autre peut manquer de temps.
        quick = self.tours.join(stops, SHORTEST)
        paths = chain([quick] if quick else [], (p for p, _ in self.tours.tight(stops, stop)))
        for path in paths:
            gap = self._gap(path)
            shorter |= gap < 0
            found |= abs(gap) <= TOUR_FIT and self._add(path)
        return shorter and not found

    def _with_free_point(self) -> None:
        """Le tour agréable, allongé d'un point libre entre deux arrêts."""
        if self._full():
            return
        free = self._free_nodes()
        dist = self.tours.lengths(NICEST)
        project = LocalProjection(self.g.nodes[self.start])
        spots = np.array([project.to_xy(*self.g.nodes[n]) for n in free]).reshape(-1, 2)

        def flight(node: int) -> np.ndarray:
            return np.hypot(*(spots - project.to_xy(*self.g.nodes[node])).T)

        # Une ligne par arrêt après lequel on s'écarte : longueur du reste, vol du détour.
        places: list[tuple[tuple[int, ...], int]] = []
        rest: list[float] = []
        flights: list[np.ndarray] = []
        for length, stops in self.tours.orders(dist):
            for i, (a, b) in enumerate(zip(stops, stops[1:]), 1):
                if self.tours.climbs(a, b):
                    continue  # la côte se monte d'une traite
                places.append((stops, i))
                rest.append(length - dist[a, b])
                flights.append(flight(a) + flight(b))
        if not free or not places:
            return
        base, fly = np.array(rest)[:, None], np.array(flights)
        usable = np.ones(len(free), dtype=bool)
        detour = DETOUR
        while not self._full():
            gaps = np.abs(base + detour * fly - self.goal_m) / self.goal_m
            gaps[:, ~usable] = math.inf
            ranked = np.argsort(gaps, axis=None, kind="stable")[:FREE_CHOICES]
            ranked = ranked[gaps.flat[ranked] <= FREE_GAP_MAX]
            if not len(ranked):
                return
            row, col = np.unravel_index(self.rng.choice(ranked.tolist()), gaps.shape)
            usable[col] = False
            stops, i = places[row]
            path = self.tours.join((*stops[:i], free[col], *stops[i:]), NICEST)
            if path is None:
                continue
            seen = (_length(self.g, path) - base[row, 0]) / max(fly[row, col], 1.0)
            detour += DETOUR_STEP * (min(max(seen, DETOUR_MIN), DETOUR_MAX) - detour)
            if abs(self._gap(path)) <= TOUR_FIT:
                self._add(path)

    def _free_nodes(self) -> list[int]:
        """Nœuds tirés au sort où la boucle peut passer, sur un chemin sans voiture si c'est
        demandé (et s'il y en a)."""
        project = LocalProjection(self.g.nodes[self.start])
        reach = FREE_REACH * self.goal_m
        taken = {self.start, *self.tours.nodes}
        near = []
        for n in sorted(self.g.nodes):
            x, y = project.to_xy(*self.g.nodes[n])
            if n in taken or math.hypot(x, y) > reach:
                continue
            if self.sector is None or self.sector.holds(x, y):
                near.append(n)

        def on(classes: tuple[str, ...] | None) -> list[int]:
            return [
                n
                for n in near
                if any(
                    not e.no_waypoint and (classes is None or e.cls in classes)
                    for e in (self.g.edges[eid] for eid, _ in self.g.adj[n])
                )
            ]

        nodes = (on(("car_free",)) if self.req.terrain.car_free else []) or on(None)
        return self.rng.sample(nodes, min(FREE_SAMPLE, len(nodes)))


def via_routes(
    graph: Graph,
    start: int,
    end: int,
    req: RouteRequest,
    deadline: float,
    cancelled: Callable[[], bool],
    vias: Vias,
) -> list[Candidate]:
    """Aller simple par tous les points, dans le meilleur ordre : jusqu'à 3 variantes,
    chacune pénalisant les tronçons déjà proposés, comme `search_a_to_b`."""
    tours = _Tours(graph, start, end, req, vias, deadline, cancelled)
    if tours.late():
        return []
    best = tours.orders(tours.lengths(NICEST), 1)
    used: dict[int, float] = {}
    kept: list[Candidate] = []
    wanted = min(A_TO_B_VARIANTS, req.count)
    for attempt in range(A_TO_B_TRIES if best else 0):
        if len(kept) >= wanted or (attempt > 0 and tours.late()):
            break
        path = tours.join(best[0][1], NICEST, used, _fixed_relief(req))
        if path is None:
            break
        for e in {e for e, _ in path}:
            used[e] = used.get(e, 0.0) + KEPT_PENALTY
        if any(overlap(graph, path, p) > A_TO_B_OVERLAP_MAX for p, _ in kept):
            continue
        c = check(graph, path, req, vias=vias)
        if not c.rejected:
            kept.append((path, c))
    return rank(kept, req)
