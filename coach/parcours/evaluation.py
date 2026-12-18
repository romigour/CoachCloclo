"""Évaluation des boucles générées.

`evaluate` mesure les boucles avec et sans l'option points d'intérêt. `evaluate_relief`
compare la génération par le relief à la recherche en cercle, et `verdict` juge le résultat.

Aucune zone n'est gardée d'une génération à l'autre (pas de `graphs`) : chacune construit son
graphe et le laisse. Un cas se mesure ainsi sur un graphe neuf, quel que soit l'ordre des cas,
et la mémoire ne s'accumule pas. Les temps ne comptent que la recherche, construction exclue :
ils restent comparables à ceux de l'application, qui garde la dernière zone.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from statistics import median
from typing import Literal

from coach.parcours.models import ElevationGoal, LatLon, ParcoursError, RouteRequest
from coach.parcours.relief import find_loops
from coach.parcours.search import SEARCH_BUDGET_S, search_loops
from coach.parcours.zone import ZoneStore
from coach.services.parcours import generate_routes

# -- Réglages -------------------------------------------------------------------------

EVAL_STARTS: dict[str, tuple[float, float]] = {
    "nancy-centre": (48.6936, 6.1834),
    "brest-port": (48.3829, -4.4945),
    # Hors centre, sur la côte vallonnée (Portzic) : objectifs groupés, relief marqué.
    "brest-ouest": (48.38119, -4.54840),
}
EVAL_KM = (8.0, 12.0, 21.0)


@dataclass
class EvalRow:
    start: str
    km: float
    pois: bool
    rank: int
    distance_km: float
    d_plus_m: int
    car_free: float
    appeal: float
    water: float
    park: float
    zigzags_per_km: float
    objective: str | None
    pois_seen: int
    search_s: float


def evaluate(
    store: ZoneStore,
    starts: dict[str, tuple[float, float]] = EVAL_STARTS,
    kms: tuple[float, ...] = EVAL_KM,
    seed: int = 1,
    warn=lambda message: None,
) -> list[EvalRow]:
    """Une génération par (départ, distance, option) ; `search_s` ne compte que la recherche."""
    rows: list[EvalRow] = []
    for name, (lat, lon) in starts.items():
        for km in kms:
            for pois in (False, True):
                req = RouteRequest(kind="loop", start=LatLon(lat=lat, lon=lon), distance_km=km, pois=pois)
                t0: list[float] = []

                def progress(stage: str) -> None:
                    if stage == "recherche":
                        t0.append(time.monotonic())

                try:
                    result, _ = generate_routes(req, store=store, progress=progress, seed=seed)
                except ParcoursError as e:
                    warn(f"{name} {km:g} km (pois={'oui' if pois else 'non'}) ignoré : {e}")
                    continue
                search_s = time.monotonic() - t0[0] if t0 else 0.0
                for rank, p in enumerate(result.proposals, start=1):
                    rows.append(
                        EvalRow(
                            start=name, km=km, pois=pois, rank=rank,
                            distance_km=p.distance_km, d_plus_m=p.d_plus_m,
                            car_free=p.car_free_share, appeal=p.appeal,
                            water=p.water_share, park=p.park_share,
                            zigzags_per_km=p.zigzags_per_km,
                            objective=p.objective.name if p.objective else None,
                            pois_seen=len(p.pois), search_s=search_s,
                        )
                    )
    return rows


def to_table(rows: list[EvalRow]) -> str:
    """Une ligne par proposition, puis les moyennes par départ et par option."""
    head = (
        f"{'départ':<14}{'km':>5}{'pois':>6}{'#':>3}{'dist':>7}{'D+':>6}{'sans voiture':>13}"
        f"{'attrayant':>10}{'eau':>6}{'parc':>6}{'zigzag/km':>10}{'vus':>4}{'recherche':>10}  objectif"
    )
    lines = [head]
    for r in rows:
        lines.append(
            f"{r.start:<14}{r.km:>5g}{'oui' if r.pois else 'non':>6}{r.rank:>3}{r.distance_km:>7.1f}"
            f"{r.d_plus_m:>6}{r.car_free:>13.2f}{r.appeal:>10.2f}{r.water:>6.2f}{r.park:>6.2f}"
            f"{r.zigzags_per_km:>10.2f}{r.pois_seen:>4}{r.search_s:>9.1f}s  {r.objective or '-'}"
        )
    lines += ["", "Moyennes par départ et option :"]
    lines.append(
        f"{'départ':<14}{'pois':>6}{'sans voiture':>13}{'attrayant':>10}{'eau':>6}{'parc':>6}"
        f"{'zigzag/km':>10}{'objectif':>9}{'recherche max':>14}"
    )
    groups: dict[tuple[str, bool], list[EvalRow]] = {}
    for r in rows:
        groups.setdefault((r.start, r.pois), []).append(r)
    for (start, pois), g in groups.items():
        n = len(g)
        lines.append(
            f"{start:<14}{'oui' if pois else 'non':>6}{sum(r.car_free for r in g) / n:>13.2f}"
            f"{sum(r.appeal for r in g) / n:>10.2f}{sum(r.water for r in g) / n:>6.2f}"
            f"{sum(r.park for r in g) / n:>6.2f}{sum(r.zigzags_per_km for r in g) / n:>10.2f}"
            f"{sum(r.objective is not None for r in g) / n:>9.0%}{max(r.search_s for r in g):>13.1f}s"
        )
    return "\n".join(lines)


# -- génération par le relief ----------------------------------------------------------

RELIEF_STARTS: dict[str, tuple[float, float]] = {
    "nancy-centre": (48.6936, 6.1834),
    "villers": (48.6660, 6.1300),
    "maxeville": (48.7130, 6.1600),
}
FLAT_KM = (8.0, 12.0, 21.0)
TIME_MAX_S = 12.0
TIME_USUAL_S = 10.0
CENTRE_BEST_M = 500  # D+ annoncé « au mieux » qui suffit au centre, pour 600 m demandés

Engine = Literal["relief", "cercle"]


@dataclass(frozen=True)
class EvalCase:
    start: str
    km: float
    d_plus_m: int | None  # None : plat

    def __str__(self) -> str:
        goal = "plat" if self.d_plus_m is None else f"/ {self.d_plus_m} m"
        return f"{self.start} {self.km:g} km {goal}"


RELIEF_CASES: list[EvalCase] = [
    EvalCase(start, km, d_plus)
    for start in RELIEF_STARTS
    for km, d_plus in (*((km, None) for km in FLAT_KM), (20.0, 400), (20.0, 600))
] + [EvalCase("maxeville", 6.0, 100), EvalCase("maxeville", 10.0, 250)]


@dataclass
class CaseResult:
    """Une génération d'un cas par l'un des deux moteurs."""

    case: EvalCase
    engine: Engine
    pois: bool
    conforming: int
    objectives: int
    d_plus: list[int]  # boucles conformes seulement
    notice: str | None
    search_s: float  # après la construction du graphe, propositions comprises


def _circle(graph, start, req, deadline, cancelled, rng, pois=None, stats=None):
    """Recherche en cercle avec son propre budget, celui d'avant la génération par le relief."""
    end = min(deadline, time.monotonic() + SEARCH_BUDGET_S)
    return search_loops(graph, start, req, end, cancelled, rng, pois, stats=stats)


