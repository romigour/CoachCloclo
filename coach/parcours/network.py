"""Réseau de points et de liaisons pour construire des boucles par le relief
(conception du 2026-12-15, 5.2).

Les points sont le bas et le haut des meilleures côtes, des nœuds ordinaires bien notés,
des sommets et des creux. Une liaison est un chemin tout prêt d'un point à un autre, avec
sa longueur, son D+ et son coût : l'enchaînement (`chain.py`) n'a plus qu'à les additionner.
"""

import gc
import heapq
import math
import random
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import cached_property

import numpy as np

from coach.parcours.appeal import is_car_free_class, node_scores
from coach.parcours.climbs import Climb, detect_climbs
from coach.parcours.geo import LocalProjection, Sector
from coach.parcours.graph import Graph
from coach.parcours.models import JobCancelled, RouteRequest
from coach.parcours.osm import PROFILES
from coach.parcours.search import (
    LOOP_REUSE_PENALTY,
    _astar,
    _base_cost,
    _cancel_backtracks,
    _Costs,
    _fixed_relief,
    _length,
    _params,
    _reachable,
    _up,
)
from coach.parcours.trace import SPUR_MAX_M, Step
from coach.parcours.via import Vias

# -- points --
MAX_POINTS = 180  # cible de D+ et « max », départ non compris
FLAT_POINTS = 160
MAX_CLIMBS = 70
# Nœuds ordinaires gardés à côté des côtes : sans eux, aucun D+ faible n'est possible.
REGULAR_POINTS_GENTLE = 80  # cible d'au plus GENTLE_M_PER_KM
REGULAR_POINTS_STEEP = 40
GENTLE_M_PER_KM = 25.0
POINT_RANGE = 0.40  # distance au départ à vol d'oiseau, en part de la distance demandée
CLIMB_MIN_UP_M = 30.0
CLIMB_MIN_CAR_FREE = 0.70  # « Sans voiture » coché
CLIMB_FULL_GRADE = 0.10  # pente à partir de laquelle le D+ d'une côte compte en entier
SAME_CLIMB_M = 250.0  # deux côtes de mêmes cases (bas et haut) n'en font qu'une
CELL_M = 300.0
CELL_GROWTH = 1.15

# -- liaisons --
LEG_SHARE = 0.35  # longueur maximale, en part de la distance demandée…
FLAT_LEG_SHARE = 0.30
LEG_MIN_M, LEG_MAX_M = 2500.0, 9000.0  # …bornée
LEG_SHORTEST_M = 200.0
HOME_SHARE = 0.45  # retour au départ, en part de la distance demandée
DIRECT_GAIN = 0.15  # liaison directe départ ↔ point : plus courte d'au moins cette part
# Un nœud plus loin du départ que cette part de la distance n'est sur aucune boucle.
ZONE_SHARE = 0.55
# Une liaison n'est utile que si aller au point, la suivre et rentrer tient dans cette part
# de la distance (au-delà de 1, pour les allers-retours retirés aux raccords).
ROUND_TRIP_MAX = 1.08
CONTRACT_DEGREE = 4  # voisins au plus d'un nœud retiré du calcul des liaisons
# -- points imposés --
VIA_REACH = 1.0  # chemins cherchés vers un point imposé, en part de la distance demandée
# Point mal desservi : presque toutes ses liaisons partent par le même chemin, trop long
# pour un aller-retour. On lui en cherche d'autres, qui l'évitent.
STEM_SHARE = 0.8
STEM_PENALTY = 20.0  # poids des tronçons à éviter : même une route passe avant
SECOND_LIMIT = 1.3  # ces liaisons peuvent être plus longues que les autres
# Poids des tronçons de la côte choisie pour les autres liaisons : la descendre pour la
# remonter gâcherait la boucle.
CLIMB_PENALTY = 20.0
# -- montées refaites --
REPEAT_MAX = 60
REPEAT_MIN_UP_M = 40.0
REPEAT_MIN_GRADE = 0.05
REPEAT_MAX_M = 2500.0
REPEAT_FULL_UP_M = 120.0  # D+ au-delà duquel une montée plus haute ne vaut pas mieux
REPEAT_SAME_MAX = 0.35  # part de la montée reprise par la descente
REPEAT_LONGER_MAX = 2.5  # descente, en longueurs de montée

