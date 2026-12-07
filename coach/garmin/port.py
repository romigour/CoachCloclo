"""Port Garmin : erreurs, modèles, Protocol et fake en mémoire pour les tests."""

from __future__ import annotations

import itertools
import datetime as dt
from datetime import date
from typing import Literal, Protocol

from pydantic import BaseModel


class GarminAuthRequired(Exception):
    """Authentification Garmin absente ou expirée : reconnexion nécessaire."""


class GarminRateLimited(Exception):
    """Garmin limite les requêtes (429), même après une nouvelle tentative."""


class GarminUnavailable(Exception):
    """Garmin est injoignable ou a répondu par une erreur."""


class GarminRejected(GarminUnavailable):
    """Garmin a refusé la demande (statut HTTP 4xx hors 401, 403 et 429) : elle n'a pas
    été prise en compte, la renvoyer modifiée ne crée pas de doublon."""


class Metrics(BaseModel):
    vo2max: float | None = None
    hr_max: int | None = None
    hr_rest: int | None = None
    threshold_hr: int | None = None
    threshold_pace_s_km: int | None = None
    pred_5k_s: int | None = None
    pred_10k_s: int | None = None
    pred_half_s: int | None = None
    pred_marathon_s: int | None = None


class NightRest(BaseModel):
    """Une nuit vue par la montre : FC repos du jour et présence de sommeil."""

    hr_rest: int | None = None
    slept: bool = False  # sommeil mesuré : la montre était portée


class ActivitySummary(BaseModel):
    garmin_id: int
    date: date
    type_key: str
    duration_s: int
    distance_m: int
    d_plus_m: int | None = None
    avg_hr: int | None = None
    raw: dict


class PersonalRecordSummary(BaseModel):
    kind: Literal["1k", "1mile", "5k", "10k", "half", "marathon", "longest_run"]
    value: float  # secondes, ou mètres pour `longest_run`
    garmin_activity_id: int | None = None
    date: dt.date | None = None


class ShoeSummary(BaseModel):
    """Paire de chaussures Garmin (gear-service v2)."""

    uuid: str
    name: str
    status: Literal["active", "retired"]
    first_use: dt.date | None = None
    distance_m: float
    max_distance_m: float | None = None  # None : absent, nul ou seuil en durée


class ShoeActivitySummary(BaseModel):
    """Activité faite avec une paire, telle que Garmin la rattache."""

    garmin_activity_id: int
    date: dt.date
    distance_m: float


class LapSummary(BaseModel):
    index: int
    duration_s: float
    distance_m: float
    avg_hr: int | None = None
    max_hr: int | None = None
    avg_pace_s_km: float | None = None
    step_order: int | None = None  # rang FIT (1-based) de l'étape exécutée, None hors workout
    raw: dict = {}


class GarminPort(Protocol):
    def today(self) -> date: ...
    def metrics(self) -> Metrics: ...
    def night_rest(self, day: date) -> NightRest: ...
    def activities(self, start: date, end: date) -> list[ActivitySummary]: ...
    def activities_page(self, offset: int, limit: int) -> list[ActivitySummary]: ...
    def personal_records(self) -> list[PersonalRecordSummary]: ...
    def activity_laps(self, garmin_id: int) -> list[LapSummary]: ...
    def shoes(self) -> list[ShoeSummary]: ...
    def shoe_activities(self, uuid: str) -> list[ShoeActivitySummary]: ...
    def upload_workout(self, workout: dict) -> int: ...
    def schedule(self, workout_id: int, d: date) -> int: ...
    def reschedule(self, schedule_id: int, d: date) -> None: ...
    def unschedule(self, schedule_id: int) -> None: ...
    def delete_workout(self, workout_id: int) -> None: ...
    def create_course(self, course: dict) -> int: ...


