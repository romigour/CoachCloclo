"""Enchaînement des liaisons en boucles (conception du 2026-12-15, 5.3).

Une recherche en faisceau part du départ et prolonge chaque suite de liaisons en
additionnant leurs longueurs et leurs D+, sans rien recalculer sur le graphe. Les boucles
fermées sont ensuite triées ; seules les plus prometteuses, et assez différentes entre
elles, sont assemblées et contrôlées par `check`.
"""

import random
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace

import numpy as np

from coach.parcours.climbs import climb_name
from coach.parcours.graph import Graph
from coach.parcours.models import JobCancelled, RouteRequest
from coach.parcours.network import Leg, Network
from coach.parcours.objectives import Target
from coach.parcours.poi import Poi
from coach.parcours.search import (
    LOOP_MIN_PROPOSALS,
    SPUR_MAX_M,
    Candidate,
    _cancel_backtracks,
    _d_plus_tol,
    _length,
    control,
    cut_lollipops,
    keeps_side,
    overlap,
    visits_all,
)
from coach.parcours.tours import via_overlap_max
from coach.parcours.trace import DISTANCE_TOL, REUSE_MAX_LOOP, TRUNK_MAX_M, Step

# -- faisceau --
BEAM = 6000  # suites gardées à chaque tour
BRANCH_SHARE = 1 / 24  # au plus par couple de premiers points
OBJECTIVE_SHARE = 0.5  # au plus pour les suites qui passent par un objectif…
PER_OBJECTIVE_SHARE = 0.2  # …dont au plus pour un même objectif
BEAM_TIME_SHARE = 0.6
# Trop peu de boucles fermées à ce moment : on prolonge, car il y en aura peu à contrôler.
# (Des points imposés au milieu de liaisons courtes demandent quinze tours et plus.)
BEAM_TIME_MAX = 0.8
# Marge interne sur la longueur estimée (le contrôle accepte ±5 % sur la trace).
LENGTH_TOL = 0.045
LENGTH_MAX = 1.08  # suite et retour, en part de la distance (allers-retours non retirés)
TRUNK_MARGIN_M = 400.0  # reprise tolérée en cours de route, au-delà du plafond
# Aller-retour au raccord : part admise de la liaison ajoutée (deux sens) et de la
# précédente (un sens) ; au-delà, le point ne sert à rien et l'estimation serait fausse.
BACKTRACK_MAX = 0.5
# Valeur d'une suite : écart au rythme de D+ voulu, retour au départ compris, plus le coût
# moyen au mètre.
TARGET_WEIGHT, TARGET_COST_WEIGHT = 2.0, 0.15
SLOPE_WEIGHT, SLOPE_COST_WEIGHT = 20.0, 0.1  # plat et « max »
# Part de hasard, pour la variété : sans elle, les suites gardées se ressemblent.
TARGET_JITTER, SLOPE_JITTER = 0.2, 0.08
POLL = 500

# -- contrôle --
UP_RATIO = 0.93  # D+ contrôlé / somme des liaisons, avant les premières mesures
UP_RATIO_AFTER = 3  # mesures avant de s'y fier
# Écart au D+ demandé, dans la tolérance : 1 % d'écart vaut 0,03 de coût au mètre (les
# boucles d'une même demande s'étalent sur 0,2 à 0,3).
TARGET_GAP_WEIGHT = 3.0
# Longueur commune (estimée) avec une boucle retenue : marge au-delà du recouvrement admis.
SIMILAR_MARGIN = 0.1
OBJECTIVE_TIME_SHARE = 0.6
# Moins de LOOP_MIN_PROPOSALS boucles et aucune nouvelle pendant ce temps : on s'arrête,
# pour laisser à la recherche en cercle le temps de faire mieux.
PICK_STALL_S = 1.5
NEAR_CHECKS = 6  # boucles hors tolérance contrôlées quand il en manque
REDO_REUSE_MAX = 0.25  # reprise admise quand une montée est refaite
REDO_DONE_SHARE = 0.65  # part de la montée vraiment faite deux fois, après nettoyage


