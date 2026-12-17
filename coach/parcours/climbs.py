"""Relevé des côtes d'une zone (conception du 2026-12-15, 5.1).

Une côte est un chemin continu du graphe, du bas vers le haut. Chacune part d'un tronçon
en montée (la graine), prolongé vers le haut puis vers le bas tant que ça monte, en
restant si possible sur la même voie.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from coach.parcours.appeal import is_car_free_class
from coach.parcours.geo import haversine_m
from coach.parcours.graph import SAMPLE_STEP_M, Edge, Graph
from coach.parcours.models import ClimbRef, JobCancelled, LatLon
from coach.parcours.trace import Step

MIN_LENGTH_M = 100.0
MIN_GRADE = 0.04
END_GRADE = 0.03  # les bouts moins pentus sont retirés
FOLLOW_GRADE = 0.025  # pente qui prolonge une côte…
SHORT_M = 40.0  # …sauf un tronçon court, presque plat ou en légère descente
SHORT_GRADE = -0.02
SEED_MIN_M = 30.0
# Choix au carrefour, en unités de pente.
SAME_STREET_BONUS = 0.03
CAR_FREE_BONUS = 0.02
SHARED_MAX = 0.5  # part d'une côte déjà prise par une côte plus haute
NEAR_STREET_M = 300.0  # voie qui nomme une côte sans nom
# Un tronçon plus court n'a pas de pente significative.
_FLAT_UNDER_M = 5.0
SAME_END_M = 50.0  # écart admis à chaque bout pour retrouver une côte
SAME_CLIMB_M = 1.0  # écart total sous lequel il est inutile de chercher mieux
# Le relevé consulte l'annulation toutes les CANCEL_POLL_SEEDS graines.
CANCEL_POLL_SEEDS = 500


@dataclass(frozen=True)
class Climb:
    bottom: int  # nœud du bas
    top: int  # nœud du haut
    steps: tuple[Step, ...]  # du bas vers le haut
    length_m: float
    up_m: float
    car_free_share: float  # part de longueur, au sens de appeal.is_car_free_class
    forest_share: float

    @property
    def grade(self) -> float:
        return self.up_m / self.length_m


def _slope(e: Edge) -> float:
    """Pente nette dans le sens u → v (opposée dans l'autre sens)."""
    return (e.up_m - e.down_m) / e.length_m if e.length_m >= _FLAT_UNDER_M else 0.0


class _Survey:
    """Pentes du graphe et pas capables de prolonger une côte."""

    def __init__(self, graph: Graph):
        self.g = graph
        self.slope: dict[Step, float] = {}
        self.leaving: dict[int, list[Step]] = {}
        self.arriving: dict[int, list[Step]] = {}
        for eid in sorted(graph.edge_ids()):
            e = graph.edges[eid]
            s = _slope(e)
            for step, slope in (((eid, True), s), ((eid, False), -s)):
                if e.oneway and not step[1]:
                    continue
                self.slope[step] = slope
                if slope >= FOLLOW_GRADE or (e.length_m < SHORT_M and slope >= SHORT_GRADE):
                    self.leaving.setdefault(self.foot(step), []).append(step)
                    self.arriving.setdefault(self.head(step), []).append(step)

    def foot(self, step: Step) -> int:
        e = self.g.edges[step[0]]
        return e.u if step[1] else e.v

    def head(self, step: Step) -> int:
        e = self.g.edges[step[0]]
        return e.v if step[1] else e.u

    def seeds(self) -> list[Step]:
        """Pas bien pentus, les plus hauts d'abord."""

        def rise(step: Step) -> float:
            return self.slope[step] * self.g.edges[step[0]].length_m

        steep = [
            s
            for s, slope in self.slope.items()
            if slope >= MIN_GRADE and self.g.edges[s[0]].length_m >= SEED_MIN_M
        ]
        return sorted(steep, key=lambda s: (-rise(s), s))

    def _preference(self, step: Step, current: Step) -> float:
        a, b = self.g.edges[step[0]], self.g.edges[current[0]]
        same_street = a.way_id == b.way_id or (a.name is not None and a.name == b.name)
        return (
            self.slope[step]
            + (SAME_STREET_BONUS if same_street else 0.0)
            + (CAR_FREE_BONUS if is_car_free_class(a) else 0.0)
        )

    def _extend(
        self, seed: Step, seen: set[int], steps_at: dict[int, list[Step]], end: Callable
    ) -> list[Step]:
        """Pas ajoutés au-delà de `seed` par son extrémité `end`, sans repasser par un nœud."""
        added: list[Step] = []
        current = seed
        while True:
            options = [s for s in steps_at.get(end(current), ()) if end(s) not in seen]
            if not options:
                return added
            current = max(options, key=lambda s: self._preference(s, current))
            seen.add(end(current))
            added.append(current)

    def grow(self, seed: Step) -> list[Step]:
        """Côte prolongée depuis la graine, vers le haut puis vers le bas, bouts trop peu
        pentus retirés."""
        seen = {self.foot(seed), self.head(seed)}
        above = self._extend(seed, seen, self.leaving, self.head)
        below = self._extend(seed, seen, self.arriving, self.foot)
        steps = [*reversed(below), seed, *above]
        while self.slope[steps[0]] < END_GRADE:
            steps.pop(0)
        while self.slope[steps[-1]] < END_GRADE:
            steps.pop()
        return steps

    def climb(self, steps: Sequence[Step]) -> Climb:
        edges = [self.g.edges[eid] for eid, _ in steps]
        length = sum(e.length_m for e in edges)
        return Climb(
            bottom=self.foot(steps[0]),
            top=self.head(steps[-1]),
            steps=tuple(steps),
            length_m=length,
            up_m=sum(self.g.edge_up(eid, fwd) for eid, fwd in steps),
            car_free_share=sum(e.length_m for e in edges if is_car_free_class(e)) / length,
            forest_share=sum(e.length_m * e.forest_share for e in edges) / length,
        )


def detect_climbs(
    graph: Graph, cancelled: Callable[[], bool] = lambda: False
) -> list[Climb]:
    """Côtes du graphe, les plus hautes d'abord : au moins MIN_LENGTH_M à MIN_GRADE de
    moyenne, et au plus SHARED_MAX de leur longueur dans une côte déjà relevée.

    Lève JobCancelled si `cancelled()` devient vrai.
    """
    survey = _Survey(graph)
    used: set[int] = set()
    found: list[Climb] = []
    for k, seed in enumerate(survey.seeds()):
        if k % CANCEL_POLL_SEEDS == 0 and cancelled():
            raise JobCancelled()
        if seed[0] in used:
            continue
        c = survey.climb(survey.grow(seed))
        shared = sum(graph.edges[eid].length_m for eid, _ in c.steps if eid in used)
        if (
            c.length_m < MIN_LENGTH_M
            or c.up_m < MIN_GRADE * c.length_m
            or shared > SHARED_MAX * c.length_m
        ):
            continue
        used.update(eid for eid, _ in c.steps)
        found.append(c)
    return sorted(found, key=lambda c: (-c.up_m, c.bottom, c.top))


def find_climb(
    graph: Graph, ref: ClimbRef, cancelled: Callable[[], bool] = lambda: False
) -> Climb | None:
    """Côte dont les deux bouts sont à SAME_END_M au plus de ceux de `ref`, la plus proche en
    bouts et en longueur ; None s'il n'y en a pas.

    Chaque graine voisine est prolongée à nouveau, sans tenir compte des autres côtes : le
    résultat ne dépend donc pas de l'emprise du graphe. Lève JobCancelled si `cancelled()`
    devient vrai.
    """
    survey = _Survey(graph)

    def off(place: LatLon, node: int) -> float:
        return haversine_m((place.lat, place.lon), graph.nodes[node])

    best: tuple[float, Climb] | None = None
    for k, seed in enumerate(survey.seeds()):
        if k % CANCEL_POLL_SEEDS == 0 and cancelled():
            raise JobCancelled()
        # Aller du bas à la graine puis au haut en ligne droite est plus court que la côte.
        crow = off(ref.bottom, survey.foot(seed)) + off(ref.top, survey.head(seed))
        if crow > ref.length_m + 2 * SAME_END_M:
            continue
        c = survey.climb(survey.grow(seed))
        below, above = off(ref.bottom, c.bottom), off(ref.top, c.top)
        if max(below, above) > SAME_END_M:
            continue
        gap = below + above + abs(c.length_m - ref.length_m)
        if best is None or gap < best[0]:
            best = (gap, c)
        if gap < SAME_CLIMB_M:
            break
    return None if best is None else best[1]


# -- nom -----------------------------------------------------------------------------


def _middle(graph: Graph, steps: Sequence[Step]) -> tuple[float, float]:
    """Point (lat, lon) à mi-longueur du chemin, au pas d'échantillonnage près."""
    half = sum(graph.edges[eid].length_m for eid, _ in steps) / 2
    for eid, fwd in steps:
        e = graph.edges[eid]
        if half <= e.length_m:
            share = half / e.length_m if e.length_m > 0 else 0.0
            points = e.points if fwd else e.points[::-1]
            lat, lon, _ = points[round(share * (len(points) - 1))]
            return lat, lon
        half -= e.length_m
    lat, lon, _ = graph.edges[steps[-1][0]].points[-1]
    return lat, lon


def _near_street(graph: Graph, at: tuple[float, float]) -> str | None:
    best: tuple[float, int] | None = None
    for eid in graph._candidates(*at, NEAR_STREET_M + SAMPLE_STEP_M):
        e = graph.edges[eid]
        if not e.name:
            continue
        dist = min(haversine_m(at, (lat, lon)) for lat, lon, _ in e.points)
        if dist <= NEAR_STREET_M and (best is None or (dist, eid) < best):
            best = (dist, eid)
    return graph.edges[best[1]].name if best is not None else None


def climb_name(graph: Graph, steps: Sequence[Step]) -> str:
    """Voie la plus longue de la côte ; sans voie nommée, « Près de » la plus proche ;
    sinon « Côte de N m »."""
    lengths: dict[str, float] = {}
    for eid, _ in steps:
        e = graph.edges[eid]
        if e.name:
            lengths[e.name] = lengths.get(e.name, 0.0) + e.length_m
    if lengths:
        return max(lengths, key=lambda name: (lengths[name], name))
    near = _near_street(graph, _middle(graph, steps))
    if near is not None:
        return f"Près de {near}"
    total = sum(graph.edges[eid].length_m for eid, _ in steps)
    return f"Côte de {round(total, -1):.0f} m"
