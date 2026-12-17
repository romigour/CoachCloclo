"""Recherche de boucles par le relief : ordre des étapes et partage du temps
(conception du 2026-12-15, 5.5).

Les boucles viennent d'abord de l'enchaînement des côtes (`network`, `chain`). S'il en
manque, la recherche en cercle (`search`) complète, puis on accepte de refaire une montée,
et enfin de montrer les boucles qui approchent le plus la demande.

Avec des points imposés ou un côté choisi, que la recherche en cercle ne connaît pas, ce
sont les tours (`tours`) qui complètent.
"""

import math
import random
import time
from collections.abc import Callable, Iterable

from coach.parcours.appeal import node_scores
from coach.parcours.chain import chain_loops
from coach.parcours.geo import LocalProjection, Sector
from coach.parcours.graph import Graph
from coach.parcours.models import JobCancelled, RouteRequest
from coach.parcours.network import add_repeats, build_network
from coach.parcours.objectives import Target, diverse_order, objective_candidates
from coach.parcours.poi import Poi
from coach.parcours.search import (
    LOOP_MIN_PROPOSALS,
    LOOP_OVERLAP_MAX,
    LOOP_POOL_FACTOR,
    OBJECTIVE_TRIES_FACTOR,
    SEARCH_BUDGET_S,
    Candidate,
    _reachable,
    _select,
    overlap,
    rank,
    search_loops,
)
from coach.parcours.tours import tour_loops, via_overlap_max
from coach.parcours.via import Vias

# Temps donné à la recherche : avec l'écriture des propositions, 12 s au plus.
SEARCH_LIMIT_S = 11.5
# Parts de ce temps au bout desquelles chaque étape s'arrête ; la dernière prend le reste.
NETWORK_UNTIL = 0.5
TOUR_FROM = 9 / 12  # enchaînement par des points ou vers un côté : 1 s reste aux tours…
FLAT_TOUR_FROM = 8 / 12  # …et 3 s en Plat, où ils réussissent mieux
CIRCLE_UNTIL = 10 / 12  # enchaînement, puis cercle : 2 s restent aux montées refaites
FLAT_CIRCLE_UNTIL = 11 / 12  # en Plat, aucune montée refaite
STEP_MIN_S = 0.5  # un recours ne commence pas avec moins de temps
# Au-delà (boucle de 40 km et plus en ville dense), préparer les liaisons prendrait presque
# tout le temps : la recherche en cercle (ou les tours) est seule, comme avant.
RELIEF_MAX_NODES = 100_000


def _targets(
    graph: Graph, start: int, req: RouteRequest, pois: list[Poi], stats: dict,
    vias: Vias | None, sector: Sector | None,
) -> dict[int, Target]:
    """Objectifs à essayer, par nœud, les caps variés d'abord : du côté choisi seulement, et
    aucun avec des points imposés, qui les remplacent."""
    stats["objective_targets"] = 0
    if not pois or vias is not None:
        return {}
    found = objective_candidates(
        graph, start, _reachable(graph, start), pois, req.distance_km * 1000, node_scores(graph)
    )
    if sector is not None:
        project = LocalProjection(graph.nodes[start])
        found = [t for t in found if sector.holds(*project.to_xy(*graph.nodes[t.node]))]
    stats["objective_targets"] = len(found)
    return {t.node: t for t in diverse_order(found)[: OBJECTIVE_TRIES_FACTOR * req.count]}


def _add_distinct(
    graph: Graph,
    kept: list[Candidate],
    more: Iterable[Candidate],
    overlap_max: float = LOOP_OVERLAP_MAX,
) -> None:
    """Ajoute à `kept` les boucles de `more` assez différentes de celles déjà gardées."""
    for cand in more:
        if all(overlap(graph, cand[0], path) <= overlap_max for path, _ in kept):
            kept.append(cand)