@dataclass
class ChainResult:
    conforming: list[Candidate] = field(default_factory=list)  # distinctes entre elles
    # Cible : distance tenue, D+ hors tolérance, les plus proches d'abord.
    near: list[Candidate] = field(default_factory=list)


@dataclass(slots=True)
class _Chain:
    """Suite de liaisons depuis le départ."""

    legs: tuple[Leg, ...]
    visited: frozenset[int]
    length: float = 0.0
    up: float = 0.0
    cost: float = 0.0
    reused: float = 0.0
    goal: int | None = None  # nœud d'objectif traversé
    seen: int = 0  # arrêts imposés déjà vus, un bit chacun


@dataclass(slots=True, eq=False)
class _Loop:
    """Boucle fermée, estimée par les sommes de ses liaisons."""

    legs: tuple[Leg, ...]
    length: float
    up: float
    quality: float  # plus petit = mieux : coût au mètre et part reprise
    goal: int | None
    tested: bool = False


class _Legs:
    """Liaisons rangées par nœud de départ, longueurs et D+ en tableaux."""

    def __init__(self, graph: Graph, net: Network, redo: bool, targets: dict[int, Target]):
        self.g = graph
        self.targets = targets
        self.all: list[Leg] = []
        self.slices: dict[int, tuple[int, int]] = {}
        for n, legs in net.legs.items():
            first = len(self.all)
            self.all += [x for x in legs if x.b in net.home and (redo or x.after is None)]
            self.slices[n] = (first, len(self.all))
        self.length = np.array([x.length_m for x in self.all], dtype=float)
        self.up = np.array([x.up_m for x in self.all], dtype=float)
        self.cost = np.array([x.cost for x in self.all], dtype=float)
        shortest = {n: min(legs, key=lambda x: x.length_m) for n, legs in net.home.items()}
        self.home = np.array([shortest[x.b].length_m for x in self.all], dtype=float)
        self.home_up = np.array([shortest[x.b].up_m for x in self.all], dtype=float)
        self._vias(net, shortest)
        # Liaisons d'un nœud par première arête, pour trouver les allers-retours.
        self._by_first: dict[int, dict[int, list[int]]] = {}
        self._joins: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        self._common: dict[tuple[int, int], float] = {}
        self._back: dict[tuple[int, int], tuple[float, float, float]] = {}

    def _vias(self, net: Network, home: dict[int, Leg]) -> None:
        """Arrêts imposés (les points, puis la côte) : ceux que voit chaque liaison, et le
        reste à parcourir."""
        vias = self.vias = net.vias
        stops = vias.stops if vias is not None else ()
        self.forced = vias.forced if vias is not None else frozenset()
        self.imposed = frozenset(vias.nodes) if vias is not None else frozenset()
        has_climb = vias is not None and vias.climb is not None
        self.climb_bit = 1 << (len(stops) - 1) if has_climb else 0
        self.bit = {s.entry: 1 << i for i, s in enumerate(stops) if 1 << i != self.climb_bit}
        self.every = (1 << len(stops)) - 1
        self._seen: dict[int, int] = {}
        if not stops:
            return
        points = sorted(home)
        column = {n: i for i, n in enumerate(points)}
        self.masks = np.array([self.seen(x) for x in self.all], dtype=np.int64)
        self.ends = np.array([column[x.b] for x in self.all], dtype=np.int64)
        # ahead[vus, point] : longueur pour voir les arrêts restants puis rentrer. Chaque
        # ligne se déduit de celles où un arrêt de plus est vu.
        ways = [net.to_via.get(s.entry, {}) for s in stops]
        to = np.array([[way.get(p, np.inf) for p in points] for way in ways])
        self.ahead = np.full((self.every + 1, len(points)), np.inf)
        self.ahead[self.every] = [home[p].length_m for p in points]
        for seen in range(self.every - 1, -1, -1):
            for i, stop in enumerate(stops):
                after = seen | 1 << i
                if after == seen:
                    continue
                if stop.exit in column:
                    then = self.ahead[after, column[stop.exit]]
                elif stop.exit == net.start and after == self.every:
                    then = 0.0  # la côte finit au départ : la boucle aussi
                else:
                    continue
                self.ahead[seen] = np.minimum(self.ahead[seen], to[i] + stop.inner + then)

    def seen(self, leg: Leg) -> int:
        """Arrêts imposés que voit la liaison, en chemin compris ; la côte, seulement si elle
        la monte en entier."""
        found = self._seen.get(leg.id)
        if found is None:
            found = 0
            for eid, _ in leg.path if self.bit else ():
                e = self.g.edges[eid]
                found |= self.bit.get(e.u, 0) | self.bit.get(e.v, 0)
            if self.climb_bit and self.vias.climbs_it(leg.path):
                found |= self.climb_bit
            self._seen[leg.id] = found
        return found

    def backtrack(self, a: Leg, b: Leg) -> tuple[float, float, float]:
        """Aller-retour entre la fin de `a` et le début de `b` : (longueur d'un sens, D+ des
        deux sens, part de la longueur qui n'est pas imposée)."""
        key = (a.id, b.id)
        found = self._back.get(key)
        if found is None:
            length = up = avoidable = 0.0
            for (e1, f1), (e2, f2) in zip(reversed(a.path), b.path):
                if e1 != e2 or f1 == f2:
                    break
                e = self.g.edges[e1]
                length += e.length_m
                up += e.up_m + e.down_m
                avoidable += e.length_m if e1 not in self.forced else 0.0
            found = self._back[key] = (length, up, avoidable)
        return found

    def join(self, a: Leg, b: Leg) -> tuple[float, float] | None:
        """(longueur, D+) retirés au raccord de `a` à `b` ; None si le raccord est refusé.
        L'aller-retour vers un objectif ou un point imposé est gardé, s'il est court."""
        one_way, up, avoidable = self.backtrack(a, b)
        if a.b in self.targets or a.b in self.imposed:
            return (0.0, 0.0) if avoidable <= SPUR_MAX_M else None
        if 2 * one_way > BACKTRACK_MAX * b.length_m or one_way > BACKTRACK_MAX * a.length_m:
            return None
        return 2 * one_way, up

    def joins(self, a: Leg) -> tuple[np.ndarray, np.ndarray]:
        """Ce que chaque liaison suivante perd au raccord avec `a` (longueur, D+),
        longueur infinie si le raccord est refusé."""
        found = self._joins.get(a.id)
        if found is None:
            first, last = self.slices.get(a.b, (0, 0))
            lengths, ups = np.zeros(last - first), np.zeros(last - first)
            by_first = self._by_first.get(a.b)
            if by_first is None:
                by_first = self._by_first[a.b] = {}
                for i in range(first, last):
                    by_first.setdefault(self.all[i].path[0][0], []).append(i - first)
            for k in by_first.get(a.path[-1][0], ()):
                lost = self.join(a, self.all[first + k])
                lengths[k], ups[k] = lost if lost is not None else (np.inf, 0.0)
            found = self._joins[a.id] = (lengths, ups)
        return found

    def common(self, a: Leg, b: Leg) -> float:
        """Longueur des arêtes communes à deux liaisons, sans celles qu'un point imposé
        oblige à reprendre."""
        key = (a.id, b.id)
        found = self._common.get(key)
        if found is None:
            both = (a.edges & b.edges) - self.forced
            found = sum(self.g.edges[e].length_m for e in both)
            self._common[key] = found
        return found

    def reused(self, chain: Sequence[Leg], new: Leg) -> float:
        """Longueur déjà parcourue que reprend `new` après `chain`, sans l'aller-retour
        retiré au raccord, ni celui qu'un point imposé demande."""
        total = sum(self.common(x, new) for x in chain)
        if new.after is not None:  # descente et montée d'une même liaison
            total += new.length_m - sum(self.g.edges[e].length_m for e in new.edges)
        if chain and chain[-1].b not in self.targets:
            total -= self.backtrack(chain[-1], new)[2]
        return max(total, 0.0)


