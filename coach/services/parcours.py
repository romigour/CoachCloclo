"""Générateur de parcours : zone → graphe → recherche → propositions et GPX, et relevé des
côtes autour d'un endroit.

`generate_routes` et `find_climbs` enchaînent leurs étapes de façon synchrone ;
`ParcoursRunner` les exécute dans un thread démon, un seul job actif à la fois (en lancer
un nouveau, quel que soit son type, annule le précédent).
"""

import logging
import math
import random
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Literal

from coach.export.garmin_course import gpx_to_course
from coach.garmin.port import GarminPort, GarminRejected
from coach.parcours.climbs import Climb, find_climb
from coach.parcours.discover import climbs_around
from coach.parcours.geo import haversine_m, sector_of
from coach.parcours.graph import (
    Graph,
    SnapTooFar,
    build_graph,
    component_lengths,
    component_with,
    snap,
)
from coach.parcours.graph_cache import GraphCache, ZoneGraph
from coach.parcours.models import (
    DISTANCE_MAX_KM,
    ClimbsRequest,
    ClimbsResult,
    JobCancelled,
    LatLon,
    ParcoursError,
    RouteProposal,
    RouteRequest,
    RouteResult,
    crow_tour_km,
)
from coach.parcours.osm import ForestIndex
from coach.parcours.relief import SEARCH_LIMIT_S, find_loops
from coach.parcours.search import SEARCH_BUDGET_S, Candidate, search_a_to_b
from coach.parcours.tours import TOUR_ERROR, announced_km, shortest_tour, via_routes
from coach.parcours.trace import DISTANCE_TOL, _beyond, gpx_filename, to_proposal
from coach.parcours.via import find_vias
from coach.parcours.ways import LazyWays, WaysLayer
from coach.parcours.zone import (
    Bbox,
    ZoneStore,
    climbs_bbox,
    default_store,
    dlat_km,
    dlon_km,
    request_bbox,
)
from coach.services import CoachError

log = logging.getLogger(__name__)

JobKind = Literal["routes", "climbs"]
Stage = Literal["zone", "graphe", "recherche", "cotes"]
JobStatus = Literal["running", "done", "error", "cancelled"]

MSG_NON_RELIEE = "L'arrivée n'est pas reliée au départ par des chemins praticables"
MSG_SANS_ITINERAIRE = "Aucun itinéraire praticable entre ces deux points"
MSG_EN_COURS = "Une génération ou une opération sur les cartes est en cours"
MSG_INATTENDUE = "Erreur inattendue pendant la génération"
MSG_INATTENDUE_COTES = "Erreur inattendue pendant la recherche des côtes"
MSG_DEPART_LOIN = "Aucun chemin praticable près du départ"
MSG_ARRIVEE_LOIN = "Aucun chemin praticable près de l'arrivée"
MSG_ILOT = (
    "Le départ est sur un îlot de chemins isolé : "
    "déplace-le de quelques centaines de mètres"
)
MSG_COTE_INTROUVABLE = "Cette côte n'a pas été retrouvée"
MSG_COTE_NON_RELIEE = "Cette côte n'est pas reliée au départ par des chemins praticables"
NOTICE_NO_OBJECTIVE = "Aucun point d'intérêt à portée de cette distance"
NOTICE_OBJECTIVE_NOT_KEPT = (
    "Points d'intérêt à portée, mais aucune boucle qui les rejoint ne respecte la demande"
)
NOTICE_OLD_MAPS = "Cartes anciennes utilisées : points d'intérêt indisponibles"
TOWARDS = {
    "n": "vers le nord",
    "ne": "vers le nord-est",
    "e": "vers l'est",
    "se": "vers le sud-est",
    "s": "vers le sud",
    "so": "vers le sud-ouest",
    "o": "vers l'ouest",
    "no": "vers le nord-ouest",
}
JOBS_KEPT = 2  # de chaque type
# Avec une côte : si le plus court tour prend cette part de la distance demandée, les boucles
# se ressemblent forcément (voir `Vias.tight`).
TIGHT_SHARE = 0.6
# Marge autour de l'emprise de la demande pour la couche des chemins.
WAYS_MARGIN_KM = 0.5