# Le calcul des liaisons consulte l'échéance et l'annulation toutes les POLL extractions.
POLL = 2048


@dataclass(frozen=True, eq=False)
class Leg:
    id: int
    a: int  # nœud de départ
    b: int  # nœud d'arrivée
    length_m: float
    up_m: float
    cost: float  # coût de la demande (classe, attrait, forêt, relief en Plat)
    path: tuple[Step, ...]
    after: int | None = None  # montée refaite : seulement juste après la liaison de cet id
    climb: tuple[Step, ...] = ()  # montée refaite : pas de la montée, pour la nommer

    @cached_property
    def edges(self) -> frozenset[int]:
        return frozenset(eid for eid, _ in self.path)


@dataclass
class Network:
    start: int
    points: list[int]  # départ compris
    legs: dict[int, list[Leg]] = field(default_factory=dict)  # sans les retours au départ
    home: dict[int, list[Leg]] = field(default_factory=dict)  # 1 à 3 retours par nœud
    vias: Vias | None = None  # points imposés : toute boucle doit y passer
    sector: Sector | None = None  # côté choisi
    # Point imposé → longueur du meilleur chemin vers lui, depuis chaque point.
    to_via: dict[int, dict[int, float]] = field(default_factory=dict)
    _count: int = 0

    def new_leg(self, a: int, b: int, length_m: float, up_m: float, cost: float,
                path: Iterable[Step], **kw) -> Leg:
        self._count += 1
        return Leg(self._count, a, b, length_m, up_m, cost, tuple(path), **kw)


# -- plus courts chemins -------------------------------------------------------------

# Arc d'un routeur : (position d'arrivée, coût, longueur, D+, pas).
_Arc = tuple[int, float, float, float, tuple[Step, ...]]


class _Tree:
    """Meilleurs chemins depuis (ou vers) un nœud : longueur, D+ et coût par position."""

    def __init__(self, n: int):
        self.length: list[float | None] = [None] * n  # None : pas atteint
        self.up: list[float] = [0.0] * n
        self.cost: list[float] = [math.inf] * n
        self.prev: list[tuple[int, tuple[Step, ...]] | None] = [None] * n

    def path(self, i: int, back: bool = False) -> list[Step]:
        """Pas du chemin entre la racine et la position `i`, dans l'ordre de marche."""
        parts: list[tuple[Step, ...]] = []
        link = self.prev[i]
        while link is not None:
            i, steps = link
            parts.append(steps)
            link = self.prev[i]
        return [step for steps in (parts if back else reversed(parts)) for step in steps]


class _Weighed:
    """Arcs d'un routeur avec un autre coût, calculé quand on les lit."""

    def __init__(self, leaving: Sequence[list[_Arc]], weight: Callable[[int], float]):
        self._leaving, self._weight = leaving, weight

    def __getitem__(self, i: int) -> list[_Arc]:
        weight = self._weight
        return [
            (j, length * weight(steps[0][0]), length, up, steps)
            for j, _, length, up, steps in self._leaving[i]
        ]