def _in_turn(groups: np.ndarray) -> np.ndarray:
    """Ordre qui prend le premier de chaque groupe, puis le deuxième de chacun, etc.

    Les meilleures suites vont vers les meilleures côtes, rarement vers celle qui est
    imposée : rangées par valeur seule, elles évinceraient celles qui y passent."""
    rank = np.empty(len(groups), dtype=np.int64)
    for g in np.unique(groups):
        same = groups == g
        rank[same] = np.arange(np.count_nonzero(same))
    return np.argsort(rank, kind="stable")


class _Beam:
    def __init__(self, net: Network, legs: _Legs, req: RouteRequest, rng: random.Random,
                 deadline: float, cancelled: Callable[[], bool], redo: bool,
                 last: float = 0.0, enough: int = 0):
        """Arrêt à `deadline`, ou à `last` tant que moins de `enough` boucles sont fermées."""
        self.net, self.legs, self.req = net, legs, req
        self.last, self.enough = last, enough
        self.deadline, self.cancelled, self.redo = deadline, cancelled, redo
        self.noise = np.random.default_rng(rng.getrandbits(64))
        self.goal_m = req.distance_km * 1000
        self.reuse_m = (REDO_REUSE_MAX if redo else REUSE_MAX_LOOP) * self.goal_m
        self.loops: list[_Loop] = []

    def _value(
        self, leg: np.ndarray, length: np.ndarray, up: np.ndarray, cost: np.ndarray
    ) -> np.ndarray:
        """Valeur des suites qui finissent par les liaisons `leg`, plus petite = mieux."""
        goal = self.req.elevation
        noise = self.noise.random(len(leg))
        if goal.mode == "target":
            want = max((goal.d_plus_m or 0) / UP_RATIO, 1.0)
            # Retour compris : un retour plat se rattrape pendant qu'on est dans les côtes.
            # En proportion du D+ dû à ce stade : un retard compté en mètres ferait préférer
            # les suites courtes, et rien ne se bouclerait à temps si la demande est trop haute.
            due = want / self.goal_m * (length + self.legs.home[leg])
            gap = np.abs(up + self.legs.home_up[leg] - due) / due
            return TARGET_WEIGHT * gap + TARGET_COST_WEIGHT * cost / length + TARGET_JITTER * noise
        sign = 1.0 if goal.mode == "flat" else -1.0
        value = (sign * SLOPE_WEIGHT * up + SLOPE_COST_WEIGHT * cost) / length
        return value + SLOPE_JITTER * noise

    def _options(self, chains: list[_Chain]) -> Iterator[tuple[_Chain, Leg, float, float, float]]:
        """Suites possibles d'un pas de plus (suite, liaison, longueur, D+, coût), de la
        meilleure à la moins bonne ; avec une côte, à tour de rôle selon ce qu'elles ont vu."""
        t = self.legs
        spans = [t.slices.get(c.legs[-1].b if c.legs else self.net.start, (0, 0)) for c in chains]
        counts = np.array([b - a for a, b in spans])
        if counts.sum() == 0:
            return
        owner = np.repeat(np.arange(len(chains)), counts)
        leg = np.concatenate([np.arange(a, b) for a, b in spans])
        nothing = np.zeros(0)
        joins = [
            t.joins(c.legs[-1]) if c.legs else (np.zeros(n), np.zeros(n)) if n else (nothing,) * 2
            for c, n in zip(chains, counts)
        ]
        length = (np.array([c.length for c in chains])[owner] + t.length[leg]
                  - np.concatenate([j[0] for j in joins]))
        up = (np.array([c.up for c in chains])[owner] + t.up[leg]
              - np.concatenate([j[1] for j in joins]))
        cost = np.array([c.cost for c in chains])[owner] + t.cost[leg]
        left = t.home[leg]
        if t.every:  # points imposés : encore à voir avant de rentrer
            left = t.ahead[np.array([c.seen for c in chains])[owner] | t.masks[leg], t.ends[leg]]
        # Un raccord refusé donne une longueur de −∞.
        fits = np.flatnonzero((length > 0) & (length + left <= LENGTH_MAX * self.goal_m))
        value = self._value(leg[fits], length[fits], up[fits], cost[fits])
        order = fits[np.argsort(value, kind="stable")]
        if t.climb_bit:
            seen = np.array([c.seen for c in chains])[owner[order]] | t.masks[leg[order]]
            order = order[_in_turn(np.bitwise_count(seen))]
        for k in range(0, len(order), POLL):
            if self.cancelled():
                raise JobCancelled()
            part = order[k : k + POLL]
            yield from zip(
                (chains[i] for i in owner[part].tolist()),
                (t.all[i] for i in leg[part].tolist()),
                length[part].tolist(),
                up[part].tolist(),
                cost[part].tolist(),
            )

    def _extend(self, chains: list[_Chain]) -> list[_Chain]:
        """Meilleures suites d'un pas de plus, en gardant de la variété."""
        targets = self.legs.targets
        limit = self.reuse_m + TRUNK_MARGIN_M
        kept: list[_Chain] = []
        branches: Counter = Counter()
        goals: Counter = Counter()
        with_goal = 0
        for chain, leg, length, up, cost in self._options(chains):
            if len(kept) >= BEAM:
                break
            if leg.after is not None:
                if leg.after != chain.legs[-1].id:
                    continue
            elif leg.b in chain.visited:
                continue
            goal = chain.goal
            if leg.b in targets and leg.after is None:
                if goal is not None:
                    continue
                goal = leg.b
            if goal is not None and (
                with_goal >= OBJECTIVE_SHARE * BEAM
                or goals[goal] >= PER_OBJECTIVE_SHARE * OBJECTIVE_SHARE * BEAM
            ):
                continue
            if goal is None and targets and len(kept) - with_goal >= (1 - OBJECTIVE_SHARE) * BEAM:
                continue
            legs = (*chain.legs, leg)
            branch = (goal is not None, *(x.b for x in legs[:2]))
            if branches[branch] >= BRANCH_SHARE * BEAM:
                continue
            reused = chain.reused + self.legs.reused(chain.legs, leg)
            if reused > limit:
                continue
            branches[branch] += 1
            if goal is not None:
                with_goal += 1
                goals[goal] += 1
            seen = chain.seen | self.legs.seen(leg)
            visited = chain.visited | {leg.b}
            kept.append(_Chain(legs, visited, length, up, cost, reused, goal, seen))
        return kept

    def _close(self, chain: _Chain) -> None:
        """Boucles fermées par chaque retour au départ, si longueur et reprise conviennent et
        si tous les points imposés sont vus."""
        if len(chain.legs) < 2 or (self.redo and all(x.after is None for x in chain.legs)):
            return
        last = chain.legs[-1]
        for home in self.net.home[last.b]:
            if chain.seen | self.legs.seen(home) != self.legs.every:
                continue
            lost = self.legs.join(last, home)
            if lost is None:
                continue
            length = chain.length + home.length_m - lost[0]
            if abs(length - self.goal_m) > LENGTH_TOL * self.goal_m:
                continue
            trunk = min(self.legs.backtrack(home, chain.legs[0])[2], TRUNK_MAX_M)
            reused = chain.reused + self.legs.reused(chain.legs, home) - trunk
            if reused > self.reuse_m:
                continue
            quality = (chain.cost + home.cost) / length + max(reused, 0.0) / self.goal_m
            legs = (*chain.legs, home)
            self.loops.append(
                _Loop(legs, length, chain.up + home.up_m - lost[1], quality, chain.goal)
            )

    def run(self) -> list[_Loop]:
        chains = [_Chain((), frozenset())]
        while chains and time.monotonic() < (
            self.deadline if len(self.loops) >= self.enough else max(self.last, self.deadline)
        ):
            chains = self._extend(chains)
            for chain in chains:
                self._close(chain)
        return self.loops


