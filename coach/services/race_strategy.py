"""Stratégie du jour J : création, réglages et lecture du plan de course."""

import hashlib
import logging
from datetime import date, datetime, timezone
from typing import Literal

from pydantic import BaseModel

from coach.analysis.gpx import _NO_ELE, ProfilePoint, profile, waypoints
from coach.analysis.race_guide import RaceGuide, build_race_guide
from coach.analysis.race_plan import AidStation, RaceBasis, RacePlan, RaceSettings, build_race_plan
from coach.analysis.zones import HrZoneName, Zones
from coach.export.garmin_workout import race_phases_to_workout_json, race_to_workout_json
from coach.garmin.port import GarminAuthRequired, GarminPort, GarminRateLimited, GarminUnavailable
from coach.llm.prompts import race_text
from coach.llm.schemas import CoachAdvice
from coach.plan.models import Goal, RaceStrategy
from coach.plan.repo import Repo
from coach.services import CoachError
from coach.services.context import zones_from_metrics
from coach.services.goals import _get_goal

MAX_PROFILE_POINTS = 500
_GARMIN_ERRORS = (GarminUnavailable, GarminAuthRequired, GarminRateLimited)
_NO_FILE = "Fichier GPX introuvable : découpage sans profil"
_IGNORED = "Ravito « {} » au-delà de la distance : ignoré"
_NAME_MAX = 60
log = logging.getLogger(__name__)


class RaceView(BaseModel):
    """Réglages et plan calculé d'un objectif, tels que l'API les renvoie."""

    goal_id: int
    goal_type: Literal["route", "trail"]
    race_date: date
    settings: RaceSettings
    target_time_s: int | None
    target_source: str | None
    basis_date: date
    profile: list[tuple[float, float]] | None
    plan: RacePlan
    workout_id: int | None
    export_error: str | None
    export_stale: bool  # plan modifié (réglages ou base) depuis le dernier envoi à la montre
    guide: RaceGuide
    advice: CoachAdvice | None = None  # conseils du coach (Claude), à la demande
    advice_at: datetime | None = None
    advice_stale: bool = False  # course modifiée depuis les conseils : à redemander
    updated_at: datetime | None = None  # date de la copie stockée pour le mobile


def _snapshot_hr(repo: Repo) -> dict[HrZoneName, tuple[int, int]] | None:
    """Zones FC du dernier instantané, ou None s'il n'y en a pas ou si ses zones sont illisibles."""
    last = repo.latest_snapshot()
    if last is None:
        return None
    try:
        return Zones.model_validate_json(last.zones_json).hr
    except ValueError:
        return None


def _capture_basis(repo: Repo, garmin: GarminPort) -> RaceBasis:
    """Base de calcul : prédictions et allure seuil lues sur Garmin, zones FC du dernier instantané.

    Ce sont les zones des séances, avec la FC repos retenue (saisie, nuits portées…) : la FC repos brute
    de Garmin, souvent vide, ne sert qu'en l'absence d'instantané.
    """
    m = garmin.metrics()
    hr = _snapshot_hr(repo)
    return RaceBasis(
        captured_on=garmin.today(),
        pred_5k_s=m.pred_5k_s,
        pred_10k_s=m.pred_10k_s,
        pred_half_s=m.pred_half_s,
        pred_marathon_s=m.pred_marathon_s,
        threshold_pace_s_km=m.threshold_pace_s_km,
        hr=hr if hr is not None else zones_from_metrics(m).hr,
    )


def _first_basis(repo: Repo, garmin: GarminPort) -> RaceBasis:
    """Base d'une stratégie créée à l'instant ; Garmin en panne : dernier instantané connu, sans prédictions.

    La date de l'instantané est gardée : la page l'affiche, et « Actualiser » relit Garmin.
    """
    try:
        return _capture_basis(repo, garmin)
    except _GARMIN_ERRORS:
        last, hr = repo.latest_snapshot(), _snapshot_hr(repo)
        if last is None or hr is None:
            raise
        return RaceBasis(
            captured_on=last.date,
            pred_5k_s=None,
            pred_10k_s=None,
            pred_half_s=None,
            pred_marathon_s=None,
            threshold_pace_s_km=round(last.threshold_pace_s_km) if last.threshold_pace_s_km else None,
            hr=hr,
        )


def _stations_from_gpx(repo: Repo, goal: Goal) -> list[AidStation]:
    """Ravitos pré-remplis depuis les waypoints du GPX (trail uniquement)."""
    data = repo.gpx(goal.id)
    if goal.type != "trail" or data is None:
        return []
    return [
        AidStation(km=w.km, name=(w.name or "").strip()[:_NAME_MAX] or "Ravito", kind="complet", stop_min=3)
        for w in waypoints(data)
    ]


