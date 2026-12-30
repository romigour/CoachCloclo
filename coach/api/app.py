"""Application FastAPI : routes JSON sous /api, protection par PIN en mode LAN."""

import dataclasses
import functools
import ipaddress
import json
import logging
import secrets
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi.exceptions import RequestValidationError
from fastapi import APIRouter, Depends, FastAPI, File, Form, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints, ValidationError, model_validator
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import select
from starlette.concurrency import run_in_threadpool

from coach.analysis.compliance import activity_types_for
from coach.analysis.gpx import GpxError
from coach.export.garmin_course import NAME_MAX
from coach.api.desktop_routes import desktop_router
from coach.api.deps import get_garmin, get_lazy_garmin, get_llm, is_loopback, verify_pin
from coach import trace
from coach.config import DEFAULT_MODEL, Settings, data_dir, load_settings, save_settings, tokenstore_dir
from coach.desktop.context import Desktop
from coach.garmin.client import GarminClient
from coach.garmin.port import (
    GarminAuthRequired,
    GarminPort,
    GarminRateLimited,
    GarminUnavailable,
)
from coach.llm.provider import (
    LLMError,
    LLMInvalidResponse,
    LLMProvider,
    LLMTimeout,
    LLMUnavailable,
    LLMUsageLimit,
)
from coach.plan import calendar
from coach.plan.goals import Proximity, proximity, proximity_label, proximity_notice
from coach.plan.models import Activity, Cycle, Event, Goal, Proposal, Session
from coach.plan.repo import (
    SCHEMA_VERSION,
    Repo,
    SchemaTooNew,
    active_cycle_stmt,
    activities_between_stmt,
    count_activities_stmt,
    done_session_ids_stmt,
    last_done_cycle_stmt,
    open_injury_stmt,
    past_goals_stmt,
    pending_proposal_stmt,
    recent_done_goals_stmt,
    sessions_stmt,
    state_stmt,
    upcoming_goals_stmt,
    week_session_activities_stmt,
)
from coach.parcours.models import BuildRequest, ClimbsRequest, RouteRequest, ZoneUnavailable
from coach.services import CoachError
from coach.services import garmin_export as export
from coach.services.goals import (
    ChangeResult,
    GoalInput,
    GoalUpdate,
    add_goal,
    parse_target_time,
    remove_goal,
    update_goal,
)
from coach.services.cycles import NextCycleInput, prepare_next_cycle
from coach.services.llm_usage import usage_summary
from coach.services.shoes import hide_alert, shoes_view
from coach.services.plans import PlanSettingsUpdate, accept_plan, generate_plan, update_plan_settings
from coach.analysis.race_plan import RaceSettings
from coach.services import race_strategy
from coach.services.race_advice import ask_race_advice
from coach.services.adjust import request_adjustment
from coach.services.events import EventInput, EventResult, create_event, delete_event, resume_injury
from coach.storage.legacy import import_legacy_files
from coach.storage.lock import SYNC_TTL, GarminLocked, LockedGarmin, garmin_lock, held_elsewhere, machine_id
from coach.storage.cloud_errors import UNREACHABLE_MSG, CloudUnreachable, is_cloud_failure
from coach.storage.hrana_errors import CloudAuthError, CloudNetworkError
from coach.storage.source import DataSource, LocalSource, same_turso_url, source_from_settings
from coach.storage.switch import (
    Adopted,
    CloudStatus,
    NeedsConfirmation,
    OpenedSource,
    delete_local_files,
    disable_cloud,
    enable_cloud,
    probe,
    sessions_on_watch,
    wipe_cloud,
)
from coach.services.history import HistoryRunner, STATE_KEY, load_state, parse_state, recover_orphan
from coach.services.laps import fetch_laps, latest_zones, session_comparison
from coach.services.rest_hr import apply_manual, rest_hr_view
from coach.services.sync import SYNC_KEY, add_pending_done, pending_done_count, remove_pending_done, sync
from coach.stats.normalize import sport_family, stat_row
from coach.version import app_version

if TYPE_CHECKING:  # httpx et numpy ne se chargent qu'à la première génération
    from coach.services.packs import PacksService
    from coach.services.parcours import ParcoursRunner

MFA_TTL_S = 600
PIN_MAX_FAILURES = 5
PIN_LOCK_S = 60
WATCH_WAIT_S = 60  # attente maximale d'un envoi vers la montre déjà en cours
COOKIE = "coach_session"
MAX_GPX_BYTES = 10 * 1024 * 1024
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
WEB_DIST = Path(__file__).resolve().parent.parent / "web_dist"
SCHEMA_TOO_NEW_MSG = "Mets à jour CoachCloclo sur ce PC"
STORAGE_RETRY_S = 10  # délai entre deux essais de réouverture d'une base cloud indisponible
SCHEMA_CHECK_S = 60  # en mode cloud, relecture de la version du schéma (un autre PC a pu mettre à jour)
STORAGE_BUSY_MSG = "Une opération est en cours, réessaie dans un instant."
SYNC_RUNNING_MSG = "Synchronisation en cours, réessaie dans un instant"
# routes utiles sans base de données : réglages du stockage, statut, PIN, réglages, connexion Garmin, bureau
NO_DB_PATHS = (
    "/api/storage",
    "/api/status",
    "/api/version",
    "/api/auth/pin",
    "/api/settings",
    "/api/diagnostics",
    "/api/logs/",
    "/api/garmin/",
    "/api/sync/phase",  # pas « /api/sync » : la synchro, elle, a besoin de la base
    "/api/setup/",
    "/api/update",
    "/api/lan",
)
# routes qui ne lisent jamais la base : seules les autres comptent comme requêtes en cours (bascule)
DB_FREE_PATHS = tuple(p for p in NO_DB_PATHS if p != "/api/status")

log = logging.getLogger(__name__)


class CourseBody(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX)]


class LoginBody(BaseModel):
    email: str
    password: str


class MfaBody(BaseModel):
    login_id: str
    code: str


class PinBody(BaseModel):
    pin: str


class DateBody(BaseModel):
    date: date


class ExportBody(DateBody):
    lap_manual: bool = False


class MatchBody(BaseModel):
    session_id: int | None = None


class RestHrBody(BaseModel):
    manual: int | None = Field(None, ge=30, le=100)  # None : retour au calcul automatique


class SettingsBody(BaseModel):
    llm_mode: Literal["cli", "api"]
    anthropic_api_key: str | None = None
    anthropic_model: str | None = None


class DiagnosticsBody(BaseModel):
    trace_claude: bool | None = None
    trace_garmin: bool | None = None


class CloudBody(BaseModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    token: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    replace_local: bool = False


class HideShoeBody(BaseModel):
    level: Literal[1, 2]


class RaceBody(BaseModel):
    name: str | None = Field(None, max_length=120)
    official_time_s: int | None = Field(None, gt=0)
    overall_rank: int | None = Field(None, ge=1)
    overall_total: int | None = Field(None, ge=1)
    category: str | None = Field(None, max_length=40)
    category_rank: int | None = Field(None, ge=1)
    category_total: int | None = Field(None, ge=1)

    @model_validator(mode="after")
    def _rank_within_total(self):
        for rank, total in (
            (self.overall_rank, self.overall_total),
            (self.category_rank, self.category_total),
        ):
            if rank is not None and total is not None and rank > total:
                raise ValueError("Le classement dépasse le nombre de participants")
        return self


def _activity_row(a: Activity) -> dict:
    return {
        "id": a.id,
        "date": a.date.isoformat(),
        "type_key": a.type_key,
        "duration_s": a.duration_s,
        "distance_m": a.distance_m,
        "d_plus_m": a.d_plus_m,
        "avg_hr": a.avg_hr,
        "session_id": a.session_id,
        "match_source": a.match_source,
    }


def _error(status: int, code: str, detail) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "detail": detail})