def ways_bbox(req: RouteRequest) -> Bbox:
    """Emprise de la couche des chemins : celle de la demande, élargie de WAYS_MARGIN_KM."""
    south, west, north, east = request_bbox(req)
    dlat = dlat_km(WAYS_MARGIN_KM)
    dlon = dlon_km(WAYS_MARGIN_KM, max(abs(south), abs(north)))
    return south - dlat, west - dlon, north + dlat, east + dlon


def _km(x: float) -> str:
    """Distance demandée : 12 ou 12,5."""
    return f"{x:.0f}" if float(x).is_integer() else f"{x:.1f}".replace(".", ",")


def _imposed(req: RouteRequest) -> bool:
    """Des points de passage ou une côte : toutes les propositions y passent."""
    return bool(req.via) or req.climb is not None


def _by_points(req: RouteRequest) -> str:
    n = len(req.via)
    points = "par ton point de passage" if n == 1 else f"par tes {n} points"
    if req.climb is None:
        return points
    return f"{points} et cette côte" if n else "par cette côte"


def _climb_and_points(req: RouteRequest) -> str:
    return f"Cette côte et {'ton point de passage' if len(req.via) == 1 else 'tes points'} sont"


def _too_far(req: RouteRequest) -> str:
    if req.climb is not None:
        these = _climb_and_points(req) if req.via else "Cette côte est"
    else:
        these = "Ce point est" if len(req.via) == 1 else "Ces points sont"
    return f"{these} trop loin de ton départ pour une boucle"


def _floor(km: float) -> int:
    """Kilomètre inférieur, à 50 m près (13,99 km font 14)."""
    return math.floor(round(km, 1))


def _check_crow(req: RouteRequest) -> RouteResult | None:
    """Refuse avant tout chargement des points ou une côte hors d'atteinte même à vol
    d'oiseau : par une erreur si ce sont les points, par une réponse sans proposition si
    c'est la côte (partir de plus près y remédie) ; None si tout est à portée."""
    if req.kind != "loop" or not _imposed(req):
        return None
    assert req.distance_km is not None
    limit = (1 + DISTANCE_TOL) * req.distance_km
    tour = crow_tour_km(req.start, req.via, None, req.climb)
    if tour <= limit:
        return None

    def climb_refused(message: str) -> RouteResult:
        return RouteResult(proposals=[], message=message, too_far=True)

    if tour > (1 + DISTANCE_TOL) * DISTANCE_MAX_KM:
        if req.climb is not None:
            return climb_refused(_too_far(req))
        raise ParcoursError(_too_far(req))
    start = (req.start.lat, req.start.lon)
    there = [2 * haversine_m(start, (p.lat, p.lon)) / 1000 for p in req.via]
    farthest = max(there, default=0.0)
    climb = 0.0 if req.climb is None else crow_tour_km(req.start, [], None, req.climb)
    if climb > limit and climb >= farthest:
        return climb_refused(f"Cette côte est trop loin : il faut plus de {_floor(climb)} km")
    if farthest > limit:
        n = there.index(farthest) + 1
        raise ParcoursError(
            f"Le point {n} est trop loin : il faut plus de {_floor(farthest)} km"
        )
    need = f"il faut plus de {_floor(tour)} km"
    if req.climb is not None:
        each = "l'un de l'autre" if len(req.via) == 1 else "les uns des autres"
        return climb_refused(f"{_climb_and_points(req)} trop éloignés {each} : {need}")
    raise ParcoursError(f"Tes points sont trop éloignés les uns des autres : {need}")


def _no_proposal_message(req: RouteRequest) -> str:
    if req.kind == "a_to_b":
        if _imposed(req):
            return f"Aucun itinéraire praticable {_by_points(req)}"
        return MSG_SANS_ITINERAIRE
    assert req.distance_km is not None
    loop = f"Aucune boucle de {_km(req.distance_km)} km"
    if _imposed(req):
        if not req.via:
            less = "retire-la"
        else:
            less = "retire-le" if len(req.via) == 1 and req.climb is None else "retire un point"
        return f"{loop} {_by_points(req)} ; essaie une autre distance ou {less}"
    if req.direction is not None:
        towards = TOWARDS[req.direction]
        if req.elevation.mode == "target":
            return (
                f"{loop} avec {req.elevation.d_plus_m} m de D+ {towards} ; "
                "essaie une autre direction ou un D+ plus bas"
            )
        return f"{loop} {towards} ; essaie une autre direction ou une autre distance"
    msg = f"{loop} ici ; essaie une autre distance"
    if req.terrain.car_free:
        msg += " ou décoche Sans voiture"
    return msg


