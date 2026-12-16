"""Recherche de boucles par le relief : ordre des étapes et partage du temps
(conception du 2026-12-15, 5.5).

Les boucles viennent d'abord de l'enchaînement des côtes (`network`, `chain`). S'il en
manque, la recherche en cercle (`search`) complète, puis on accepte de refaire une montée,
et enfin de montrer les boucles qui approchent le plus la demande.
"""

import math
import random
import time
from collections.abc import Callable, Iterable

from coach.parcours.appeal import node_scores
from coach.parcours.chain import chain_loops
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

# Temps donné à la recherche : avec l'écriture des propositions, 12 s au plus.
SEARCH_LIMIT_S = 11.5
# Parts de ce temps au bout desquelles chaque étape s'arrête ; la dernière prend le reste.
NETWORK_UNTIL = 0.5
CIRCLE_UNTIL = 10 / 12  # enchaînement, puis cercle : 2 s restent aux montées refaites
FLAT_CIRCLE_UNTIL = 11 / 12  # en Plat, aucune montée refaite
STEP_MIN_S = 0.5  # un recours ne commence pas avec moins de temps
# Au-delà (boucle de 40 km et plus en ville dense), préparer les liaisons prendrait presque
# tout le temps : la recherche en cercle est seule, comme avant.
RELIEF_MAX_NODES = 100_000


def _targets(
    graph: Graph, start: int, req: RouteRequest, pois: list[Poi], stats: dict
) -> dict[int, Target]:
    """Objectifs à essayer, par nœud, les caps variés d'abord."""
    stats["objective_targets"] = 0
    if not pois:
        return {}
    found = objective_candidates(
        graph, start, _reachable(graph, start), pois, req.distance_km * 1000, node_scores(graph)
    )
    stats["objective_targets"] = len(found)
    return {t.node: t for t in diverse_order(found)[: OBJECTIVE_TRIES_FACTOR * req.count]}


def _add_distinct(graph: Graph, kept: list[Candidate], more: Iterable[Candidate]) -> None:
    """Ajoute à `kept` les boucles de `more` assez différentes de celles déjà gardées."""
    for cand in more:
        if all(overlap(graph, cand[0], path) <= LOOP_OVERLAP_MAX for path, _ in kept):
            kept.append(cand)


def find_loops(
    graph: Graph,
    start: int,
    req: RouteRequest,
    deadline: float,
    cancelled: Callable[[], bool],
    rng: random.Random,
    pois: list[Poi] | None = None,
    stats: dict | None = None,
) -> list[Candidate]:
    """Boucles distinctes, au plus `req.count`, les meilleures d'abord : conformes, puis
    conformes qui refont une montée, puis hors tolérance (s'il y a moins de 3 conformes).

    Même signature que `search_loops`, dont la recherche en cercle sert de secours.
    Lève JobCancelled si `cancelled()` devient vrai.
    """
    if cancelled():
        raise JobCancelled()
    begin = time.monotonic()
    total = deadline - begin
    stats = stats if stats is not None else {}
    if len(graph.nodes) > RELIEF_MAX_NODES:
        until = min(deadline, begin + SEARCH_BUDGET_S)
        return search_loops(graph, start, req, until, cancelled, rng, pois, stats=stats)
    pois = pois or []
    mode = req.elevation.mode
    wanted = min(LOOP_MIN_PROPOSALS, req.count)
    pool = math.ceil(LOOP_POOL_FACTOR * req.count)

    targets = _targets(graph, start, req, pois, stats)
    net = build_network(
        graph, start, req, begin + NETWORK_UNTIL * total, cancelled, rng, list(targets)
    )
    until = begin + CIRCLE_UNTIL * total
    found = chain_loops(graph, net, req, targets, pois, rng, until, cancelled, pool=pool)
    good, spare = list(found.conforming), list(found.near)

    def lacking(end: float) -> bool:
        return len(good) < wanted and end - time.monotonic() > STEP_MIN_S

    if mode == "flat":
        until = begin + FLAT_CIRCLE_UNTIL * total
    if lacking(until):
        circle = search_loops(graph, start, req, until, cancelled, rng, pois)
        _add_distinct(graph, good, (x for x in circle if x[1].conforming))
        spare += [x for x in circle if not x[1].conforming]
    if mode != "flat" and lacking(deadline):
        now = time.monotonic()
        add_repeats(graph, net, req, now + (deadline - now) / 2, cancelled)
        again = chain_loops(
            graph, net, req, targets, pois, rng, deadline, cancelled,
            pool=wanted, kept=good, redo=True,
        )
        good += again.conforming
        spare += again.near

    out = _select(rank(good, req), req)
    room = wanted - len(out)
    if room > 0:
        # Plat et « max » : hors tolérance veut dire hors distance, une seule suffit.
        places = len(out) + (room if mode == "target" else 1)
        _add_distinct(graph, out, rank(spare, req))
        del out[places:]
    return out