def _local_only() -> JSONResponse:
    return _error(403, "local_only", "Action possible seulement depuis l'ordinateur où tourne CoachCloclo")


def _invalid(errors: list[dict], prefix: tuple = ()) -> JSONResponse:
    # jamais d'écho de `input` : il peut contenir clé API ou mot de passe
    # pydantic préfixe les ValueError des validateurs par « Value error, »
    return _error(422, "invalid", [
        {"loc": [*prefix, *e["loc"]], "msg": e["msg"].removeprefix("Value error, ")} for e in errors
    ])


def _prox(repo: Repo) -> dict[int, Proximity]:
    """Blocs et courses rapprochées des objectifs à venir et des courses des 14 derniers jours."""
    return proximity([*repo.upcoming_goals(), *repo.recent_done_goals(date.today())])


def _change_dict(result: ChangeResult, goal: Goal | None = None, prox: dict[int, Proximity] | None = None) -> dict:
    """Effet d'un changement d'objectif ; `notice` signale un bloc ou des courses rapprochées."""
    notice = proximity_notice(goal, prox) if goal is not None and prox is not None else None
    body = {
        "proposal_id": result.proposal_id,
        "needs_generation": result.needs_generation,
        "adjust_due": result.adjust_due,
        "notice": notice,
    }
    return body if goal is None else {"goal": _goal_dict(goal, prox), **body}


def _goal_dict(goal: Goal, prox: dict[int, Proximity] | None = None) -> dict:
    return {
        "id": goal.id,
        "type": goal.type,
        "distance_km": goal.distance_km,
        "d_plus_m": goal.d_plus_m,
        "race_date": goal.race_date.isoformat(),
        "priority": goal.priority,
        "status": goal.status,
        "target_time_s": goal.target_time_s,
        "target_source": goal.target_source,
        "notes": goal.notes,
        "gpx_summary": json.loads(goal.gpx_summary_json) if goal.gpx_summary_json else None,
        "proximity_label": proximity_label(goal, prox) if prox is not None else None,
    }


def _cycle_dict(cycle: Cycle, pending_done: int = 0) -> dict:
    """`pending_done` : séances rattachées en attente d'analyse par Claude (0 hors cycle actif lu)."""
    return {
        "id": cycle.id,
        "status": cycle.status,
        "plan_start": cycle.plan_start.isoformat(),
        "end_date": cycle.end_date.isoformat(),
        "sessions_per_week": cycle.sessions_per_week,
        "available_days": cycle.available_days(),
        "long_run_day": cycle.long_run_day,
        "include_bike": cycle.include_bike,
        "plan_accepted": cycle.plan_accepted,
        "needs_generation": cycle.needs_generation,
        "adjust_due": cycle.adjust_due,
        "pending_done": pending_done,
    }


def _pending(done_ids, syncs) -> int:
    """Séances en attente d'analyse, à partir des lignes lues de l'état `sync`."""
    return pending_done_count(done_ids, json.loads(syncs[0].value_json) if syncs else None)


def _event_dict(e: Event) -> dict:
    return {
        "id": e.id,
        "kind": e.kind,
        "start_date": e.start_date.isoformat(),
        "end_date": e.end_date.isoformat() if e.end_date else None,
        "max_sessions": e.max_sessions,
        "days": e.days(),
        "session_id": e.session_id,
        "note": e.note,
    }


def _session_dict(s: Session) -> dict:
    return {
        "id": s.id,
        "order": s.order,
        "type": s.type,
        "sport": s.sport,
        "d_plus_m": s.d_plus_m,
        "title": s.title,
        "description": s.description,
        "target_kind": s.target_kind,
        "status": s.status,
        "suggested_day": s.suggested_day,
        "scheduled_date": s.scheduled_date.isoformat() if s.scheduled_date else None,
        "chaining_note": s.chaining_note,
        "steps": json.loads(s.steps_json),
        "sync_error": s.sync_error,
    }


class WatchBusy(CoachError):
    """Un autre envoi vers la montre n'en finit pas."""

    def __init__(self) -> None:
        super().__init__("Un envoi vers la montre est déjà en cours, réessaie dans un instant")


class AlreadyGenerating(CoachError):
    def __init__(self) -> None:
        super().__init__("Claude construit déjà ton plan, attends qu'il ait terminé")


def _register_errors(app: FastAPI) -> None:
    def add(exc_type, status: int, code: str, message: str | None = None) -> None:
        async def handler(request: Request, exc: Exception) -> JSONResponse:
            return _error(status, code, message or str(exc))

        app.add_exception_handler(exc_type, handler)

    add(GarminAuthRequired, 401, "garmin_auth", "Connexion Garmin requise")
    add(GarminRateLimited, 429, "garmin_rate_limited", "Garmin limite les requêtes, réessaie plus tard")
    add(GarminLocked, 409, "garmin_locked")  # avant GarminUnavailable, dont elle hérite
    add(GarminUnavailable, 502, "garmin_unavailable")
    add(LLMUsageLimit, 429, "llm_limit", "Limite d'usage de Claude atteinte")
    add(LLMUnavailable, 503, "llm_unavailable")
    add(LLMTimeout, 502, "llm_timeout", "Claude a mis trop de temps à répondre")
    add(LLMInvalidResponse, 502, "llm_invalid", "Claude a renvoyé une réponse invalide")
    add(LLMError, 502, "llm_error")  # après les sous-classes (la plus précise l'emporte)
    add(ZoneUnavailable, 503, "parcours_unavailable")  # avant CoachError, dont elle hérite
    add(WatchBusy, 409, "watch_busy")
    add(AlreadyGenerating, 409, "generating")
    add(CoachError, 422, "invalid")  # inclut GoalError et ExportError
    add(GpxError, 422, "invalid_gpx")
    add(SchemaTooNew, 409, "schema_too_new", SCHEMA_TOO_NEW_MSG)
    add(CloudUnreachable, 503, "cloud_unreachable", UNREACHABLE_MSG)

    async def database_handler(request: Request, exc: Exception) -> JSONResponse:
        # Seules les pannes réseau en mode cloud sont traduites :
        # toute autre erreur (bug, erreur SQL, mode local) reste une erreur serveur.
        if request.app.state.cloud and is_cloud_failure(exc):
            log.warning("Base cloud injoignable : %s", type(exc).__name__)
            return _error(503, "cloud_unreachable", UNREACHABLE_MSG)
        raise exc

    for exc_type in (DBAPIError, CloudNetworkError, CloudAuthError):  # enveloppées par SQLAlchemy, ou brutes
        app.add_exception_handler(exc_type, database_handler)

    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _invalid(exc.errors())

    app.add_exception_handler(RequestValidationError, validation_handler)


def _host_name(host_header: str) -> str:
    """Nom d'hôte sans port ('[::1]:80' -> '[::1]')."""
    host = host_header.strip().lower()
    if host.startswith("["):
        return host[: host.find("]") + 1]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _host_allowed(host_header: str, lan: bool, extra: set[str]) -> bool:
    name = _host_name(host_header)
    if name in LOCAL_HOSTS or name in extra:
        return True
    if not lan:
        return False
    try:
        ipaddress.ip_address(name.strip("[]"))
        return True
    except ValueError:
        pass
    machine = socket.gethostname().lower()
    return name in {machine, machine + ".local"}


def garmin_state(factory: Callable[[], GarminPort]) -> str:
    """« ok », « auth_required » ou « unavailable » selon ce que renvoie la fabrique Garmin."""
    try:
        factory()
    except GarminAuthRequired:
        return "auth_required"
    except (GarminUnavailable, GarminRateLimited):
        return "unavailable"
    return "ok"