def d_plus_notice(req: RouteRequest, proposals: list[RouteProposal]) -> str | None:
    """« 800 m visés : 640 m au mieux depuis ce départ » quand aucune boucle n'atteint la
    cible de D+ : le D+ le plus proche parmi celles qui tiennent la distance."""
    target = req.elevation.d_plus_m
    if req.kind != "loop" or req.elevation.mode != "target" or target is None:
        return None
    if any(p.conforming for p in proposals):
        return None
    asked = req.distance_km
    ups = [
        p.d_plus_m
        for p in proposals
        if not _beyond(p.distance_km - asked, DISTANCE_TOL * asked)
    ]
    if not ups:
        return None  # c'est la distance qui manque, pas le D+
    best = min(ups, key=lambda up: abs(up - target))
    where = "depuis ce départ"
    if _imposed(req):
        where = _by_points(req)
    elif req.direction is not None:
        where = TOWARDS[req.direction]
    return f"{target} m visés : {best} m au mieux {where}"


def _check_cancelled(cancelled: Callable[[], bool]) -> None:
    if cancelled():
        raise JobCancelled()


def _snap(graph: Graph, p: LatLon, message: str) -> int:
    try:
        return snap(graph, (p.lat, p.lon))
    except SnapTooFar:
        raise ParcoursError(message) from None


def _snap_via(full: Graph, graph: Graph, p: LatLon, n: int) -> int:
    """Accroche du point de passage `n` sur le chemin le plus proche parmi ceux reliés au
    départ (`graph`) ; sinon, dit s'il n'y a aucun chemin ou s'il n'est pas relié."""
    try:
        return snap(graph, (p.lat, p.lon))
    except SnapTooFar:
        _snap(full, p, f"Aucun chemin praticable près du point {n}")
        raise ParcoursError(
            f"Le point {n} n'est pas relié au départ par des chemins praticables"
        ) from None


def _leave_islet(full: Graph, p: LatLon, goal_m: float) -> int:
    """Accroche du départ sur une composante assez longue pour la boucle, à ≤ 300 m.

    Le départ est tombé sur un îlot (composante plus courte que la boucle demandée,
    qui ne peut donc pas la contenir sans reprise) ; lève ParcoursError sinon.
    """
    label, length = component_lengths(full)
    try:
        return snap(full, (p.lat, p.lon), accept=lambda e: length[label[e.u]] >= goal_m)
    except SnapTooFar:
        raise ParcoursError(MSG_ILOT) from None


def _linked_climb(
    full: Graph, graph: Graph, req: RouteRequest, cancelled: Callable[[], bool]
) -> Climb | None:
    """Côte choisie par l'athlète, dans le réseau relié au départ (`graph`) ; sinon, dit si
    elle n'existe pas ou si elle n'est pas reliée."""
    if req.climb is None:
        return None
    found = find_climb(graph, req.climb, cancelled)
    if found is None:
        known = find_climb(full, req.climb, cancelled) is not None
        raise ParcoursError(MSG_COTE_NON_RELIEE if known else MSG_COTE_INTROUVABLE)
    return found


@contextmanager
def _opened(store: ZoneStore | None) -> Iterator[ZoneStore]:
    """`store`, ou le cache des zones de l'application, fermé ensuite."""
    if store is not None:
        yield store
        return
    own = default_store()
    try:
        yield own
    finally:
        own.close()


@contextmanager
def _zone_in(
    bbox: Bbox,
    store: ZoneStore | None,
    graphs: GraphCache | None,
    stage: Callable[[Stage], None],
    detail: Callable[[str | None], None],
    cancelled: Callable[[], bool],
) -> Iterator[ZoneGraph]:
    """Graphe de l'emprise : celui du job précédent s'il la contient, sinon construit ; rendu
    ensuite pour le prochain. Sans `graphs`, construit et laissé : personne ne pourrait le
    réutiliser, et le garder 15 minutes accumulerait les zones d'un appel à l'autre.
    Passe par les étapes « zone » et « graphe »."""
    stage("zone")
    zone, token = graphs.take(bbox) if graphs is not None else (None, 0)
    if zone is None:
        with _opened(store) as maps:
            osm, elevation = maps.load(bbox, progress=detail, cancelled=cancelled)
        _check_cancelled(cancelled)
        stage("graphe")
        full = build_graph(osm, elevation, ForestIndex(osm.forests), cancelled=cancelled)
        zone = ZoneGraph(bbox, full, osm.pois, osm.complete)
    else:
        stage("graphe")
    try:
        yield zone
    finally:
        if graphs is not None:
            graphs.give(zone, token)


