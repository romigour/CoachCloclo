"""Synchro Garmin : import des activités, séances manquées, proposition (rattachement manuel uniquement)."""

import logging
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta

from pydantic import BaseModel
from sqlmodel import select

from coach.analysis.compliance import mark_missed
from coach.analysis.zones import Zones
from coach.garmin.port import GarminAuthRequired, GarminPort, GarminRateLimited, GarminUnavailable
from coach.llm.provider import LLMProvider
from coach.plan.models import Activity, Cycle, Session
from coach.plan.repo import Repo
from coach.services.activities import store_summaries
from coach.services.adjust import ask_adjustment, save_proposal
from coach.services.context import update_snapshot
from coach.services.cycles import close_passed
from coach.services.garmin_export import retry_pending_cleanup
from coach.services.history import refresh_records
from coach.services.shoes import refresh_shoes
from coach.services.laps import fetch_missing_laps
from coach.services.rezone import resend_for_zones

_log = logging.getLogger(__name__)

FIRST_SYNC_DAYS = 56
OVERLAP_DAYS = 2


SYNC_KEY = "sync"


class SyncState(BaseModel):
    last_sync_at: datetime | None = None
    proposal_due: bool = False
    # séances rattachées à la main depuis la dernière proposition : transmises à Claude à la synchro suivante
    pending_done: list[int] = []


def parse_sync_state(raw: dict | None) -> SyncState:
    """État de synchro lu tel quel ; absent ou invalide → valeurs par défaut."""
    if raw is None:
        return SyncState()
    try:
        return SyncState.model_validate(raw)
    except ValueError:
        return SyncState()


def load_sync_state(repo: Repo) -> SyncState:
    return parse_sync_state(repo.get_state(SYNC_KEY))


def pending_done_count(done_ids: Iterable[int], raw: dict | None) -> int:
    """Séances en attente d'analyse parmi `done_ids` (séances réalisées du cycle actif)."""
    done = set(done_ids)
    return sum(1 for i in parse_sync_state(raw).pending_done if i in done)


def save_sync_state(repo: Repo, s: SyncState) -> None:
    repo.set_state(SYNC_KEY, s.model_dump(mode="json"))


def add_pending_done(repo: Repo, session_id: int) -> None:
    """Met une séance rattachée à la main en attente d'analyse par Claude (sans doublon)."""
    s = load_sync_state(repo)
    if session_id not in s.pending_done:
        s.pending_done.append(session_id)
        save_sync_state(repo, s)


def remove_pending_done(repo: Repo, session_id: int) -> None:
    """Retire une séance de l'attente d'analyse (détachée avant la synchro)."""
    s = load_sync_state(repo)
    if session_id in s.pending_done:
        s.pending_done.remove(session_id)
        save_sync_state(repo, s)


class SyncResult(BaseModel):
    new_activities: int
    missed: int
    proposal_id: int | None
    resent: int = 0  # séances renvoyées à la montre avec les nouvelles zones FC
    hr_rest: int | None = None  # FC repos retenue pour l'instantané de cette synchro
    changed: bool  # au moins une donnée visible a changé : l'affichage est à recharger


def done_pairs(repo: Repo, sessions: list[Session], ids: list[int]) -> list[tuple[Session, Activity]]:
    """(séance, activité) pour les ids de `ids` encore réalisés dans `sessions` avec une activité
    rattachée, dans l'ordre d'origine ; les autres sont ignorés."""
    by_id = {s.id: s for s in sessions}
    with repo.transaction() as db:
        acts = {
            a.session_id: a
            for a in db.exec(select(Activity).where(Activity.session_id.in_(ids))).all()  # type: ignore[union-attr]
        } if ids else {}
    return [(by_id[i], acts[i]) for i in ids if i in by_id and by_id[i].status == "done" and i in acts]


def _attached_done(repo: Repo, sessions: list[Session], ids: list[int]) -> list[int]:
    return [s.id for s, _ in done_pairs(repo, sessions, ids)]


def mark_proposed(repo: Repo, done_ids: list[int]) -> None:
    """Après une proposition enregistrée : plus de proposition due, séances transmises retirées de
    l'attente (relue, pour garder un rattachement fait pendant l'appel à Claude)."""
    s = load_sync_state(repo)
    s.proposal_due = False
    s.pending_done = [i for i in s.pending_done if i not in done_ids]
    save_sync_state(repo, s)