def _proposals(
    graph: Graph,
    good: list[Candidate],
    spare: list[Candidate],
    req: RouteRequest,
    overlap_max: float,
) -> list[Candidate]:
    """Les meilleures conformes (`good`), complétées par celles hors tolérance (`spare`)."""
    out = _select(rank(good, req), req)
    room = min(LOOP_MIN_PROPOSALS, req.count) - len(out)
    if room > 0:
        # Plat et « max » : hors tolérance veut dire hors distance, une seule suffit.
        places = len(out) + (room if req.elevation.mode == "target" else 1)
        _add_distinct(graph, out, rank(spare, req), overlap_max)
        del out[places:]
    return out


def find_loops(
    graph: Graph,
    start: int,
    req: RouteRequest,
    deadline: float,
    cancelled: Callable[[], bool],
    rng: random.Random,
    pois: list[Poi] | None = None,
    stats: dict | None = None,
    *,
    vias: Vias | None = None,
    sector: Sector | None = None,
) -> list[Candidate]:
    """Boucles distinctes, au plus `req.count`, les meilleures d'abord : conformes, puis
    conformes qui refont une montée, puis hors tolérance (s'il y a moins de 3 conformes).

    `vias` : points imposés, vus par toutes les boucles. `sector` : côté où elles partent.
    Sans eux, même appel que `search_loops`, dont la recherche en cercle sert de secours.
    Lève JobCancelled si `cancelled()` devient vrai.
    """
    if cancelled():
        raise JobCancelled()
    begin = time.monotonic()
    total = deadline - begin
    stats = stats if stats is not None else {}
    imposed = vias is not None or sector is not None
    overlap_max = via_overlap_max(vias)

    def tours(until: float, kept: list[Candidate], want: int) -> list[Candidate]:
        return tour_loops(
            graph, start, req, until, cancelled, rng,
            vias=vias, sector=sector, pois=pois or (), kept=tuple(kept), want=want,
        )

    def split(cands: list[Candidate]) -> tuple[list[Candidate], list[Candidate]]:
        return [x for x in cands if x[1].conforming], [x for x in cands if not x[1].conforming]

    if len(graph.nodes) > RELIEF_MAX_NODES:
        until = min(deadline, begin + SEARCH_BUDGET_S)
        if imposed:
            return _proposals(graph, *split(tours(until, [], req.count)), req, overlap_max)
        return search_loops(graph, start, req, until, cancelled, rng, pois, stats=stats)
    pois = pois or []
    mode = req.elevation.mode
    wanted = min(LOOP_MIN_PROPOSALS, req.count)
    pool = math.ceil(LOOP_POOL_FACTOR * req.count)

    targets = _targets(graph, start, req, pois, stats, vias, sector)
    net = build_network(
        graph, start, req, begin + NETWORK_UNTIL * total, cancelled, rng, list(targets),
        vias=vias, sector=sector,
    )
    share = CIRCLE_UNTIL
    if imposed:
        share = FLAT_TOUR_FROM if mode == "flat" else TOUR_FROM
    until = begin + share * total
    found = chain_loops(graph, net, req, targets, pois, rng, until, cancelled, pool=pool)
    good, spare = list(found.conforming), list(found.near)

    def lacking(end: float) -> bool:
        return len(good) < wanted and end - time.monotonic() > STEP_MIN_S

    until = begin + (FLAT_CIRCLE_UNTIL if mode == "flat" else CIRCLE_UNTIL) * total
    if lacking(until):
        if imposed:
            more, off = split(tours(until, good, wanted))
        else:
            more, off = split(search_loops(graph, start, req, until, cancelled, rng, pois))
        _add_distinct(graph, good, more, overlap_max)
        spare += off
    if mode != "flat" and lacking(deadline):
        now = time.monotonic()
        add_repeats(graph, net, req, now + (deadline - now) / 2, cancelled)
        again = chain_loops(
            graph, net, req, targets, pois, rng, deadline, cancelled,
            pool=wanted, kept=good, redo=True,
        )
        good += again.conforming
        spare += again.near

    return _proposals(graph, good, spare, req, overlap_max)