class FakeGarminClient:
    """Garmin en mémoire. `calls` ne contient que les écritures réussies."""

    def __init__(
        self,
        metrics: Metrics | None = None,
        activities: list[ActivitySummary] | None = None,
        today: date = date(2026, 11, 4),
        personal_records: list[PersonalRecordSummary] | None = None,
        fail_on: set[str] | None = None,
        laps: dict[int, list[LapSummary]] | None = None,
        nights: dict[date, NightRest] | None = None,
        shoes: list[ShoeSummary] | None = None,
        shoe_activities: dict[str, list[ShoeActivitySummary]] | None = None,
    ):
        self._metrics = metrics or Metrics()
        self._activities = list(activities or [])
        self._today = today
        self._personal_records = list(personal_records or [])
        self._laps = dict(laps or {})
        self._nights = dict(nights or {})
        self.night_calls: list[date] = []  # jours lus via `night_rest`
        self._shoes = list(shoes or [])
        self._shoe_activities = dict(shoe_activities or {})
        self.shoe_activity_calls: list[str] = []  # paires dont les activités ont été lues
        self.fail_on: set[str] = set(fail_on or ())
        self.workouts: dict[int, dict] = {}
        self.calendar: dict[date, list[int]] = {}  # jour -> ids planifiés
        self.schedules: dict[int, tuple[int, date]] = {}  # id planifié -> (workout, jour)
        self.calls: list[str] = []
        self._workout_ids = itertools.count(1000)
        self._schedule_ids = itertools.count(5000)
        self.courses: dict[int, dict] = {}  # parcours créés
        self._course_ids = itertools.count(8000)

    def _check(self, name: str, write: bool = False) -> None:
        if name in self.fail_on:
            raise GarminUnavailable(f"Garmin indisponible ({name}, simulé)")
        if write:
            self.calls.append(name)

    def today(self) -> date:
        return self._today

    def metrics(self) -> Metrics:
        self._check("metrics")
        return self._metrics

    def night_rest(self, day: date) -> NightRest:
        self.night_calls.append(day)
        self._check("night_rest")
        return self._nights.get(day, NightRest())

    def activities(self, start: date, end: date) -> list[ActivitySummary]:
        self._check("activities")
        return [a for a in self._activities if start <= a.date <= end]

    def activities_page(self, offset: int, limit: int) -> list[ActivitySummary]:
        self._check("activities_page")
        ordered = sorted(self._activities, key=lambda a: (a.date, a.garmin_id), reverse=True)
        return ordered[offset : offset + limit]

    def personal_records(self) -> list[PersonalRecordSummary]:
        self._check("personal_records")
        return list(self._personal_records)

    def activity_laps(self, garmin_id: int) -> list[LapSummary]:
        self._check("activity_laps")
        return list(self._laps.get(garmin_id, []))

    def shoes(self) -> list[ShoeSummary]:
        self._check("shoes")
        return list(self._shoes)

    def shoe_activities(self, uuid: str) -> list[ShoeActivitySummary]:
        self.shoe_activity_calls.append(uuid)
        self._check("shoe_activities")
        return list(self._shoe_activities.get(uuid, []))

    def upload_workout(self, workout: dict) -> int:
        self._check("upload_workout", write=True)
        wid = next(self._workout_ids)
        self.workouts[wid] = workout
        return wid

    def schedule(self, workout_id: int, d: date) -> int:
        self._check("schedule", write=True)
        if workout_id not in self.workouts:
            raise GarminUnavailable(f"Séance Garmin {workout_id} introuvable")
        sid = next(self._schedule_ids)
        self.schedules[sid] = (workout_id, d)
        self.calendar.setdefault(d, []).append(sid)
        return sid

    def _detach(self, schedule_id: int) -> int:
        workout_id, d = self.schedules.pop(schedule_id)
        self.calendar[d].remove(schedule_id)
        if not self.calendar[d]:
            del self.calendar[d]
        return workout_id

    def reschedule(self, schedule_id: int, d: date) -> None:
        self._check("reschedule", write=True)
        if schedule_id not in self.schedules:
            raise GarminUnavailable(f"Planification {schedule_id} introuvable")
        workout_id = self._detach(schedule_id)
        self.schedules[schedule_id] = (workout_id, d)
        self.calendar.setdefault(d, []).append(schedule_id)

    def unschedule(self, schedule_id: int) -> None:
        self._check("unschedule", write=True)
        if schedule_id in self.schedules:
            self._detach(schedule_id)

    def delete_workout(self, workout_id: int) -> None:
        self._check("delete_workout", write=True)
        self.workouts.pop(workout_id, None)

    def create_course(self, course: dict) -> int:
        self._check("create_course", write=True)
        cid = next(self._course_ids)
        self.courses[cid] = course
        return cid
