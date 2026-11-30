"""Générateur de parcours : zone → graphe → recherche → propositions et GPX.

`generate_routes` enchaîne les étapes de façon synchrone ; `ParcoursRunner` l'exécute
dans un thread démon, un seul job actif à la fois (en lancer un nouveau annule le
précédent).
"""

import logging
import random
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Literal

from coach.parcours.graph import build_graph, component_with, snap
from coach.parcours.models import ParcoursError, RouteRequest, RouteResult
from coach.parcours.osm import ForestIndex
from coach.parcours.search import SEARCH_BUDGET_S, search_a_to_b, search_loops
from coach.parcours.trace import to_proposal
from coach.parcours.zone import JobCancelled, ZoneStore, default_store, request_bbox
from coach.services import CoachError

log = logging.getLogger(__name__)

Stage = Literal["zone", "graphe", "recherche"]
JobStatus = Literal["running", "done", "error", "cancelled"]

MSG_NON_RELIEE = "L'arrivée n'est pas reliée au départ par des chemins praticables"
MSG_SANS_ITINERAIRE = "Aucun itinéraire praticable entre ces deux points"
MSG_EN_COURS = "Une génération est en cours"
MSG_INATTENDUE = "Erreur inattendue pendant la génération"
JOBS_KEPT = 2


def _km(x: float) -> str:
    """Distance demandée : 12 ou 12,5."""
    return f"{x:.0f}" if float(x).is_integer() else f"{x:.1f}".replace(".", ",")


def _no_proposal_message(req: RouteRequest) -> str:
    if req.kind == "a_to_b":
        return MSG_SANS_ITINERAIRE
    assert req.distance_km is not None
    msg = f"Aucune boucle de {_km(req.distance_km)} km ici ; essaie une autre distance"
    if req.terrain.car_free:
        msg += " ou décoche Sans voiture"
    return msg


def _check_cancelled(cancelled: Callable[[], bool]) -> None:
    if cancelled():
        raise JobCancelled()


def generate_routes(
    req: RouteRequest,
    *,
    store: ZoneStore,
    progress: Callable[[Stage], None] = lambda stage: None,
    cancelled: Callable[[], bool] = lambda: False,
    seed: int | None = None,
) -> tuple[RouteResult, dict[str, str]]:
    """Propositions de parcours et leur GPX (par id de proposition).

    Lève ParcoursError (message pour l'utilisateur) ou JobCancelled.
    """
    _check_cancelled(cancelled)
    progress("zone")
    osm, elevation = store.load(request_bbox(req), cancelled=cancelled)

    _check_cancelled(cancelled)
    progress("graphe")
    full = build_graph(osm, elevation, ForestIndex(osm.forests))
    # Accroches sur le graphe complet, avant d'isoler la composante du départ.
    start = snap(full, (req.start.lat, req.start.lon))
    end = None
    if req.kind == "a_to_b":
        assert req.end is not None
        end = snap(full, (req.end.lat, req.end.lon))
    graph = component_with(full, start)
    if end is not None and end not in graph.nodes:
        raise ParcoursError(MSG_NON_RELIEE)

    _check_cancelled(cancelled)
    progress("recherche")
    deadline = time.monotonic() + SEARCH_BUDGET_S
    if end is None:
        cands = search_loops(graph, start, req, deadline, cancelled, random.Random(seed))
    else:
        cands = search_a_to_b(graph, start, end, req, deadline, cancelled)

    proposals = []
    gpx: dict[str, str] = {}
    for k, (path, check) in enumerate(cands, 1):
        proposal, text = to_proposal(graph, path, check, f"p{k}")
        proposals.append(proposal)
        gpx[proposal.id] = text
    message = None if proposals else _no_proposal_message(req)
    return RouteResult(proposals=proposals, message=message), gpx


@dataclass
class JobState:
    id: str
    status: JobStatus
    stage: Stage | None = None
    error: str | None = None
    result: RouteResult | None = None


@dataclass
class _Job:
    state: JobState
    cancel: threading.Event = field(default_factory=threading.Event)
    gpx: dict[str, str] = field(default_factory=dict)


class ParcoursRunner:
    """Génère dans un thread démon ; seuls le dernier job et le précédent sont connus."""

    def __init__(self, store_factory: Callable[[], ZoneStore] = default_store):
        self._factory = store_factory
        self._lock = threading.Lock()
        self._jobs: dict[str, _Job] = {}  # ordre de lancement
        # Threads pas encore terminés, y compris ceux annulés ou sortis de `_jobs`.
        self._active = 0

    def start(self, req: RouteRequest) -> str:
        """Annule le job en cours et lance la génération ; renvoie l'id du nouveau job."""
        job = _Job(JobState(id=uuid.uuid4().hex[:12], status="running"))
        with self._lock:
            for old in self._jobs.values():
                old.cancel.set()
                old.gpx = {}  # le GPX n'est gardé que pour le dernier job
            self._jobs[job.state.id] = job
            while len(self._jobs) > JOBS_KEPT:
                del self._jobs[next(iter(self._jobs))]
            self._active += 1
        try:
            threading.Thread(
                target=self._run, args=(job, req), name="parcours", daemon=True
            ).start()
        except BaseException:
            self._finish(job, "error", error=MSG_INATTENDUE)
            raise
        return job.state.id

    def _set_stage(self, job: _Job, stage: Stage) -> None:
        with self._lock:
            job.state.stage = stage

    def _finish(
        self,
        job: _Job,
        status: JobStatus,
        error: str | None = None,
        result: RouteResult | None = None,
        gpx: dict[str, str] | None = None,
    ) -> None:
        with self._lock:
            self._active -= 1
            if job.cancel.is_set():  # remplacé entre-temps : son résultat est abandonné
                job.state.status = "cancelled"
                return
            job.state.status = status
            job.state.error = error
            job.state.result = result
            job.gpx = gpx or {}

    def _run(self, job: _Job, req: RouteRequest) -> None:
        try:
            result, gpx = generate_routes(
                req,
                store=self._factory(),
                progress=lambda stage: self._set_stage(job, stage),
                cancelled=job.cancel.is_set,
            )
        except JobCancelled:
            self._finish(job, "cancelled")
        except CoachError as exc:
            self._finish(job, "error", error=str(exc))
        except Exception:
            log.exception("Génération de parcours échouée")
            self._finish(job, "error", error=MSG_INATTENDUE)
        except BaseException:
            # SystemExit, KeyboardInterrupt… : le job est clos (compteur `_active`) puis on relaie.
            log.exception("Génération de parcours interrompue")
            self._finish(job, "error", error=MSG_INATTENDUE)
            raise
        else:
            self._finish(job, "done", result=result, gpx=gpx)

    def state(self, job_id: str) -> JobState | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return None if job is None else replace(job.state)

    def gpx(self, job_id: str, proposal_id: str) -> str | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return None if job is None else job.gpx.get(proposal_id)

    def clear_cache(self) -> None:
        """Vide le cache des zones ; refusé pendant une génération."""
        with self._lock:
            if self._active:
                raise ParcoursError(MSG_EN_COURS)
            self._factory().clear()