ENGINES: dict[Engine, Callable] = {"relief": find_loops, "cercle": _circle}


def evaluate_relief(
    store: ZoneStore,
    cases: Iterable[EvalCase] = RELIEF_CASES,
    seeds: tuple[int, ...] = (1, 2, 3),
    starts: dict[str, tuple[float, float]] = RELIEF_STARTS,
    warn: Callable[[str], None] = lambda message: None,
    done: Callable[[CaseResult], None] = lambda result: None,
) -> list[CaseResult]:
    """Chaque cas, avec et sans points d'intérêt, par les deux moteurs. `done` reçoit chaque
    résultat dès qu'il est connu. Le graphe est reconstruit à chaque fois, comme à froid."""
    out: list[CaseResult] = []
    for case in cases:
        lat, lon = starts[case.start]
        if case.d_plus_m is None:
            elevation = ElevationGoal(mode="flat")
        else:
            elevation = ElevationGoal(mode="target", d_plus_m=case.d_plus_m)
        for pois in (False, True):
            req = RouteRequest(
                kind="loop", start=LatLon(lat=lat, lon=lon), distance_km=case.km,
                elevation=elevation, pois=pois,
            )
            for engine, search in ENGINES.items():
                for seed in seeds:
                    begin: list[float] = []

                    def progress(stage: str) -> None:
                        if stage == "recherche":
                            begin.append(time.monotonic())

                    try:
                        found, _ = generate_routes(
                            req, store=store, progress=progress, seed=seed, loop_search=search
                        )
                    except ParcoursError as e:
                        warn(f"{case} ({engine}, pois={'oui' if pois else 'non'}) ignoré : {e}")
                        continue
                    good = [p for p in found.proposals if p.conforming]
                    result = CaseResult(
                        case=case, engine=engine, pois=pois, conforming=len(good),
                        objectives=sum(p.objective is not None for p in good),
                        d_plus=[p.d_plus_m for p in good], notice=found.notice,
                        search_s=time.monotonic() - begin[0],
                    )
                    out.append(result)
                    done(result)
    return out


@dataclass
class Criterion:
    label: str
    blocking: bool
    ok: bool
    detail: str


