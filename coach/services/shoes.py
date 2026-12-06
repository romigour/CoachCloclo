"""Chaussures Garmin : rafraîchissement des paires et de leurs activités, vue pour le front."""

from typing import Literal

from coach.garmin.port import (
    GarminAuthRequired,
    GarminPort,
    GarminRateLimited,
    GarminUnavailable,
    ShoeActivitySummary,
    ShoeSummary,
)
from coach.plan.models import Shoe, ShoeActivity
from coach.plan.repo import Repo

_GARMIN_ERRORS = (GarminUnavailable, GarminRateLimited, GarminAuthRequired)
_GARMIN_FIELDS = ("name", "status", "first_use", "distance_m", "max_distance_m")


def _link_key(link: ShoeActivity | ShoeActivitySummary) -> tuple:
    return (link.garmin_activity_id, link.date, link.distance_m)


def _needs_activities(summary: ShoeSummary, known: Shoe | None) -> bool:
    """Paire active, ou retirée que la base ne connaît pas encore comme retirée (lue une dernière fois)."""
    return summary.status == "active" or known is None or known.status != "retired"


def refresh_shoes(repo: Repo, garmin: GarminPort) -> Literal["failed", "unchanged", "changed"]:
    """Met à jour les paires et leurs activités ; n'écrit rien si rien n'a changé.

    Échec de la liste : rien n'est touché. Échec des activités d'une paire : cette paire est laissée
    telle quelle (pas encore insérée si elle est nouvelle). Une réponse vide n'efface pas des liens
    existants. Une paire absente de la liste est effacée avec ses liens.
    """
    try:
        summaries = garmin.shoes()
    except _GARMIN_ERRORS:
        return "failed"
    known = {s.uuid: s for s in repo.shoes()}
    old_links: dict[str, set[tuple]] = {}
    for link in repo.shoe_activities():
        old_links.setdefault(link.shoe_uuid, set()).add(_link_key(link))

    shoes: list[Shoe] = []
    links: dict[str, list[ShoeActivitySummary]] = {}
    seen: set[str] = set()
    for summary in summaries:
        seen.add(summary.uuid)
        current = known.get(summary.uuid)
        if _needs_activities(summary, current):
            try:
                fetched = garmin.shoe_activities(summary.uuid)
            except _GARMIN_ERRORS:
                continue  # paire laissée telle quelle jusqu'à la prochaine synchro
            new_keys = {_link_key(a) for a in fetched}
            if fetched and new_keys != old_links.get(summary.uuid, set()):
                links[summary.uuid] = fetched
        fields = {f: getattr(summary, f) for f in _GARMIN_FIELDS}
        if current is None:
            shoes.append(Shoe(uuid=summary.uuid, **fields))
        elif any(getattr(current, f) != v for f, v in fields.items()):
            for f, v in fields.items():
                setattr(current, f, v)  # champs d'alerte conservés
            shoes.append(current)

    removed = [uuid for uuid in known if uuid not in seen]
    if not shoes and not links and not removed:
        return "unchanged"
    repo.save_shoes(
        shoes,
        {uuid: [ShoeActivity(shoe_uuid=uuid, **a.model_dump()) for a in rows] for uuid, rows in links.items()},
        removed,
    )
    return "changed"