class _Retained:
    """Boucle retenue ; longueur partagée avec chaque liaison, calculée une fois."""

    def __init__(self, graph: Graph, path: list[Step]):
        self.g = graph
        self.path = path
        self.edges = {eid for eid, _ in path}
        self.length = _length(graph, path)
        self._shared: dict[int, float] = {}

    def shared(self, leg: Leg) -> float:
        found = self._shared.get(leg.id)
        if found is None:
            found = sum(self.g.edges[e].length_m for e in leg.edges & self.edges)
            self._shared[leg.id] = found
        return found

    def similar(self, loop: _Loop, most: float) -> bool:
        """Boucle dont plus de `most` de la longueur est commune, d'après ses liaisons."""
        common = sum(self.shared(leg) for leg in loop.legs)
        return common > most * min(loop.length, self.length)


class _Picker:
    """Choisit, assemble et contrôle les boucles estimées par le faisceau."""

    def __init__(self, graph: Graph, net: Network, req: RouteRequest, targets: dict[int, Target],
                 pois: list[Poi], deadline: float, cancelled: Callable[[], bool], redo: bool,
                 pool: int, kept: Sequence[Candidate]):
        self.g, self.net, self.req, self.targets, self.pois = graph, net, req, targets, pois
        self.deadline, self.cancelled, self.redo = deadline, cancelled, redo
        self.goal_m = req.distance_km * 1000
        self.overlap_max = via_overlap_max(net.vias)
        self.d_plus = req.elevation.d_plus_m if req.elevation.mode == "target" else None
        self.retained = [_Retained(graph, path) for path, _ in kept]
        self.room = pool - len(kept)
        self.ratios: list[float] = []
        self.out = ChainResult()
        self.goals_done = {t.node for _, c in kept for t in targets.values()
                           if c.objective == t.poi}

    def _ratio(self) -> float:
        if len(self.ratios) < UP_RATIO_AFTER:
            return UP_RATIO
        return sum(self.ratios) / len(self.ratios)

    def _scores(self, up: np.ndarray, quality: np.ndarray, known: np.ndarray) -> np.ndarray:
        """Note de chaque boucle, plus petite = mieux, infinie si son D+ sort de la
        tolérance. `known` : D+ contrôlé, NaN s'il n'est qu'estimé."""
        if self.d_plus is None:
            return up if self.req.elevation.mode == "flat" else -up
        gap = np.abs(np.where(np.isnan(known), up * self._ratio(), known) - self.d_plus)
        score = quality + TARGET_GAP_WEIGHT / max(self.d_plus, 1) * gap
        return np.where(gap <= _d_plus_tol(self.d_plus), score, np.inf)

    def _assemble(self, loop: _Loop) -> list[Step] | None:
        path = [step for leg in loop.legs for step in leg.path]
        keep = () if loop.goal is None else (loop.goal,)
        if self.net.vias is not None:
            keep = (*keep, *self.net.vias.nodes)
        path = _cancel_backtracks(self.g, path, keep)
        if self.redo:  # une montée refaite est elle-même une raquette : rien n'est coupé
            ok = path and self._near_distance(path) and self._visits_all(path)
            return path if ok else None
        cut = cut_lollipops(self.g, path, self.net.start, keep) if path else []
        for option in (cut, path):
            if option and self._near_distance(option) and self._visits_all(option):
                return option
        return None

    def _visits_all(self, path: list[Step]) -> bool:
        return visits_all(self.g, path, self.net.start, self.net.vias)

    def _near_distance(self, path: list[Step]) -> bool:
        return abs(_length(self.g, path) - self.goal_m) <= LENGTH_TOL * self.goal_m

    def _climbed_twice(self, path: list[Step], climb: Sequence[Step]) -> bool:
        times = Counter(path)
        twice = _length(self.g, [step for step in climb if times[step] >= 2])
        return twice >= REDO_DONE_SHARE * _length(self.g, list(climb))

    def _too_close(self, a: list[Step], b: list[Step]) -> bool:
        return overlap(self.g, a, b) > self.overlap_max

    def _control(self, loop: _Loop, others: Sequence[_Retained] = ()) -> Candidate | None:
        """Boucle assemblée et contrôlée ; None si elle ressemble à une autre, ou si elle
        est rejetée."""
        if self.cancelled():
            raise JobCancelled()
        path = self._assemble(loop)
        if path is None:
            return None
        if any(self._too_close(path, r.path) for r in (*self.retained, *others)):
            return None
        if not keeps_side(self.g, path, self.net.start, self.net.sector, self.net.vias):
            return None
        repeats = [leg.climb for leg in loop.legs if leg.after is not None]
        if not all(self._climbed_twice(path, climb) for climb in repeats):
            return None
        reuse_max = REDO_REUSE_MAX if self.redo else REUSE_MAX_LOOP
        target = self.targets.get(loop.goal) if loop.goal is not None else None
        c = control(
            self.g, path, self.net.start, self.req, target, self.pois, reuse_max, self.net.vias
        )
        if loop.up > 0:
            self.ratios.append(c.d_plus_m / loop.up)
        if c.rejected:
            return None
        if repeats:
            c = replace(c, repeated_climbs=[(climb_name(self.g, x), 2) for x in repeats])
        return path, c

    def _keep(self, loop: _Loop, cand: Candidate) -> None:
        self.out.conforming.append(cand)
        self.retained.append(_Retained(self.g, cand[0]))
        if loop.goal is not None:
            self.goals_done.add(loop.goal)

    def _skip(self, loop: _Loop, others: Sequence[_Retained] = ()) -> bool:
        """Objectif déjà pris, ou boucle à peu près identique à une autre."""
        return loop.goal in self.goals_done or any(
            r.similar(loop, self.overlap_max + SIMILAR_MARGIN)
            for r in (*self.retained, *others)
        )

    def _probe(self, loops: list[_Loop], scores: np.ndarray, end: float) -> dict[int, Candidate | None]:
        """Cible de D+ : premières boucles contrôlées sans être retenues, pour savoir ce
        que valent les D+ estimés avant de choisir (par rang dans `loops`)."""
        probes: dict[int, Candidate | None] = {}
        seen: list[_Retained] = []
        if self.d_plus is None:
            return probes
        for i in np.argsort(scores, kind="stable").tolist():
            if len(self.ratios) >= UP_RATIO_AFTER or time.monotonic() > end:
                break
            if scores[i] == np.inf:
                break
            if self._skip(loops[i], seen):
                continue
            loops[i].tested = True
            cand = probes[i] = self._control(loops[i])
            if cand is not None:
                seen.append(_Retained(self.g, cand[0]))
        return probes

    def pick(self, loops: list[_Loop], end: float) -> None:
        """Retient les conformes parmi `loops`, une seule par objectif."""
        if not loops:
            return
        up = np.array([x.up for x in loops], dtype=float)
        quality = np.array([x.quality for x in loops], dtype=float)
        known = np.full(len(loops), np.nan)
        done = np.zeros(len(loops), dtype=bool)
        probes = self._probe(loops, self._scores(up, quality, known), end)
        for i, cand in probes.items():
            if cand is None:
                done[i] = True
            else:
                known[i] = cand[1].d_plus_m
        last = time.monotonic()  # dernière boucle retenue
        while len(self.out.conforming) < self.room:
            # Le rapport s'affine à chaque contrôle, donc l'ordre change.
            scores = np.where(done, np.inf, self._scores(up, quality, known))
            now = time.monotonic()
            stalled = len(self.retained) < LOOP_MIN_PROPOSALS and now - last > PICK_STALL_S
            if now > end or stalled:  # reste à retenir les boucles déjà contrôlées
                scores[np.isnan(known)] = np.inf
            i = int(np.argmin(scores))
            if scores[i] == np.inf:
                break
            done[i] = True
            loop = loops[i]
            if self._skip(loop):
                continue
            cand = probes.get(i)
            if cand is None:
                loop.tested = True
                cand = self._control(loop)
            elif any(self._too_close(cand[0], r.path) for r in self.retained):
                continue
            if cand is None:
                continue
            if cand[1].conforming:
                self._keep(loop, cand)
                last = time.monotonic()
            else:
                self.out.near.append(cand)
        self.out.near += [
            cand for i, cand in probes.items()
            if cand is not None and not done[i] and not cand[1].conforming
        ]

    def pick_near(self, loops: list[_Loop]) -> None:
        """Cible de D+ : boucles distinctes dont le D+ approche le plus la demande."""
        if self.d_plus is None:
            return
        ratio = self._ratio()
        found: list[tuple[_Retained, Candidate]] = []
        # Des suites de liaisons différentes donnent souvent la même boucle : refusée une
        # fois, elle n'use pas les autres contrôles.
        refused: set[tuple[int | None, frozenset[Step]]] = set()
        checks = 0
        for loop in sorted(
            (x for x in loops if not x.tested), key=lambda x: abs(x.up * ratio - self.d_plus)
        ):
            if checks >= NEAR_CHECKS or time.monotonic() > self.deadline:
                break
            others = [r for r, _ in found]
            if self._skip(loop, others):
                continue
            key = loop.goal, frozenset(step for leg in loop.legs for step in leg.path)
            if key in refused:
                continue
            loop.tested = True
            checks += 1
            cand = self._control(loop, others)
            if cand is None:
                refused.add(key)
                continue
            if cand[1].conforming:
                if len(self.out.conforming) < self.room:
                    self._keep(loop, cand)
            else:
                found.append((_Retained(self.g, cand[0]), cand))
        self.out.near += [cand for _, cand in found]

    def result(self) -> ChainResult:
        """`near` trié, distance tenue, sans boucle semblable à une autre."""
        near: list[Candidate] = []
        if self.d_plus is not None and len(self.retained) < LOOP_MIN_PROPOSALS:
            paths = [r.path for r in self.retained]
            for path, c in sorted(
                self.out.near, key=lambda x: abs(x[1].d_plus_m - self.d_plus)
            ):
                off = abs(c.distance_km * 1000 - self.goal_m) > DISTANCE_TOL * self.goal_m
                if off or any(self._too_close(path, p) for p in paths):
                    continue
                near.append((path, c))
                paths.append(path)
        return replace(self.out, near=near)