def _fmt_km(km: float) -> str:
    """Kilométrage à la française, deux décimales au plus : 10.0872 → « 10,09 »."""
    return f"{round(km, 2):g}".replace(".", ",")


def _fingerprint(strategy: RaceStrategy, goal: Goal) -> str:
    """Empreinte des réglages, de la base, de la date et du temps visé : change dès que le plan envoyé est périmé."""
    raw = f"{strategy.settings_json}|{strategy.basis_json}|{goal.race_date}|{goal.target_time_s}"
    return hashlib.sha256(raw.encode()).hexdigest()


def advice_fingerprint(goal: Goal, plan: RacePlan) -> str:
    """Empreinte de ce qui change la course pour les conseils : temps de référence, date, distance, GPX, précisions.

    L'heure de départ et la nutrition n'y entrent pas : un détail ne rend pas les conseils périmés.
    """
    raw = f"{plan.reference_time_s}|{goal.race_date}|{goal.distance_km}|{goal.gpx_summary_json}|{goal.notes}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _downsample(points: list[ProfilePoint]) -> list[tuple[float, float]]:
    """Au plus MAX_PROFILE_POINTS points, régulièrement espacés, premier et dernier compris."""
    n = len(points)
    if n <= MAX_PROFILE_POINTS:
        idx = range(n)
    else:
        idx = [round(i * (n - 1) / (MAX_PROFILE_POINTS - 1)) for i in range(MAX_PROFILE_POINTS)]
    return [(points[i].km, points[i].ele_m) for i in idx]


def _compute(
    repo: Repo, strategy: RaceStrategy, goal: Goal, today: date, *, strict: bool = False
) -> tuple[RacePlan, list[ProfilePoint] | None]:
    """Plan de course ; un ravito au-delà de la distance est refusé (`strict`) ou ignoré avec un avertissement."""
    settings = RaceSettings.model_validate_json(strategy.settings_json)
    basis = RaceBasis.model_validate_json(strategy.basis_json)
    data = repo.gpx(goal.id)
    prof = profile(data) if data is not None else None
    distance = prof[-1].km if prof else goal.distance_km
    beyond = [st for st in settings.aid_stations if st.km >= distance]
    if strict and beyond:
        st = beyond[0]
        raise CoachError(
            f"Le ravito « {st.name} » (km {_fmt_km(st.km)}) dépasse la distance du parcours ({_fmt_km(distance)} km)"
        )
    if beyond:
        kept = [st for st in settings.aid_stations if st.km < distance]
        settings = settings.model_copy(update={"aid_stations": kept})
    try:
        plan = build_race_plan(
            distance_km=distance,
            trail=goal.type == "trail",
            profile=prof,
            basis=basis,
            settings=settings,
            today=today,
            target_time_s=goal.target_time_s,
        )
    except ValueError as exc:
        raise CoachError(str(exc)) from exc
    plan.warnings.extend(_IGNORED.format(st.name) for st in beyond)
    if goal.gpx_summary_json and data is None:  # le GPX a existé, la base ne l'a plus
        plan.warnings.append(_NO_FILE)
    elif data is not None and prof is None:
        plan.warnings.append(_NO_ELE)
    return plan, prof


def _store_snapshot(repo: Repo, strategy: RaceStrategy, view: RaceView) -> RaceView:
    """Écrit la copie JSON de la vue si elle a changé ; un échec d'écriture est journalisé, la vue reste servie."""
    raw = view.model_dump_json(exclude={"updated_at"})
    if strategy.view_json == raw:
        return view.model_copy(update={"updated_at": strategy.view_updated_at})
    strategy.view_json = raw
    strategy.view_updated_at = datetime.now(timezone.utc).replace(microsecond=0)
    try:
        strategy = repo.update(strategy)
    except Exception:
        log.exception("copie de la vue Jour J non enregistrée (objectif %s)", view.goal_id)
        return view
    return view.model_copy(update={"updated_at": strategy.view_updated_at})