class _Router:
    """Dijkstra depuis beaucoup de nœuds d'un même graphe, arcs préparés une fois."""

    def __init__(self, ids: list[int], leaving: Sequence[list[_Arc]], cancelled: Callable[[], bool]):
        self.ids = ids
        self.pos = {n: i for i, n in enumerate(ids)}
        self.leaving = leaving
        self.cancelled = cancelled

    @classmethod
    def of_graph(
        cls,
        graph: Graph,
        nodes: Iterable[int],
        cost: Callable[[int, bool], float],
        cancelled: Callable[[], bool],
    ) -> "_Router":
        ids = sorted(nodes)
        pos = {n: i for i, n in enumerate(ids)}
        leaving: list[list[_Arc]] = []
        for n in ids:
            arcs: list[_Arc] = []
            for eid, fwd in graph.adj[n]:
                e = graph.edges[eid]
                j = pos.get(e.v if fwd else e.u)
                if j is None or ids[j] == n:
                    continue
                c = cost(eid, fwd)
                if c < math.inf:
                    up = e.up_m if fwd else e.down_m
                    arcs.append((j, c, e.length_m, up, ((eid, fwd),)))
            leaving.append(arcs)
        return cls(ids, leaving, cancelled)

    def weighed(self, weight: Callable[[int], float]) -> "_Router":
        """Mêmes arcs, un tronçon chacun, au coût longueur × `weight(id d'arête)`, calculé à
        la demande : pour un seul arbre, c'est plus rapide que de tout préparer."""
        router = _Router.__new__(_Router)
        router.ids, router.pos, router.cancelled = self.ids, self.pos, self.cancelled
        router.leaving = _Weighed(self.leaving, weight)
        return router

    def reversed(self) -> "_Router":
        """Routeur des mêmes arcs pris à l'envers : ses arbres mènent *vers* leur racine."""
        arriving: list[list[_Arc]] = [[] for _ in self.ids]
        for i, arcs in enumerate(self.leaving):
            for j, c, length, up, steps in arcs:
                arriving[j].append((i, c, length, up, steps))
        return _Router(self.ids, arriving, self.cancelled)

    def contracted(self, keep: set[int]) -> "_Router":
        """Routeur plus petit aux mêmes meilleurs chemins entre les nœuds de `keep`.

        Les autres nœuds d'au plus CONTRACT_DEGREE voisins sont retirés un à un, chaque
        passage par eux devenant un arc direct (gardé s'il est le moins cher). Les
        impasses disparaissent, et le calcul des liaisons va deux à trois fois plus vite.
        """
        n = len(self.ids)
        out: list[dict[int, tuple]] = [{} for _ in range(n)]
        into: list[dict[int, tuple]] = [{} for _ in range(n)]
        for i, arcs in enumerate(self.leaving):
            for j, *arc in arcs:
                if j not in out[i] or arc[0] < out[i][j][0]:
                    out[i][j] = into[j][i] = tuple(arc)
        fixed = [node in keep for node in self.ids]
        alive = [True] * n
        polls = 0
        for degree in range(1, CONTRACT_DEGREE + 1):
            stack = [v for v in range(n) if alive[v] and not fixed[v]]
            while stack:
                v = stack.pop()
                polls += 1
                if polls % POLL == 0 and self.cancelled():
                    raise JobCancelled()
                if not alive[v] or fixed[v]:
                    continue
                around = out[v].keys() | into[v].keys()
                if len(around) > degree:
                    continue
                alive[v] = False
                for a, (c1, l1, u1, s1) in into[v].items():
                    for b, (c2, l2, u2, s2) in out[v].items():
                        if a != b and (b not in out[a] or c1 + c2 < out[a][b][0]):
                            out[a][b] = into[b][a] = (c1 + c2, l1 + l2, u1 + u2, s1 + s2)
                for a in into[v]:
                    del out[a][v]
                for b in out[v]:
                    del into[b][v]
                stack.extend(sorted(around))
        left = [v for v in range(n) if alive[v]]
        pos = {v: k for k, v in enumerate(left)}
        return _Router(
            [self.ids[v] for v in left],
            [[(pos[j], *arc) for j, arc in out[v].items()] for v in left],
            self.cancelled,
        )

    def tree(
        self,
        node: int,
        limit_m: float,
        deadline: float | None = None,
        ahead_m: Sequence[float] | None = None,
        total_m: float = math.inf,
    ) -> _Tree | None:
        """Chemins depuis `node`, sans prolonger ceux de plus de `limit_m`, ni ceux dont
        la longueur plus `ahead_m` (reste minimal à parcourir, par position) dépasse
        `total_m` ; None si l'échéance passe. Lève JobCancelled si annulé."""
        src = self.pos[node]
        t = _Tree(len(self.ids))
        length, ups, cost, prev, leaving = t.length, t.up, t.cost, t.prev, self.leaving
        cost[src] = 0.0
        heap = [(0.0, src, 0.0, 0.0)]
        pops = 0
        pop, push = heapq.heappop, heapq.heappush
        while heap:
            d, i, so_far, up = pop(heap)
            pops += 1
            if pops % POLL == 0:
                if self.cancelled():
                    raise JobCancelled()
                if deadline is not None and time.monotonic() > deadline:
                    return None
            if length[i] is not None:
                continue
            length[i] = so_far
            ups[i] = up
            if so_far > limit_m or (ahead_m is not None and so_far + ahead_m[i] > total_m):
                continue
            for j, c, seg, rise, steps in leaving[i]:
                nd = d + c
                if nd < cost[j]:
                    cost[j] = nd
                    prev[j] = (i, steps)
                    push(heap, (nd, j, so_far + seg, up + rise))
        return t


