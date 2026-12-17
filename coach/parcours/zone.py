"""Zone : emprise d'une requête, carreaux de 0,1°, cache disque et téléchargement.

Les données OSM (Overpass) sont mises en cache par carreau fixe de 0,1° × 0,1°
(`osm/<i>_<j>.json.gz`, périmé après 90 jours) ; les tuiles d'altitude Terrarium
(`elevation/13/<x>/<y>.png`) ne sont jamais périmées. Une tuile absente côté serveur
(404 : mer, pas de données) est mémorisée par un fichier vide `<y>.none`.

Un verrou par fichier du cache (commun à toutes les instances de ZoneStore) garantit
que deux générations ne téléchargent ni n'écrivent jamais le même carreau ou la même
tuile en même temps : la seconde attend, puis relit le cache.
"""

import gzip
import json
import math
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np

from coach.config import data_dir
from coach.parcours.elevation import ZOOM, ElevationGrid, decode_terrarium, tiles_for_bbox
from coach.parcours.geo import BEARINGS, R_TERRE_M
from coach.parcours.models import (
    ClimbsRequest,
    JobCancelled,
    LatLon,
    RouteRequest,
    ZoneUnavailable,
)
from coach.parcours.osm import SATURE, OsmData, OsmWay, overpass_query, parse_overpass
from coach.parcours.poi import Poi
from coach.version import app_version

TILE_DEG = 0.1
OSM_MAX_AGE = timedelta(days=90)
# Format des carreaux OSM du cache : 2 = parcs, eau, itinéraires de randonnée et points
# d'intérêt en plus des voies et forêts. Un carreau sans « format » est à rafraîchir.
OSM_FORMAT = 2

LOOP_SIDE_MIN_KM = 6.0
LOOP_SIDE_MAX_KM = 30.0
A_TO_B_MARGIN_KM = 2.0
VIA_MARGIN_KM = 2.0  # autour des points de passage et de la côte d'une boucle
# Autour du rayon où l'on cherche des côtes : sans elle, celles du bord seraient coupées.
CLIMBS_MARGIN_KM = 2.0
DIRECTION_REACH = 0.4  # emprise du côté choisi, en part de la distance

# Serveurs Overpass essayés dans cet ordre à chaque tour.
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
# Pauses (s) avant chaque nouveau tour quand tous les serveurs sont saturés :
# dans l'application, et pour la construction des packs (bien plus patiente).
APP_PAUSES_S = (10.0, 20.0)
BUILD_PAUSES_S = (30.0, 60.0, 120.0, 240.0, 300.0, 300.0, 300.0)
TERRARIUM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
OVERPASS_TIMEOUT_S = 120.0
TILE_TIMEOUT_S = 30.0

HORS_LIGNE = "Pas de connexion Internet : impossible de télécharger la zone"
SANS_ALTITUDE = "Aucune donnée d'altitude pour cette zone"

Bbox = tuple[float, float, float, float]  # (sud, ouest, nord, est)

_KM_PAR_DEGRE = math.radians(1) * R_TERRE_M / 1000
# Intervalle (s) de consultation de l'annulation pendant l'attente d'un verrou.
LOCK_POLL_S = 0.1

_verrous: dict[Path, threading.Lock] = {}
_verrous_garde = threading.Lock()


def _verrou(path: Path) -> threading.Lock:
    """Verrou propre à un fichier du cache, partagé par tous les ZoneStore du processus."""
    key = Path(path).resolve()
    with _verrous_garde:
        return _verrous.setdefault(key, threading.Lock())


class _Tenu:
    """Prend le verrou en consultant l'annulation pendant l'attente."""

    def __init__(self, lock: threading.Lock, cancelled: Callable[[], bool]):
        self._lock = lock
        self._cancelled = cancelled

    def __enter__(self) -> None:
        while not self._lock.acquire(timeout=LOCK_POLL_S):
            if self._cancelled():
                raise JobCancelled()

    def __exit__(self, *exc) -> None:
        self._lock.release()


def dlat_km(km: float) -> float:
    return km / _KM_PAR_DEGRE


def dlon_km(km: float, lat: float) -> float:
    return km / (_KM_PAR_DEGRE * math.cos(math.radians(lat)))


def climbs_bbox(req: ClimbsRequest) -> Bbox:
    """Emprise à charger pour relever les côtes autour d'un centre."""
    return _around([req.center], req.radius_km + CLIMBS_MARGIN_KM)


