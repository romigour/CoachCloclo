"""Test réel : télécharge une vraie zone (Overpass + Tilezen). Réseau requis.

    uv run pytest -m live tests/parcours/test_live.py -q

Le premier téléchargement d'une zone peut prendre une à deux minutes.
"""

import gpxpy
import pytest

from coach.parcours.geo import haversine_m
from coach.parcours.models import ElevationGoal, LatLon, RouteRequest
from coach.parcours.zone import HttpDownloader, ZoneStore
from coach.services.parcours import generate_routes

BARBIZON = LatLon(lat=48.4447, lon=2.6064)


@pytest.mark.live
def test_boucle_reelle_autour_de_barbizon(tmp_path):
    store = ZoneStore(tmp_path, HttpDownloader())
    req = RouteRequest(
        kind="loop",
        start=BARBIZON,
        distance_km=6,
        elevation=ElevationGoal(mode="flat"),
    )

    result, gpx = generate_routes(req, store=store, seed=1)

    conformes = [p for p in result.proposals if p.conforming]
    assert conformes, result.message or [p.issues for p in result.proposals]
    assert all(p.reused_share <= 0.10 for p in result.proposals)

    p = conformes[0]
    points = [pt for t in gpxpy.parse(gpx[p.id]).tracks for s in t.segments for pt in s.points]
    longueur_km = sum(
        haversine_m((a.latitude, a.longitude), (b.latitude, b.longitude))
        for a, b in zip(points, points[1:])
    ) / 1000
    assert longueur_km == pytest.approx(p.distance_km, rel=0.05)
