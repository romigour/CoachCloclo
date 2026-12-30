"""Enregistrement commun des activités Garmin (synchro et import de l'historique)."""

import json
from collections.abc import Iterable
from typing import NamedTuple

from sqlalchemy.exc import IntegrityError

from coach.garmin.port import ActivitySummary
from coach.plan.models import Activity
from coach.plan.repo import Repo


class Stored(NamedTuple):
    added: int
    updated: int  # activités déjà en base, corrigées dans Garmin depuis


def _fields(a: ActivitySummary) -> dict:
    """Colonnes d'une activité lues chez Garmin (le rattachement à une séance n'en fait pas partie)."""
    return {
        "date": a.date,
        "type_key": a.type_key,
        "duration_s": a.duration_s,
        "distance_m": a.distance_m,
        "d_plus_m": a.d_plus_m,
        "avg_hr": a.avg_hr,
        "avg_pace_s_km": a.duration_s / (a.distance_m / 1000) if a.distance_m else None,
    }


def _same_raw(known: Activity, a: ActivitySummary) -> bool:
    """Compare le contenu : l'ordre des clés peut varier d'une lecture à l'autre."""
    try:
        return json.loads(known.raw_json) == json.loads(json.dumps(a.raw))
    except ValueError:
        return False


def _update(repo: Repo, known: Activity, a: ActivitySummary) -> bool:
    """Reporte les corrections faites dans Garmin ; faux si rien n'a changé."""
    changed = {k: v for k, v in _fields(a).items() if getattr(known, k) != v}
    if not changed and _same_raw(known, a):
        return False
    for key, value in changed.items():
        setattr(known, key, value)
    known.raw_json = json.dumps(a.raw)
    repo.update(known)
    if changed.keys() & {"duration_s", "distance_m"}:  # activité recoupée : ses tours ne valent plus
        repo.delete_laps(known.id)
    return True


def store_summaries(repo: Repo, summaries: Iterable[ActivitySummary]) -> Stored:
    """Enregistre les activités absentes de la base et met à jour celles que Garmin a corrigées.

    Chaque insertion a sa propre transaction : une insertion concurrente de la même
    activité (IntegrityError) est ignorée sans bloquer les suivantes.
    """
    added = updated = 0
    for a in sorted(summaries, key=lambda a: (a.date, a.garmin_id)):
        known = repo.activity_by_garmin_id(a.garmin_id)
        if known is not None:
            updated += _update(repo, known, a)
            continue
        try:
            repo.add(Activity(garmin_activity_id=a.garmin_id, raw_json=json.dumps(a.raw), **_fields(a)))
        except IntegrityError:
            continue
        added += 1
    return Stored(added, updated)
