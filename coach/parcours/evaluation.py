"""Évaluation des boucles générées, avec et sans l'option points d'intérêt."""

from __future__ import annotations

import time
from dataclasses import dataclass

from coach.parcours.models import LatLon, ParcoursError, RouteRequest
from coach.parcours.zone import ZoneStore
from coach.services.parcours import generate_routes

# -- Réglages -------------------------------------------------------------------------

EVAL_STARTS: dict[str, tuple[float, float]] = {
    "nancy-centre": (48.6936, 6.1834),
    "brest-port": (48.3829, -4.4945),
    # Hors centre, sur la côte vallonnée (Portzic) : objectifs groupés, relief marqué.
    "brest-ouest": (48.38119, -4.54840),
}
EVAL_KM = (8.0, 12.0, 21.0)


@dataclass
class EvalRow:
    start: str
    km: float
    pois: bool
    rank: int
    distance_km: float
    d_plus_m: int
    car_free: float
    appeal: float
    water: float
    park: float
    zigzags_per_km: float
    objective: str | None
    pois_seen: int
    search_s: float


def evaluate(
    store: ZoneStore,
    starts: dict[str, tuple[float, float]] = EVAL_STARTS,
    kms: tuple[float, ...] = EVAL_KM,
    seed: int = 1,
    warn=lambda message: None,
) -> list[EvalRow]:
    """Une génération par (départ, distance, option) ; `search_s` ne compte que la recherche."""
    rows: list[EvalRow] = []
    for name, (lat, lon) in starts.items():
        for km in kms:
            for pois in (False, True):
                req = RouteRequest(kind="loop", start=LatLon(lat=lat, lon=lon), distance_km=km, pois=pois)
                t0: list[float] = []

                def progress(stage: str) -> None:
                    if stage == "recherche":
                        t0.append(time.monotonic())

                try:
                    result, _ = generate_routes(req, store=store, progress=progress, seed=seed)
                except ParcoursError as e:
                    warn(f"{name} {km:g} km (pois={'oui' if pois else 'non'}) ignoré : {e}")
                    continue
                search_s = time.monotonic() - t0[0] if t0 else 0.0
                for rank, p in enumerate(result.proposals, start=1):
                    rows.append(
                        EvalRow(
                            start=name, km=km, pois=pois, rank=rank,
                            distance_km=p.distance_km, d_plus_m=p.d_plus_m,
                            car_free=p.car_free_share, appeal=p.appeal,
                            water=p.water_share, park=p.park_share,
                            zigzags_per_km=p.zigzags_per_km,
                            objective=p.objective.name if p.objective else None,
                            pois_seen=len(p.pois), search_s=search_s,
                        )
                    )
    return rows


def to_table(rows: list[EvalRow]) -> str:
    """Une ligne par proposition, puis les moyennes par départ et par option."""
    head = (
        f"{'départ':<14}{'km':>5}{'pois':>6}{'#':>3}{'dist':>7}{'D+':>6}{'sans voiture':>13}"
        f"{'attrayant':>10}{'eau':>6}{'parc':>6}{'zigzag/km':>10}{'vus':>4}{'recherche':>10}  objectif"
    )
    lines = [head]
    for r in rows:
        lines.append(
            f"{r.start:<14}{r.km:>5g}{'oui' if r.pois else 'non':>6}{r.rank:>3}{r.distance_km:>7.1f}"
            f"{r.d_plus_m:>6}{r.car_free:>13.2f}{r.appeal:>10.2f}{r.water:>6.2f}{r.park:>6.2f}"
            f"{r.zigzags_per_km:>10.2f}{r.pois_seen:>4}{r.search_s:>9.1f}s  {r.objective or '-'}"
        )
    lines += ["", "Moyennes par départ et option :"]
    lines.append(
        f"{'départ':<14}{'pois':>6}{'sans voiture':>13}{'attrayant':>10}{'eau':>6}{'parc':>6}"
        f"{'zigzag/km':>10}{'objectif':>9}{'recherche max':>14}"
    )
    groups: dict[tuple[str, bool], list[EvalRow]] = {}
    for r in rows:
        groups.setdefault((r.start, r.pois), []).append(r)
    for (start, pois), g in groups.items():
        n = len(g)
        lines.append(
            f"{start:<14}{'oui' if pois else 'non':>6}{sum(r.car_free for r in g) / n:>13.2f}"
            f"{sum(r.appeal for r in g) / n:>10.2f}{sum(r.water for r in g) / n:>6.2f}"
            f"{sum(r.park for r in g) / n:>6.2f}{sum(r.zigzags_per_km for r in g) / n:>10.2f}"
            f"{sum(r.objective is not None for r in g) / n:>9.0%}{max(r.search_s for r in g):>13.1f}s"
        )
    return "\n".join(lines)