def request_bbox(req: RouteRequest) -> Bbox:
    """Emprise (sud, ouest, nord, est) à charger pour la requête."""
    places = list(req.via)
    if req.climb is not None:
        places += [req.climb.bottom, req.climb.top]
    if req.kind == "loop":
        side = min(max(req.distance_km / 2, LOOP_SIDE_MIN_KM), LOOP_SIDE_MAX_KM)
        lat, lon = req.start.lat, req.start.lon
        dlat, dlon = dlat_km(side / 2), dlon_km(side / 2, lat)
        box = (lat - dlat, lon - dlon, lat + dlat, lon + dlon)
        if req.direction is not None:
            box = _union(box, _ahead(req.start, req.direction, req.distance_km))
        if places:
            box = _union(box, _around([req.start, *places], VIA_MARGIN_KM))
        return box
    return _around([req.start, req.end, *places], A_TO_B_MARGIN_KM)


def _around(places: list[LatLon], margin_km: float) -> Bbox:
    """Rectangle qui contient les points, élargi de `margin_km`."""
    south, north = min(p.lat for p in places), max(p.lat for p in places)
    west, east = min(p.lon for p in places), max(p.lon for p in places)
    dlat = dlat_km(margin_km)
    # Marge en longitude calculée à la latitude la plus éloignée de l'équateur (la plus large).
    dlon = dlon_km(margin_km, max(abs(south), abs(north)) + dlat)
    return south - dlat, west - dlon, north + dlat, east + dlon


def _ahead(start: LatLon, direction: str, distance_km: float) -> Bbox:
    """Rectangle entre le départ et le point le plus loin utile du côté choisi."""
    bearing = math.radians(BEARINGS[direction])
    reach = DIRECTION_REACH * distance_km
    lat = start.lat + dlat_km(reach * math.cos(bearing))
    lon = start.lon + dlon_km(reach * math.sin(bearing), start.lat)
    return min(lat, start.lat), min(lon, start.lon), max(lat, start.lat), max(lon, start.lon)


def _union(a: Bbox, b: Bbox) -> Bbox:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _indice(v: float) -> int:
    # Arrondi préalable : 45.3 / 0.1 vaut 452.99999999999994 en flottant.
    return math.floor(round(v / TILE_DEG, 9))


def carreaux(bbox: Bbox) -> list[tuple[int, int]]:
    """Carreaux (floor(lat/0,1), floor(lon/0,1)) couvrant l'emprise."""
    south, west, north, east = bbox
    return [
        (i, j)
        for i in range(_indice(south), _indice(north) + 1)
        for j in range(_indice(west), _indice(east) + 1)
    ]


def elevation_keys(bbox: Bbox) -> list[tuple[int, int]]:
    """Tuiles d'altitude (x, y) de l'emprise, plus une tuile de marge tout autour
    (le flou rend les bords inutilisables)."""
    inner = tiles_for_bbox(*bbox, z=ZOOM)
    xs = [x for x, _ in inner]
    ys = [y for _, y in inner]
    return [
        (x, y)
        for y in range(min(ys) - 1, max(ys) + 2)
        for x in range(min(xs) - 1, max(xs) + 2)
    ]