def _view(repo: Repo, strategy: RaceStrategy, goal: Goal, today: date) -> RaceView:
    plan, prof = _compute(repo, strategy, goal, today)
    settings = RaceSettings.model_validate_json(strategy.settings_json)
    basis = RaceBasis.model_validate_json(strategy.basis_json)
    advice = CoachAdvice.model_validate_json(strategy.advice_json) if strategy.advice_json else None
    view = RaceView(
        goal_id=goal.id,
        goal_type=goal.type,
        race_date=goal.race_date,
        settings=settings,
        target_time_s=goal.target_time_s,
        target_source=goal.target_source,
        basis_date=basis.captured_on,
        profile=_downsample(prof) if prof else None,
        plan=plan,
        workout_id=strategy.garmin_workout_id,
        export_error=strategy.export_error,
        export_stale=strategy.garmin_workout_id is not None and strategy.exported_hash != _fingerprint(strategy, goal),
        guide=build_race_guide(plan=plan, trail=goal.type == "trail", settings=settings, basis=basis),
        advice=advice,
        advice_at=strategy.advice_at if advice is not None else None,
        advice_stale=advice is not None and strategy.advice_hash != advice_fingerprint(goal, plan),
    )
    return _store_snapshot(repo, strategy, view)


def _get_or_create(repo: Repo, garmin: GarminPort, goal: Goal) -> RaceStrategy:
    strategy = repo.race_strategy(goal.id)
    if strategy is not None:
        return strategy
    settings = RaceSettings(aid_stations=_stations_from_gpx(repo, goal), carbs_g_h=None, water_ml_h=None)
    return repo.add(
        RaceStrategy(
            goal_id=goal.id,
            settings_json=settings.model_dump_json(),
            basis_json=_first_basis(repo, garmin).model_dump_json(),
        )
    )


def get_race_view(repo: Repo, garmin: GarminPort, goal_id: int) -> RaceView:
    """Stratégie de l'objectif actif, créée à la première lecture."""
    goal = _get_goal(repo, goal_id)
    return _view(repo, _get_or_create(repo, garmin, goal), goal, garmin.today())


def save_settings(repo: Repo, garmin: GarminPort, goal_id: int, settings: RaceSettings) -> RaceView:
    """Enregistre les réglages (ravitos triés par km) après vérification contre le plan."""
    goal = _get_goal(repo, goal_id)
    strategy = _get_or_create(repo, garmin, goal)
    settings = settings.model_copy(update={"aid_stations": sorted(settings.aid_stations, key=lambda s: s.km)})
    strategy.settings_json = settings.model_dump_json()
    _compute(repo, strategy, goal, garmin.today(), strict=True)  # refuse les réglages incohérents avant d'enregistrer
    strategy = repo.update(strategy)
    return _view(repo, strategy, goal, garmin.today())


def refresh_basis(repo: Repo, garmin: GarminPort, goal_id: int) -> RaceView:
    """Recapture la base de calcul depuis Garmin."""
    goal = _get_goal(repo, goal_id)
    strategy = _get_or_create(repo, garmin, goal)
    strategy.basis_json = _capture_basis(repo, garmin).model_dump_json()
    return _view(repo, repo.update(strategy), goal, garmin.today())


def reimport_stations(repo: Repo, garmin: GarminPort, goal_id: int) -> RaceView:
    """Remplace les ravitos par les waypoints du GPX."""
    goal = _get_goal(repo, goal_id)
    strategy = _get_or_create(repo, garmin, goal)
    settings = RaceSettings.model_validate_json(strategy.settings_json)
    settings.aid_stations = _stations_from_gpx(repo, goal)
    strategy.settings_json = settings.model_dump_json()
    return _view(repo, repo.update(strategy), goal, garmin.today())


def refresh_snapshot(repo: Repo, goal: Goal, today: date) -> None:
    """Remet à jour la copie de la vue d'un objectif ; sans stratégie (jamais créée ici), ne fait rien."""
    strategy = repo.race_strategy(goal.id)
    if strategy is not None:
        _view(repo, strategy, goal, today)


def refresh_snapshots(repo: Repo, goals: list[Goal], today: date) -> None:
    """Rafraîchit la copie de chaque objectif, hors transaction ; une erreur est journalisée, jamais remontée."""
    for goal in goals:
        try:
            refresh_snapshot(repo, goal, today)
        except Exception:
            log.exception("copie de la vue Jour J non rafraîchie (objectif %s)", goal.id)


def race_plan_for(repo: Repo, goal: Goal, today: date) -> RacePlan | None:
    """Plan de course de l'objectif, ou None s'il n'a pas de stratégie."""
    strategy = repo.race_strategy(goal.id)
    return None if strategy is None else _compute(repo, strategy, goal, today)[0]


def race_line_for_prompt(repo: Repo, goal: Goal, today: date) -> str | None:
    """Ligne « Stratégie jour J » pour Claude ; None sans stratégie ni si elle est devenue incohérente."""
    try:
        plan = race_plan_for(repo, goal, today)
    except CoachError:
        return None  # une stratégie cassée ne doit jamais empêcher la génération ni la synchro
    return None if plan is None else race_text(plan)