# -- choix des points ----------------------------------------------------------------


class _Points:
    """Choix des points parmi les nœuds `near` (proches, d'où l'on sait revenir)."""

    def __init__(self, graph: Graph, req: RouteRequest, near: set[int],
                 xy: dict[int, tuple[float, float]], rng: random.Random):
        self.g, self.req, self.near, self.xy, self.rng = graph, req, near, xy, rng
        car_free = req.terrain.car_free
        # Nœuds où faire passer une boucle : hors parkings et accès privés.
        self.good = [
            n
            for n in sorted(near)
            if any(
                not graph.edges[eid].no_waypoint
                and (not car_free or is_car_free_class(graph.edges[eid]))
                for eid, _ in graph.adj[n]
            )
        ]

    def _cell(self, n: int, size: float) -> tuple[int, int]:
        x, y = self.xy[n]
        return math.floor(x / size), math.floor(y / size)

    def _cells(self, size: float) -> dict[tuple[int, int], list[int]]:
        cells: dict[tuple[int, int], list[int]] = {}
        for n in self.good:
            cells.setdefault(self._cell(n, size), []).append(n)
        return cells

    def climbs(self, found: Sequence[Climb], max_ends: int) -> list[Climb]:
        """Meilleures côtes, sans deux presque identiques, `max_ends` bouts au plus."""

        def value(c: Climb) -> float:
            return c.up_m * min(1.0, c.grade / CLIMB_FULL_GRADE)

        out: list[Climb] = []
        seen: set[tuple] = set()
        ends: set[int] = set()
        for c in sorted(found, key=lambda c: (-value(c), c.bottom, c.top)):
            if len(out) >= MAX_CLIMBS:
                break
            if c.up_m < CLIMB_MIN_UP_M or c.bottom not in self.near or c.top not in self.near:
                continue
            if self.req.terrain.car_free and c.car_free_share < CLIMB_MIN_CAR_FREE:
                continue
            key = (self._cell(c.bottom, SAME_CLIMB_M), self._cell(c.top, SAME_CLIMB_M))
            if key in seen or len(ends | {c.bottom, c.top}) > max_ends:
                continue
            seen.add(key)
            ends |= {c.bottom, c.top}
            out.append(c)
        return out

    def regular(self, count: int) -> list[int]:
        """Nœud le mieux noté de chaque case d'une grille d'au plus `count` cases."""
        if not self.good:
            return []
        scores = node_scores(self.g)
        xy = np.array([self.xy[n] for n in self.good])
        size = CELL_M
        while True:
            cells = np.floor(xy / size).astype(np.int64)
            if len(np.unique(cells[:, 0] * 1_000_003 + cells[:, 1])) <= count:
                break
            size *= CELL_GROWTH
        cells = self._cells(size)
        return [max(nodes, key=lambda n: (scores.get(n, 0.0), n)) for nodes in cells.values()]

    def extrema(self) -> list[int]:
        """Sommets puis creux : nœud le plus haut (le plus bas) de sa case et des 8 voisines."""
        alt: dict[int, float] = {}
        for n in self.good:
            eid, fwd = self.g.adj[n][0]
            alt[n] = self.g.edges[eid].points[0 if fwd else -1][2]
        cells = self._cells(CELL_M)
        out: list[int] = []
        for sign in (1, -1):
            best = {
                cell: max(nodes, key=lambda n: (sign * alt[n], n)) for cell, nodes in cells.items()
            }
            for (i, j), n in best.items():
                around = (best.get((i + di, j + dj)) for di in (-1, 0, 1) for dj in (-1, 0, 1))
                if all(m is None or sign * alt[n] >= sign * alt[m] for m in around):
                    out.append(n)
        return out