def sync(
    repo: Repo,
    garmin: GarminPort,
    llm: LLMProvider,
    *,
    now: datetime,
    on_phase: Callable[[str], None] = lambda _: None,
) -> SyncResult:
    """Importe, marque les séances manquées, clôt objectifs et cycle passés, puis propose un ajustement.

    La synchro ne rattache jamais d'activité : les séances rattachées à la main depuis la dernière
    proposition (`pending_done`) sont transmises à Claude comme réalisées.
    `on_phase` reçoit « garmin » au départ, puis « claude » juste avant la proposition s'il y en a une."""
    on_phase("garmin")
    snapshot, zones, changed = update_snapshot(repo, garmin)
    today = garmin.today()
    settings = load_sync_state(repo)
    if settings.last_sync_at is not None:
        since = settings.last_sync_at.date() - timedelta(days=OVERLAP_DAYS)
    else:
        since = today - timedelta(days=FIRST_SYNC_DAYS)

    new_activities, corrected = store_summaries(repo, garmin.activities(since, today))
    changed |= new_activities > 0 or corrected > 0
    changed |= refresh_records(repo, garmin) == "replaced"
    changed |= refresh_shoes(repo, garmin) == "changed"

    cycle = repo.active_cycle()
    done_ids: list[int] = []
    missed_ids: list[int] = []
    if cycle is not None:
        sessions = repo.sessions(cycle.id)
        done_ids = _attached_done(repo, sessions, settings.pending_done)
        missed_ids = mark_missed(sessions, cycle, today)
        with repo.transaction() as db:
            for sid in missed_ids:
                s = db.get(Session, sid)
                s.status = "missed"
                db.add(s)
        changed |= bool(missed_ids)
        changed |= fetch_missing_laps(repo, garmin) > 0

    # après le rattachement (la séance du jour de course reste rattachable) et avant la proposition
    closed = close_passed(repo, today)
    changed |= closed != "nothing"
    if closed == "cycle":
        cycle = None  # cycle clos : plus de proposition jusqu'au cycle suivant
    # retraits Garmin restés en échec, y compris ceux d'un cycle terminé (plus affiché)
    changed |= retry_pending_cleanup(repo, garmin, today)
    # zones FC changées : les séances à venir déjà sur la montre sont remplacées (activité du jour connue)
    resent = 0
    if cycle is not None:
        try:
            rezone = resend_for_zones(repo, garmin, zones, today)
            resent = rezone.resent
            changed |= resent > 0 or bool(rezone.failed)  # un échec passe la séance en erreur
        except (GarminUnavailable, GarminAuthRequired, GarminRateLimited):
            _log.exception("Renvoi des séances après changement de zones FC échoué")
            changed = True  # des séances ont pu être marquées avant l'échec

    # état relu : un rattachement manuel fait pendant la synchro (autre requête) ne doit pas être perdu
    abandoned = set(settings.pending_done) - set(done_ids)
    settings = load_sync_state(repo)
    settings.last_sync_at = now
    settings.proposal_due = cycle is not None and (settings.proposal_due or bool(done_ids or missed_ids))
    # séances disparues ou plus réalisées abandonnées ; cycle clos : plus rien à analyser
    settings.pending_done = [i for i in settings.pending_done if i not in abandoned] if cycle is not None else []
    save_sync_state(repo, settings)

    proposal_id = None
    # arrêt en cours : pas de proposition ; `proposal_due` reste vrai jusqu'à la reprise ou la suppression
    if (
        cycle is not None
        and cycle.plan_accepted
        and settings.proposal_due
        and repo.open_injury(cycle.id) is None
    ):
        on_phase("claude")
        proposal_id = _propose(repo, garmin, llm, cycle, zones, done_ids, missed_ids, today)
        mark_proposed(repo, done_ids)
        changed = True
    return SyncResult(
        new_activities=new_activities,
        missed=len(missed_ids),
        proposal_id=proposal_id,
        resent=resent,
        hr_rest=snapshot.hr_rest,
        changed=changed,
    )


def _propose(
    repo: Repo,
    garmin: GarminPort,
    llm: LLMProvider,
    cycle: Cycle,
    zones: Zones,
    done_ids: list[int],
    missed_ids: list[int],
    today: date,
) -> int:
    """Demande l'ajustement à Claude et enregistre la Proposal (l'ancienne passe `stale`)."""
    sessions = repo.sessions(cycle.id)
    by_id = {s.id: s for s in sessions}
    done = done_pairs(repo, sessions, done_ids)
    missed = [by_id[sid] for sid in missed_ids]
    adj = ask_adjustment(
        repo, garmin, llm, cycle, zones, sessions, today, done=done, missed=missed
    )
    with repo.transaction() as db:
        return save_proposal(db, adj, cycle.adjust_notes())