# --- export vers la montre -------------------------------------------------------------------

_NO_REFERENCE = "Pas de temps de référence : fixe un temps visé sur l'objectif"


def _cleanup_old(repo: Repo, garmin: GarminPort, strategy: RaceStrategy) -> RaceStrategy:
    """Supprime les anciens ids Garmin en attente ; chaque id est effacé dès qu'il est traité."""
    if strategy.pending_old_schedule_id is not None:
        garmin.unschedule(strategy.pending_old_schedule_id)
        strategy.pending_old_schedule_id = None
        strategy = repo.update(strategy)
    if strategy.pending_old_workout_id is not None:
        garmin.delete_workout(strategy.pending_old_workout_id)
        strategy.pending_old_workout_id = None
        strategy = repo.update(strategy)
    return strategy


def _upload_and_schedule(garmin: GarminPort, workout: dict, d: date) -> tuple[int, int]:
    """Upload puis planifie ; si la planification échoue, supprime le workout téléversé."""
    workout_id = garmin.upload_workout(workout)
    try:
        return workout_id, garmin.schedule(workout_id, d)
    except Exception:
        try:
            garmin.delete_workout(workout_id)
        except _GARMIN_ERRORS:
            pass  # meilleur effort : on remonte l'erreur d'origine
        raise


def export_race(repo: Repo, garmin: GarminPort, goal_id: int) -> RaceView:
    """Envoie le plan sur la montre, programmé le jour de la course ; remplace l'export précédent.

    Le nouveau workout est envoyé et programmé avant de retirer l'ancien ; si ce retrait échoue,
    ses ids sont gardés dans `pending_old_*` et retentés au prochain export.
    """
    goal = _get_goal(repo, goal_id)
    strategy = _get_or_create(repo, garmin, goal)
    plan, prof = _compute(repo, strategy, goal, garmin.today())
    if plan.reference_time_s is None:
        raise CoachError(_NO_REFERENCE)
    name = f"Jour J – {goal.distance_km:g} km"
    if goal.type == "route" and prof is None:  # sans profil : une étape par phase du guide
        guide = build_race_guide(
            plan=plan, trail=False,
            settings=RaceSettings.model_validate_json(strategy.settings_json),
            basis=RaceBasis.model_validate_json(strategy.basis_json),
        )
        try:
            workout = race_phases_to_workout_json(guide, name=name)
        except ValueError as exc:  # phase sans allure : rien d'exploitable à envoyer
            raise CoachError("Impossible de préparer le Jour J pour la montre : une phase n'a pas d'allure") from exc
    else:
        workout = race_to_workout_json(plan, name=name)
    try:
        strategy = _cleanup_old(repo, garmin, strategy)
        workout_id, schedule_id = _upload_and_schedule(garmin, workout, goal.race_date)
    except _GARMIN_ERRORS as e:
        strategy.export_error = f"Export Garmin échoué : {e}"
        repo.update(strategy)
        raise
    strategy.pending_old_workout_id = strategy.garmin_workout_id
    strategy.pending_old_schedule_id = strategy.garmin_schedule_id
    strategy.garmin_workout_id, strategy.garmin_schedule_id = workout_id, schedule_id
    strategy.export_error = None
    strategy.exported_hash = _fingerprint(strategy, goal)
    strategy = repo.update(strategy)
    try:
        strategy = _cleanup_old(repo, garmin, strategy)
    except _GARMIN_ERRORS:
        pass  # ids conservés dans pending_old_* : retentés au prochain export
    return _view(repo, strategy, goal, garmin.today())


def withdraw_race(repo: Repo, garmin: GarminPort, goal_id: int) -> None:
    """Retire de la montre le Jour J exporté de l'objectif (déprogrammation puis suppression).

    Chaque id est remis à None dès qu'il est traité ; une erreur Garmin remonte. Les anciens ids
    en attente sont nettoyés au mieux.
    """
    strategy = repo.race_strategy(goal_id)
    if strategy is None:
        return
    if strategy.garmin_schedule_id is not None:
        garmin.unschedule(strategy.garmin_schedule_id)
        strategy.garmin_schedule_id = None
        strategy = repo.update(strategy)
    if strategy.garmin_workout_id is not None:
        garmin.delete_workout(strategy.garmin_workout_id)
        strategy.garmin_workout_id = None
        strategy.exported_hash = None
        strategy = repo.update(strategy)
    try:
        _cleanup_old(repo, garmin, strategy)
    except _GARMIN_ERRORS:
        pass  # ids conservés dans pending_old_* : sans conséquence pour un objectif retiré
