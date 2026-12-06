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


def shoe_view(shoe: Shoe, links: list[ShoeActivity]) -> dict:
    """Une paire pour le front ; ses activités triées par date (et identifiant)."""
    ordered = sorted(links, key=lambda l: (l.date, l.garmin_activity_id))
    return {
        "uuid": shoe.uuid,
        "name": shoe.name,
        "status": shoe.status,
        "first_use": shoe.first_use.isoformat() if shoe.first_use else None,
        "distance_m": shoe.distance_m,
        "max_distance_m": shoe.max_distance_m,
        "alert_hidden_level": shoe.alert_hidden_level,
        "alert_hidden_max_m": shoe.alert_hidden_max_m,
        "activities": [{"date": l.date.isoformat(), "distance_m": l.distance_m} for l in ordered],
    }


def shoes_view(repo: Repo) -> dict:
    """Toutes les paires, actives d'abord, puis par nom (même tri que la lecture mobile)."""
    by_shoe: dict[str, list[ShoeActivity]] = {}
    for link in repo.shoe_activities():
        by_shoe.setdefault(link.shoe_uuid, []).append(link)
    shoes = sorted(repo.shoes(), key=lambda s: (s.status != "active", s.name, s.uuid))
    return {"shoes": [shoe_view(s, by_shoe.get(s.uuid, [])) for s in shoes]}


def hide_alert(repo: Repo, uuid: str, level: int) -> dict | None:
    """Masque l'alerte d'une paire ; sa vue à jour, ou None si elle est inconnue."""
    shoe = repo.hide_shoe_alert(uuid, level)
    if shoe is None:
        return None
    return shoe_view(shoe, [l for l in repo.shoe_activities() if l.shoe_uuid == uuid])