def chain_loops(
    graph: Graph,
    net: Network,
    req: RouteRequest,
    targets: dict[int, Target],
    pois: list[Poi],
    rng: random.Random,
    deadline: float,
    cancelled: Callable[[], bool],
    *,
    pool: int,
    kept: Sequence[Candidate] = (),
    redo: bool = False,
) -> ChainResult:
    """Boucles conformes faites de liaisons de `net`, jusqu'à `pool` avec celles de `kept`,
    distinctes entre elles et de `kept`. Toutes passent par les points imposés du réseau, et
    partent du côté choisi.

    `targets` (objectifs par nœud) : les boucles qui en contiennent un sont essayées
    d'abord, une seule par objectif. `redo` : seulement des boucles où une montée est
    refaite (`network.add_repeats`). Lève JobCancelled si `cancelled()` devient vrai.
    """
    if cancelled():
        raise JobCancelled()
    now = time.monotonic()
    legs = _Legs(graph, net, redo, targets)
    imposed = net.vias is not None or net.sector is not None
    beam = _Beam(
        net, legs, req, rng, now + BEAM_TIME_SHARE * (deadline - now), cancelled, redo,
        last=now + BEAM_TIME_MAX * (deadline - now), enough=pool if imposed else 0,
    )
    loops = beam.run()
    picker = _Picker(graph, net, req, targets, pois, deadline, cancelled, redo, pool, kept)
    with_goal = [x for x in loops if x.goal is not None]
    now = time.monotonic()
    picker.pick(with_goal, now + OBJECTIVE_TIME_SHARE * (deadline - now))
    picker.pick([x for x in loops if x.goal is None], deadline)
    if len(picker.retained) < LOOP_MIN_PROPOSALS:
        picker.pick_near(loops)
    return picker.result()