def _stages(
    progress: Callable[[Stage], None], detail: Callable[[str | None], None]
) -> Callable[[Stage], None]:
    def stage(s: Stage) -> None:
        progress(s)
        detail(None)

    return stage


def find_climbs(
    req: ClimbsRequest,
    *,
    store: ZoneStore | None = None,
    progress: Callable[[Stage], None] = lambda stage: None,
    detail: Callable[[str | None], None] = lambda text: None,
    cancelled: Callable[[], bool] = lambda: False,
    graphs: GraphCache | None = None,
) -> ClimbsResult:
    """Côtes autour d'un endroit ; mêmes paramètres que `generate_routes`.

    Lève ParcoursError (message pour l'utilisateur) ou JobCancelled.
    """
    _check_cancelled(cancelled)
    stage = _stages(progress, detail)
    with _zone_in(climbs_bbox(req), store, graphs, stage, detail, cancelled) as zone:
        _check_cancelled(cancelled)
        stage("cotes")
        climbs = climbs_around(zone.graph, req.center, req.radius_km, cancelled)
    message = None if climbs else f"Aucune côte à {_km(req.radius_km)} km"
    return ClimbsResult(climbs=climbs, message=message)


def generate_routes(
    req: RouteRequest,
    *,
    store: ZoneStore | None = None,
    progress: Callable[[Stage], None] = lambda stage: None,
    detail: Callable[[str | None], None] = lambda text: None,
    cancelled: Callable[[], bool] = lambda: False,
    seed: int | None = None,
    ways: Callable[[LazyWays], None] = lambda layer: None,
    loop_search: Callable | None = None,
    graphs: GraphCache | None = None,
) -> tuple[RouteResult, dict[str, str]]:
    """Propositions de parcours et leur GPX (par id de proposition).

    `store` vaut par défaut le cache des zones de l'application (`default_store()`,
    fermé en fin d'appel). `progress` reçoit chaque étape ; `detail` la progression
    du téléchargement (« Téléchargement des chemins (2/6) »), puis None à chaque
    nouvelle étape. `ways` reçoit une fois la couche des chemins, dès que le graphe est
    construit, même si l'accroche ou l'isolement de la composante échoue ensuite.
    `loop_search` remplace la recherche de boucles (`find_loops`), pour l'évaluation.
    `graphs` : graphe de la génération précédente, réutilisé si sa zone contient celle-ci ;
    sans lui, le graphe construit n'est pas gardé après l'appel.
    Lève ParcoursError (message pour l'utilisateur) ou JobCancelled.
    """
    _check_cancelled(cancelled)
    if (refused := _check_crow(req)) is not None:
        return refused, {}
    stage = _stages(progress, detail)
    with _zone_in(request_bbox(req), store, graphs, stage, detail, cancelled) as zone:
        return _routes_in(zone, req, stage, cancelled, seed, ways, loop_search or find_loops)


