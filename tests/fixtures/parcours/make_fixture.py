"""Télécharge une fois la zone réelle des tests du générateur (résultat committé).

Forêt de Fontainebleau (données publiques OSM et Terrarium, aucune donnée personnelle) :
le départ est centré dans le carreau OSM (484, 26) pour que l'emprise d'une boucle de
5 km (6 km de côté) tienne dans ce seul carreau. Les fichiers sont écrits par un vrai
`ZoneStore` dans `cache/`, au format du cache de l'appli.

Données © contributeurs OpenStreetMap, licence ODbL (https://www.openstreetmap.org/copyright) ; altitude : Tilezen / Mapzen terrain tiles

Lancer : `uv run python tests/fixtures/parcours/make_fixture.py`
"""

import shutil
from datetime import datetime, timezone
from pathlib import Path

from coach.parcours.models import LatLon, RouteRequest
from coach.parcours.zone import HttpDownloader, ZoneStore, request_bbox

FIXTURE_DIR = Path(__file__).parent / "cache"
FIXTURE_START = (48.4450, 2.6500)
FIXTURE_KM = 5.0
# Date d'écriture du carreau OSM ; les tests figent `now` dessus (jamais périmé).
FIXTURE_NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


def fixture_request() -> RouteRequest:
    lat, lon = FIXTURE_START
    return RouteRequest(kind="loop", start=LatLon(lat=lat, lon=lon), distance_km=FIXTURE_KM)


def main() -> None:
    if FIXTURE_DIR.exists():
        shutil.rmtree(FIXTURE_DIR)
    store = ZoneStore(FIXTURE_DIR, HttpDownloader(), now=lambda: FIXTURE_NOW)
    osm, _ = store.load(request_bbox(fixture_request()), progress=print)
    total = sum(p.stat().st_size for p in FIXTURE_DIR.rglob("*") if p.is_file())
    print(f"{len(osm.ways)} voies, {len(osm.forests)} forêts, {total / 1e6:.2f} Mo")


if __name__ == "__main__":
    main()