def verdict(results: list[CaseResult]) -> list[Criterion]:
    """Critères de la conception (section 9). Le nombre de boucles d'un cas est la médiane sur
    les graines, la plus faible des deux options ; un cas non mesuré compte pour zéro."""
    groups: dict[tuple[EvalCase, Engine, bool], list[CaseResult]] = {}
    for r in results:
        groups.setdefault((r.case, r.engine, r.pois), []).append(r)

    def mid(case: EvalCase, engine: Engine, pois: bool, value=lambda r: r.conforming) -> float:
        return median([value(r) for r in groups.get((case, engine, pois), [])] or [0])

    def loops(start: str, km: float, d_plus: int | None) -> float:
        return min(mid(EvalCase(start, km, d_plus), "relief", pois) for pois in (False, True))

    def at_least(label: str, blocking: bool, wanted: list[tuple[EvalCase, int]]) -> Criterion:
        got = [(case, loops(case.start, case.km, case.d_plus_m), n) for case, n in wanted]
        detail = ", ".join(f"{case.start} {case.km:g} km : {n:g}" for case, n, _ in got)
        return Criterion(label, blocking, all(n >= least for _, n, least in got), detail)

    def best_notice(case: EvalCase) -> int:
        """Plus petit D+ annoncé « au mieux » ; 0 si une génération n'annonce rien."""
        told = [
            re.search(r"(\d+) m au mieux", r.notice or "")
            for pois in (False, True)
            for r in groups.get((case, "relief", pois), [])
            if not r.conforming
        ]
        return min((int(m[1]) if m else 0 for m in told), default=0)

    below = [
        f"{case} (pois={'oui' if pois else 'non'}) {new:g} contre {old:g}"
        for case in RELIEF_CASES
        for pois in (False, True)
        if (new := mid(case, "relief", pois)) < (old := mid(case, "cercle", pois)) - 1
        or (case, "relief", pois) not in groups
    ]
    objectives = {
        engine: sum(mid(c, engine, True, lambda r: r.objectives) for c in RELIEF_CASES)
        for engine in ENGINES
    }
    times = [r.search_s for r in results if r.engine == "relief"] or [float("inf")]

    centre = EvalCase("nancy-centre", 20.0, 600)
    centre_loops, centre_best = loops(centre.start, centre.km, centre.d_plus_m), best_notice(centre)
    flat = at_least(
        "Plat, au moins 3 conformes et D+ médian au plus celui du cercle", False,
        [(EvalCase(start, km, None), 3) for start in RELIEF_STARTS for km in FLAT_KM],
    )
    for start in RELIEF_STARTS:
        for km in FLAT_KM:
            for pois in (False, True):
                ups = {
                    engine: [
                        up for r in groups.get((EvalCase(start, km, None), engine, pois), [])
                        for up in r.d_plus
                    ]
                    for engine in ENGINES
                }
                if all(ups.values()) and median(ups["relief"]) > median(ups["cercle"]):
                    flat.ok = False
                    flat.detail += (
                        f" ; {start} {km:g} km (pois={'oui' if pois else 'non'}) : D+ "
                        f"{median(ups['relief']):g} contre {median(ups['cercle']):g}"
                    )

    return [
        at_least(
            "20 km / 600 m, Maxéville au moins 5 et Villers au moins 3", True,
            [(EvalCase("maxeville", 20.0, 600), 5), (EvalCase("villers", 20.0, 600), 3)],
        ),
        Criterion(
            "Chaque cas, au plus une boucle de moins que le cercle", True, not below,
            " ; ".join(below) or "aucun cas en dessous",
        ),
        Criterion(
            "Boucles à point d'intérêt, pas moins que le cercle au total", True,
            objectives["relief"] >= objectives["cercle"],
            f"{objectives['relief']:g} contre {objectives['cercle']:g}",
        ),
        Criterion(
            f"Temps maximal, {TIME_MAX_S:g} s", True, max(times) <= TIME_MAX_S, f"{max(times):.1f} s"
        ),
        Criterion(
            f"20 km / 600 m, centre : 1 conforme ou {CENTRE_BEST_M} m au mieux", False,
            centre_loops >= 1 or centre_best >= CENTRE_BEST_M,
            f"{centre_loops:g} conforme(s), {centre_best} m au mieux",
        ),
        at_least(
            "20 km / 400 m, trois départs : au moins 3", False,
            [(EvalCase(start, 20.0, 400), 3) for start in RELIEF_STARTS],
        ),
        flat,
        at_least(
            "6 km / 100 m et 10 km / 250 m, Maxéville : au moins 3", False,
            [(EvalCase("maxeville", 6.0, 100), 3), (EvalCase("maxeville", 10.0, 250), 3)],
        ),
        Criterion(
            f"Temps habituel, {TIME_USUAL_S:g} s", False, median(times) <= TIME_USUAL_S,
            f"médiane {median(times):.1f} s",
        ),
    ]


def relief_line(r: CaseResult) -> str:
    """Un résultat sur une ligne."""
    ups = " ".join(map(str, r.d_plus)) or "-"
    return (
        f"{str(r.case):<28}{r.engine:>8}{'oui' if r.pois else 'non':>6}{r.conforming:>10}"
        f"{r.objectives:>10}{r.search_s:>8.1f}s  {ups}" + (f"  « {r.notice} »" if r.notice else "")
    )


def relief_table(results: list[CaseResult]) -> str:
    head = f"{'cas':<28}{'moteur':>8}{'pois':>6}{'conformes':>10}{'objectifs':>10}{'temps':>9}  D+"
    return "\n".join([head, *map(relief_line, results)])


def verdict_table(criteria: list[Criterion]) -> str:
    return "\n".join(
        f"{'tenu' if c.ok else 'MANQUÉ':<8}{'bloquant' if c.blocking else 'visé':<10}{c.label} ({c.detail})"
        for c in criteria
    )