def _regular_count(req: RouteRequest) -> int:
    goal = req.elevation
    if goal.mode == "flat":
        return FLAT_POINTS
    gentle = goal.mode == "target" and (goal.d_plus_m or 0) <= GENTLE_M_PER_KM * req.distance_km
    return REGULAR_POINTS_GENTLE if gentle else REGULAR_POINTS_STEEP


@contextmanager
def _gc_paused() -> Iterator[None]:
    """Suspend le ramasse-miettes cyclique : des centaines de milliers d'arcs sont créés
    d'un coup, sans cycle, et chaque passage reparcourrait tout le graphe (1 à 2 s perdues
    sur une ville)."""
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


# -- réseau --------------------------------------------------------------------------


class _Builder:
    def __init__(self, graph: Graph, start: int, req: RouteRequest, deadline: float,
                 cancelled: Callable[[], bool], rng: random.Random,
                 vias: Vias | None = None, sector: Sector | None = None):
        self.g, self.start, self.req = graph, start, req
        self.deadline, self.cancelled, self.rng = deadline, cancelled, rng
        self.flat = req.elevation.mode == "flat"
        self.goal_m = req.distance_km * 1000
        share = FLAT_LEG_SHARE if self.flat else LEG_SHARE
        self.limit_m = min(max(share * self.goal_m, LEG_MIN_M), LEG_MAX_M)
        # Le relief ne pèse sur les liaisons qu'en Plat : ailleurs, c'est l'enchaînement
        # qui choisit combien monter.
        self.params = _params(req, *(_fixed_relief(req) if self.flat else ("neutral", 0.0)), {})
        proj = LocalProjection(graph.nodes[start])
        zone = ZONE_SHARE * self.goal_m
        self.xy = {}
        for n in _reachable(graph, start):
            x, y = proj.to_xy(*graph.nodes[n])
            if math.hypot(x, y) <= zone:
                self.xy[n] = (x, y)
        self.climb = vias.climb if vias is not None else None
        self.avoid = vias.avoid if vias is not None else frozenset()
        self.router = _Router.of_graph(graph, self.xy, self._route_cost, cancelled)
        self.back_m = max(HOME_SHARE * self.goal_m, self.limit_m)
        reach = self.back_m if vias is None else VIA_REACH * self.goal_m
        self.back = self.router.reversed().tree(start, reach)
        self.net = Network(start, [start], vias=vias, sector=sector)

    def _cost(self, eid: int, fwd: bool) -> float:
        return _base_cost(self.g, eid, fwd, self.params)

    def _penalty(self, eid: int) -> float:
        return CLIMB_PENALTY if eid in self.avoid else 1.0

    def _route_cost(self, eid: int, fwd: bool) -> float:
        """Coût pour choisir un chemin, qui s'écarte de la côte choisie."""
        return self._cost(eid, fwd) * self._penalty(eid)

    def _choose(self, targets: Sequence[int]) -> dict[tuple[int, int], Climb]:
        """Remplit `net.points`, les plus utiles d'abord ; rend les côtes retenues."""
        reach = POINT_RANGE * self.goal_m
        returns = {
            n: i for n, i in self.router.pos.items()
            if n != self.start and self.back.length[i] is not None
        }
        near = {n for n in returns if math.hypot(*self.xy[n]) <= reach} | {self.start}
        vias, sector = self.net.vias, self.net.sector
        if vias is not None:  # retours cherchés plus loin, pour les points imposés seulement
            near = {n for n in near if self.back.length[self.router.pos[n]] <= self.back_m}
        if sector is not None:
            near = {n for n in near if sector.holds(*self.xy[n])}
        must = [n for n in vias.nodes if n in returns] if vias is not None else []
        picker = _Points(self.g, self.req, near, self.xy, self.rng)
        count = _regular_count(self.req)
        climbs: list[Climb] = []
        if not self.flat:
            climbs = picker.climbs(detect_climbs(self.g, self.cancelled), MAX_POINTS - count)
        chosen = dict.fromkeys([self.start, *must, *(n for n in targets if n in returns)])
        chosen.update(dict.fromkeys(n for c in climbs for n in (c.bottom, c.top)))
        chosen.update(dict.fromkeys(picker.regular(count)))
        if not self.flat:
            rest = [n for n in dict.fromkeys(picker.extrema()) if n not in chosen]
            room = max(MAX_POINTS + 1 - len(chosen), 0)
            chosen.update(dict.fromkeys(self.rng.sample(rest, min(room, len(rest)))))
        self.net.points = list(chosen)[: (FLAT_POINTS if self.flat else MAX_POINTS) + 1]
        # Une côte qui recouvre celle qui est choisie la ferait monter deux fois.
        apart = (c for c in climbs if not any(eid in self.avoid for eid, _ in c.steps))
        legs = {(c.bottom, c.top): c for c in apart}
        if self.climb is not None:
            legs[self.climb.bottom, self.climb.top] = self.climb
        return legs

    def _climb_leg(self, c: Climb) -> Leg:
        cost = sum(self._cost(eid, fwd) for eid, fwd in c.steps)
        return self.net.new_leg(c.bottom, c.top, c.length_m, c.up_m, cost, c.steps)

    def _add(self, leg: Leg) -> None:
        table = self.net.home if leg.b == self.start else self.net.legs
        table.setdefault(leg.a, []).append(leg)

    def _homes(self, climbs: dict[tuple[int, int], Climb]) -> None:
        for n in self.net.points[1:]:
            climb = climbs.get((n, self.start))
            if climb is not None:
                self._add(self._climb_leg(climb))
                continue
            i = self.router.pos[n]
            t = self.back
            path = t.path(i, back=True)
            self._add(self.net.new_leg(n, self.start, t.length[i], t.up[i], t.cost[i], path))

    def _direct(self) -> None:
        """Seconde liaison départ ↔ point, par le chemin le plus court en profil « doux »
        (routes calmes admises), quand elle fait gagner au moins DIRECT_GAIN."""
        profile, edges = PROFILES["soft"], self.g.edges
        soft = self.router.weighed(lambda eid: profile[edges[eid].cls] * self._penalty(eid))
        tree = soft.tree(self.start, self.limit_m)
        normal = {leg.b: leg.length_m for leg in self.net.legs.get(self.start, [])}
        for n in self.net.points[1:]:
            length = tree.length[soft.pos[n]]
            if length is None:
                continue
            path = tree.path(soft.pos[n])
            back = [(eid, not fwd) for eid, fwd in reversed(path)]
            home = self.net.home[n][0].length_m
            if n in normal and length <= (1 - DIRECT_GAIN) * normal[n]:
                self._add_path(self.start, n, length, path)
            if length <= (1 - DIRECT_GAIN) * home and not any(
                self.g.edges[eid].oneway for eid, _ in path
            ):
                self._add_path(n, self.start, length, back)

    def _shortest_to_climb(self) -> None:
        """Côte imposée : liaisons les plus courtes du départ au bas et du haut au départ,
        quand elles font gagner au moins DIRECT_GAIN. Les autres suivent les préférences :
        loin de la côte, elles allongent tant le tour qu'aucune boucle ne tient plus dans
        la distance demandée."""
        c, start, reach = self.climb, self.start, VIA_REACH * self.goal_m
        if c.bottom != start and c.bottom in self.router.pos:
            leaving = self.router.weighed(self._penalty)
            tree = leaving.tree(start, reach)
            self._add_shorter(start, c.bottom, tree, leaving.pos[c.bottom], back=False)
        if c.top != start and c.top in self.router.pos:
            arriving = self.router.reversed().weighed(self._penalty)
            tree = arriving.tree(start, reach)
            self._add_shorter(c.top, start, tree, arriving.pos[c.top], back=True)

    def _add_shorter(self, a: int, b: int, tree: _Tree, i: int, back: bool) -> None:
        """Liaison de `a` à `b` par le chemin de `tree` à la position `i`, si elle fait
        gagner au moins DIRECT_GAIN sur celles qui existent."""
        length = tree.length[i]
        table = self.net.home if b == self.start else self.net.legs
        known = [leg.length_m for leg in table.get(a, []) if leg.b == b]
        if length is not None and (not known or length <= (1 - DIRECT_GAIN) * min(known)):
            self._add_path(a, b, length, tree.path(i, back=back))

    def _add_path(self, a: int, b: int, length: float, path: list[Step]) -> None:
        if self.climb is not None and (a, b) == (self.climb.bottom, self.climb.top):
            return  # du bas au haut, seulement par la côte
        cost = sum(self._cost(eid, fwd) for eid, fwd in path)
        if cost < math.inf:
            up = sum(self.g.edge_up(eid, fwd) for eid, fwd in path)
            self._add(self.net.new_leg(a, b, length, up, cost, path))

    def _legs_from(self, n: int, climbs: dict[tuple[int, int], Climb]) -> bool:
        """Liaisons de `n` vers les autres points ; False si l'échéance est passée."""
        # Le départ passe toujours : sans ses liaisons, il n'y a pas de boucle.
        deadline = None if n == self.start else self.deadline
        total = ROUND_TRIP_MAX * self.goal_m - math.hypot(*self.xy[n])
        tree = self.small.tree(n, self.limit_m, deadline, self.ahead, total)
        if tree is None:
            return False
        for m in self.net.points[1:]:
            if m == n:
                continue
            if (climb := climbs.get((n, m))) is not None:
                self._add(self._climb_leg(climb))
                continue
            i = self.small.pos[m]
            length = tree.length[i]
            if length is None or (length < LEG_SHORTEST_M and not self._imposed(n, m)):
                continue
            self._add(self.net.new_leg(n, m, length, tree.up[i], tree.cost[i], tree.path(i)))
        return True

    def _imposed(self, *nodes: int) -> bool:
        vias = self.net.vias
        return vias is not None and any(n in vias.nodes for n in nodes)

    def _ways_to_vias(self) -> None:
        arriving = self.small.reversed()
        for v in (stop.entry for stop in self.net.vias.stops):
            if v not in self.net.home:
                continue
            length = arriving.tree(v, VIA_REACH * self.goal_m).length
            self.net.to_via[v] = {
                n: m for n in self.net.points if (m := length[arriving.pos[n]]) is not None
            }

    def _avoidable_m(self, steps: Iterable[Step]) -> float:
        """Longueur des tronçons, sans ceux qu'un point imposé oblige à prendre."""
        forced = self.net.vias.forced
        return sum(self.g.edges[eid].length_m for eid, _ in steps if eid not in forced)

    def _stem(self, legs: Sequence[Leg]) -> list[Step]:
        """Premiers pas communs à presque toutes les liaisons d'un point."""
        stem: list[Step] = []
        while legs:
            following = Counter(
                leg.path[len(stem)]
                for leg in legs
                if len(leg.path) > len(stem) and leg.path[: len(stem)] == tuple(stem)
            )
            step, count = following.most_common(1)[0] if following else (None, 0)
            if count < STEM_SHARE * len(legs):
                break
            stem.append(step)
        return stem

    def _second_way(self, v: int) -> None:
        """Point imposé au bout d'un bon chemin unique : liaisons par un autre accès, dans
        les deux sens, sans quoi toute boucle y ferait un trop long demi-tour."""
        stem = self._stem(self.net.legs.get(v, []) + self.net.home[v])
        if self._avoidable_m(stem) <= SPUR_MAX_M:
            return
        avoid = {eid for eid, _ in stem if eid not in self.net.vias.forced}
        # Sur tout le graphe : le réseau contracté n'a gardé que le meilleur chemin.
        away = self.router.weighed(
            lambda eid: self._per_m(eid) * (STEM_PENALTY if eid in avoid else 1.0)
        )
        tree = away.tree(v, VIA_REACH * self.goal_m)
        for m in self.net.points:
            length = tree.length[away.pos[m]]
            if m == v or length is None:
                continue
            if m != self.start and length > SECOND_LIMIT * self.limit_m:
                continue
            path = tree.path(away.pos[m])
            if self._avoidable_m(s for s in path if s[0] in avoid) > SPUR_MAX_M:
                continue
            self._add_path(v, m, length, path)
            if not any(self.g.edges[eid].oneway for eid, _ in path):
                self._add_path(m, v, length, [(eid, not fwd) for eid, fwd in reversed(path)])

    def _per_m(self, eid: int) -> float:
        return self._route_cost(eid, True) / max(self.g.edges[eid].length_m, 1e-9)

    def build(self, targets: Sequence[int]) -> Network:
        if time.monotonic() > self.deadline:
            return self.net
        climbs = self._choose(targets)
        if time.monotonic() > self.deadline:
            return self.net
        self._homes(climbs)
        self.small = self.router.contracted(set(self.net.points))
        self.ahead = [math.hypot(*self.xy[n]) for n in self.small.ids]  # retour à vol d'oiseau
        self._legs_from(self.start, climbs)
        self._direct()
        if self.climb is not None:
            self._shortest_to_climb()
        if self.net.vias is not None:
            self._ways_to_vias()
        for n in self.net.points[1:]:
            if time.monotonic() > self.deadline or not self._legs_from(n, climbs):
                break
            if self._imposed(n):
                self._second_way(n)
        return self.net