def create_app(
    *,
    lan: bool,
    garmin_factory: Callable[[], GarminPort],
    llm_factory: Callable[[], LLMProvider],
    repo: Repo | None = None,
    login_client=GarminClient,
    clock: Callable[[], float] = time.monotonic,
    today: Callable[[], date] = date.today,
    extra_hosts: set[str] | frozenset[str] = frozenset(),
    desktop: Desktop | None = None,
    source_for: Callable[[Settings], DataSource] = source_from_settings,
    parcours_runner: "ParcoursRunner | None" = None,
    packs_service: "PacksService | None" = None,
) -> FastAPI:
    """`login_client` (start_login/finish_login), `clock`, `today` et `source_for` sont injectables pour les tests."""
    if lan and not load_settings().pin_hash:
        raise ValueError("Le mode LAN exige un PIN : lance `coach start --lan` pour en définir un")

    app = FastAPI(title="CoachCloclo")
    # gzip au-delà de 1 Ko : la couche des chemins d'une ville pèse plusieurs Mo en JSON
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    holder = machine_id()
    # chaque écriture Garmin passe par le verrou entre PC, sur la base courante (bascule à chaud)
    app.state.garmin_factory = lambda: LockedGarmin(garmin_factory(), lambda: app.state.repo, holder)
    app.state.llm_factory = llm_factory
    app.state.today = today
    app.state.repo = None  # None : base cloud indisponible (voir `storage_error`)
    app.state.history = None
    app.state.parcours = parcours_runner  # créé à la première utilisation (voir `parcours`)
    app.state.packs = packs_service  # idem (voir `packs_service_`)
    app.state.storage_error = None  # (statut HTTP, code, message) tant que la base est indisponible
    app.state.storage_retry_at = 0.0
    app.state.schema_check_at = 0.0
    storage_lock = threading.Lock()  # une seule bascule ou réouverture de base à la fois
    # requêtes en cours sur la base, et bascule en cours : une bascule attend que la base soit au repos,
    # et aucune requête ne démarre sur l'ancienne base pendant la bascule
    activity_lock = threading.Lock()
    activity = {"in_flight": 0, "switching": False}

    def install_repo(new: Repo, cloud: bool) -> None:
        """Branche l'app sur `new` ; l'import d'historique suit la base courante."""
        app.state.repo = new
        app.state.cloud = cloud
        app.state.history = HistoryRunner(new, app.state.garmin_factory, holder)
        app.state.storage_error = None
        app.state.schema_check_at = clock() + SCHEMA_CHECK_S  # version contrôlée à l'ouverture
        # un import « en cours » dans la nouvelle base a été interrompu (sauf s'il tourne sur un autre PC)
        recover_orphan(new, holder)

    def open_storage() -> bool:
        """Ouvre la base des réglages. En mode cloud, une panne laisse l'app démarrée mais « indisponible »."""
        settings = load_settings()
        app.state.cloud = settings.storage_mode == "turso"
        try:
            engine = source_for(settings).engine()
        except Exception as exc:
            if not app.state.cloud:
                raise
            if isinstance(exc, SchemaTooNew):
                app.state.storage_error = (409, "schema_too_new", SCHEMA_TOO_NEW_MSG)
            elif is_cloud_failure(exc):
                app.state.storage_error = (503, "cloud_unreachable", UNREACHABLE_MSG)
            else:
                raise
            app.state.storage_retry_at = clock() + STORAGE_RETRY_S
            log.warning("Base cloud indisponible : %s", exc)
            return False
        install_repo(Repo(engine), app.state.cloud)
        return True

    def retry_storage() -> None:
        """Nouvel essai d'ouverture de la base cloud, au plus une fois par STORAGE_RETRY_S."""
        if app.state.repo is not None or clock() < app.state.storage_retry_at:
            return
        if not storage_lock.acquire(blocking=False):
            return
        try:
            if app.state.repo is None:
                open_storage()
        finally:
            storage_lock.release()

    def drop_repo_if_schema_too_new() -> bool:
        """Mode cloud : un autre PC a pu mettre la base à jour. Relu au plus une fois par SCHEMA_CHECK_S.

        Vrai si la base est désormais refusée (schéma plus récent) : l'app passe « indisponible »."""
        current: Repo | None = app.state.repo
        if current is None or not app.state.cloud or clock() < app.state.schema_check_at:
            return False
        if not storage_lock.acquire(blocking=False):  # bascule ou réouverture en cours
            return False
        try:
            if app.state.repo is not current:
                return False
            app.state.schema_check_at = clock() + SCHEMA_CHECK_S
            try:
                row = current.get_state("schema_version")
            except Exception as exc:
                if not is_cloud_failure(exc):
                    raise
                return False  # panne réseau : la requête elle-même répondra 503
            if row is None or row.get("v", 0) <= SCHEMA_VERSION:
                return False
            log.warning("Base cloud mise à jour par un autre PC (schéma %s)", row.get("v"))
            app.state.repo = None
            app.state.storage_error = (409, "schema_too_new", SCHEMA_TOO_NEW_MSG)
            app.state.storage_retry_at = clock() + STORAGE_RETRY_S
            current.engine.dispose()
            return True
        finally:
            storage_lock.release()

    def clean_leftover_files() -> None:
        """Mode cloud ouvert : fichiers locaux restés d'une bascule (suppression ou renommage raté).

        `coach.db` n'est jamais supprimé : ses données n'ont peut-être jamais été copiées (adoption dont le
        renommage a échoué). Il devient `coach.db.bak` ; si le renommage échoue encore, il reste en place."""
        try:
            delete_local_files(data_dir(), keep_backup=True)
        except OSError:
            log.warning("Fichiers locaux restants non nettoyés (coach.db laissé en place)", exc_info=True)

    if repo is not None:
        install_repo(repo, cloud=False)
    elif open_storage():
        if app.state.cloud:
            clean_leftover_files()
        else:
            import_legacy_files(app.state.repo, data_dir())  # reprise des fichiers d'une installation existante (idempotente)
            recover_orphan(app.state.repo, holder)  # history.json repris peut être resté « en cours »
    app.state.mfa = {}  # login_id -> (état MFA, expiration) ; jamais renvoyé au client
    app.state.lan = lan
    app.state.sessions = set()
    app.state.pin_failures = 0
    app.state.pin_locked_until = 0.0
    pin_lock = threading.Lock()
    # synchro, saisie de la FC repos et application d'une proposition réécrivent les workouts Garmin :
    # une seule à la fois sur ce PC (le verrou garmin_lock est réentrant pour un même PC)
    app.state.garmin_work = threading.Lock()
    # envois vers la montre (séances, Jour J) l'un après l'autre : sans cela, deux demandes simultanées
    # voient toutes deux la séance « à envoyer » et la planifient deux fois
    app.state.watch_writes = threading.Lock()
    # une seule génération de plan à la fois : chacune est un long appel à Claude
    app.state.generating = threading.Lock()
    # phase de la synchro en cours (« garmin », « claude »), écrite par elle seule sous `garmin_work`
    app.state.sync_phase = None
    _register_errors(app)

    def get_repo(request: Request) -> Repo:
        return request.app.state.repo

    RepoDep = Annotated[Repo, Depends(get_repo)]
    GarminDep = Annotated[GarminPort, Depends(get_garmin)]
    LazyGarminDep = Annotated[GarminPort, Depends(get_lazy_garmin)]
    LLMDep = Annotated[LLMProvider, Depends(get_llm)]

    @app.middleware("http")
    async def storage_guard(request: Request, call_next):
        # au plus près des routes : PIN, CSRF et hôte sont contrôlés avant
        path = request.url.path
        if path.startswith("/api/storage") and not is_loopback(request):
            return _local_only()
        if not path.startswith("/api") or path.startswith(DB_FREE_PATHS):
            return await call_next(request)
        with activity_lock:
            if activity["switching"]:  # l'ancienne base est en train d'être quittée
                return _error(409, "storage_busy", STORAGE_BUSY_MSG)
            activity["in_flight"] += 1
        try:
            if not path.startswith(NO_DB_PATHS):
                if await run_in_threadpool(drop_repo_if_schema_too_new):
                    return _error(*app.state.storage_error)
                if app.state.repo is None:
                    await run_in_threadpool(retry_storage)
                    if app.state.repo is None:
                        return _error(*app.state.storage_error)
            return await call_next(request)
        finally:
            with activity_lock:
                activity["in_flight"] -= 1

    @app.middleware("http")
    async def require_pin(request: Request, call_next):
        # le mode LAN se lit à chaque requête : il peut être basculé à chaud
        path = request.url.path
        if (
            request.app.state.lan
            and not is_loopback(request)
            and path.startswith("/api")
            and path not in ("/api/auth/pin", "/api/version")
        ):
            if request.cookies.get(COOKIE) not in request.app.state.sessions:
                return _error(401, "pin_required", "PIN requis")
        return await call_next(request)

    @app.middleware("http")
    async def csrf_guard(request: Request, call_next):
        h = request.headers
        if request.url.path.startswith("/api") and request.method not in SAFE_METHODS:
            origin = h.get("origin")
            fetch_site = h.get("sec-fetch-site")
            if (
                h.get("x-coach") != "1"
                or (origin is not None and urlparse(origin).netloc != h.get("host", ""))
                or (fetch_site is not None and fetch_site not in ("same-origin", "none"))
            ):
                return _error(403, "csrf", "Requête refusée")
        return await call_next(request)

    @app.middleware("http")
    async def host_guard(request: Request, call_next):
        if not _host_allowed(request.headers.get("host", ""), request.app.state.lan, set(extra_hosts)):
            return JSONResponse(status_code=400, content={"code": "bad_host", "detail": "Hôte refusé"})
        return await call_next(request)

    api = APIRouter(prefix="/api")

    @contextmanager
    def watch_writes() -> Iterator[None]:
        """Attend la fin de l'envoi en cours vers la montre, puis la réserve pour ce bloc."""
        if not app.state.watch_writes.acquire(timeout=WATCH_WAIT_S):
            raise WatchBusy()
        try:
            yield
        finally:
            app.state.watch_writes.release()

    @contextmanager
    def generation() -> Iterator[None]:
        """Réserve la génération du plan ; refusée tout de suite si une autre est en cours."""
        if not app.state.generating.acquire(blocking=False):
            raise AlreadyGenerating()
        try:
            yield
        finally:
            app.state.generating.release()

    # --- statut et authentification ---------------------------------------------------------

    @api.get("/status")
    def status():
        retry_storage()
        repo: Repo | None = app.state.repo
        if repo is None:  # base cloud indisponible : statut minimal, l'erreur pour le bandeau
            _, code, detail = app.state.storage_error
            return {
                "llm_mode": load_settings().llm_mode,
                "pending_proposal_id": None,
                "cycle": None,
                "goals": [],
                "next_goal": None,
                "past_goals": [],
                "last_cycle": None,
                "has_activities": False,
                "history": {"status": "idle", "imported": 0, "error": None, "total": None, "finished_at": None},
                "storage": {"code": code, "detail": detail},
            }
        # une seule lecture groupée : sur une base distante, chaque envoi coûte un aller-retour réseau
        cycles, goals, recent, past, proposals, counts, states, done_ids, syncs = repo.read_batch(
            active_cycle_stmt(),
            upcoming_goals_stmt(),
            recent_done_goals_stmt(date.today()),
            past_goals_stmt(),
            pending_proposal_stmt(),
            count_activities_stmt(),
            state_stmt(STATE_KEY),
            done_session_ids_stmt(),
            state_stmt(SYNC_KEY),
        )
        cycle = cycles[0] if cycles else None
        proposal = proposals[0] if proposals else None
        prox = proximity([*goals, *recent])
        history = parse_state(json.loads(states[0].value_json) if states else None)
        last = None
        if cycle is None:
            (lasts,) = repo.read_batch(last_done_cycle_stmt(date.today()))
            last = lasts[0] if lasts else None
        # le thread peut ne pas avoir encore écrit son état : le runner fait foi
        history_status = "running" if app.state.history.running else history.status
        return {
            "llm_mode": load_settings().llm_mode,
            "pending_proposal_id": proposal.id if proposal else None,
            "cycle": _cycle_dict(cycle, _pending(done_ids, syncs)) if cycle else None,
            "goals": [_goal_dict(g, prox) for g in goals],
            "next_goal": _goal_dict(goals[0], prox) if goals else None,
            "past_goals": [_goal_dict(g, prox) for g in past],
            # réglages à reprendre pour « Préparer le cycle suivant » (sans cycle actif seulement)
            "last_cycle": _cycle_dict(last) if last else None,
            "has_activities": counts[0] > 0,
            "history": {
                "status": history_status,
                "imported": history.imported,
                "error": history.error,
                "total": counts[0],
                "finished_at": history.model_dump(mode="json")["finished_at"],
            },
            "storage": None,
        }

    @api.get("/version")
    def version():
        return {"version": app_version()}

    @api.post("/auth/pin")
    def auth_pin(body: PinBody):
        stored = load_settings().pin_hash
        if not stored:
            return _error(422, "no_pin", "Aucun PIN défini")
        with pin_lock:  # verrou + vérification + compteur : pas de course entre tentatives
            if clock() < app.state.pin_locked_until:
                return _error(429, "pin_locked", "Trop d'essais, réessaie dans une minute")
            if not verify_pin(body.pin, stored):
                app.state.pin_failures += 1
                if app.state.pin_failures >= PIN_MAX_FAILURES:
                    app.state.pin_failures = 0
                    app.state.pin_locked_until = clock() + PIN_LOCK_S
                return _error(401, "pin_invalid", "PIN incorrect")
            app.state.pin_failures = 0
        token = secrets.token_urlsafe(32)
        app.state.sessions.add(token)
        response = JSONResponse({"status": "ok"})
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict")
        return response

    def _login_refused() -> JSONResponse:
        return _error(401, "garmin_login_failed", "Identifiants Garmin refusés")

    @api.get("/garmin/state")
    def get_garmin_state():
        """État de la connexion Garmin (construit un client) ; ne lit jamais la base."""
        return {"garmin": garmin_state(app.state.garmin_factory)}

    @api.post("/garmin/login")
    def garmin_login(body: LoginBody):
        try:
            status_, state = login_client.start_login(body.email, body.password, tokenstore_dir())
        except GarminAuthRequired:
            return _login_refused()
        if status_ == "ok":
            return {"status": "ok"}
        now = clock()
        pending = app.state.mfa
        for k in [k for k, (_, exp) in pending.items() if exp <= now]:
            del pending[k]
        login_id = secrets.token_urlsafe(16)
        pending[login_id] = (state, now + MFA_TTL_S)
        return {"status": "needs_mfa", "login_id": login_id}

    @api.post("/garmin/mfa")
    def garmin_mfa(body: MfaBody):
        entry = app.state.mfa.get(body.login_id)
        if entry is None or entry[1] <= clock():
            app.state.mfa.pop(body.login_id, None)
            return _error(422, "mfa_expired", "Connexion expirée, recommence")
        try:
            login_client.finish_login(entry[0], body.code, tokenstore_dir())
        except GarminAuthRequired:
            return _login_refused()
        del app.state.mfa[body.login_id]
        return {"status": "ok"}

    # --- objectifs et plan ------------------------------------------------------------------

    @api.post("/goals")
    def post_goal(
        repo: RepoDep,
        garmin: LazyGarminDep,
        type: Annotated[Literal["route", "trail"], Form()],
        distance_km: Annotated[float, Form()],
        race_date: Annotated[date, Form()],
        sessions_per_week: Annotated[int | None, Form()] = None,
        d_plus_m: Annotated[int, Form()] = 0,
        target_time: Annotated[str | None, Form()] = None,
        available_days: Annotated[str | None, Form()] = None,
        long_run_day: Annotated[str | None, Form()] = None,
        include_bike: Annotated[bool, Form()] = False,
        priority: Annotated[Literal["principal", "secondaire", "plaisir"], Form()] = "principal",
        notes: Annotated[str | None, Form()] = None,
        gpx: Annotated[UploadFile | None, File()] = None,
    ):
        target_time_s = parse_target_time(target_time) if target_time else None
        raw = gpx.file.read(MAX_GPX_BYTES + 1) if gpx is not None else None
        if raw is not None and len(raw) > MAX_GPX_BYTES:
            return _error(413, "too_large", "Fichier GPX trop volumineux (10 Mo maximum)")
        days = {}  # absent : GoalInput garde ses 7 jours par défaut
        if available_days:
            days["available_days"] = [d.strip() for d in available_days.split(",") if d.strip()]
        try:
            data = GoalInput(
                **days,
                long_run_day=long_run_day or None,
                include_bike=include_bike,
                priority=priority,
                type=type,
                distance_km=distance_km,
                d_plus_m=d_plus_m,
                race_date=race_date,
                sessions_per_week=sessions_per_week,
                gpx=raw,
                target_time_s=target_time_s,
                notes=notes,
            )
        except ValidationError as e:
            return _invalid(e.errors(), ("body",))
        goal, result = add_goal(repo, garmin, data)
        return _change_dict(result, goal, _prox(repo))

    @api.patch("/goals/{goal_id}")
    def patch_goal(goal_id: int, body: GoalUpdate, repo: RepoDep, garmin: LazyGarminDep):
        goal, result = update_goal(repo, garmin, goal_id, body)
        return _change_dict(result, goal, _prox(repo))

    @api.delete("/goals/{goal_id}")
    def delete_goal(goal_id: int, repo: RepoDep, garmin: LazyGarminDep):
        return _change_dict(remove_goal(repo, garmin, goal_id))

    @api.patch("/cycle")
    def patch_cycle(body: PlanSettingsUpdate, repo: RepoDep, garmin: GarminDep, llm: LLMDep):
        with generation():  # un nombre de séances changé régénère le plan
            cycle, proposal_id = update_plan_settings(repo, garmin, llm, body)
        return {"cycle": _cycle_dict(cycle), "proposal_id": proposal_id, "regenerated": proposal_id is None}

    @api.post("/cycle/next")
    def post_next_cycle(repo: RepoDep, garmin: LazyGarminDep, body: NextCycleInput | None = None):
        return _cycle_dict(prepare_next_cycle(repo, garmin, body))

    @api.post("/cycle/generate")
    def post_generate(repo: RepoDep, garmin: GarminDep, llm: LLMDep):
        with generation():
            plan = generate_plan(repo, garmin, llm)
        return {"summary": plan.summary, "weeks": len(plan.weeks)}

    @api.post("/cycle/accept")
    def post_accept(repo: RepoDep):
        accept_plan(repo)
        return {"status": "ok"}

    @api.get("/goals/{goal_id}/race-plan")
    def get_race_plan(goal_id: int, repo: RepoDep, garmin: LazyGarminDep):
        return race_strategy.get_race_view(repo, garmin, goal_id).model_dump(mode="json")

    @api.put("/goals/{goal_id}/race-plan")
    def put_race_plan(goal_id: int, body: RaceSettings, repo: RepoDep, garmin: LazyGarminDep):
        return race_strategy.save_settings(repo, garmin, goal_id, body).model_dump(mode="json")

    @api.post("/goals/{goal_id}/race-plan/refresh")
    def post_race_plan_refresh(goal_id: int, repo: RepoDep, garmin: GarminDep):
        return race_strategy.refresh_basis(repo, garmin, goal_id).model_dump(mode="json")

    @api.post("/goals/{goal_id}/race-plan/reimport")
    def post_race_plan_reimport(goal_id: int, repo: RepoDep, garmin: LazyGarminDep):
        return race_strategy.reimport_stations(repo, garmin, goal_id).model_dump(mode="json")

    @api.post("/goals/{goal_id}/race-plan/export")
    def post_race_plan_export(goal_id: int, repo: RepoDep, garmin: GarminDep):
        with watch_writes():
            return race_strategy.export_race(repo, garmin, goal_id).model_dump(mode="json")

    @api.post("/goals/{goal_id}/race-plan/advice")
    def post_race_plan_advice(goal_id: int, repo: RepoDep, garmin: GarminDep, llm: LLMDep):
        return ask_race_advice(repo, garmin, llm, goal_id).model_dump(mode="json")

    @api.get("/plan")
    def get_plan(repo: RepoDep):
        (cycles,) = repo.read_batch(active_cycle_stmt())
        if not cycles:
            return {"cycle": None, "goals": [], "horizon": [], "open_injury": None, "weeks": []}
        cycle = cycles[0]
        upcoming, recent, sessions, injuries, syncs = repo.read_batch(
            upcoming_goals_stmt(),
            recent_done_goals_stmt(date.today()),
            sessions_stmt(cycle.id),
            open_injury_stmt(cycle.id),
            state_stmt(SYNC_KEY),
        )
        weeks: dict[int, list[dict]] = {}
        for s in sessions:
            weeks.setdefault(s.week_index, []).append(_session_dict(s))
        injury = injuries[0] if injuries else None
        prox = proximity([*upcoming, *recent])
        return {
            "cycle": _cycle_dict(cycle, _pending([s.id for s in sessions if s.status == "done"], syncs)),
            "goals": [_goal_dict(g, prox) for g in upcoming if cycle.plan_start <= g.race_date <= cycle.end_date],
            "horizon": [_goal_dict(g, prox) for g in upcoming if g.race_date > cycle.end_date],
            "open_injury": _event_dict(injury) if injury else None,
            "weeks": [
                {
                    "week_index": idx,
                    "week_monday": calendar.week_monday(cycle, idx).isoformat(),
                    "sessions": sessions,
                }
                for idx, sessions in sorted(weeks.items())
            ],
        }

    # --- imprévus ---------------------------------------------------------------------------

    def _exists(repo: Repo, model, id: int) -> bool:
        with repo.transaction() as db:
            return db.get(model, id) is not None

    @api.post("/cycle/events")
    def post_event(body: EventInput, repo: RepoDep, garmin: GarminDep, llm: LLMDep) -> EventResult:
        return create_event(repo, garmin, llm, body)

    @api.get("/cycle/events")
    def get_events(repo: RepoDep):
        """Imprévus du cycle actif ; liste vide sans plan en cours."""
        cycle = repo.active_cycle()
        return [_event_dict(e) for e in repo.events(cycle.id)] if cycle else []

    @api.delete("/events/{event_id}")
    def delete_event_route(event_id: int, repo: RepoDep):
        if not _exists(repo, Event, event_id):
            return _error(404, "not_found", "Imprévu introuvable")
        delete_event(repo, event_id)
        return {"status": "ok"}

    @api.post("/events/{event_id}/resume")
    def post_resume(event_id: int, body: DateBody, repo: RepoDep, garmin: GarminDep, llm: LLMDep) -> EventResult:
        if not _exists(repo, Event, event_id):
            return _error(404, "not_found", "Imprévu introuvable")
        return resume_injury(repo, garmin, llm, event_id, body.date)

    @api.post("/cycle/adjust")
    def post_adjust(repo: RepoDep, garmin: GarminDep, llm: LLMDep):
        return {"proposal_id": request_adjustment(repo, garmin, llm)}

    # --- export Garmin ----------------------------------------------------------------------

    @api.get("/sessions/{session_id}/export-check")
    def export_check(session_id: int, date: date, repo: RepoDep):
        return {"warnings": export.check_export(repo, session_id, date)}

    @api.post("/sessions/{session_id}/export")
    def post_export(session_id: int, body: ExportBody, repo: RepoDep, garmin: GarminDep):
        with watch_writes():
            warnings = export.export_session(repo, garmin, session_id, body.date, lap_manual=body.lap_manual)
        return {"warnings": warnings}

    @api.post("/sessions/{session_id}/move")
    def post_move(session_id: int, body: DateBody, repo: RepoDep, garmin: GarminDep):
        with watch_writes():
            return {"warnings": export.move_session(repo, garmin, session_id, body.date)}

    @api.post("/sessions/{session_id}/unschedule")
    def post_unschedule(session_id: int, repo: RepoDep, garmin: GarminDep):
        with watch_writes():
            export.unschedule_session(repo, garmin, session_id)
        return {"status": "ok"}

    @api.post("/sessions/{session_id}/retry")
    def post_retry(session_id: int, repo: RepoDep, garmin: GarminDep):
        with watch_writes():
            export.retry_sync_error(repo, garmin, session_id)
        return {"status": "ok"}

    @api.get("/sessions/{session_id}/comparison")
    def get_comparison(session_id: int, repo: RepoDep):
        """Prévu / réalisé étape par étape, ou la raison pour laquelle la comparaison est impossible."""
        try:
            session = repo.session(session_id)
        except KeyError:
            return _error(404, "not_found", "Séance introuvable")
        result = session_comparison(repo, session, latest_zones(repo))
        if isinstance(result, str):
            return {"available": False, "reason": result}
        return {"available": True, **result.model_dump(exclude={"laps": {"__all__": {"raw"}}})}

    @api.get("/zones")
    def get_zones(repo: RepoDep):
        """Zones d'allure et de FC du dernier instantané, `null` s'il n'y en a pas encore."""
        zones = latest_zones(repo)
        return zones.model_dump() if zones else None

    @api.get("/rest-hr")
    def get_rest_hr(repo: RepoDep):
        """FC repos retenue, saisie manuelle et moyenne automatique des nuits ; sans appel à Garmin."""
        return rest_hr_view(repo, date.today())

    @api.put("/rest-hr")
    def put_rest_hr(body: RestHrBody, repo: RepoDep, garmin: GarminDep):
        """Saisit (ou efface) la FC repos : zones FC recalculées et séances renvoyées à la montre."""
        if not app.state.garmin_work.acquire(blocking=False):
            return _error(409, "sync_running", SYNC_RUNNING_MSG)
        try:
            with garmin_lock(repo, holder, SYNC_TTL), watch_writes():
                return apply_manual(repo, garmin, body.manual)
        finally:
            app.state.garmin_work.release()

    # --- activités, synchro, propositions ---------------------------------------------------

    @api.get("/activities")
    def get_activities(week: int, repo: RepoDep):
        """Activités de la semaine `week` du plan du cycle actif (lundi..dimanche), plus celles
        rattachées à une séance de cette semaine même datées d'une autre semaine."""
        (cycles,) = repo.read_batch(active_cycle_stmt())
        if not cycles:
            return []
        cycle = cycles[0]
        monday = calendar.week_monday(cycle, week)
        in_week, attached = repo.read_batch(
            activities_between_stmt(monday, monday + timedelta(days=6)),
            week_session_activities_stmt(cycle.id, week),
        )
        rows = {a.id: a for a in [*in_week, *attached]}
        return [_activity_row(a) for a in sorted(rows.values(), key=lambda a: (a.date, a.id))]

    @api.get("/activities/trail")
    def get_trail_activities(since: date, repo: RepoDep):
        """Sorties trail depuis `since`, sans leur JSON brut (allure estimée des séances à dénivelé)."""
        (recent,) = repo.read_batch(activities_between_stmt(since, date.today()))
        return [_activity_row(a) for a in recent if sport_family(a.type_key) == "trail"]

    @api.get("/activities/free")
    def get_free_activities(
        days: Annotated[int, Query(ge=1, le=90)], repo: RepoDep, sport: Literal["run", "bike"] = "run"
    ):
        """Activités du `sport` (course par défaut) des `days` derniers jours, rattachées à aucune séance."""
        since = date.today() - timedelta(days=days)
        types = activity_types_for(sport)
        free = [a for a in repo.activities_since(since) if a.session_id is None and a.type_key in types]
        return [_activity_row(a) for a in reversed(free)]

    @api.post("/activities/{activity_id}/match")
    def post_match(activity_id: int, body: MatchBody, request: Request, repo: RepoDep):
        """Correction manuelle du rattachement ; `session_id` nul détache l'activité."""
        with repo.transaction() as db:
            activity = db.get(Activity, activity_id)
            if activity is None:
                return _error(404, "not_found", "Activité introuvable")
            new = None
            if body.session_id is not None:
                new = db.get(Session, body.session_id)
                if new is None:
                    return _error(404, "not_found", "Séance introuvable")
                if activity.type_key not in activity_types_for(new.sport):
                    return _error(422, "sport_mismatch", "Cette activité ne correspond pas au sport de la séance")
                # une séance n'a qu'une activité : on libère l'éventuelle précédente
                others = db.exec(
                    select(Activity).where(Activity.session_id == new.id, Activity.id != activity.id)
                ).all()
                for o in others:
                    o.session_id = None
                    db.add(o)
            old_id = activity.session_id
            activity.session_id = body.session_id
            activity.match_source = "manual"
            db.add(activity)
            db.flush()
            to_analyze = unpend = None
            if new is not None and new.status != "sync_error":
                new.status = "done"
                db.add(new)
                to_analyze = new.id
            if old_id is not None and old_id != body.session_id:
                old = db.get(Session, old_id)
                still = db.exec(select(Activity).where(Activity.session_id == old_id)).first()
                if still is None:
                    unpend = old_id
                if old is not None and old.status == "done" and still is None:
                    old.status = "exported" if old.garmin_schedule_id else "todo"
                    db.add(old)
        # la séance réalisée sera analysée par Claude à la synchro suivante ; détachée, elle ne l'est plus
        if unpend is not None:
            remove_pending_done(repo, unpend)
        if to_analyze is not None:
            add_pending_done(repo, to_analyze)
        if body.session_id is not None and repo.laps(activity_id) is None:
            # lecture des tours hors transaction ; un Garmin déconnecté ou en panne ne doit pas faire échouer
            # le rattachement, déjà enregistré (les tours seront lus à la synchro suivante)
            try:
                garmin = request.app.state.garmin_factory()
            except (GarminAuthRequired, GarminUnavailable, GarminRateLimited):
                pass
            else:
                fetch_laps(repo, garmin, repo.activity(activity_id))
        return {"status": "ok"}

    @api.get("/sync/phase")
    def get_sync_phase():
        """Phase de la synchro en cours sur ce PC, `null` sinon ; ne lit jamais la base."""
        return {"phase": app.state.sync_phase}

    @api.post("/sync")
    def post_sync(repo: RepoDep, garmin: GarminDep, llm: LLMDep):
        def set_phase(phase: str) -> None:
            app.state.sync_phase = phase

        if not app.state.garmin_work.acquire(blocking=False):
            return _error(409, "sync_running", SYNC_RUNNING_MSG)
        try:
            with garmin_lock(repo, holder, SYNC_TTL):
                result = sync(repo, garmin, llm, now=datetime.now(timezone.utc), on_phase=set_phase)
        finally:
            # avant de rendre `garmin_work` : la synchro suivante pose sa propre phase
            app.state.sync_phase = None
            app.state.garmin_work.release()
        if load_state(repo).status == "idle":  # premier lancement : import de l'historique complet
            app.state.history.start()
        return result

    @api.get("/proposals/pending")
    def get_pending(repo: RepoDep):
        p: Proposal | None = repo.pending_proposal()
        if p is None:
            return None
        return {
            "id": p.id,
            "created_at": p.created_at.isoformat(),
            "analysis": p.analysis,
            "changes": json.loads(p.changes_json),
        }

    @api.post("/proposals/{proposal_id}/accept")
    def post_proposal_accept(proposal_id: int, repo: RepoDep, garmin: GarminDep):
        if not app.state.garmin_work.acquire(blocking=False):
            return _error(409, "sync_running", SYNC_RUNNING_MSG)
        try:
            with watch_writes():
                return {"sync_error_ids": export.apply_proposal(repo, garmin, proposal_id)}
        finally:
            app.state.garmin_work.release()

    @api.post("/proposals/{proposal_id}/reject")
    def post_proposal_reject(proposal_id: int, repo: RepoDep):
        export.reject_proposal(repo, proposal_id)
        return {"status": "ok"}

    # --- réglages ---------------------------------------------------------------------------

    def _settings_view(s: Settings) -> dict:
        return {
            "llm_mode": s.llm_mode,
            "anthropic_model": s.anthropic_model,  # null : modèle par défaut
            "default_model": DEFAULT_MODEL,
            "has_api_key": bool(s.anthropic_api_key),
        }

    @api.get("/settings")
    def get_settings():
        return _settings_view(load_settings())

    @api.put("/settings")
    def put_settings(body: SettingsBody):
        s = load_settings()
        s.llm_mode = body.llm_mode
        if body.anthropic_api_key is not None:
            s.anthropic_api_key = body.anthropic_api_key or None
        if body.anthropic_model is not None:
            s.anthropic_model = body.anthropic_model.strip() or None
        save_settings(s)
        return _settings_view(s)

    def _diagnostics_view(request: Request) -> dict:
        s = load_settings()
        return {
            "trace_claude": s.trace_claude,
            "trace_garmin": s.trace_garmin,
            "logs_dir": str(trace.logs_dir()),
            "can_open": desktop is not None and is_loopback(request),
        }

    @api.get("/diagnostics")
    def get_diagnostics(request: Request):
        return _diagnostics_view(request)

    @api.put("/diagnostics")
    def put_diagnostics(body: DiagnosticsBody, request: Request):
        update = body.model_dump(exclude_none=True)
        save_settings(load_settings().model_copy(update=update))
        return _diagnostics_view(request)

    @api.get("/llm-usage")
    def get_llm_usage(repo: RepoDep):
        return usage_summary(repo, datetime.now(timezone.utc))

    # --- statistiques -----------------------------------------------------------------------

    @api.get("/stats/activities")
    def get_stats_activities(repo: RepoDep):
        races = {r.activity_id: r for r in repo.races()}
        rows = [stat_row(a, races.get(a.id)) for a in repo.all_activities()]
        rows.sort(key=lambda r: (r["date"], r["id"]))
        return {"activities": rows}

    @api.get("/stats/records")
    def get_stats_records(repo: RepoDep):
        return {
            "records": [
                {
                    "kind": r.kind,
                    "value": r.value,
                    "garmin_activity_id": r.garmin_activity_id,
                    "date": r.date.isoformat() if r.date else None,
                }
                for r in repo.records()
            ]
        }

    @api.get("/stats/shoes")
    def get_stats_shoes(repo: RepoDep):
        return shoes_view(repo)

    @api.post("/shoes/{uuid}/hide")
    def post_hide_shoe(uuid: str, body: HideShoeBody, repo: RepoDep):
        view = hide_alert(repo, uuid, body.level)
        if view is None:
            return _error(404, "not_found", "Paire introuvable")
        return view

    def _race_row(repo: Repo, activity_id: int) -> dict:
        race = next((r for r in repo.races() if r.activity_id == activity_id), None)
        return stat_row(repo.activity(activity_id), race)

    @api.put("/races/{activity_id}")
    def put_race(activity_id: int, body: RaceBody, repo: RepoDep):
        try:
            repo.activity(activity_id)
        except KeyError:
            return _error(404, "not_found", "Activité introuvable")
        repo.upsert_race(activity_id, body.model_dump())
        return _race_row(repo, activity_id)

    @api.delete("/races/{activity_id}")
    def delete_race(activity_id: int, repo: RepoDep):
        try:
            repo.activity(activity_id)
        except KeyError:
            return _error(404, "not_found", "Activité introuvable")
        repo.exclude_race(activity_id)
        return {"status": "ok"}

    @api.post("/history/import")
    def post_history_import(repo: RepoDep):
        if held_elsewhere(repo, holder, datetime.now(timezone.utc)):
            raise GarminLocked()
        if not app.state.history.start():
            return _error(409, "history_running", "Un import est déjà en cours")
        return {"status": "started"}

    # --- stockage des données (réservé à ce PC : filtré par `storage_guard`) ----------------

    def storage_view() -> CloudStatus:
        s = load_settings()  # le jeton n'est jamais renvoyé
        return CloudStatus(mode=s.storage_mode, turso_url=s.turso_url, has_turso_token=bool(s.turso_token))

    def switch_refused() -> JSONResponse | None:
        """Refus de bascule : la base changerait sous un import d'historique en cours."""
        if app.state.history is not None and app.state.history.running:
            return _error(409, "history_running", "Import de l'historique en cours : réessaie quand il sera terminé")
        return None

    def exclusive(route: Callable[..., object]) -> Callable[..., object]:
        """Une seule bascule de stockage à la fois, base au repos (aucune requête ni import en cours)."""

        @functools.wraps(route)
        def wrapped(*args, **kwargs):
            if not storage_lock.acquire(blocking=False):
                return _error(409, "storage_busy", "Changement de stockage déjà en cours")
            try:
                with activity_lock:
                    if activity["in_flight"] > 0:
                        return _error(409, "storage_busy", STORAGE_BUSY_MSG)
                    refused = switch_refused()
                    if refused is not None:
                        return refused
                    activity["switching"] = True
                try:
                    return route(*args, **kwargs)
                finally:
                    with activity_lock:
                        activity["switching"] = False
            finally:
                storage_lock.release()

        return wrapped

    def save_storage_settings(update: dict) -> None:
        """Réglages relus juste avant l'écriture : seuls les champs du stockage changent."""
        save_settings(load_settings().model_copy(update=update))

    def adoption_warning(current: Repo) -> str:
        detail = "Les données de ce PC seront remplacées par celles du cloud"
        on_watch = sessions_on_watch(current.engine)
        if on_watch:
            detail += (
                f". Attention : {on_watch} séance(s) de ce PC sont sur ta montre ; elles n'y seront pas retirées."
                " Retire d'abord ce plan de la montre si besoin."
            )
        return detail

    def enable(body: CloudBody):
        settings = load_settings()
        was_local = settings.storage_mode == "local"
        if not was_local and not same_turso_url(settings.turso_url, body.url):
            # une autre base adoptée sans copie ni marqueur pourrait être écrasée plus tard par un autre PC
            return _error(409, "cloud_url_change", "Reviens d'abord au stockage local pour changer de base cloud.")
        storage = {"storage_mode": "turso", "turso_url": body.url, "turso_token": body.token}
        target = settings.model_copy(update=storage)
        source = source_for(target)
        try:
            engine = probe(source)  # 1. SchemaTooNew -> 409 (gestionnaire global)
        except CloudUnreachable as exc:
            return _error(422, "cloud_unreachable", str(exc))
        current: Repo | None = app.state.repo
        adopted = False
        if was_local and current is not None:
            try:
                result = enable_cloud(current.engine, OpenedSource(source.kind, engine), replace_local=body.replace_local)
            except Exception:  # réseau, copie incomplète... : rien n'a changé de ce côté
                log.exception("Transfert vers le cloud échoué")
                engine.dispose()
                return _error(422, "cloud_copy_failed", "Le transfert vers le cloud a échoué : tes données locales sont intactes.")
            if isinstance(result, NeedsConfirmation):
                engine.dispose()
                return _error(409, "needs_confirmation", adoption_warning(current))
            if isinstance(result, Adopted):
                adopted, result = True, result.engine
        else:
            # déjà en mode cloud, même base (nouveau jeton, base indisponible) : jamais de copie
            result = engine
        save_storage_settings(storage)  # 3.
        install_repo(Repo(result), cloud=True)  # 4.
        if current is not None:
            current.engine.dispose()  # libère coach.db avant sa suppression (Windows)
        if was_local:
            try:
                # adoption : les données de ce PC ne sont pas dans le cloud, coach.db est gardé en coach.db.bak
                delete_local_files(data_dir(), keep_backup=adopted)  # 5.
            except OSError:
                log.warning("Fichiers locaux non supprimés (encore ouverts ?)", exc_info=True)
        return storage_view()

    def back_to_local() -> Engine | JSONResponse:
        """Recopie le cloud en local, puis bascule l'app ; renvoie le moteur cloud quitté."""
        current: Repo | None = app.state.repo
        if current is None:
            return _error(503, "cloud_unreachable", UNREACHABLE_MSG)
        storage = {"storage_mode": "local", "turso_url": None, "turso_token": None}
        local = source_for(load_settings().model_copy(update=storage))
        if not isinstance(local, LocalSource):
            raise TypeError("source locale attendue")
        try:
            engine = disable_cloud(current.engine, local)  # 1.
        except Exception as exc:
            if is_cloud_failure(exc):
                raise
            log.exception("Retour en local échoué")
            return _error(422, "local_copy_failed", "Le retour en local a échoué : tes données restent dans le cloud.")
        save_storage_settings(storage)  # 2.
        install_repo(Repo(engine), cloud=False)  # 3.
        return current.engine

    @api.get("/storage")
    def get_storage() -> CloudStatus:
        return storage_view()

    @api.post("/storage/cloud")
    @exclusive
    def post_storage_cloud(body: CloudBody):
        return enable(body)

    @api.delete("/storage/cloud")
    @exclusive
    def delete_storage_cloud():
        if load_settings().storage_mode == "local":
            return storage_view()
        left = back_to_local()
        if isinstance(left, JSONResponse):
            return left
        left.dispose()
        return storage_view()

    @api.post("/storage/cloud/wipe")
    @exclusive
    def post_storage_wipe():
        """Ce PC repasse en local (avec ses données), puis la base cloud est vidée pour tous les PC."""
        if load_settings().storage_mode != "turso":
            return _error(409, "not_cloud", "Le stockage dans le cloud n'est pas activé")
        left = back_to_local()
        if isinstance(left, JSONResponse):
            return left
        try:
            wipe_cloud(left)
        except Exception as exc:
            if not is_cloud_failure(exc):
                raise
            return _error(503, "cloud_unreachable", "Ce PC est revenu en local, mais la base cloud n'a pas pu être vidée")
        finally:
            left.dispose()
        return storage_view()

    # --- générateur de parcours ------------------------------------------------------------

    parcours_lock = threading.Lock()

    def parcours() -> "ParcoursRunner":
        with parcours_lock:
            if app.state.parcours is None:
                from coach.services.parcours import ParcoursRunner

                app.state.parcours = ParcoursRunner()
            return app.state.parcours

    @api.post("/parcours/jobs", status_code=202)
    def parcours_start(body: RouteRequest):
        return {"id": parcours().start(body)}

    @api.post("/parcours/climbs", status_code=202)
    def parcours_climbs(body: ClimbsRequest):
        return {"id": parcours().start_climbs(body)}

    @api.get("/parcours/jobs/{job_id}")
    def parcours_state(job_id: str):
        job = parcours().state(job_id)
        if job is None:
            return _error(404, "not_found", "Génération introuvable")
        return {
            "id": job.id,
            "kind": job.kind,
            "status": job.status,
            "stage": job.stage,
            "detail": job.detail,
            "error": job.error,
            "result": job.result.model_dump(mode="json") if job.result else None,
            "ways": job.ways,
        }

    @api.get("/parcours/jobs/{job_id}/ways")
    def parcours_ways(job_id: str):
        compact = parcours().ways_compact(job_id)
        if compact is None:
            return _error(404, "not_found", "Chemins introuvables")
        return JSONResponse(compact)  # déjà sérialisable : pas de jsonable_encoder (coûteux ici)

    @api.get("/parcours/jobs/{job_id}/proposals/{proposal_id}.gpx")
    def parcours_gpx(job_id: str, proposal_id: str):
        found = parcours().gpx_file(job_id, proposal_id)
        if found is None:
            return _error(404, "not_found", "Parcours introuvable")
        filename, gpx = found
        return Response(
            gpx,
            media_type="application/gpx+xml",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @api.post("/parcours/jobs/{job_id}/proposals/{proposal_id}/garmin")
    def parcours_to_garmin(job_id: str, proposal_id: str, body: CourseBody, garmin: GarminDep):
        from coach.services.parcours import send_course

        sent = send_course(parcours(), garmin, job_id, proposal_id, body.name)
        if sent is None:
            return _error(404, "not_found", "Parcours introuvable")
        return {"course_id": sent[0], "points_sent": sent[1]}

    @api.delete("/parcours/cache")
    def parcours_clear_cache():
        parcours().clear_cache()
        return {"status": "cleared"}

    def packs_service_() -> "PacksService":
        runner = parcours()
        with parcours_lock:
            if app.state.packs is None:
                from coach.services.packs import PacksService

                app.state.packs = PacksService(runner)
            return app.state.packs

    def pack_job_json(job) -> dict | None:
        return None if job is None else dataclasses.asdict(job)

    @api.get("/parcours/packs")
    def packs_view(refresh: bool = False):
        view = packs_service_().view(refresh=refresh)
        return {**view, "job": pack_job_json(view["job"])}

    @api.post("/parcours/packs/build", status_code=202)
    def packs_build(body: BuildRequest):
        return {"id": packs_service_().start_build(body)}

    # Avant `/parcours/packs/{pack_id}` : « job » n'est pas un id de pack.
    @api.get("/parcours/packs/job")
    def packs_job():
        job = packs_service_().job()
        if job is None:
            return _error(404, "not_found", "Aucune opération sur les packs")
        return pack_job_json(job)

    @api.delete("/parcours/packs/job")
    def packs_cancel():
        packs_service_().cancel()
        return {"status": "cancelling"}

    @api.post("/parcours/packs/{pack_id}/install", status_code=202)
    def packs_install(pack_id: str):
        return {"id": packs_service_().start_install(pack_id)}

    @api.delete("/parcours/packs/{pack_id}")
    def packs_remove(pack_id: str, refuser: bool = False):
        packs_service_().remove(pack_id, refuser)
        return {"status": "removed"}

    @api.get("/parcours/packs/{pack_id}/proposal")
    def packs_proposal(pack_id: str):
        return packs_service_().proposal(pack_id)

    @api.get("/parcours/geocode")
    def parcours_geocode(q: Annotated[str, Query(min_length=2, max_length=200)]):
        from coach.parcours import geocode

        return geocode.search_places(q)  # route synchrone : exécutée hors de la boucle d'événements

    app.include_router(api)
    if desktop is not None:
        app.state.garmin_state = lambda: garmin_state(app.state.garmin_factory)
        app.include_router(desktop_router(desktop))
    if WEB_DIST.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
    return app
