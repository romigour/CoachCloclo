"""Calage du D+ : compare le D+ de notre chaîne d'altitude à celui de la montre.

Outil de développement : pour des traces GPX exportées de Garmin Connect (altitude
barométrique de la montre), recalcule le D+ à partir des tuiles Terrarium pour plusieurs
flous σ, avec la même mesure que l'application (échantillon tous les 20 m, `analyze_gpx`).
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import gpxpy

from coach.analysis.gpx import GpxError, analyze_gpx
from coach.parcours.elevation import ZOOM, ElevationGrid
from coach.parcours.geo import resample
from coach.parcours.trace import to_gpx
from coach.parcours.models import ZoneUnavailable
from coach.parcours.zone import Bbox, ZoneStore, dlat_km, dlon_km

SIGMAS = (1.0, 1.5, 2.0, 3.0)
MARGIN_KM = 0.5
STEP_M = 20


@dataclass
class CalibrationRow:
    file: str
    reference_m: int
    computed_m: dict[float, int]


def _score(computed: list[int], reference: list[int]) -> float:
    """Moyenne des |ln(calculé / référence)| sur les paires strictement positives."""
    logs = [abs(math.log(c / r)) for c, r in zip(computed, reference) if c > 0 and r > 0]
    return sum(logs) / len(logs) if logs else math.nan


def _bbox(points: list[tuple[float, float]]) -> Bbox:
    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    mid = (min(lats) + max(lats)) / 2
    dlat, dlon = dlat_km(MARGIN_KM), dlon_km(MARGIN_KM, mid)
    return min(lats) - dlat, min(lons) - dlon, max(lats) + dlat, max(lons) + dlon


def calibrate(
    files: list[Path],
    store: ZoneStore,
    sigmas: tuple[float, ...] = SIGMAS,
    warn: Callable[[str], None] = lambda message: None,
) -> tuple[list[CalibrationRow], dict[float, float]]:
    """Lignes par fichier exploitable et score par σ (NaN si aucune paire exploitable)."""
    rows: list[CalibrationRow] = []
    for path in files:
        try:
            data = Path(path).read_bytes()
            summary = analyze_gpx(data)
        except (OSError, GpxError) as e:
            warn(f"{Path(path).name} ignoré : fichier illisible ({e})")
            continue
        if summary.d_plus_m is None:
            warn(f"{Path(path).name} ignoré : pas d'altitude dans le fichier")
            continue
        gpx = gpxpy.parse(data)
        raw = [(p.latitude, p.longitude) for t in gpx.tracks for s in t.segments for p in s.points]
        points = resample(raw, STEP_M)
        try:
            tiles = store.elevation_tiles(_bbox(raw))
        except ZoneUnavailable as e:
            warn(f"{Path(path).name} ignoré : {e}")
            continue
        computed: dict[float, int] = {}
        for sigma in sigmas:
            grid = ElevationGrid.from_tiles(tiles, z=ZOOM, sigma=sigma)
            if not all(grid.covers(lat, lon) for lat, lon in points):
                warn(f"{Path(path).name} ignoré : trace hors de la zone d'altitude")
                break
            xml = to_gpx([(lat, lon, grid.sample(lat, lon)) for lat, lon in points], Path(path).name)
            computed[sigma] = analyze_gpx(xml.encode("utf-8")).d_plus_m or 0
        else:
            rows.append(CalibrationRow(Path(path).name, summary.d_plus_m, computed))
    scores = {
        s: _score([r.computed_m[s] for r in rows], [r.reference_m for r in rows]) for s in sigmas
    }
    return rows, scores