class Downloader(Protocol):
    def overpass(
        self,
        query: str,
        cancelled: Callable[[], bool] | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> dict:
        """Réponse Overpass ; lève JobCancelled si `cancelled()` devient vrai avant le
        repli sur le serveur suivant. `progress` reçoit les messages d'attente."""
        ...

    def elevation_tile(self, z: int, x: int, y: int) -> bytes | None:
        """Octets PNG de la tuile, ou None si le serveur n'a pas de données (404)."""
        ...


class HttpDownloader:
    """Téléchargements HTTP : Overpass (principal puis repli) et tuiles Terrarium."""

    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        overpass_urls: tuple[str, ...] = OVERPASS_URLS,
        pauses: tuple[float, ...] = APP_PAUSES_S,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._client = httpx.Client(
            transport=transport,
            headers={"User-Agent": f"CoachCloclo/{app_version()}"},
            follow_redirects=True,
        )
        self._overpass_urls = overpass_urls
        self._pauses = pauses
        self._sleep = sleep

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "HttpDownloader":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def overpass(
        self,
        query: str,
        cancelled: Callable[[], bool] | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> dict:
        """Tours sur les serveurs, avec une pause croissante entre deux tours.

        Dans un tour, une tentative par serveur ; repli sur 429, 5xx, délai ou réponse
        inexploitable. Est inexploitable une réponse qui n'est pas un objet JSON avec
        une liste `elements`, ou dont le `remark` signale une « runtime error »
        (Overpass tronqué). Hors ligne, pas de nouveau tour. Un job annulé ne lance pas
        la requête suivante et interrompt la pause (JobCancelled).
        """
        for pause in (*self._pauses, None):
            payload, hors_ligne = self._tour(query, cancelled)
            if payload is not None:
                return payload
            if hors_ligne or pause is None:
                raise ZoneUnavailable(HORS_LIGNE if hors_ligne else SATURE)
            if progress is not None:
                progress(f"Serveur de cartes saturé, nouvel essai dans {round(pause)} s")
            self._attendre(pause, cancelled)
        raise AssertionError("inaccessible")

    def _attendre(self, pause: float, cancelled: Callable[[], bool] | None) -> None:
        reste = pause
        while reste > 0:
            if cancelled is not None and cancelled():
                raise JobCancelled()
            pas = min(1.0, reste)
            self._sleep(pas)
            reste -= pas
        if cancelled is not None and cancelled():
            raise JobCancelled()

    def _tour(
        self, query: str, cancelled: Callable[[], bool] | None
    ) -> tuple[dict | None, bool]:
        """(payload, hors_ligne) : un essai par serveur."""
        hors_ligne = True
        for url in self._overpass_urls:
            if cancelled is not None and cancelled():
                raise JobCancelled()
            try:
                r = self._client.post(url, data={"data": query}, timeout=OVERPASS_TIMEOUT_S)
            except httpx.ConnectTimeout:
                continue  # serveur injoignable : comme une absence de connexion
            except httpx.TimeoutException:
                hors_ligne = False
                continue
            except httpx.TransportError:
                continue
            hors_ligne = False
            if r.status_code != 200:
                continue
            try:
                payload = r.json()
            except ValueError:
                continue
            if _overpass_exploitable(payload):
                return payload, False
        return None, hors_ligne

    def elevation_tile(self, z: int, x: int, y: int) -> bytes | None:
        url = TERRARIUM_URL.format(z=z, x=x, y=y)
        try:
            r = self._client.get(url, timeout=TILE_TIMEOUT_S)
        except httpx.ConnectTimeout as e:
            raise ZoneUnavailable(HORS_LIGNE) from e
        except httpx.TimeoutException as e:
            raise ZoneUnavailable(SATURE) from e
        except httpx.TransportError as e:
            raise ZoneUnavailable(HORS_LIGNE) from e
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise ZoneUnavailable(SATURE)
        return r.content


def _overpass_exploitable(payload: object) -> bool:
    return (
        isinstance(payload, dict)
        and isinstance(payload.get("elements"), list)
        and "runtime error" not in str(payload.get("remark") or "")
    )


def _write_atomic(path: Path, data: bytes) -> None:
    """Écrit dans un fichier temporaire du même dossier puis renomme."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ZoneStore:
    """Cache disque des carreaux OSM et des tuiles d'altitude."""

    def __init__(
        self,
        root: Path,
        downloader: Downloader,
        now: Callable[[], datetime] = _utc_now,
        packs=None,
    ):
        self.root = Path(root)
        self.downloader = downloader
        self._now = now
        # Packs de cartes (coach.parcours.packs.Packs) : interrogés avant Overpass.
        self.packs = packs

    # --- OSM ---

    def _osm_path(self, i: int, j: int) -> Path:
        return self.root / "osm" / f"{i}_{j}.json.gz"

    def _read_doc(self, path: Path) -> dict | None:
        """Document du carreau, ou None s'il manque ou est illisible."""
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                doc = json.load(f)
            datetime.fromisoformat(doc["fetched_at"])
            if not isinstance(doc["payload"], dict):
                raise TypeError("payload")
        except (OSError, ValueError, KeyError, TypeError, EOFError):
            return None
        return doc

    def _read_osm(self, path: Path) -> tuple[dict | None, bool, bool]:
        """(payload en cache, frais, ancien format) ; (None, False, False) s'il manque
        ou est illisible. Un carreau à l'ancien format n'est jamais frais."""
        doc = self._read_doc(path)
        if doc is None:
            return None, False, False
        ancien = doc.get("format") != OSM_FORMAT
        # Un carreau venu d'un pack ne périme jamais (seul un pack plus récent le remplace).
        frais = not ancien and (
            bool(doc.get("pack"))
            or self._now() - datetime.fromisoformat(doc["fetched_at"]) <= OSM_MAX_AGE
        )
        return doc["payload"], frais, ancien

    def _fetch_osm(
        self,
        i: int,
        j: int,
        cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[str], None] | None = None,
    ) -> dict:
        south, west = i * TILE_DEG, j * TILE_DEG
        payload = self.downloader.overpass(
            overpass_query(south, west, south + TILE_DEG, west + TILE_DEG),
            cancelled=cancelled,
            progress=progress,
        )
        parse_overpass(payload)  # lève ZoneUnavailable sur réponse tronquée : jamais en cache
        doc = {
            "format": OSM_FORMAT,
            "fetched_at": self._now().isoformat(),
            "payload": payload,
        }
        _write_atomic(
            self._osm_path(i, j),
            gzip.compress(json.dumps(doc, separators=(",", ":")).encode("utf-8")),
        )
        return payload

    def _carreau_de_pack(self, c: tuple[int, int]) -> bool:
        doc = self._read_doc(self._osm_path(*c))
        return doc is not None and bool(doc.get("pack"))

    # --- Altitude ---

    def _tile_path(self, x: int, y: int) -> Path:
        return self.root / "elevation" / str(ZOOM) / str(x) / f"{y}.png"

    def _read_tile(self, x: int, y: int) -> tuple[bool, np.ndarray | None]:
        """(en cache, altitudes) ; (True, None) pour une tuile connue sans données."""
        path = self._tile_path(x, y)
        if path.with_suffix(".none").exists():
            return True, None
        try:
            return True, decode_terrarium(path.read_bytes())
        except Exception:  # absent ou illisible : à télécharger
            return False, None

    def _fetch_tile(self, x: int, y: int) -> np.ndarray | None:
        png = self.downloader.elevation_tile(ZOOM, x, y)
        path = self._tile_path(x, y)
        if png is None:
            _write_atomic(path.with_suffix(".none"), b"")
            return None
        try:
            tile = decode_terrarium(png)
        except Exception as e:
            raise ZoneUnavailable(SATURE) from e
        _write_atomic(path, png)
        return tile

    # --- Chargement ---

    def elevation_tiles(
        self,
        bbox: Bbox,
        progress: Callable[[str], None] | None = None,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> dict[tuple[int, int], np.ndarray]:
        """Tuiles d'altitude décodées de l'emprise + 1 tuile de marge, téléchargées si absentes."""

        def avant_telechargement(message: str) -> None:
            if cancelled():
                raise JobCancelled()
            if progress is not None:
                progress(message)

        tuiles = elevation_keys(bbox)
        grilles: dict[tuple[int, int], np.ndarray] = {}
        a_telecharger = []
        for t in tuiles:
            en_cache, data = self._read_tile(*t)
            if not en_cache:
                a_telecharger.append(t)
            elif data is not None:
                grilles[t] = data
        for k, t in enumerate(a_telecharger, 1):
            avant_telechargement(f"Téléchargement de l'altitude ({k}/{len(a_telecharger)})")
            with _Tenu(_verrou(self._tile_path(*t)), cancelled):
                # Une autre génération a pu la télécharger pendant l'attente du verrou.
                en_cache, data = self._read_tile(*t)
                if not en_cache:
                    data = self._fetch_tile(*t)
            if data is not None:
                grilles[t] = data
        if not grilles:
            raise ZoneUnavailable(SANS_ALTITUDE)
        return grilles

    def load(
        self,
        bbox: Bbox,
        progress: Callable[[str], None] | None = None,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> tuple[OsmData, ElevationGrid]:
        """Chemins et altitude de l'emprise, en ne téléchargeant que ce qui manque."""

        def avant_telechargement(message: str) -> None:
            if cancelled():
                raise JobCancelled()
            if progress is not None:
                progress(message)

        # OSM : un appel Overpass par carreau manquant ou périmé, séquentiellement.
        cases = carreaux(bbox)
        payloads: dict[tuple[int, int], dict | None] = {}
        anciens: dict[tuple[int, int], bool] = {}
        manquants = []
        for c in cases:
            payloads[c], frais, anciens[c] = self._read_osm(self._osm_path(*c))
            if not frais:
                manquants.append(c)
        if manquants and self.packs is not None:
            # Un carreau de pack à l'ancien format : le catalogue en cache peut ignorer
            # le pack plus récent qui le remplace.
            forcer = any(
                payloads[c] is not None and anciens[c] and self._carreau_de_pack(c)
                for c in manquants
            )
            if self.packs.ensure_for(manquants, progress, cancelled, force_catalogue=forcer):
                relus = {c: self._read_osm(self._osm_path(*c)) for c in manquants}
                for c, (payload, _, ancien) in relus.items():
                    if payload is not None:
                        payloads[c], anciens[c] = payload, ancien
                manquants = [c for c in manquants if not relus[c][1]]
        secours: set[tuple[int, int]] = set()  # carreaux à l'ancien format gardés faute de mieux
        for k, c in enumerate(manquants, 1):
            avant_telechargement(f"Téléchargement des chemins ({k}/{len(manquants)})")
            path = self._osm_path(*c)
            with _Tenu(_verrou(path), cancelled):
                # Une autre génération a pu le rafraîchir pendant l'attente du verrou.
                payload, frais, ancien = self._read_osm(path)
                if frais:
                    payloads[c], anciens[c] = payload, False
                    continue
                if payload is not None:
                    payloads[c], anciens[c] = payload, ancien
                try:
                    payloads[c] = self._fetch_osm(*c, cancelled=cancelled, progress=progress)
                except ZoneUnavailable:
                    if payloads[c] is None:
                        raise  # jamais téléchargé : rien pour se rabattre
                    # Périmé mais utilisable : mieux vaut d'anciennes données que rien.
                    if anciens[c]:
                        secours.add(c)
        parts = []
        for c in cases:
            part = parse_overpass(payloads[c])
            part.complete = c not in secours
            parts.append(part)
        osm = _fusionner(parts)

        grilles = self.elevation_tiles(bbox, progress, cancelled)
        return osm, ElevationGrid.from_tiles(grilles, z=ZOOM)

    def close(self) -> None:
        """Libère les connexions du téléchargeur (s'il en a)."""
        for owner in (self.downloader, self.packs):
            close = getattr(owner, "close", None)
            if close is not None:
                close()

    def clear(self) -> None:
        """Vide le cache (le dossier racine est conservé). Les choix de l'utilisateur
        sur les packs sont gardés : refus, packs construits ici et leurs zips."""
        if not self.root.exists():
            return
        gardes = {self.root / "packs" / n for n in _PACKS_GARDES}
        for p in self.root.iterdir():
            if p == self.root / "packs" and p.is_dir() and not p.is_symlink():
                enfants = [c for c in p.iterdir() if c not in gardes]
            else:
                enfants = [p]
            for c in enfants:
                if c.is_dir() and not c.is_symlink():
                    shutil.rmtree(c)
                else:
                    c.unlink()


# Fichiers de `packs/` que « Vider le cache » conserve.
_PACKS_GARDES = ("refuses.json", "locaux.json", "locaux")


def _sans_doublon(listes: list[list[list[tuple[float, float]]]]) -> list[list[tuple[float, float]]]:
    """Réunit des listes d'anneaux ou de lignes, un seul exemplaire par suite de points."""
    vus: set[tuple[tuple[float, float], ...]] = set()
    out: list[list[tuple[float, float]]] = []
    for liste in listes:
        for ligne in liste:
            key = tuple(ligne)
            if key not in vus:
                vus.add(key)
                out.append(ligne)
    return out


def _fusionner(parts: list[OsmData]) -> OsmData:
    """Fusionne les carreaux : voies dédoublonnées par id, points d'intérêt par id OSM,
    forêts, parcs, eau et lignes par suite de points ; `complete` si tous le sont."""
    ways: dict[int, OsmWay] = {}
    pois: dict[str, Poi] = {}
    hiking: set[int] = set()
    for part in parts:
        for w in part.ways:
            ways.setdefault(w.id, w)
        for poi in part.pois:
            pois.setdefault(poi.osm_id, poi)
        hiking |= part.hiking_ways
    return OsmData(
        list(ways.values()),
        _sans_doublon([p.forests for p in parts]),
        parks=_sans_doublon([p.parks for p in parts]),
        water_lines=_sans_doublon([p.water_lines for p in parts]),
        streams=_sans_doublon([p.streams for p in parts]),
        water_rings=_sans_doublon([p.water_rings for p in parts]),
        hiking_ways=hiking,
        pois=list(pois.values()),
        complete=all(p.complete for p in parts),
    )


def default_packs():
    """Packs de cartes du cache de l'application (`coach.parcours.packs.Packs`)."""
    from coach.parcours.packs import HttpPackSource, Packs, pack_repo

    return Packs(data_dir() / "parcours", HttpPackSource(pack_repo()))


def default_store() -> ZoneStore:
    packs = default_packs()
    return ZoneStore(packs.root, HttpDownloader(), packs=packs)