def _routes_in(
    zone: ZoneGraph,
    req: RouteRequest,
    stage: Callable[[Stage], None],
    cancelled: Callable[[], bool],
    seed: int | None,
    ways: Callable[[LazyWays], None],
    loop_search: Callable,
) -> tuple[RouteResult, dict[str, str]]:
    """Accroches, recherche et propositions dans une zone construite (voir `generate_routes`)."""
    full = zone.graph
    linked: Graph | None = None
    try:
        # Accroches sur le graphe complet, avant d'isoler la composante du départ.
        start = _snap(full, req.start, MSG_DEPART_LOIN)
        end = None
        if req.kind == "a_to_b":
            assert req.end is not None
            end = _snap(full, req.end, MSG_ARRIVEE_LOIN)
        graph = linked = component_with(full, start)
        if req.kind == "loop":
            assert req.distance_km is not None
            goal_m = req.distance_km * 1000
            if graph.total_length_m() < goal_m:
                start = _leave_islet(full, req.start, goal_m)
                graph = linked = component_with(full, start)
        if end is not None and end not in graph.nodes:
            raise ParcoursError(MSG_NON_RELIEE)
        snapped = [_snap_via(full, graph, p, n) for n, p in enumerate(req.via, 1)]
    finally:
        ways(LazyWays(full, linked, ways_bbox(req)))

    _check_cancelled(cancelled)
    stage("recherche")
    deadline = time.monotonic() + (SEARCH_LIMIT_S if end is None else SEARCH_BUDGET_S)
    climb = _linked_climb(full, graph, req, cancelled)
    vias = find_vias(graph, start, snapped, end, climb)
    stats: dict = {}
    if end is None:
        # Points d'intérêt : boucles seulement, et seulement si l'option est cochée.
        pois = zone.pois if req.pois else None
        short = None
        if vias is not None:
            tour = shortest_tour(graph, start, req, vias, deadline, cancelled)
            if tour is not None and _too_long(tour, req, TOUR_ERROR):
                return _too_short(tour, req), {}
            if tour is not None and _too_long(tour, req):
                short = _too_short(tour, req)  # peut-être : la recherche tranchera
            if tour is not None and climb is not None:
                share = tour[1].distance_km / req.distance_km
                vias = replace(vias, tight=share >= TIGHT_SHARE)
        sector = sector_of(req.direction, req.distance_km)
        imposed = {k: v for k, v in (("vias", vias), ("sector", sector)) if v is not None}
        cands = loop_search(
            graph, start, req, deadline, cancelled, random.Random(seed), pois, stats=stats,
            **imposed,
        )
        if not cands and short is not None:
            return short, {}
    elif vias is not None:
        cands = via_routes(graph, start, end, req, deadline, cancelled, vias)
    else:
        cands = search_a_to_b(graph, start, end, req, deadline, cancelled)

    proposals = []
    gpx: dict[str, str] = {}
    for k, (path, check) in enumerate(cands, 1):
        proposal, text = to_proposal(graph, path, check, f"p{k}", req.kind)
        proposals.append(proposal)
        gpx[proposal.id] = text
    message = None if proposals else _no_proposal_message(req)
    notice = d_plus_notice(req, proposals)
    # Les points de passage et la côte remplacent les points d'intérêt : rien à en dire.
    if notice is None and req.pois and req.kind == "loop" and not _imposed(req):
        if not zone.complete:
            notice = NOTICE_OLD_MAPS
        elif proposals and not any(p.objective for p in proposals):
            # Des objectifs à portée, mais aucune boucle qui les rejoint n'est retenue
            # (hors tolérance, aller-retour trop long, garde sans voiture…).
            in_range = stats.get("objective_targets", 0) > 0
            notice = NOTICE_OBJECTIVE_NOT_KEPT if in_range else NOTICE_NO_OBJECTIVE
    return RouteResult(proposals=proposals, message=message, notice=notice), gpx


def _too_long(tour: Candidate, req: RouteRequest, error: float = 0.0) -> bool:
    """Le plus court tour, même trop long de `error`, dépasse la distance demandée."""
    over = tour[1].distance_km / (1 + error) - req.distance_km
    return _beyond(max(over, 0.0), DISTANCE_TOL * req.distance_km)


def _too_short(tour: Candidate, req: RouteRequest) -> RouteResult:
    """Réponse à une distance trop courte pour passer par tous les points et la côte, avec
    celle qu'il faut demander."""
    need = announced_km(tour[1].distance_km)
    if need > DISTANCE_MAX_KM:
        return RouteResult(proposals=[], message=_too_far(req), too_far=True)
    message = f"Il faut au moins {_km(need)} km pour passer {_by_points(req)}"
    return RouteResult(proposals=[], message=message, min_distance_km=need, too_far=True)


@dataclass
class JobState:
    id: str
    status: JobStatus
    stage: Stage | None = None
    detail: str | None = None  # progression du téléchargement dans l'étape « zone »
    error: str | None = None
    result: RouteResult | ClimbsResult | None = None
    kind: JobKind = "routes"
    ways: bool = False  # couche des chemins disponible (dernier job, graphe construit)