def build_network(
    graph: Graph,
    start: int,
    req: RouteRequest,
    deadline: float,
    cancelled: Callable[[], bool],
    rng: random.Random,
    targets: Sequence[int] = (),
    *,
    vias: Vias | None = None,
    sector: Sector | None = None,
) -> Network:
    """Points autour du départ et liaisons entre eux. À l'échéance, les points restants
    n'ont pas de liaison vers les autres, seulement un retour au départ. Échéance passée
    avant les liaisons : réseau vide.

    `targets` : nœuds à garder parmi les points (objectifs), s'ils sont à portée.
    `vias` : points imposés, toujours gardés. `sector` : côté où prendre les autres points.
    Lève JobCancelled si `cancelled()` devient vrai.
    """
    if cancelled():
        raise JobCancelled()
    with _gc_paused():
        builder = _Builder(graph, start, req, deadline, cancelled, rng, vias, sector)
        return builder.build(targets)


def add_repeats(
    graph: Graph,
    net: Network,
    req: RouteRequest,
    deadline: float,
    cancelled: Callable[[], bool],
) -> int:
    """Ajoute des liaisons qui refont une montée : depuis le haut, redescendre par un autre
    chemin, puis remonter par le même. Chacune ne peut que suivre sa montée (`after`), qui
    est donc faite deux fois au plus. Rend le nombre de liaisons ajoutées.
    """

    def rise(leg: Leg) -> float:  # dénivelé net : un chemin en dents de scie n'est pas une côte
        return leg.up_m - sum(graph.edge_down(eid, fwd) for eid, fwd in leg.path)

    hills = [
        (up, leg)
        for legs in net.legs.values()
        for leg in legs
        if leg.after is None and leg.length_m <= REPEAT_MAX_M and leg.up_m >= REPEAT_MIN_UP_M
        if (up := rise(leg)) >= max(REPEAT_MIN_UP_M, REPEAT_MIN_GRADE * leg.length_m)
    ]
    hills.sort(key=lambda x: (-x[0] / x[1].length_m * min(x[0], REPEAT_FULL_UP_M), x[1].id))
    params = _params(req, "neutral", 0.0, {})
    costs = _Costs(graph)
    tops: set[int] = set()
    for _, hill in hills:
        if len(tops) >= REPEAT_MAX or time.monotonic() > deadline:
            break
        if cancelled():
            raise JobCancelled()
        if hill.b in tops:
            continue
        avoid = replace(params, used=dict.fromkeys(hill.edges, LOOP_REUSE_PENALTY))
        down = _astar(graph, hill.b, hill.a, avoid, costs, deadline, cancelled)
        if down is None or _length(graph, down) > REPEAT_LONGER_MAX * hill.length_m:
            continue
        same = sum(graph.edges[eid].length_m for eid, _ in down if eid in hill.edges)
        if same > REPEAT_SAME_MAX * hill.length_m:
            continue
        path = _cancel_backtracks(graph, [*down, *hill.path])
        cost = sum(_base_cost(graph, eid, fwd, params) for eid, fwd in path)
        leg = net.new_leg(
            hill.b, hill.b, _length(graph, path), _up(graph, path), cost, path,
            after=hill.id, climb=hill.path,
        )
        net.legs.setdefault(hill.b, []).append(leg)
        tops.add(hill.b)
    return len(tops)
