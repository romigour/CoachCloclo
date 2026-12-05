"""Normalisation des activités Garmin en lignes JSON pour la page Stats."""

import json
import math
from typing import Literal

from coach.plan.models import Activity, Race

Family = Literal["run", "trail", "bike", "swim", "strength", "walk", "other"]

FAMILIES: dict[str, Family] = {
    **dict.fromkeys(
        ["running", "treadmill_running", "track_running", "street_running",
         "indoor_running", "virtual_run"], "run"),
    **dict.fromkeys(["trail_running", "ultra_run"], "trail"),
    **dict.fromkeys(
        ["cycling", "road_biking", "mountain_biking", "gravel_cycling",
         "indoor_cycling", "virtual_ride", "e_bike_fitness"], "bike"),
    **dict.fromkeys(["lap_swimming", "open_water_swimming", "swimming"], "swim"),
    **dict.fromkeys(
        ["strength_training", "indoor_cardio", "hiit", "yoga", "pilates"], "strength"),
    **dict.fromkeys(["walking", "hiking", "casual_walking"], "walk"),
}

_RACE_FIELDS = (
    "name", "official_time_s", "overall_rank", "overall_total",
    "category", "category_rank", "category_total",
)


def sport_family(type_key: str) -> Family:
    """Famille de sport d'un `typeKey` Garmin (inconnu : « other »)."""
    return FAMILIES.get(type_key, "other")


def race_view(race: Race) -> dict:
    """Les 7 champs de saisie d'une course."""
    return {f: getattr(race, f) for f in _RACE_FIELDS}


def _raw(activity: Activity) -> dict:
    """JSON brut de l'activité ; illisible ou non-objet : `{}`."""
    try:
        raw = json.loads(activity.raw_json)
    except (TypeError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _finite(value):
    """Nombre fini (booléens exclus), sinon `None` : NaN/Infinity casseraient la réponse JSON."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _positive(value):
    """Valeur numérique finie strictement positive, sinon `None`."""
    value = _finite(value)
    return value if value is not None and value > 0 else None


def _active_calories(calories, bmr):
    """Calories de la séance moins le métabolisme de base ; `None` sans les deux valeurs."""
    if calories is None or bmr is None:
        return None
    return max(calories - bmr, 0)


def stat_row(activity: Activity, race: Race | None) -> dict:
    """Ligne normalisée d'une activité (consommée par le front)."""
    raw = _raw(activity)
    zones = [_finite(raw.get(f"hrTimeInZone_{i}")) for i in range(1, 6)]
    event = raw.get("eventType")
    is_race = isinstance(event, dict) and event.get("typeKey") == "race"
    if race is not None and not race.excluded:
        race_out = race_view(race)
    elif race is None and is_race:
        race_out = race_view(Race(activity_id=activity.id))
    else:
        race_out = None
    calories = _positive(raw.get("calories"))
    return {
        "id": activity.id,
        "garmin_id": activity.garmin_activity_id,
        "date": activity.date.isoformat(),
        "start": raw.get("startTimeLocal"),
        "name": raw.get("activityName"),
        "family": sport_family(activity.type_key),
        "type_key": activity.type_key,
        "duration_s": _positive(activity.duration_s),
        "distance_m": _positive(activity.distance_m),
        "d_plus_m": _finite(activity.d_plus_m),
        "avg_hr": _finite(activity.avg_hr),
        "max_hr": _finite(raw.get("maxHR")),
        "vo2max": _finite(raw.get("vO2MaxValue")),
        "hr_zones_s": zones if all(z is not None for z in zones) else None,
        "race": race_out,
        "calories": calories,
        "active_calories": _active_calories(calories, _finite(raw.get("bmrCalories"))),
    }