@dataclass
class _Job:
    state: JobState
    cancel: threading.Event = field(default_factory=threading.Event)
    gpx: dict[str, str] = field(default_factory=dict)
    filenames: dict[str, str] = field(default_factory=dict)
    ways: LazyWays | None = None


def _unexpected(kind: JobKind) -> str:
    return MSG_INATTENDUE if kind == "routes" else MSG_INATTENDUE_COTES


# Ce qu'un job rend : résultat, GPX et noms de fichiers par id de proposition.
_Output = tuple[RouteResult | ClimbsResult, dict[str, str], dict[str, str]]


class ParcoursRunner:
    """Travaille dans un thread démon ; seuls les deux derniers jobs de chaque type sont
    connus."""

    def __init__(self, store_factory: Callable[[], ZoneStore] = default_store):
        self._factory = store_factory
        self._lock = threading.Lock()
        self._jobs: dict[str, _Job] = {}  # ordre de lancement
        # Threads pas encore terminés, y compris ceux annulés ou sortis de `_jobs`.
        self._active = 0
        self._graphs = GraphCache()

    def start(self, req: RouteRequest) -> str:
        """Annule le job en cours et lance la génération ; renvoie l'id du nouveau job."""
        return self._launch("routes", lambda job: self._generate(job, req))

    def start_climbs(self, req: ClimbsRequest) -> str:
        """Annule le job en cours et lance la recherche de côtes ; renvoie l'id du nouveau
        job. Les boucles déjà trouvées et leur GPX restent disponibles."""
        return self._launch("climbs", lambda job: self._discover(job, req))

    def _launch(self, kind: JobKind, work: Callable[[_Job], _Output]) -> str:
        job = _Job(JobState(id=uuid.uuid4().hex[:12], status="running", kind=kind))
        with self._lock:
            same = [old for old in self._jobs.values() if old.state.kind == kind]
            for old in self._jobs.values():
                old.cancel.set()
                old.ways = None  # retient le graphe entier : seulement pour le dernier job
            for old in same:
                old.gpx = {}
                old.filenames = {}
            for old in same[: len(same) + 1 - JOBS_KEPT]:
                del self._jobs[old.state.id]
            self._jobs[job.state.id] = job
            self._active += 1
        try:
            threading.Thread(
                target=self._run, args=(job, work), name="parcours", daemon=True
            ).start()
        except BaseException:
            self._finish(job, "error", error=_unexpected(kind))
            raise
        return job.state.id

    def _set_stage(self, job: _Job, stage: Stage) -> None:
        with self._lock:
            job.state.stage = stage

    def _set_detail(self, job: _Job, text: str | None) -> None:
        with self._lock:
            job.state.detail = text

    def _set_ways(self, job: _Job, layer: LazyWays) -> None:
        with self._lock:
            if not job.cancel.is_set():
                job.ways = layer

    def _finish(
        self,
        job: _Job,
        status: JobStatus,
        error: str | None = None,
        result: RouteResult | ClimbsResult | None = None,
        gpx: dict[str, str] | None = None,
        filenames: dict[str, str] | None = None,
    ) -> None:
        with self._lock:
            self._active -= 1
            if job.cancel.is_set():  # remplacé entre-temps : son résultat est abandonné
                job.state.status = "cancelled"
                job.ways = None
                return
            job.state.status = status
            job.state.detail = None
            job.state.error = error
            job.state.result = result
            job.gpx = gpx or {}
            job.filenames = filenames or {}

    @contextmanager
    def _followed(self, job: _Job) -> Iterator[dict]:
        """Ce que les deux recherches reçoivent : cartes, suivi, annulation, graphe gardé."""
        store = self._factory()
        try:
            yield {
                "store": store,
                "progress": lambda stage: self._set_stage(job, stage),
                "detail": lambda text: self._set_detail(job, text),
                "cancelled": job.cancel.is_set,
                "graphs": self._graphs,
            }
        finally:
            store.close()

    def _generate(self, job: _Job, req: RouteRequest) -> _Output:
        with self._followed(job) as follow:
            result, gpx = generate_routes(
                req, ways=lambda layer: self._set_ways(job, layer), **follow
            )
        filenames = {
            p.id: gpx_filename(req.kind, p.distance_km, p.d_plus_m) for p in result.proposals
        }
        return result, gpx, filenames

    def _discover(self, job: _Job, req: ClimbsRequest) -> _Output:
        with self._followed(job) as follow:
            return find_climbs(req, **follow), {}, {}

    def _run(self, job: _Job, work: Callable[[_Job], _Output]) -> None:
        unexpected = _unexpected(job.state.kind)
        try:
            result, gpx, filenames = work(job)
        except JobCancelled:
            self._finish(job, "cancelled")
        except CoachError as exc:
            self._finish(job, "error", error=str(exc))
        except Exception:
            log.exception("Recherche de parcours échouée")
            self._finish(job, "error", error=unexpected)
        except BaseException:
            # SystemExit, KeyboardInterrupt… : le job est clos (compteur `_active`) puis on relaie.
            log.exception("Recherche de parcours interrompue")
            self._finish(job, "error", error=unexpected)
            raise
        else:
            self._finish(job, "done", result=result, gpx=gpx, filenames=filenames)

    def state(self, job_id: str) -> JobState | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return None if job is None else replace(job.state, ways=job.ways is not None)

    def ways(self, job_id: str) -> WaysLayer | None:
        """Couche des chemins du dernier job, si son graphe a été construit ; sinon None.
        Construite au premier appel (hors du verrou du runner), puis gardée."""
        lazy = self._lazy_ways(job_id)
        if lazy is None:
            return None
        try:
            return lazy.layer()
        except Exception:
            log.exception("Couche des chemins impossible à construire")
            return None

    def ways_compact(self, job_id: str) -> dict | None:
        """Format compact de la couche (voir `WaysLayer.compact`), gardé après le premier appel."""
        if self.ways(job_id) is None:
            return None
        lazy = self._lazy_ways(job_id)
        return None if lazy is None else lazy.compact()

    def _lazy_ways(self, job_id: str) -> LazyWays | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return None if job is None else job.ways

    def gpx(self, job_id: str, proposal_id: str) -> str | None:
        found = self.gpx_file(job_id, proposal_id)
        return None if found is None else found[1]

    def gpx_file(self, job_id: str, proposal_id: str) -> tuple[str, str] | None:
        """(nom de fichier, texte GPX) d'une proposition de la dernière génération, ou None."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or proposal_id not in job.gpx:
                return None
            name = job.filenames.get(proposal_id, f"parcours-{proposal_id}.gpx")
            return name, job.gpx[proposal_id]

    def busy(self) -> bool:
        """Vrai tant qu'une recherche ou une opération sur les packs tourne."""
        with self._lock:
            return self._active > 0

    @contextmanager
    def hold(self) -> Iterator[None]:
        """Compte une opération longue sur le cache (packs) : « Vider le cache » est
        refusé tant qu'elle dure. Les cartes peuvent changer : le graphe gardé est oublié
        avant et après."""
        with self._lock:
            self._active += 1
        self._graphs.forget()
        try:
            yield
        finally:
            self._graphs.forget()
            with self._lock:
                self._active -= 1

    def clear_cache(self) -> None:
        """Vide le cache des zones ; refusé pendant une génération ou une opération sur les packs."""
        with self._lock:
            if self._active:
                raise ParcoursError(MSG_EN_COURS)
            self._graphs.forget()
            store = self._factory()
            try:
                store.clear()
            finally:
                store.close()


def send_course(
    runner: ParcoursRunner, garmin: GarminPort, job_id: str, proposal_id: str, name: str
) -> tuple[int, bool] | None:
    """Crée la proposition dans les parcours Garmin (même trace que le GPX) ; None si elle n'existe plus.
    Renvoie (id du parcours, points remarquables envoyés) : si Garmin refuse (4xx) le parcours avec
    ses points, il est renvoyé une fois sans eux. Toute autre erreur (coupure, délai dépassé, réponse
    inattendue) remonte : le parcours a pu être créé, un second envoi ferait doublon."""
    found = runner.gpx_file(job_id, proposal_id)
    if found is None:
        return None
    course = gpx_to_course(found[1], name)
    try:
        return garmin.create_course(course), True
    except GarminRejected:
        if not course["coursePoints"]:
            raise
    return garmin.create_course(gpx_to_course(found[1], name, with_points=False)), False
